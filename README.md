# Бот star.pets на бесплатном Render (всё делается с телефона)

Файлы: bot.py, requirements.txt (загрузите оба на GitHub).

## 1. GitHub
1. Зарегистрируйтесь на github.com.
2. New repository -> имя `starpets-bot` -> Private -> Create.
3. Add file -> Upload files -> загрузите bot.py и requirements.txt -> Commit changes.

## 2. База данных (чтобы слежения не пропадали)
1. Зарегистрируйтесь на neon.tech, создайте проект.
2. Скопируйте Connection string (начинается с postgresql://).

## 3. Render
1. render.com -> Sign up через GitHub.
2. New -> Web Service -> выберите репозиторий starpets-bot.
3. Language: Python 3. Instance Type: Free.
4. Build Command: pip install -r requirements.txt
5. Start Command: python bot.py
6. Environment Variables:
   - BOT_TOKEN = токен от @BotFather
   - PYTHON_VERSION = 3.12.3
   - DATABASE_URL = строка из Neon
   - API_URL = адрес JSON сайта (если нашли, см. /debug)
7. Create Web Service. Подождите "Live" в логах.

## 4. Не даём заснуть (рекомендуется)
Бот сам пингует свой адрес каждые 10 минут. Для надёжности добавьте
uptimerobot.com -> New monitor -> HTTP(s) -> URL https://ВАШ-СЕРВИС.onrender.com/health -> интервал 5 минут.

## 5. Проверка
В Telegram: /start, /debug, /add Shadow Dragon 25
