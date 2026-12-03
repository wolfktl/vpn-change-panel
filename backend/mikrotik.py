"""
Минимальный клиент RouterOS API (без внешних зависимостей).

Написан, потому что routeros_api / librouteros / RouterOS-7-api ломаются на
ответе `!empty`, которым RouterOS 7 отвечает на фильтр по пустому списку.
Здесь ответ разбирается вручную: !re / !done / !trap / !fatal / !empty.

Работает поверх обычного или TLS-сокета (для api-ssl без сертификата —
анонимный ADH-контекст передаётся снаружи).
"""
import socket
import ssl as _ssl


def _enc_len(n):
    if n < 0x80:
        return bytes([n])
    if n < 0x4000:
        n |= 0x8000
        return bytes([(n >> 8) & 0xFF, n & 0xFF])
    if n < 0x200000:
        n |= 0xC00000
        return bytes([(n >> 16) & 0xFF, (n >> 8) & 0xFF, n & 0xFF])
    if n < 0x10000000:
        n |= 0xE0000000
        return bytes([(n >> 24) & 0xFF, (n >> 16) & 0xFF, (n >> 8) & 0xFF, n & 0xFF])
    return bytes([0xF0, (n >> 24) & 0xFF, (n >> 16) & 0xFF, (n >> 8) & 0xFF, n & 0xFF])


class MikrotikError(Exception):
    pass


class MikrotikAPI:
    def __init__(self, host, username, password, port=8728,
                 use_ssl=False, ssl_context=None, timeout=15):
        self.sock = socket.create_connection((host, port), timeout)
        self.sock.settimeout(timeout)
        if use_ssl:
            ctx = ssl_context or _ssl.create_default_context()
            self.sock = ctx.wrap_socket(self.sock)
        self._login(username, password)

    # ---- низкий уровень ----
    def _read(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise MikrotikError("соединение закрыто")
            buf += chunk
        return buf

    def _read_len(self):
        c = self._read(1)[0]
        if (c & 0x80) == 0x00:
            return c
        if (c & 0xC0) == 0x80:
            return ((c & 0x3F) << 8) + self._read(1)[0]
        if (c & 0xE0) == 0xC0:
            b = self._read(2)
            return ((c & 0x1F) << 16) + (b[0] << 8) + b[1]
        if (c & 0xF0) == 0xE0:
            b = self._read(3)
            return ((c & 0x0F) << 24) + (b[0] << 16) + (b[1] << 8) + b[2]
        b = self._read(4)
        return (b[0] << 24) + (b[1] << 16) + (b[2] << 8) + b[3]

    def _send(self, words):
        data = b""
        for w in words:
            if isinstance(w, str):
                w = w.encode("utf-8")
            data += _enc_len(len(w)) + w
        data += _enc_len(0)  # пустое слово — конец предложения
        self.sock.sendall(data)

    def _read_sentence(self):
        words = []
        while True:
            n = self._read_len()
            if n == 0:
                return words
            words.append(self._read(n))

    def talk(self, words):
        """Отправить команду, вернуть список записей (!re) как dict."""
        self._send(words)
        records = []
        while True:
            sentence = self._read_sentence()
            if not sentence:
                continue
            reply = sentence[0]
            attrs = {}
            for w in sentence[1:]:
                if w.startswith(b"="):
                    k, _, v = w[1:].partition(b"=")
                    attrs[k.decode("utf-8", "replace")] = v.decode("utf-8", "replace")
            if reply == b"!re":
                records.append(attrs)
            elif reply == b"!trap":
                raise MikrotikError(attrs.get("message", "RouterOS trap"))
            elif reply == b"!fatal":
                raise MikrotikError("RouterOS fatal: соединение разорвано")
            elif reply in (b"!done", b"!empty"):
                # !empty — пустой результат фильтра в RouterOS 7, считаем завершением
                return records

    def _login(self, username, password):
        # post-6.43 / v7: отправляем имя и пароль открытым текстом, ждём !done
        self.talk(["/login", "=name=" + username, "=password=" + password])

    def close(self):
        try:
            self.sock.close()
        except Exception:  # noqa: BLE001
            pass
