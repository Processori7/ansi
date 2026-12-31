import argparse
import asyncio
import configparser
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import time
import webbrowser
from datetime import datetime

import requests
from colorama import init, Fore
from packaging import version

init()  # Инициализация colorama

# --- Значения по умолчанию для бесплатного OpenAI-совместимого API ---
DEFAULT_BASE_URL = "https://api.apisfreellm.com/v1"
DEFAULT_MODEL = "free-ai"
DEFAULT_API_KEY = "free"  # API не требует ключ, но клиенты просят непустую строку
# Альтернативный провайдер — Pollinations (как в версиях до 1.6)
POLLINATIONS_BASE_URL = "https://text.pollinations.ai"
POLLINATIONS_DEFAULT_MODEL = "openai"
REQUEST_TIMEOUT = (15, 120)  # (connect, read) — по документации не меньше 120 секунд
MAX_RETRIES = 3

CURRENT_VERSION = "1.6"
config_file = "config.ini"
ansi_folder = "C:\\ansi\\"
ansi_config_file_path = os.path.join(ansi_folder, config_file)
# В собранном exe (PyInstaller) __file__ указывает во временную папку, поэтому берём папку exe
if getattr(sys, "frozen", False):
    script_dir = os.path.dirname(os.path.abspath(sys.executable))
else:
    script_dir = os.path.dirname(os.path.abspath(__file__))
local_config_file_path = os.path.join(script_dir, config_file)
local_history_file_path = os.path.join(script_dir, "history.txt")

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


class ApiError(Exception):
    """Ошибка обращения к API."""


# Функция для удаления эмодзи (Unicode > 0xFFFF)
def remove_emojis(text):
    return re.sub(r'[\U00010000-\U0010ffff]', '', text)


def remove_sponsor_block(text):
    # Удаляет всё между **Sponsor и ---
    return re.sub(r'---\*\*Sponsor.*?', '', text, flags=re.DOTALL).strip()


def update_app(update_url):
    webbrowser.open(update_url)


def check_for_updates():
    try:
        response = requests.get(
            "https://api.github.com/repos/Processori7/ansi/releases/latest",
            timeout=5,
        )
        response.raise_for_status()
        latest_release = response.json()

        assets = latest_release.get("assets", [])
        download_url = None
        for asset in assets:
            if asset["name"].endswith(".exe"):
                download_url = asset["browser_download_url"]
                break
        if not download_url:
            print("Не удалось найти файл exe для последней версии.")
            return

        latest_version_str = latest_release["tag_name"]
        match = re.search(r'\d+\.\d+', latest_version_str)
        latest_version = match.group() if match else latest_version_str

        if version.parse(latest_version) > version.parse(CURRENT_VERSION):
            ans = input(f"Доступна новая версия {latest_version}. Хотите обновить?\nВведите да - для обновления.\n>>> ").lower()
            if ans == 'да':
                update_app(download_url)
    except Exception as e:
        print("Ошибка при проверке обновлений:", e)


# --- Работа с конфигурацией ---

def get_config_path():
    """C:\\ansi\\config.ini, если он есть, иначе локальный config.ini рядом со скриптом."""
    if os.path.exists(ansi_config_file_path):
        return ansi_config_file_path
    if os.path.exists(local_config_file_path):
        return local_config_file_path
    return None


def get_writable_config_path():
    """Куда сохранять конфиг: существующий файл или папка C:\\ansi (если доступна), иначе рядом со скриптом."""
    existing = get_config_path()
    if existing:
        return existing
    if os.path.isdir(ansi_folder) and os.access(ansi_folder, os.W_OK):
        return ansi_config_file_path
    return local_config_file_path


