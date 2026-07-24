# Tattoo Bot

Aiogram Telegram bot for Arina appointment requests.

## Runtime

- `Arina_bot` uses Docker Compose deployment through Tailscale/Funnel.
- `main` remains the Railway/webhook deployment branch without Tailscale/Funnel.
- Bot mode: webhook by default, polling fallback via `BOT_MODE=polling`.
- Database: SQLite via `DB_PATH`.
- FSM storage: Redis via `REDIS_URL`.
- Public webhook endpoint: an external HTTPS reverse proxy forwards traffic to the bot.
- Client main menu and master main menu are separate.
- Master/admin access is controlled by `ADMIN_IDS`.
- Master contact text is read from `MASTER_CONTACT`.
- Calendar dates and daily reminders use `BOT_TIMEZONE`; default fallback is
  `Europe/Moscow`.

## Main Flows

- Client main menu has `Запись`, `Посмотреть свободные окошки`, `Мои заявки`,
  and `Мой ТГК`.
- Clients start from the `Запись` button and choose `Нужен эскиз` or
  `Есть эскиз`.
- `Нужен эскиз` lets the client create a request without a sketch or open
  `Чат с мастером`.
- `Есть эскиз` accepts only a Telegram photo, attaches it to the appointment
  request, or lets the client open `Чат с мастером`.
- The client sketch catalog is not part of the Arina flow.
- The master sees client sketch photos next to admin appointment cards.
- Clients can view free slots, see their requests, and open `Мой ТГК`.
- The client calendar is view-only: booking starts from the `Запись` menu.
- Appointment slots are treated as busy for both `pending` and `confirmed`
  appointments. `rejected` and `cancelled` appointments free the slot.
- The master can view appointments, manage the appointment calendar, configure
  working hours, and process requests.
- Admin style/sketch management is disabled in this branch.
- This branch does not change the database schema and does not require a
  migration.

## Deployment

### Railway / main

Use the `main` branch for Railway deployment without Tailscale/Funnel.

The app starts with:

```bash
python -m bot.main
```

`bot.main` applies database migrations before starting polling or webhook mode.

### Docker Compose / Arina_bot

Use the `Arina_bot` branch for this bot variant through Tailscale Funnel. Create
a local `.env` from `.env.example` and set real values:

```env
BOT_TOKEN="your-telegram-bot-token"
BOT_MODE="webhook"
COMPOSE_PROJECT_NAME="arina_bot"
BOT_CONTAINER_NAME="arina_bot_bot"
REDIS_CONTAINER_NAME="arina_bot_redis"
TAILSCALE_CONTAINER_NAME="arina_bot_tailscale"
DB_PATH="/app/data/tattoo_bot.db"
DATA_DIR="./data"
ADMIN_IDS="123456789"
MASTER_CONTACT="@master_username"
BOT_TIMEZONE="Europe/Moscow"
WEBHOOK_URL="https://your-tailnet-host.your-tailnet.ts.net"
WEBHOOK_PATH="/webhook"
WEBHOOK_SECRET_TOKEN="replace-with-random-webhook-secret"
TS_AUTHKEY="your-tailscale-auth-key"
TAILSCALE_HOSTNAME="arina-bot"
```

Build and start:

```bash
mkdir -p data
docker compose build
docker compose up -d
```

In webhook mode the bot registers:

```text
WEBHOOK_URL + WEBHOOK_PATH
```

with Telegram and validates Telegram's webhook secret header using
`WEBHOOK_SECRET_TOKEN`. The `tailscale` service starts before the bot, proxies
traffic to the bot service, and exposes the same public `WEBHOOK_URL` through
Tailscale Funnel.

The `main` branch Docker Compose file contains only `bot` and `redis`.
The `Arina_bot` branch keeps the additional `tailscale` service,
`tailscale_state` volume, `TS_AUTHKEY`, and `TAILSCALE_HOSTNAME`.
Keep `COMPOSE_PROJECT_NAME="arina_bot"`, unique `*_CONTAINER_NAME` values, and
`TAILSCALE_HOSTNAME="arina-bot"` for this bot instance so Docker containers,
volumes, and Tailscale machine identity do not collide with other deployed bot
variants.

SQLite data is stored on the server in `${DATA_DIR:-./data}` and mounted into
the bot container at `/app/data`. With the default values, the database file is
created at `./data/tattoo_bot.db` on the host and at `/app/data/tattoo_bot.db`
inside the container. The bot container prepares `/app/data` and `/app/logs` for
the internal `bot` user during startup, so a fresh bind-mounted data directory
can be used without manual container-side `chown`. Redis data is stored in the
`redis_data` Docker volume. Tailscale state is stored in the `tailscale_state`
volume. Treat the SQLite directory and backups as sensitive: appointment records
can include Telegram user IDs, usernames, comments, and Telegram `file_id`
values for client sketch photos. Do not commit `data/` or `.db` files.

