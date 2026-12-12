# COSMIC CLICKER — Telegram Mini App (v1)

Локальный стартовый проект: Telegram Mini App + Python/aiogram + SQLite.

## Возможности v1
- Telegram WebApp UI в пиксельной космической стилистике.
- Клики, 6 улучшений, пассивная добыча.
- Серверный расчёт ресурсов и стоимости (клиент не может сам начислить валюту).
- SQLite-профили, автосохранение на сервере, офлайн-доход с лимитом 24 часа.
- Ежедневная награда, достижения, таблица лидеров.
- Проверка подписи Telegram `initData` в production-режиме.

## Требования
- Python 3.11+
- публичный HTTPS URL для Telegram Mini App (на локальном компьютере для теста можно использовать туннель HTTPS)
- токен бота от @BotFather

## Запуск локально

1. Создайте и активируйте виртуальное окружение:
   ```bash
   python -m venv .venv
   source .venv/bin/activate  # Windows: .venv\\Scripts\\activate
   pip install -r requirements.txt
   ```
2. Скопируйте `.env.example` в `.env` и заполните `BOT_TOKEN`.
3. Запустите API и бота:
   ```bash
   python -m bot.main
   ```
   API будет доступно на `http://127.0.0.1:8000`.
4. Для Telegram Mini App нужен HTTPS. Пробросьте порт 8000 через HTTPS-туннель (например, Cloudflare Tunnel или ngrok), затем укажите публичный URL в `WEBAPP_URL` в `.env` и перезапустите бота.
5. В @BotFather настройте Menu Button / Mini App URL на тот же `WEBAPP_URL`.

Для локального браузерного теста откройте `http://127.0.0.1:8000`. Вне Telegram используйте демо-режим только при `DEV_MODE=true`.

## Переменные окружения
- `BOT_TOKEN` — токен Telegram-бота.
- `WEBAPP_URL` — HTTPS URL Mini App.
- `DEV_MODE` — `true` разрешает локальный тест без Telegram initData. Перед публикацией обязательно `false`.
- `DATABASE_PATH` — путь к SQLite-файлу.

## Структура
- `bot/main.py` — Telegram-бот, API, игровая логика и SQLite.
- `web/index.html` — интерфейс Mini App.
- `requirements.txt` — зависимости.
- `.env.example` — шаблон конфигурации.

## Важно перед публикацией
- Установить `DEV_MODE=false`.
- Использовать HTTPS.
- Не публиковать токен бота и `.env`.
- Для большого онлайна перейти с SQLite на PostgreSQL и добавить миграции, резервные копии и мониторинг.
