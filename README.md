# VPN Change Panel

Веб-панель, которая показывает три адреса:

| Поле | Как определяется | Где выполняется |
|------|------------------|-----------------|
| 🖥 Локальный IP | WebRTC ICE | в браузере |
| 🌍 Внешний | `curl ifconfig.me` | на сервере (backend) |
| 🇷🇺 РФ | `curl 2ip.io` | на сервере (backend) |

Два внешних адреса определяет backend реальными `curl`-командами, поэтому
CORS этих сервисов роли не играет (в отличие от варианта «из браузера»).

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

`docker-compose.yml` читает его как `"${PORT:-8080}:8080"`. После изменения —
`docker compose up -d`.

## Структура

```
.
├── .env                # PORT (внешний порт)
├── .env.example
├── docker-compose.yml
├── backend/
│   ├── Dockerfile
│   ├── requirements.txt
│   └── app.py          # Flask + gunicorn, выполняет curl
└── web/
    └── index.html      # панель (отдаётся тем же контейнером)
```

## API

- `GET /api/ips` → `{"external":{"ok":true,"ip":"...","ms":..},"ru":{...},"ts":..}`
- `GET /api/ip/external` / `GET /api/ip/ru` — по одному источнику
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
  Нужен только IPv4 — добавь флаг `-4` в команду: `["curl","-s","-4","--max-time","10","ifconfig.me"]`.
- Backend слушает `0.0.0.0:8080` внутри контейнера; наружу маппится через `PORT` из `.env`.
