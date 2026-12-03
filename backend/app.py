"""
VPN Change Panel backend.

Выполняет на сервере две команды и отдаёт результат панели:
    Внешний : curl ifconfig.me
    РФ      : curl 2ip.io

Плюс /api/whoami — локальный IP ПК по входящему соединению (так его видит
сервер). curl и remote_addr работают на стороне сервера, поэтому CORS и
mDNS-маскировка WebRTC роли не играют.
"""
import concurrent.futures
import hmac
import json
import os
import secrets
import subprocess
import time

from flask import (Flask, jsonify, redirect, request, session,
                   send_from_directory)
from werkzeug.security import check_password_hash

try:
    import routeros_api
except ImportError:  # VPN-часть просто отключится, панель продолжит работать
    routeros_api = None

app = Flask(__name__, static_folder=None)
WEB_DIR = "/app/web"


def _app_version():
    v = os.environ.get("APP_VERSION")
    if v:
        return v
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION")) as f:
            return f.read().strip() or "dev"
    except Exception:  # noqa: BLE001
        return "dev"


APP_VERSION = _app_version()

# ---- авторизация (учётные данные из .env) ----
PANEL_USER = os.environ.get("PANEL_USER", "")
PANEL_PASS = os.environ.get("PANEL_PASS", "")
PANEL_PASS_HASH = os.environ.get("PANEL_PASS_HASH", "")  # приоритетнее PANEL_PASS
AUTH_ENABLED = bool(PANEL_USER and (PANEL_PASS or PANEL_PASS_HASH))

# SECRET_KEY для подписи cookie-сессии; без него в .env ключ генерится при старте
# (тогда сессии слетают при рестарте контейнера — лучше задать явно).
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")
# при работе за HTTPS добавь в .env COOKIE_SECURE=1
if os.environ.get("COOKIE_SECURE") == "1":
    app.config["SESSION_COOKIE_SECURE"] = True

OPEN_PATHS = {"/login", "/api/login", "/healthz", "/favicon.svg", "/api/version"}

# ---- MikroTik (правка address-list) ----
MT_HOST = os.environ.get("MIKROTIK_HOST", "")
MT_PORT = int(os.environ.get("MIKROTIK_PORT", "8728") or "8728")
MT_USER = os.environ.get("MIKROTIK_USER", "")
MT_PASS = os.environ.get("MIKROTIK_PASS", "")
MT_SSL = os.environ.get("MIKROTIK_SSL", "0") == "1"      # 1 = api-ssl (обычно 8729)
# api-ssl без сертификата (RouterOS отдаёт анонимный TLS) — только ADH-шифры.
# Поставь 0, если на роутере api-ssl назначен сертификат (тогда обычный TLS).
MT_SSL_ANON = os.environ.get("MIKROTIK_SSL_ANON", "1") == "1"
MT_LIST = os.environ.get("MIKROTIK_LIST", "LOCAL_IP_TO_VPN")
MT_ENABLED = bool(routeros_api and MT_HOST and MT_USER)


def _mt_pool():
    if MT_SSL:
        import ssl
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        if MT_SSL_ANON:
            # api-ssl без сертификата: предлагаем ТОЛЬКО анонимные (ADH) шифры —
            # смесь с обычными ломает handshake на сервере без сертификата.
            try:
                ctx.set_ciphers("ADH:@SECLEVEL=0")
            except ssl.SSLError:
                pass
        pool = routeros_api.RouterOsApiPool(
            MT_HOST, username=MT_USER, password=MT_PASS, port=MT_PORT,
            use_ssl=True, ssl_context=ctx, plaintext_login=True,
        )
    else:
        pool = routeros_api.RouterOsApiPool(
            MT_HOST, username=MT_USER, password=MT_PASS, port=MT_PORT,
            use_ssl=False, plaintext_login=True,
        )
    pool.set_timeout(10)
    return pool


