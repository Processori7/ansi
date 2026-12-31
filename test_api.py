"""Проверка вариантов API apisfreellm.com и функций ansi.py.

Запуск:  venv\\Scripts\\python.exe test_api.py
Скрипт делает запросы последовательно с паузой ~1.1 с (лимит API: 1 запрос/сек).
"""
import json
import os
import subprocess
import sys
import time

import requests

BASE_URL = "https://api.apisfreellm.com/v1"
ROOT_URL = "https://api.apisfreellm.com"
POLL_URL = "https://text.pollinations.ai"
API_KEY = "free"
MODEL = "free-ai"
TIMEOUT = (15, 120)
PAUSE = 1.1

results = []


def check(name, fn):
    """Выполняет проверку, печатает результат и возвращает True/False."""
    try:
        detail = fn()
        results.append((name, True, detail))
        print(f"[OK]   {name}: {detail}")
        return True
    except Exception as e:
        results.append((name, False, str(e)))
        print(f"[FAIL] {name}: {e}")
        return False
    finally:
        time.sleep(PAUSE)


def chat(payload, headers=None):
    h = {"Content-Type": "application/json"}
    if headers is None:
        h["Authorization"] = f"Bearer {API_KEY}"
    else:
        h.update(headers)
    r = requests.post(f"{BASE_URL}/chat/completions", headers=h, json=payload, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()


def chat_text(payload, headers=None):
    data = chat(payload, headers)
    return data["choices"][0]["message"]["content"]


# --- 1. Варианты HTTP API ---

def t_health():
    r = requests.get(f"{ROOT_URL}/health", timeout=TIMEOUT)
    r.raise_for_status()
    status = r.json().get("status")
    assert status == "ok", f"status={status}"
    return f"HTTP {r.status_code}, status={status}"


def t_models():
    r = requests.get(f"{BASE_URL}/models", headers={"Authorization": f"Bearer {API_KEY}"}, timeout=TIMEOUT)
    r.raise_for_status()
    ids = [m["id"] for m in r.json()["data"]]
    assert MODEL in ids, f"нет модели {MODEL} в {ids}"
    return f"HTTP {r.status_code}, модели={ids}"


def t_chat_bearer():
    text = chat_text({"model": MODEL, "messages": [{"role": "user", "content": "Say OK and nothing else."}], "max_tokens": 10})
    assert text.strip(), "пустой ответ"
    return f"ответ={text!r}"


def t_chat_no_auth():
    text = chat_text(
        {"model": MODEL, "messages": [{"role": "user", "content": "Say OK and nothing else."}], "max_tokens": 10},
        headers={},  # без Authorization — API не требует ключ
    )
    assert text.strip(), "пустой ответ"
    return f"ответ без ключа={text!r}"


def t_chat_alias_model():
    # По документации любое имя модели маппится на free-ai
    text = chat_text({"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "Say OK and nothing else."}], "max_tokens": 10})
    assert text.strip(), "пустой ответ"
    return f"ответ с model=gpt-4o-mini={text!r}"


def t_chat_system_role():
    data = chat({
        "model": MODEL,
        "messages": [
            {"role": "system", "content": "Отвечай только одним словом."},
            {"role": "user", "content": "Столица Франции?"},
        ],
        "max_tokens": 20,
    })
    text = data["choices"][0]["message"]["content"]
    assert text.strip(), "пустой ответ"
    return f"ответ={text!r}, usage={data.get('usage', {}).get('total_tokens')} токенов"


def t_chat_stream():
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": "Посчитай от 1 до 5 через запятую."}],
        "stream": True,
        "max_tokens": 40,
    }
    with requests.post(
        f"{BASE_URL}/chat/completions",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {API_KEY}"},
        json=payload,
        timeout=TIMEOUT,
        stream=True,
    ) as r:
        r.raise_for_status()
        chunks, text, done = 0, "", False
        for raw in r.iter_lines(decode_unicode=False):
            if not raw:
                continue
            line = raw.decode("utf-8", errors="replace").strip()
            if not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if data_str == "[DONE]":
                done = True
                break
            chunk = json.loads(data_str)
            for choice in chunk.get("choices") or []:
                piece = (choice.get("delta") or {}).get("content") or ""
                if piece:
                    text += piece
                    chunks += 1
    assert done, "не пришёл маркер [DONE]"
    assert text.strip(), "пустой потоковый ответ"
    return f"частей={chunks}, [DONE] получен, текст={text!r}"


def t_completions():
    r = requests.post(
        f"{BASE_URL}/completions",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {API_KEY}"},
        json={"model": MODEL, "prompt": "The capital of France is", "max_tokens": 10},
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    data = r.json()
    text = data["choices"][0].get("text", "")
    assert text.strip(), f"пустой ответ: {data}"
    return f"HTTP {r.status_code}, text={text!r}"


def t_ask_get():
    r = requests.get(f"{ROOT_URL}/ask", params={"q": "Say OK and nothing else."}, timeout=TIMEOUT)
    r.raise_for_status()
    text = r.text.strip()
    assert text, "пустой ответ"
    return f"HTTP {r.status_code}, text={text[:80]!r}"


def t_ask_get_json():
    r = requests.get(f"{ROOT_URL}/ask", params={"q": "Say OK and nothing else.", "format": "json"}, timeout=TIMEOUT)
    r.raise_for_status()
    data = r.json()
    assert data.get("answer", "").strip(), f"нет answer: {data}"
    return f"HTTP {r.status_code}, answer={data['answer'][:80]!r}"


def t_ask_post():
    r = requests.post(f"{ROOT_URL}/ask", params={"q": "Say OK and nothing else.", "format": "json"}, timeout=TIMEOUT)
    r.raise_for_status()
    data = r.json()
    assert data.get("answer", "").strip(), f"нет answer: {data}"
    return f"HTTP {r.status_code}, answer={data['answer'][:80]!r}"


def t_error_shape():
    # Несуществующий эндпоинт должен вернуть JSON-ошибку, а не HTML
    r = requests.get(f"{BASE_URL}/no-such-endpoint", timeout=TIMEOUT)
    try:
        body = r.json()
    except Exception:
        body = None
    assert r.status_code >= 400, f"ожидалась ошибка, получено {r.status_code}"
    return f"HTTP {r.status_code}, тело={'JSON' if body is not None else 'не JSON'}"


# --- 1b. Pollinations (как в версиях до 1.6) ---

def t_pollinations_models():
    r = requests.get(f"{POLL_URL}/models", timeout=TIMEOUT)
    r.raise_for_status()
    data = r.json()
    names = [m["name"] for m in data if isinstance(m, dict) and "name" in m]
    assert names, f"пустой список моделей: {data}"
    return f"HTTP {r.status_code}, модели={names}"


def t_pollinations_get_chat():
    r = requests.get(f"{POLL_URL}/Say%20OK%20and%20nothing%20else", params={"model": "openai"}, timeout=TIMEOUT)
    r.raise_for_status()
    text = r.text.strip()
    assert text, "пустой ответ"
    return f"HTTP {r.status_code}, text={text[:80]!r}"


def t_pollinations_openai():
    r = requests.post(
        f"{POLL_URL}/openai",
        headers={"Content-Type": "application/json"},
        json={"model": "openai", "messages": [{"role": "user", "content": "Say OK and nothing else."}], "max_tokens": 10},
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    data = r.json()
    text = data["choices"][0]["message"]["content"]
    assert text.strip(), f"пустой ответ: {data}"
    return f"HTTP {r.status_code}, text={text!r}"


def t_pollinations_openai_stream():
    payload = {
        "model": "openai",
        "messages": [{"role": "user", "content": "Посчитай от 1 до 3 через запятую."}],
        "stream": True,
        "max_tokens": 30,
    }
    with requests.post(
        f"{POLL_URL}/openai",
        headers={"Content-Type": "application/json"},
        json=payload,
        timeout=TIMEOUT,
        stream=True,
    ) as r:
        r.raise_for_status()
        chunks, text = 0, ""
        for raw in r.iter_lines(decode_unicode=False):
            if not raw:
                continue
            line = raw.decode("utf-8", errors="replace").strip()
            if not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if data_str == "[DONE]":
                break
            try:
                chunk = json.loads(data_str)
            except json.JSONDecodeError:
                continue
            for choice in chunk.get("choices") or []:
                piece = (choice.get("delta") or {}).get("content") or ""
                if piece:
                    text += piece
                    chunks += 1
    assert text.strip(), "пустой потоковый ответ"
    return f"частей={chunks}, текст={text!r}"


# --- 2. Модуль ansi.py ---

def t_ansi_import_and_defaults():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import ansi
    assert ansi.DEFAULT_BASE_URL == "https://api.apisfreellm.com/v1"
    assert ansi.DEFAULT_MODEL == "free-ai"
    assert ansi.DEFAULT_API_KEY == "free"
    cfg = ansi.read_config()
    assert cfg["base_url"] == "https://api.apisfreellm.com/v1", cfg
    assert cfg["model"] == "free-ai", cfg
    return f"defaults: {cfg['base_url']} | {cfg['model']} | key={cfg['api_key']}"


def t_ansi_functions():
    import ansi
    cfg = ansi.read_config()
    assert ansi.health_check() is True
    time.sleep(PAUSE)
    models = ansi.list_models()
    assert "free-ai" in models, models
    time.sleep(PAUSE)
    text = ansi.chat_completion(
        [{"role": "user", "content": "Say OK and nothing else."}],
        cfg["model"], cfg["base_url"], cfg["api_key"], False,
    )
    assert text.strip(), "пустой ответ"
    return f"health=True, models={models}, chat={text!r}"


def t_ansi_config_switch_pollinations():
    """Проверяет, что переключение на Pollinations делается одной строкой в конфиге."""
    import tempfile
    import ansi

    tmp = tempfile.NamedTemporaryFile("w", suffix=".ini", delete=False, encoding="utf-8")
    tmp.write("[api]\nprovider = pollinations\n\n[model]\nname = free-ai\n")
    tmp.close()
    original = ansi.get_config_path
    ansi.get_config_path = lambda: tmp.name
    try:
        cfg = ansi.read_config()
    finally:
        ansi.get_config_path = original
        os.unlink(tmp.name)
    assert cfg["provider"] == "pollinations", cfg
    assert cfg["base_url"] == POLL_URL, cfg
    assert cfg["model"] == "openai", cfg
    return f"provider=pollinations -> {cfg['base_url']} | {cfg['model']}"


def t_ansi_pollinations_functions():
    import ansi
    models = ansi.list_models(POLL_URL, "free", "pollinations")
    assert models, "список моделей пуст"
    time.sleep(PAUSE)
    text = ansi.chat_completion(
        [{"role": "user", "content": "Say OK and nothing else."}],
        "openai", POLL_URL, "free", False, provider="pollinations",
    )
    assert text.strip(), "пустой ответ"
    return f"models={models}, chat={text!r}"


def t_ansi_cli_pollinations():
    res = _run_ansi("--provider", "pollinations", "--prompt", "Say OK and nothing else.")
    assert res.returncode == 0, f"rc={res.returncode}, stderr={res.stderr[-300:]}"
    assert res.stdout.strip(), "пустой stdout"
    return f"rc=0, stdout={res.stdout.strip()[:80]!r}"


def t_ansi_cli_check_pollinations():
    res = _run_ansi("--check", "--provider", "pollinations")
    assert res.returncode == 0, f"rc={res.returncode}, stdout={res.stdout[-500:]}"
    return "rc=0, все 4 проверки пройдены"


def _run_ansi(*args):
    py = os.path.join(os.path.dirname(os.path.abspath(__file__)), "venv", "Scripts", "python.exe")
    if not os.path.exists(py):
        py = sys.executable
    return subprocess.run(
        [py, os.path.join(os.path.dirname(os.path.abspath(__file__)), "ansi.py"), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
    )


def t_ansi_cli_prompt():
    res = _run_ansi("--prompt", "Say OK and nothing else.")
    assert res.returncode == 0, f"rc={res.returncode}, stderr={res.stderr[-300:]}"
    assert res.stdout.strip(), "пустой stdout"
    return f"rc=0, stdout={res.stdout.strip()[:80]!r}"


def t_ansi_cli_models():
    res = _run_ansi("--models")
    assert res.returncode == 0, f"rc={res.returncode}, stderr={res.stderr[-300:]}"
    assert "free-ai" in res.stdout, res.stdout
    return f"rc=0, stdout={res.stdout.strip()!r}"


def t_ansi_cli_check():
    res = _run_ansi("--check")
    assert res.returncode == 0, f"rc={res.returncode}, stdout={res.stdout[-500:]}"
    return "rc=0, все 4 проверки пройдены"


def main():
    print("=== Проверка HTTP API (https://api.apisfreellm.com) ===")
    check("GET /health", t_health)
    check("GET /v1/models (Bearer free)", t_models)
    check("POST /v1/chat/completions (Bearer free)", t_chat_bearer)
    check("POST /v1/chat/completions (без ключа)", t_chat_no_auth)
    check("POST /v1/chat/completions (другое имя модели)", t_chat_alias_model)
    check("POST /v1/chat/completions (system+user)", t_chat_system_role)
    check("POST /v1/chat/completions (stream=true)", t_chat_stream)
    check("POST /v1/completions", t_completions)
    check("GET /ask", t_ask_get)
    check("GET /ask?format=json", t_ask_get_json)
    check("POST /ask?format=json", t_ask_post)
    check("Ошибка на несуществующем эндпоинте", t_error_shape)

    print("\n=== Проверка Pollinations (как в версиях до 1.6) ===")
    check("GET text.pollinations.ai/models", t_pollinations_models)
    check("GET text.pollinations.ai/{prompt}?model=openai", t_pollinations_get_chat)
    check("POST text.pollinations.ai/openai", t_pollinations_openai)
    check("POST text.pollinations.ai/openai (stream=true)", t_pollinations_openai_stream)

    print("\n=== Проверка ansi.py ===")
    check("Импорт и значения по умолчанию", t_ansi_import_and_defaults)
    check("Функции health_check/list_models/chat_completion", t_ansi_functions)
    check("CLI: ansi.py --prompt", t_ansi_cli_prompt)
    check("CLI: ansi.py --models", t_ansi_cli_models)
    check("CLI: ansi.py --check", t_ansi_cli_check)
    check("Конфиг: переключение на pollinations одной строкой", t_ansi_config_switch_pollinations)
    check("Функции ansi.py с провайдером pollinations", t_ansi_pollinations_functions)
    check("CLI: ansi.py --provider pollinations --prompt", t_ansi_cli_pollinations)
    check("CLI: ansi.py --check --provider pollinations", t_ansi_cli_check_pollinations)

    passed = sum(1 for _, ok, _ in results if ok)
    failed = len(results) - passed
    print(f"\n=== ИТОГ: {passed} passed, {failed} failed из {len(results)} ===")
    for name, ok, detail in results:
        if not ok:
            print(f"  FAILED: {name}: {detail}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
