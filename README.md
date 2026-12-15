# COSMIC CLICKER — Планета ЭОН

Telegram Mini App с серверной игровой логикой на Python, FastAPI и aiogram.

## Что обновлено
- Новый интерфейс в фиолетово-бирюзовой палитре.
- Планета ЭОН: сферическая поверхность, атмосфера, светящиеся жилы, орбитальные кольца и развивающиеся объекты.
- Главная валюта в интерфейсе — звёздная пыль.
- Разделы улучшений, исследований, экспедиций, достижений и рейтинга.
- Сохранена совместимость API и таблицы `players` с предыдущей версией проекта.
- PostgreSQL через `DATABASE_URL`; локально без неё используется SQLite.

## Локальный запуск
1. Установи Python 3.11+.
2. Выполни `pip install -r requirements.txt`.
3. Скопируй `.env.example` в `.env`.
4. В `.env` укажи `BOT_TOKEN`, `WEBAPP_URL`, а для локального теста `DEV_MODE=true`.
5. Запусти `python -m bot.main`.

Для открытия Mini App из Telegram нужен публичный HTTPS-адрес. В Render укажи `DEV_MODE=false` и `DATABASE_URL` от PostgreSQL.

## Render
- Build command: `pip install -r requirements.txt`
- Start command: `python -m bot.main`
- Environment: `BOT_TOKEN`, `WEBAPP_URL`, `DEV_MODE=false`, `DATABASE_URL`
- Проверь `https://АДРЕС-СЕРВИСА/health`: ожидается `{"status":"ok","database":"postgresql"}`.

## Важно
Не загружай `.env` и не публикуй токен бота или URL базы данных. Реальные секреты в архив не включены.
