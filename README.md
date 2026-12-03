# VPN Change Panel

![VPN Change Panel](docs/screenshot.png)

Веб-панель, которая показывает три адреса:

| Поле | Как определяется | Где выполняется |
|------|------------------|-----------------|
| 🖥 Локальный IP | IP входящего соединения (`/api/whoami`) + WebRTC | на сервере / в браузере |
| 🌍 Внешний | `curl ifconfig.me` | на сервере (backend) |
| 🇷🇺 РФ | `curl 2ip.io` | на сервере (backend) |

Внешние адреса определяет backend реальными `curl`-командами, поэтому CORS этих
сервисов роли не играет. Локальный IP ПК берётся по входящему соединению (так
его видит сервер) — это надёжнее WebRTC, который в Chrome по умолчанию маскирует
`192.168.x.x` за mDNS-именем `*.local`.

## Запуск

```bash
cp .env.example .env     # при необходимости поменять порт
docker compose up -d --build
```

Панель: `http://<host>:${PORT}` (по умолчанию `8080`).

## Порт

Внешний порт задаётся в `.env`:

```env
PORT=8080
```

Сервис работает в `network_mode: host` и слушает `${PORT}` напрямую на хосте.

## Авторизация

Вход в панель по логину/паролю из `.env`:

```env
PANEL_USER=admin
PANEL_PASS=changeme
SECRET_KEY=<случайная строка>
```

- Если `PANEL_USER` и пароль заданы — панель требует вход (`/login`, cookie-сессия).
  Если не заданы — авторизация выключена.
- Вместо `PANEL_PASS` лучше хранить хэш в `PANEL_PASS_HASH` (если задан — используется он):
  ```bash
  docker compose run --rm vpn-change-panel \
    python -c "from werkzeug.security import generate_password_hash as g; print(g('ваш-пароль'))"
  ```
- `SECRET_KEY` — подпись cookie. Сгенерировать: `python -c "import secrets; print(secrets.token_hex(32))"`.
  Без него ключ генерится при старте, и сессии слетают при рестарте.
- За HTTPS выстави `COOKIE_SECURE=1`.

> `.env` с реальными паролями в git **не** попадает (в `.gitignore`); в репозитории
> только `.env.example`. Пароль по умолчанию `changeme` — обязательно смени.

## Локальный IP и host network

Чтобы backend видел **реальный** IP клиента (локальный IP ПК), сервис запускается
с `network_mode: host`. При обычном bridge-режиме Docker подменяет адрес клиента
на адрес docker-бриджа (`172.x`), и `/api/whoami` вернул бы его вместо `192.168.x.x`.

Нюансы:
- Работает, когда ПК и сервер в одной сети. Если между ними NAT/маршрутизация
  (разные подсети, VPN), `/api/whoami` покажет адрес ПК после трансляции.
- Нужен именно адрес сетевого интерфейса ПК, а ПК в другой подсети — отключи mDNS
  в Chrome: `chrome://flags/#enable-webrtc-hide-local-ips-with-mdns` → Disabled;
  тогда карточка подхватит адрес из WebRTC.
- `network_mode: host` — для Linux. Порт-маппинг в host-режиме не применяется:
  приложение само слушает `${PORT}`.

## MikroTik — правка address-list

Панель умеет добавлять/убирать текущий локальный IP ПК (источник для
selective routing) в address-list на MikroTik (по умолчанию `LOCAL_IP_TO_VPN`)
через RouterOS API. Локальный IP берётся по входящему соединению. Настройка в `.env`:

```env
MIKROTIK_HOST=192.168.x.x
MIKROTIK_PORT=8728          # api; для api-ssl — 8729 + MIKROTIK_SSL=1
MIKROTIK_USER=panelbot
MIKROTIK_PASS=...
MIKROTIK_SSL=0
MIKROTIK_LIST=LOCAL_IP_TO_VPN
```

Если `MIKROTIK_HOST`/`MIKROTIK_USER` пусты — VPN-блок в панели скрыт.

**Безопасность (на стороне роутера):** не используй admin. Заведи отдельного
пользователя с минимумом прав и ограничь источник подключения:

```
/user group add name=panel policy=api,read,write
/user add name=panelbot group=panel password=... address=<ip-сервера-панели>
```

Для защиты пароля в сети включи api-ssl (`/ip service set api-ssl ...`,
`MIKROTIK_PORT=8729`, `MIKROTIK_SSL=1`). Пароль хранится в `.env` — права
на файл `chmod 600`, в git не попадает.

Endpoints: `GET /api/vpn/status`, `POST /api/vpn/add`, `POST /api/vpn/remove`.

## Структура

```
.
├── .env                # PORT (внешний порт)
├── .env.example
├── docker-compose.yml
├── backend/
│   ├── Dockerfile
│   ├── requirements.txt
│   └── app.py          # Flask + gunicorn: curl + whoami
└── web/
    └── index.html      # панель (отдаётся тем же контейнером)
```

## API

- `GET /api/ips` → `{"external":{"ok":true,"ip":"...","ms":..},"ru":{...},"ts":..}`
- `GET /api/ip/external` / `GET /api/ip/ru` — по одному источнику
- `GET /api/whoami` → `{"ok":true,"ip":"192.168.x.x","via":"remote_addr"}`
- `GET /healthz`

## Поменять адреса / команды

Всё в одном месте — `backend/app.py`, словарь `COMMANDS`:

```python
COMMANDS = {
    "external": ["curl", "-s", "--max-time", "10", "ifconfig.me"],
    "ru":       ["curl", "-s", "--max-time", "10", "2ip.io"],
}
```

После правки: `docker compose up -d --build`.
Правка `web/index.html` пересборки не требует (том примонтирован) — просто обнови страницу.

## Заметки

- Если у сервера есть IPv6, `ifconfig.me` может вернуть IPv6-адрес.
  Нужен только IPv4 — добавь флаг `-4` в команду.