def read_config():
    """Возвращает настройки с подстановкой значений по умолчанию.

    Провайдер выбирается в секции [api]:
      provider = apisfreellm  (по умолчанию) — https://api.apisfreellm.com/v1
      provider = pollinations             — https://text.pollinations.ai (как в версиях до 1.6)
      provider = auto                     — по base_url: есть ли в нём "pollinations"
    """
    config = configparser.ConfigParser()
    path = get_config_path()
    if path:
        try:
            config.read(path, encoding="utf-8")
        except Exception as e:
            print(f"Ошибка при чтении {path}: {e}")

    raw_provider = config.get("api", "provider", fallback="auto").strip().lower()
    raw_base = config.get("api", "base_url", fallback="").strip()
    raw_model = config.get("model", "name", fallback="").strip()
    api_key = config.get("api", "api_key", fallback=DEFAULT_API_KEY).strip()

    if raw_provider in ("pollinations", "pollinations.ai"):
        provider = "pollinations"
    elif raw_provider in ("apisfreellm", "apisfreellm.com", "openai", "openai-compatible"):
        provider = "apisfreellm"
    else:  # auto
        provider = "pollinations" if "pollinations" in raw_base.lower() else "apisfreellm"

    if provider == "pollinations":
        base_url = raw_base if "pollinations" in raw_base.lower() else POLLINATIONS_BASE_URL
        # Если в конфиге осталась модель по умолчанию от apisfreellm, берём модель Pollinations
        model = raw_model if (raw_model and raw_model != DEFAULT_MODEL) else POLLINATIONS_DEFAULT_MODEL
    else:
        base_url = raw_base if (raw_base and "pollinations" not in raw_base.lower()) else DEFAULT_BASE_URL
        model = raw_model or DEFAULT_MODEL

    write_history = config.getboolean("history", "write_history", fallback=False)

    return {
        "provider": provider,
        "base_url": base_url.rstrip("/"),
        "api_key": api_key if api_key else DEFAULT_API_KEY,
        "model": model,
        "write_history": write_history,
    }


def _chat_url(base_url, provider):
    """URL чата: у apisfreellm это /chat/completions, у Pollinations — /openai."""
    base = base_url.rstrip("/")
    if provider == "pollinations":
        if base.endswith("/openai"):
            return base
        return f"{base}/openai"
    return f"{base}/chat/completions"


def _update_config(section, option, value):
    path = get_writable_config_path()
    config = configparser.ConfigParser()
    if os.path.exists(path):
        config.read(path, encoding="utf-8")
    if not config.has_section(section):
        config.add_section(section)
    config.set(section, option, str(value))
    with open(path, "w", encoding="utf-8") as configfile:
        config.write(configfile)


async def write_model_config(model_name):
    _update_config("model", "name", model_name)


async def set_history(enabled):
    _update_config("history", "write_history", "True" if enabled else "False")


# --- HTTP-слой ---

def _headers(api_key):
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def _extract_error(resp):
    try:
        data = resp.json()
        err = data.get("error")
        if isinstance(err, dict):
            return err.get("message") or json.dumps(err, ensure_ascii=False)
        if err:
            return str(err)
    except Exception:
        pass
    text = (resp.text or "").strip()
    return text[:500] if text else f"HTTP {resp.status_code}"


def _request(method, url, api_key, payload=None, stream=False):
    """HTTP-запрос с ретраями на 503 и 429 (кроме исчерпания дневного лимита)."""
    last_error = None
    for attempt in range(MAX_RETRIES):
        try:
            resp = requests.request(
                method,
                url,
                headers=_headers(api_key),
                json=payload,
                timeout=REQUEST_TIMEOUT,
                stream=stream,
            )
        except requests.exceptions.RequestException as e:
            last_error = ApiError(f"Сетевая ошибка: {e}")
            if attempt < MAX_RETRIES - 1:
                time.sleep(2 ** attempt + 1)
                continue
            raise last_error

        if resp.status_code == 200:
            return resp

        body = ""
        try:
            body = resp.text
        except Exception:
            pass
        resp.close()

        retry_after = resp.headers.get("Retry-After")
        daily_limit = "daily" in body.lower()
        retryable = resp.status_code == 503 or (
            resp.status_code == 429 and not daily_limit
        )
        last_error = ApiError(f"HTTP {resp.status_code}: {body[:500] or 'ошибка сервера'}")
        if retryable and attempt < MAX_RETRIES - 1:
            try:
                delay = float(retry_after)
            except (TypeError, ValueError):
                delay = 2 ** attempt + 1
            time.sleep(min(max(delay, 2), 5))
            continue
        raise last_error
    raise last_error or ApiError("Неизвестная ошибка запроса")


