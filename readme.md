# Описание
Это продвинутая версия pipboy: https://github.com/Processori7/pipboy  
Отличия: 
1. Ведение истории запросов и ответов.
2. При запуске файла с рабочего стола (не из папки) от имени администратора копирует файл в C:\ansi и добавлет его в пользовательскую переменную Path, поэтому просто в любой момент остается ввести в CMD: ansi и можно приступать к работе.
3. Эта версия никак не связана с Fallout, это просто дополнительный помощник при работе с командной строкой.

# API
По умолчанию используется бесплатный OpenAI-совместимый API (ключ не требуется):
- Base URL: `https://api.apisfreellm.com/v1`
- Модель: `free-ai`
- API-ключ: любая непустая строка, например `free`

Настройки хранятся в `config.ini` (рядом со скриптом или в `C:\ansi\config.ini`, если папка существует):
```ini
[api]
provider = apisfreellm
base_url = https://api.apisfreellm.com/v1
api_key = free

[model]
name = free-ai

[history]
write_history = False
```
Лимиты API apisfreellm: 1 запрос в секунду, 2 параллельных запроса, 10 000 запросов или 10 000 000 токенов в сутки на IP.

## Как вернуться на Pollinations (как было до 1.6)
Провайдер Pollinations остался в коде. Достаточно в `config.ini` поменять одну строку:
```ini
[api]
provider = pollinations
```
`base_url` (`https://text.pollinations.ai`) и модель (`openai`) подставятся автоматически, `api_key` не используется. Если хотите другую модель Pollinations — укажите её в `[model] name = ...` (список: команда `модель` в чате или `python ansi.py --provider pollinations --models`).

Вариант без `provider` (определение по URL):
```ini
[api]
base_url = https://text.pollinations.ai
```
Обратно на apisfreellm — `provider = apisfreellm` (или вернуть `base_url = https://api.apisfreellm.com/v1` и `[model] name = free-ai`).
На один запуск: `python ansi.py --provider pollinations --prompt "Привет"`.

# Использование
1. Клонировать репозиторий:  
```git clone https://github.com/Processori7/ansi.git```
2. Перейти в папку:  
```cd /d ansi```
3. Создать виртуальное окружение:  
```python -m venv venv```
4. Активировать виртуальное окружение:  
```venv\Scripts\activate```
5. Установить зависимости:  
```pip install -r requirements.txt```
6. Запустить файл:  
```python ansi.py```

## Режимы запуска
- `python ansi.py` — интерактивный чат (потоковый вывод ответа).
- `python ansi.py --prompt "Вопрос"` (или `-p`, `--ask`) — один запрос и выход.
- `python ansi.py --provider pollinations --prompt "Вопрос"` — разовый запрос через Pollinations (как раньше).
- `python ansi.py --models` — показать доступные модели.
- `python ansi.py --check` — проверить API (`/health`, `/v1/models`, обычный и потоковый `/v1/chat/completions`).
- `python ansi.py --base-url URL --api-key KEY --model NAME ...` — переопределить настройки на один запуск.

## Проверка API
```python test_api.py```
Скрипт последовательно проверяет варианты API (`/health`, `/v1/models`, `/v1/chat/completions` с ключом и без, потоковый режим, `/v1/completions`, `GET|POST /ask`), а также импорт и CLI `ansi.py`.