def _al_fetch(res, address=None):
    """Все записи нужного address-list (фильтр в Python — надёжнее серверного)."""
    out = []
    for item in res.get():
        d = dict(item)
        if d.get("list") != MT_LIST:
            continue
        if address is not None and d.get("address", "").split("/")[0] != address:
            continue
        out.append(d)
    return out


def current_external_ip():
    """Текущий внешний IP (curl ifconfig.me), без geo."""
    r = run_curl("external", with_geo=False)
    return r.get("ip") if r.get("ok") else None


def current_local_ip():
    """Локальный IP ПК по входящему соединению — источник для address-list."""
    ip, _ = client_ip()
    return ip or None


def check_credentials(user, pw):
    if not hmac.compare_digest(user or "", PANEL_USER):
        return False
    if PANEL_PASS_HASH:
        return check_password_hash(PANEL_PASS_HASH, pw or "")
    return hmac.compare_digest(pw or "", PANEL_PASS)


@app.before_request
def require_auth():
    if not AUTH_ENABLED or request.path in OPEN_PATHS:
        return None
    if session.get("auth"):
        return None
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    return redirect("/login")

# key -> команда. Правь адрес/флаги здесь — панель поля подхватит сама.
COMMANDS = {
    "external": ["curl", "-s", "--max-time", "10", "ifconfig.me"],
    "ru":       ["curl", "-s", "--max-time", "10", "2ip.io"],
}

LABELS = {"external": "curl ifconfig.me", "ru": "curl 2ip.io"}


def geo(ip):
    """Geo-инфо по IP через ipwho.is (страна, город, провайдер). Best-effort."""
    try:
        proc = subprocess.run(
            ["curl", "-s", "--max-time", "8", "https://ipwho.is/" + ip],
            capture_output=True, text=True, timeout=10,
        )
        data = json.loads(proc.stdout or "{}")
        if data.get("success") is False:
            return {}
        conn = data.get("connection") or {}
        flag = data.get("flag") or {}
        return {
            "country": data.get("country") or "",
            "flag": flag.get("emoji") or "",
            "city": data.get("city") or "",
            "isp": conn.get("isp") or conn.get("org") or "",
        }
    except Exception:  # noqa: BLE001
        return {}


def run_curl(key, with_geo=True):
    """Запускает команду и возвращает {ok, ip|error, ms, cmd, country, city, isp}."""
    cmd = COMMANDS[key]
    t0 = time.time()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=12)
        ms = int((time.time() - t0) * 1000)  # ms — только основной запрос, без geo
        out = (proc.stdout or "").strip()
        ip = out.split()[0] if out else ""
        if not ip:
            err = (proc.stderr or "").strip() or "пустой ответ"
            return {"ok": False, "error": err[:200], "ms": ms, "cmd": LABELS[key]}
        res = {"ok": True, "ip": ip, "ms": ms, "cmd": LABELS[key]}
        if with_geo:
            res.update(geo(ip))
        return res
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "timeout",
                "ms": int((time.time() - t0) * 1000), "cmd": LABELS[key]}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)[:200],
                "ms": int((time.time() - t0) * 1000), "cmd": LABELS[key]}


def client_ip():
    """IP клиента. За reverse-proxy берём первый из X-Forwarded-For."""
    xff = request.headers.get("X-Forwarded-For", "")
    if xff:
        return xff.split(",")[0].strip(), "x-forwarded-for"
    return (request.remote_addr or ""), "remote_addr"