def health_check(base_url=None, api_key=None, provider=None):
    """Проверка доступности API. Для apisfreellm — GET /health, для Pollinations — доступность /models."""
    cfg = read_config()
    provider = provider or cfg["provider"]
    base = (base_url or cfg["base_url"]).rstrip("/")
    if provider == "pollinations":
        try:
            return bool(list_models(base, api_key or cfg["api_key"], provider="pollinations"))
        except ApiError:
            return False
    root = base[:-3] if base.endswith("/v1") else base
    resp = _request("GET", f"{root}/health", api_key or cfg["api_key"])
    try:
        return resp.json().get("status") == "ok"
    except Exception:
        return False


def list_models(base_url=None, api_key=None, provider=None):
    """Список id моделей: apisfreellm — GET /models ({"data": [...]}), Pollinations — GET /models ([...])."""
    cfg = read_config()
    provider = provider or cfg["provider"]
    base = (base_url or cfg["base_url"]).rstrip("/")
    if provider == "pollinations" and base.endswith("/openai"):
        base = base[: -len("/openai")]
    resp = _request("GET", f"{base}/models", api_key or cfg["api_key"])
    try:
        payload = resp.json()
    except Exception:
        return []
    if isinstance(payload, dict):
        payload = payload.get("data", [])
    names = []
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict):
                name = item.get("id") or item.get("name")
                if name:
                    names.append(str(name))
            elif isinstance(item, str):
                names.append(item)
    return names


def chat_completion(messages, model=None, base_url=None, api_key=None,
                    stream=False, on_chunk=None, provider=None, **options):
    """Запрос к чату выбранного провайдера. Возвращает текст ответа модели."""
    cfg = read_config()
    provider = provider or cfg["provider"]
    base = (base_url or cfg["base_url"]).rstrip("/")
    api_key = api_key if api_key is not None else cfg["api_key"]
    model = model or cfg["model"]
    url = _chat_url(base, provider)

    payload = {"model": model, "messages": messages, "stream": bool(stream)}
    payload.update(options)

    resp = _request("POST", url, api_key, payload, stream=stream)

    if stream:
        parts = []
        try:
            for raw_line in resp.iter_lines(decode_unicode=False):
                if not raw_line:
                    continue
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                if chunk.get("error"):
                    err = chunk["error"]
                    raise ApiError(err.get("message", str(err)) if isinstance(err, dict) else str(err))
                for choice in chunk.get("choices") or []:
                    piece = (choice.get("delta") or {}).get("content") or ""
                    if piece:
                        parts.append(piece)
                        if on_chunk:
                            on_chunk(piece)
        finally:
            resp.close()
        return "".join(parts)

    try:
        data = resp.json()
    except Exception as e:
        raise ApiError(f"Некорректный JSON в ответе: {e}")
    finally:
        resp.close()

    if data.get("error"):
        err = data["error"]
        raise ApiError(err.get("message", str(err)) if isinstance(err, dict) else str(err))

    choices = data.get("choices") or []
    if not choices:
        raise ApiError("В ответе нет choices")
    message = choices[0].get("message") or {}
    text = message.get("content") or ""
    if not text:
        text = message.get("reasoning_content") or ""
    return text


# --- Вывод ---

async def clear_terminal():
    try:
        subprocess.run('cls' if os.name == 'nt' else 'clear', shell=True)
    except Exception as e:
        print(f"Ошибка при очистке терминала: {e}")


async def print_flush2(text):
    cleaned_text = remove_emojis(text)
    for char in cleaned_text:
        sys.stdout.write(char)
        sys.stdout.flush()
    time.sleep(0.005)


async def print_flush3(text):
    cleaned_text = remove_emojis(text)
    cleaned_text = remove_sponsor_block(cleaned_text)
    for char in cleaned_text:
        sys.stdout.write(char)
        sys.stdout.flush()
    print()