`BOT_TIMEZONE` must be an IANA timezone name supported by Python `zoneinfo`,
for example `Europe/Moscow`. If the value is empty or invalid, the bot safely
falls back to `Europe/Moscow`. Calendar "today" checks and the daily reminder
job use this timezone. If the container has no system timezone database, the
last fallback is fixed UTC+3 for the default `Europe/Moscow` setting.

## Client Texts

Client-facing text can be customized in `config/client_texts.json`. The file is
loaded by the bot on startup/use and already contains the default texts.

In `Arina_bot`, the active client flow does not use the sketch catalog. The
`catalog_*` text keys are kept only because the internal legacy catalog code
still exists, but its routers are not registered in this branch.

Supported keys:

- `welcome_new_user`
- `welcome_existing_user`
- `master_contact`
- `master_contact_missing`
- `appointment_created`
- `appointment_confirmed`
- `appointment_rejected`
- `reminder_tomorrow`
- `stale_session`
- `my_socials`
- `main_menu`
- `choose_action`
- `booking_menu_prompt`
- `need_sketch_menu_prompt`
- `custom_sketch_menu_prompt`
- `custom_sketch_photo_prompt`
- `custom_sketch_photo_required`
- `appointment_choose_date`
- `appointment_choose_available_day`
- `appointment_no_slots_for_date`
- `appointment_date_unavailable`
- `appointment_date_in_past`
- `appointment_temporary_day_off`
- `appointment_weekly_day_off`
- `appointment_choose_time`
- `appointment_choose_time_button`
- `appointment_comment_prompt`
- `appointment_cancelled`
- `appointment_create_missing_data`
- `appointment_create_failed`
- `appointment_missing_data`
- `appointment_sketch_missing`
- `appointment_sketch_unavailable`
- `appointment_summary`
- `appointment_card`
- `appointment_list_item`
- `appointment_back_to_sketch_card`
- `appointments_choose_from_list`
- `appointments_empty`
- `appointments_list`
- `appointment_not_found`
- `appointment_not_selected`
- `user_unknown`
- `appointment_user_cancelled`
- `appointment_cancel_confirmed_not_allowed`
- `appointment_cancel_unavailable`
- `catalog_empty`
- `catalog_empty_short`
- `catalog_choose_style_button`
- `catalog_style_empty`
- `catalog_choose_sketch_button`
- `catalog_sketch_unavailable`
- `catalog_return_failed`
- `catalog_open_failed`
- `catalog_choose_style_title`
- `catalog_choose_sketch_title`
- `catalog_page_title`
- `client_calendar_opened`
- `client_calendar_use_inline_buttons`
- `client_calendar_no_slots`
- `client_calendar_day_slots`
- `client_calendar_month`

Allowed placeholders:

- `master_contact`: `{contact}`
- `appointment_confirmed`: `{appointment_date}`, `{appointment_time}`,
  `{sketch_name}`
- `reminder_tomorrow`: `{appointment_date}`, `{appointment_time}`,
  `{sketch_name}`
- `appointment_choose_date`: `{month_title}`
- `appointment_summary`: `{sketch_name}`, `{appointment_date}`,
  `{appointment_time}`, `{comment}`
- `appointment_card`: `{appointment_id}`, `{sketch_name}`, `{appointment_date}`,
  `{appointment_time}`, `{status}`, `{comment}`
- `appointment_list_item`: `{appointment_id}`, `{appointment_date}`,
  `{appointment_time}`, `{status}`
- `appointments_list`: `{appointments}`
- `catalog_page_title`: `{title}`, `{page}`, `{pages}`
- `client_calendar_day_slots`: `{appointment_date}`, `{available_times}`
- `client_calendar_month`: `{month_title}`

Limitations:

- Telegram messages are limited to 4096 characters.
- Empty, too long, missing, or invalid text values fall back to built-in defaults.
- Default `my_socials` text is `ТГК еще не добавлен`.
- Do not use unknown placeholders or positional placeholders such as `{}`.
- HTML/Markdown parse mode is not enabled for custom texts.
- Do not put tokens, passwords, webhook secrets, or deployment auth keys in this
  file.

## Useful Commands

```bash
docker compose config --no-interpolate
docker compose logs -f bot
docker compose run --rm bot alembic upgrade head
docker compose down
```

For local polling without webhook, set:

```env
BOT_MODE="polling"
REDIS_URL="redis://localhost:6379/0"
```

## Tests

```bash
pytest
ruff check .
black --check .
pre-commit run -a
```

Do not commit real `.env` values, bot tokens, or webhook secrets.