@app.after_request
def add_cors(resp):
    # чтобы панель можно было открыть и с другого origin
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/api/ips")
def api_ips():
    """Оба curl параллельно."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        futs = {k: ex.submit(run_curl, k) for k in COMMANDS}
        res = {k: f.result() for k, f in futs.items()}
    res["ts"] = int(time.time())
    return jsonify(res)


@app.route("/api/ip/<key>")
def api_one(key):
    if key not in COMMANDS:
        return jsonify({"ok": False, "error": "unknown source"}), 404
    return jsonify(run_curl(key))


@app.route("/api/whoami")
def api_whoami():
    """Локальный IP ПК — как его видит сервер по входящему соединению."""
    ip, via = client_ip()
    if not ip:
        return jsonify({"ok": False, "error": "не удалось определить"})
    return jsonify({"ok": True, "ip": ip, "via": via})


@app.route("/api/vpn/status")
def api_vpn_status():
    if not MT_ENABLED:
        return jsonify({"ok": False, "enabled": False,
                        "error": "MikroTik не настроен в .env"})
    ip = current_local_ip()
    pool = _mt_pool()
    try:
        res = pool.get_api().get_resource("/ip/firewall/address-list")
        entries = _al_fetch(res)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"ok": False, "enabled": True,
                        "error": str(exc)[:200], "current_ip": ip})
    finally:
        try:
            pool.disconnect()
        except Exception:  # noqa: BLE001
            pass
    addrs = [e.get("address", "").split("/")[0] for e in entries]
    return jsonify({
        "ok": True, "enabled": True, "list": MT_LIST, "current_ip": ip,
        "in_list": bool(ip) and ip in addrs,
        "entries": [{"address": e.get("address"), "comment": e.get("comment", "")}
                    for e in entries],
    })


def _vpn_mutate(remove=False):
    if not MT_ENABLED:
        return jsonify({"ok": False, "error": "MikroTik не настроен в .env"}), 400
    ip = current_local_ip()
    if not ip:
        return jsonify({"ok": False, "error": "не удалось определить локальный IP"}), 502
    pool = _mt_pool()
    try:
        res = pool.get_api().get_resource("/ip/firewall/address-list")
        existing = _al_fetch(res, address=ip)
        if remove:
            for e in existing:
                res.remove(id=e["id"])
            msg = "удалён" if existing else "в списке не было"
            return jsonify({"ok": True, "ip": ip, "removed": len(existing), "msg": msg})
        if existing:
            return jsonify({"ok": True, "ip": ip, "msg": "уже в списке"})
        res.add(list=MT_LIST, address=ip, comment="vpn-change-panel")
        return jsonify({"ok": True, "ip": ip, "msg": "добавлен"})
    except Exception as exc:  # noqa: BLE001
        return jsonify({"ok": False, "error": str(exc)[:200]}), 502
    finally:
        try:
            pool.disconnect()
        except Exception:  # noqa: BLE001
            pass


@app.route("/api/vpn/add", methods=["POST"])
def api_vpn_add():
    return _vpn_mutate(remove=False)


@app.route("/api/vpn/remove", methods=["POST"])
def api_vpn_remove():
    return _vpn_mutate(remove=True)


@app.route("/healthz")
def healthz():
    return jsonify({"ok": True})


@app.route("/login")
def login_page():
    if not AUTH_ENABLED or session.get("auth"):
        return redirect("/")
    return send_from_directory(WEB_DIR, "login.html")


@app.route("/api/login", methods=["POST"])
def api_login():
    data = request.get_json(silent=True) or request.form
    if check_credentials(data.get("user", ""), data.get("pass", "")):
        session["auth"] = True
        session["user"] = data.get("user", "")
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": "неверный логин или пароль"}), 401


@app.route("/api/logout", methods=["POST"])
def api_logout():
    session.clear()
    return jsonify({"ok": True})


@app.route("/api/me")
def api_me():
    return jsonify({"ok": True, "auth": AUTH_ENABLED,
                    "user": session.get("user", ""), "version": APP_VERSION,
                    "mikrotik": MT_ENABLED, "current_ip": current_local_ip()})


@app.route("/api/version")
def api_version():
    return jsonify({"version": APP_VERSION})


@app.route("/")
def index():
    return send_from_directory(WEB_DIR, "index.html")


@app.route("/<path:path>")
def static_files(path):
    return send_from_directory(WEB_DIR, path)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080)