def get_history_file():
    if os.path.isdir(ansi_folder) and os.access(ansi_folder, os.W_OK):
        return os.path.join(ansi_folder, "history.txt")
    return local_history_file_path


async def print_history():
    history_file = get_history_file()
    if os.path.exists(history_file):
        try:
            with open(history_file, "r", encoding="utf-8") as f:
                for line in f:
                    cleaned_line = remove_emojis(line.strip())
                    cleaned_line = remove_sponsor_block(cleaned_line)
                    print(cleaned_line)
        except UnicodeDecodeError:
            print("Файл истории повреждён или записан в другой кодировке.")
            print("Попытка перечитать с автоматическим определением кодировки...")
            try:
                with open(history_file, "r", encoding="utf-8-sig") as f:
                    for line in f:
                        cleaned_line = remove_emojis(line.strip())
                        cleaned_line = remove_sponsor_block(cleaned_line)
                        print(cleaned_line)
            except Exception as e:
                print(f"Не удалось прочитать файл: {e}")
                print("Рекомендуется очистить историю командой 'cls'")
        ans = input("\nДля возврата в меню введите 'да' или 'yes'\nДля очистки истории введите cls: ")
        if ans.lower() in ['да', 'yes']:
            await main()
        elif ans.lower() == 'cls':
            os.remove(history_file)
            print("Готово")
            await main()
    else:
        print("Ой! История не найдена!\n")


async def save_history(user_input, response):
    history_file = get_history_file()
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cleaned_response = remove_sponsor_block(response)
    try:
        with open(history_file, "a", encoding="utf-8") as f:
            f.write(f"Дата и время: {timestamp}\n"
                    f"Вопрос пользователя: {user_input}\n"
                    f"Ответ Ansi: {cleaned_response}\n\n")
    except Exception as e:
        print(f"Не удалось сохранить историю: {e}")


async def show_model():
    cfg = read_config()
    print(f"Сейчас используется: {cfg['model']}.\nAPI: {cfg['base_url']} "
          f"(провайдер: {cfg['provider']})\nДоступные модели:")
    model_names = await asyncio.to_thread(
        list_models, cfg["base_url"], cfg["api_key"], cfg["provider"]
    )
    for name in model_names:
        print(f"- {name}")
    if not model_names:
        print("(список моделей получить не удалось, доступна модель по умолчанию "
              f"'{cfg['model']}')")
    ans = input("Введите название выбранной модели: ").strip()
    if ans:
        await write_model_config(ans)
        await print_flush2("Готово, модель добавлена в config.ini\n")
        return ans
    print("Ошибка! Пожалуйста, введите правильное имя модели.")
    return await show_model()


async def add_to_path(path, root=None, key_path='Environment', access=None):
    import winreg
    root = winreg.HKEY_CURRENT_USER if root is None else root
    access = winreg.KEY_ALL_ACCESS if access is None else access
    root_key = winreg.ConnectRegistry(None, root)
    key = winreg.OpenKey(root_key, key_path, 0, access)
    try:
        value, value_type = winreg.QueryValueEx(key, 'path')
        value = value.rstrip(';') + ';' + path
        winreg.SetValueEx(key, 'path', 0, value_type, value)
    finally:
        winreg.CloseKey(key)
        winreg.CloseKey(root_key)


async def _ask_and_print(user_input, cfg):
    """Стриминговый запрос к модели с выводом по мере поступления текста."""
    collected = []

    def on_chunk(piece):
        collected.append(piece)
        cleaned = remove_emojis(piece)
        sys.stdout.write(cleaned)
        sys.stdout.flush()

    text = await asyncio.to_thread(
        chat_completion,
        [{"role": "user", "content": user_input}],
        cfg["model"],
        cfg["base_url"],
        cfg["api_key"],
        True,
        on_chunk,
        provider=cfg["provider"],
    )

    if not text:
        # Сервер не отдал поток — пробуем обычный запрос
        text = await asyncio.to_thread(
            chat_completion,
            [{"role": "user", "content": user_input}],
            cfg["model"],
            cfg["base_url"],
            cfg["api_key"],
            False,
            provider=cfg["provider"],
        )
        await print_flush3(text + "\n")
        return text

    print()
    return text


async def main():
    """Основная функция программы (интерактивный режим)."""
    try:
        if os.name == 'nt' and hasattr(ctypes, 'windll'):
            try:
                if ctypes.windll.shell32.IsUserAnAdmin():
                    if not os.path.exists(ansi_folder):
                        os.makedirs(ansi_folder)
                        await add_to_path(ansi_folder)
                    ansi_exe_path = os.path.join(ansi_folder, "ansi.exe")
                    if not os.path.exists(ansi_exe_path):
                        desktop_path = os.path.join(os.path.expanduser("~"), "Desktop")
                        source_path = os.path.join(desktop_path, "ansi.exe")
                        if os.path.exists(source_path):
                            shutil.copy(source_path, ansi_folder)
            except Exception as e:
                print(f"Не удалось выполнить установку в C:\\ansi: {e}")

        cfg = read_config()

        await print_flush2(
f"""
Ansi GPT3 готова к общению. По умолчанию ведение истории выключено.
API: {cfg['base_url']} | Провайдер: {cfg['provider']} | Модель: {cfg['model']}
Основные команды:
- Введите 'выход' или 'ex' или 'exit', чтобы завершить.
- Введите 'очистить' или 'cls' или 'clear', чтобы удалить переписку.
- Введите 'история' или 'history', чтобы вывести историю переписки на экран.
- Введите 'model' или 'модель', чтобы выбрать LLM из доступных.
- Введите 'dishistory' или 'выклисторию' чтобы выключить ведение истории
- Введите 'onhistory' или 'вклисторию' чтобы включить ведение истории
""")

        while True:
            user_input = input(Fore.LIGHTGREEN_EX + "\nВы: " + Fore.WHITE)
            print()
            cmd = user_input.strip().lower()
            if cmd in ['история', 'history']:
                await print_history()
            elif cmd in ['выход', 'ex', 'exit']:
                print("До свидания!")
                sys.exit()
            elif cmd in ['очистить', 'cls', 'clear']:
                await clear_terminal()
                continue
            elif cmd in ['модель', 'model']:
                await show_model()
                continue
            elif cmd in ['dishistory', 'выклисторию']:
                await set_history(False)
                print("Ведение истории выключено.")
                continue
            elif cmd in ['onhistory', 'вклисторию']:
                await set_history(True)
                print("Ведение истории включено.")
                continue
            elif not cmd:
                continue
            else:
                try:
                    response = await _ask_and_print(user_input, cfg)
                    response = remove_sponsor_block(response)
                    response = remove_emojis(response)
                    if cfg["write_history"]:
                        await save_history(user_input, response)
                except ApiError as e:
                    print(f"Ошибка API: {e}")
                except Exception as e:
                    print(f"Внимание! Произошла ошибка: {e}")

    except KeyboardInterrupt:
        print("\nПрограмма завершена пользователем.")
    except Exception as e:
        print(f"Внимание! Произошла ошибка: {e}\n")


async def _check_api(cfg=None):
    """Проверка доступных вариантов API (health, models, chat, stream)."""
    cfg = cfg or read_config()
    provider = cfg["provider"]
    chat_label = "POST /openai" if provider == "pollinations" else "POST /v1/chat/completions"
    print(f"API: {cfg['base_url']} | провайдер: {provider} | модель: {cfg['model']} | ключ: {cfg['api_key']}")
    ok = True

    try:
        status = await asyncio.to_thread(health_check, cfg["base_url"], cfg["api_key"], provider)
        label = "GET /models (health)" if provider == "pollinations" else "GET /health"
        print(f"[{'OK' if status else 'FAIL'}] {label} -> {status}")
        ok = ok and status
    except Exception as e:
        print(f"[FAIL] health -> {e}")
        ok = False

    try:
        models = await asyncio.to_thread(list_models, cfg["base_url"], cfg["api_key"], provider)
        print(f"[{'OK' if models else 'FAIL'}] GET /models -> {models}")
        ok = ok and bool(models)
    except Exception as e:
        print(f"[FAIL] GET /models -> {e}")
        ok = False

    try:
        text = await asyncio.to_thread(
            chat_completion,
            [{"role": "user", "content": "Ответь одним словом: работает"}],
            cfg["model"], cfg["base_url"], cfg["api_key"], False,
            provider=provider,
        )
        print(f"[{'OK' if text else 'FAIL'}] {chat_label} -> {text!r}")
        ok = ok and bool(text)
    except Exception as e:
        print(f"[FAIL] {chat_label} -> {e}")
        ok = False

    try:
        time.sleep(1)  # лимит apisfreellm: 1 запрос в секунду
        chunks = []
        text = await asyncio.to_thread(
            chat_completion,
            [{"role": "user", "content": "Посчитай от 1 до 5 через запятую."}],
            cfg["model"], cfg["base_url"], cfg["api_key"], True,
            lambda piece: chunks.append(piece),
            provider=provider,
        )
        print(f"[{'OK' if text else 'FAIL'}] {chat_label} (stream) -> "
              f"{text!r} (частей: {len(chunks)})")
        ok = ok and bool(text)
    except Exception as e:
        print(f"[FAIL] {chat_label} (stream) -> {e}")
        ok = False

    print("ИТОГ:", "все проверки пройдены" if ok else "есть ошибки")
    return 0 if ok else 1


def run_cli():
    parser = argparse.ArgumentParser(description="Ansi — консольный помощник (OpenAI-совместимый API)")
    parser.add_argument("-p", "--prompt", "--ask", dest="prompt", help="один запрос к модели и выход")
    parser.add_argument("--model", help=f"имя модели (по умолчанию {DEFAULT_MODEL})")
    parser.add_argument("--base-url", help=f"базовый URL API (по умолчанию {DEFAULT_BASE_URL})")
    parser.add_argument("--api-key", help="API-ключ (по умолчанию любая строка, например free)")
    parser.add_argument("--provider", choices=["apisfreellm", "pollinations"],
                        help="провайдер API (по умолчанию из config.ini: apisfreellm)")
    parser.add_argument("--models", action="store_true", help="показать список моделей и выйти")
    parser.add_argument("--check", action="store_true", help="проверить доступные варианты API и выйти")
    args = parser.parse_args()

    cfg = read_config()
    if args.model:
        cfg["model"] = args.model
    if args.base_url:
        cfg["base_url"] = args.base_url.rstrip("/")
        if not args.provider:
            cfg["provider"] = "pollinations" if "pollinations" in cfg["base_url"].lower() else "apisfreellm"
    if args.api_key:
        cfg["api_key"] = args.api_key
    if args.provider:
        cfg["provider"] = args.provider
        if args.provider == "pollinations":
            if "pollinations" not in cfg["base_url"].lower():
                cfg["base_url"] = POLLINATIONS_BASE_URL
            if cfg["model"] == DEFAULT_MODEL:
                cfg["model"] = POLLINATIONS_DEFAULT_MODEL
        elif "pollinations" in cfg["base_url"].lower():
            cfg["base_url"] = DEFAULT_BASE_URL
            if cfg["model"] == POLLINATIONS_DEFAULT_MODEL:
                cfg["model"] = DEFAULT_MODEL

    if args.check:
        sys.exit(asyncio.run(_check_api(cfg)))

    if args.models:
        try:
            models = list_models(cfg["base_url"], cfg["api_key"], cfg["provider"])
            print("\n".join(models) if models else "Список моделей пуст")
            sys.exit(0 if models else 1)
        except ApiError as e:
            print(f"Ошибка API: {e}")
            sys.exit(1)

    if args.prompt:
        try:
            text = chat_completion(
                [{"role": "user", "content": args.prompt}],
                cfg["model"], cfg["base_url"], cfg["api_key"], False,
                provider=cfg["provider"],
            )
            print(remove_emojis(remove_sponsor_block(text)))
            sys.exit(0)
        except ApiError as e:
            print(f"Ошибка API: {e}")
            sys.exit(1)

    check_for_updates()
    asyncio.run(main())


if __name__ == "__main__":
    run_cli()
