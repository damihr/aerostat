#!/usr/bin/env python3
"""
Telegram bot for Smart Health Alerts. Same DB and credentials as the website.
- Without account: send location → interval-only updates (no threshold, no /status profile).
- With account (/register or /link): full profile (name, group, sensitivity), /threshold, /status.
- /register логин пароль Имя Фамилия [группа] [чувствительность] — same fields as web signup.
- /link логин пароль — attach existing web account.
"""
from __future__ import annotations

import json
import math
import os
import ssl
import threading
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE_DIR = Path(__file__).resolve().parent

# Match website registration (server.py)
ALLOWED_GROUPS = {"children", "elderly", "asthma", "general"}
ALLOWED_SENSITIVITY = {"high", "medium", "low"}


def _ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx.load_verify_locations(certifi.where())
    except ImportError:
        pass
    return ctx

# Load .env (inline # = comment)
def load_dotenv() -> None:
    env_path = BASE_DIR / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if value and not (value.startswith('"') or value.startswith("'")):
            value = value.split("#")[0].strip()
        value = value.strip("\"'")
        if key and key not in os.environ:
            os.environ[key] = value


def pm25_to_aqi(pm25: float) -> int:
    if pm25 <= 12:
        return max(0, min(50, round(50 * pm25 / 12)))
    if pm25 <= 35.4:
        return round(50 + (pm25 - 12) / (35.4 - 12) * 50)
    if pm25 <= 55.4:
        return round(100 + (pm25 - 35.4) / (55.4 - 35.4) * 50)
    if pm25 <= 150.4:
        return round(150 + (pm25 - 55.4) / (150.4 - 55.4) * 100)
    if pm25 <= 250.4:
        return round(200 + (pm25 - 150.4) / (250.4 - 150.4) * 100)
    if pm25 <= 500.4:
        return round(300 + (pm25 - 250.4) / (250.4) * 200)
    return min(500, round(400 + (pm25 - 500.4) / 499.6 * 100))


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = math.pi / 180
    dlat = (lat2 - lat1) * r
    dlon = (lon2 - lon1) * r
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1 * r) * math.cos(lat2 * r) * math.sin(dlon / 2) ** 2
    return 6371 * (2 * math.atan2(math.sqrt(a), math.sqrt(1 - a)))


def fetch_air_quality(lat: float, lon: float, api_base: str = "http://127.0.0.1:8080") -> list[dict] | None:
    snap = fetch_snapshot(lat, lon, api_base)
    return snap.get("points") if isinstance(snap, dict) else None


def fetch_snapshot(lat: float, lon: float, api_base: str = "http://127.0.0.1:8080") -> dict | None:
    """Get current air-quality snapshot from backend (cache or fresh). Used for /status."""
    url = f"{api_base.rstrip('/')}/api/air-quality?lat={lat}&lon={lon}&limit=40&radius=25000"
    try:
        req = Request(url, method="GET")
        with urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) and isinstance(data.get("points"), list) else None


def approximate_pm25_at(user_lat: float, user_lon: float, points: list[dict], k: int = 4) -> float | None:
    if not points:
        return None
    with_dist = []
    for p in points:
        plat = p.get("lat")
        plon = p.get("lon")
        pm25 = p.get("pm25")
        if plat is None or plon is None or pm25 is None:
            continue
        try:
            d = distance_km(user_lat, user_lon, float(plat), float(plon))
        except (TypeError, ValueError):
            continue
        with_dist.append((d, float(pm25)))
    if not with_dist:
        return None
    with_dist.sort(key=lambda x: x[0])
    nearest = with_dist[: min(k, len(with_dist))]
    total_inv = 0.0
    weighted = 0.0
    for d, pm in nearest:
        if d < 0.001:
            return pm
        inv = 1.0 / (d + 0.01)
        total_inv += inv
        weighted += pm * inv
    return weighted / total_inv if total_inv > 0 else None


def _main_keyboard_json() -> str:
    """Reply keyboard: buttons so users don't need to type commands."""
    keyboard = [
        [
            {"text": "📍 Геолокация", "request_location": True},
            {"text": "📊 Статус"},
        ],
        [
            {"text": "⏱ Интервал"},
            {"text": "🔔 Порог"},
        ],
        [
            {"text": "💬 Чат"},
            {"text": "🔗 Вход / Регистрация"},
            {"text": "❓ Помощь"},
        ],
    ]
    markup = {"keyboard": keyboard, "resize_keyboard": True}
    return json.dumps(markup, ensure_ascii=False)


# Map button text -> internal action (command or hint)
_BUTTON_ACTIONS = {
    "📊 Статус": "/status",
    "Статус": "/status",
    "❓ Помощь": "/start",
    "Помощь": "/start",
    "⏱ Интервал": "_interval_hint",
    "Интервал": "_interval_hint",
    "🔔 Порог": "_threshold_hint",
    "Порог": "_threshold_hint",
    "🔗 Вход / Регистрация": "_link_hint",
    "🔗 Вход": "_link_hint",
    "Регистрация": "_link_hint",
    "💬 Чат": "/chat",
    "Чат": "/chat",
    "Выйти из чата": "/stop",
}

# Chat mode: chat_id -> {"messages": [{"role": "user"|"assistant", "content": str}], "system_prompt": str}
_chat_sessions: dict[str, dict] = {}
MAX_CHAT_HISTORY = 24


def _chat_model() -> str:
    return os.environ.get("CHAT_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini"


def _exit_chat_keyboard_json() -> str:
    """Shown only while in chat; tap to quit."""
    markup = {"keyboard": [[{"text": "Выйти из чата"}]], "resize_keyboard": True}
    return json.dumps(markup, ensure_ascii=False)


def _get_chat_context(conn, chat_id: str, api_base: str) -> str:
    """Build context string: user's last location + latest air quality at that location (from API)."""
    import db
    sub = db.get_subscriber_by_chat_id(conn, chat_id)
    if not sub:
        return "User has not shared location yet. Suggest they send location or tap «Геолокация»."
    lat, lon = sub.get("default_lat"), sub.get("default_lon")
    if lat is None or lon is None:
        return "User has not shared location yet. Suggest they send location or tap «Геолокация»."
    snap = fetch_snapshot(float(lat), float(lon), api_base)
    lines = [f"User's last shared location: {lat:.4f}, {lon:.4f}."]
    if snap and isinstance(snap.get("points"), list):
        points = snap["points"]
        approx = approximate_pm25_at(lat, lon, points)
        aqi = pm25_to_aqi(approx) if approx is not None else None
        if aqi is not None and approx is not None:
            lines.append(f"Current air quality at that location: approximate AQI {aqi}, PM2.5 ≈ {approx:.1f} µg/m³. Data from backend (OpenAQ/cache).")
        with_dist = []
        for p in points:
            plat, plon = p.get("lat"), p.get("lon")
            pm25 = p.get("pm25")
            if plat is None or plon is None or pm25 is None:
                continue
            try:
                d = distance_km(lat, lon, float(plat), float(plon))
                with_dist.append((d, p.get("name", "—"), float(pm25)))
            except (TypeError, ValueError):
                continue
        with_dist.sort(key=lambda x: x[0])
        if with_dist:
            lines.append("Nearest stations:")
            for d, name, pm in with_dist[:4]:
                lines.append(f"  - {name}: PM2.5 {pm:.1f}, AQI {pm25_to_aqi(pm)} ({d:.1f} km)")
    else:
        lines.append("Current air quality data for that location is temporarily unavailable.")
    return "\n".join(lines)


def _chat_system_prompt(context: str) -> str:
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return (
        "You are a helpful assistant for Smart Health Alerts — an air quality (AQI, PM2.5) service for Almaty. "
        "Answer in the same language the user uses (Russian or English). Be concise and friendly. "
        "Current date/time: " + now + ". "
        "Context about the user and latest data:\n" + context + "\n\n"
        "Use the context to answer questions about air quality, their location, or recommendations. "
        "If they ask about something outside air quality, answer briefly and suggest they can ask about AQI or their area."
    )


def _call_openai_chat(messages: list[dict], system_prompt: str) -> str | None:
    """Call OpenAI chat completions (gpt-4o-mini). Returns assistant reply or None if API key missing/error."""
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        return None
    payload = {
        "model": _chat_model(),
        "messages": [{"role": "system", "content": system_prompt}] + [
            {"role": m["role"], "content": m["content"]} for m in messages
        ],
        "max_tokens": 512,
        "temperature": 0.7,
    }
    body = json.dumps(payload).encode("utf-8")
    req = Request(
        "https://api.openai.com/v1/chat/completions",
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
    )
    try:
        with urlopen(req, timeout=30, context=_ssl_context()) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        choices = data.get("choices")
        if choices and isinstance(choices, list) and choices[0].get("message", {}).get("content"):
            return choices[0]["message"]["content"].strip()
    except Exception:
        pass
    return None


def send_telegram(bot_token: str, chat_id: str, text: str, reply_markup: str | None = None) -> bool:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    data = {"chat_id": chat_id, "text": text, "disable_web_page_preview": "true"}
    if reply_markup:
        data["reply_markup"] = reply_markup
    body = urlencode(data).encode("utf-8")
    req = Request(url, data=body, method="POST", headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urlopen(req, timeout=15, context=_ssl_context()) as resp:
            resp_data = json.loads(resp.read().decode("utf-8"))
        return bool(resp_data.get("ok"))
    except Exception:
        return False


def get_updates(bot_token: str, offset: int | None) -> list[dict]:
    bot_token = (bot_token or "").strip()
    url = f"https://api.telegram.org/bot{bot_token}/getUpdates?timeout=50"
    if offset is not None:
        url += f"&offset={offset}"
    try:
        req = Request(url, method="GET")
        with urlopen(req, timeout=60, context=_ssl_context()) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except HTTPError as e:
        if e.code == 401:
            print("Bot error: Invalid TELEGRAM_BOT_TOKEN (401 Unauthorized). Check .env")
        elif e.code == 404:
            print("Bot error: 404 = bot not found. Check TELEGRAM_BOT_TOKEN in .env: get a new token from @BotFather and paste it with no spaces or #comments.")
        else:
            print(f"Bot getUpdates HTTP error: {e.code}")
        return []
    except Exception as e:
        print(f"Bot getUpdates error: {e}")
        return []
    if not data.get("ok"):
        print("Bot getUpdates: ok=false", data.get("description", ""))
        return []
    return data.get("result") or []


def _format_snapshot_time(iso_str: str | None) -> str:
    if not iso_str:
        return "—"
    try:
        from datetime import datetime, timezone
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.strftime("%H:%M UTC")
    except Exception:
        return "—"


def _current_area_status(lat: float, lon: float, api_base: str) -> str:
    """Current air quality in user's area from backend cache (no extra OpenAQ call)."""
    snap = fetch_snapshot(lat, lon, api_base)
    if not snap:
        return "\nТекущие данные по воздуху: недоступны."
    points = snap.get("points") or []
    updated_at = _format_snapshot_time(snap.get("updatedAt"))
    fallback_note = snap.get("fallbackFromCache")
    dist_km = snap.get("fallbackDistanceKm")
    approx = approximate_pm25_at(lat, lon, points)
    aqi = pm25_to_aqi(approx) if approx is not None else None
    lines = []
    if fallback_note:
        if dist_km is not None:
            lines.append(f"⚠ Данные из кэша ближайшего района (OpenAQ недоступен). Расстояние: {dist_km} км.")
        else:
            lines.append("⚠ Данные из кэша ближайшего района (OpenAQ недоступен).")
    if aqi is not None and approx is not None:
        lines.append(f"Текущий AQI у вас: {aqi} (PM2.5 ≈ {approx:.1f}). Данные на {updated_at}.")
    else:
        lines.append(f"Текущий AQI: нет данных. Снимок на {updated_at}.")
    with_dist = []
    for p in points:
        plat, plon = p.get("lat"), p.get("lon")
        pm25 = p.get("pm25")
        if plat is None or plon is None or pm25 is None:
            continue
        try:
            d = distance_km(lat, lon, float(plat), float(plon))
            with_dist.append((d, p.get("name", "—"), float(pm25)))
        except (TypeError, ValueError):
            continue
    with_dist.sort(key=lambda x: x[0])
    if with_dist:
        lines.append("Ближайшие точки:")
        for d, name, pm in with_dist[:4]:
            lines.append(f"  • {name}: PM2.5 {pm:.1f}, AQI {pm25_to_aqi(pm)} ({d:.1f} км)")
    return "\n" + "\n".join(lines)


def _aqi_threshold_for_sensitivity(sensitivity: str) -> int:
    s = (sensitivity or "medium").strip().lower()
    if s == "high":
        return 70
    if s == "low":
        return 110
    return 90


def _should_send_now(u: dict, now_ts: float, aqi: int | None) -> bool:
    interval_min = int(u.get("update_interval_minutes") or 60)
    # Anonymous (no username) = interval-only; no threshold-based skipping
    threshold_only = 0 if u.get("username") is None else int(u.get("alert_only_when_threshold") or 0)
    last = u.get("last_sent_at")
    if last:
        try:
            from datetime import datetime, timezone
            dt = datetime.fromisoformat(last.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            elapsed = (now_ts - dt.timestamp()) / 60.0
            if elapsed < interval_min:
                return False
        except Exception:
            pass
    if threshold_only and aqi is not None:
        th = _aqi_threshold_for_sensitivity(u.get("sensitivity") or "medium")
        if aqi < th:
            return False
    return True


def run_updates_loop(bot_token: str, api_base: str) -> None:
    import db
    from datetime import datetime, timezone
    while True:
        time.sleep(60)
        if not bot_token:
            continue
        now_ts = datetime.now(timezone.utc).timestamp()
        conn = db.get_connection()
        try:
            users = db.get_all_telegram_subscribers(conn)
        finally:
            conn.close()
        for u in users:
            chat_id = u.get("chat_id") or u.get("telegram_chat_id")
            lat = u.get("default_lat")
            lon = u.get("default_lon")
            if not chat_id or lat is None or lon is None:
                continue
            try:
                lat, lon = float(lat), float(lon)
            except (TypeError, ValueError):
                continue
            snap = fetch_snapshot(lat, lon, api_base)
            points = (snap.get("points") or []) if isinstance(snap, dict) else []
            if not points:
                continue
            approx = approximate_pm25_at(lat, lon, points)
            aqi = pm25_to_aqi(approx) if approx is not None else None
            if not _should_send_now(u, now_ts, aqi):
                continue
            with_dist = []
            for p in points:
                plat, plon = p.get("lat"), p.get("lon")
                pm25 = p.get("pm25")
                if plat is None or plon is None or pm25 is None:
                    continue
                try:
                    d = distance_km(lat, lon, float(plat), float(plon))
                    with_dist.append((d, p.get("name", "—"), float(pm25)))
                except (TypeError, ValueError):
                    continue
            with_dist.sort(key=lambda x: x[0])
            closest4 = with_dist[:4]
            sensitivity = (u.get("sensitivity") or "medium").strip()
            group = (u.get("user_group") or "general").strip()
            now_str = datetime.now(timezone.utc).strftime("%H:%M UTC")
            if u.get("username") is None:
                header = "🟢 Smart Health — обновление по воздуху (по интервалу, без порога)"
            else:
                header = f"🟢 Smart Health — обновление по воздуху\nЧувствительность: {sensitivity} | Группа: {group}"
            fallback_note = snap.get("fallbackFromCache") if isinstance(snap, dict) else False
            dist_km = snap.get("fallbackDistanceKm") if isinstance(snap, dict) else None
            lines = [
                header,
                *([f"⚠ Данные из кэша ближайшего района (OpenAQ недоступен). Расстояние до центра данных: {dist_km} км."] if fallback_note and dist_km is not None else []),
                *([f"⚠ Данные из кэша ближайшего района (OpenAQ недоступен)."] if fallback_note and dist_km is None else []),
                f"Примерный AQI у вас: {aqi} (PM2.5 ≈ {approx:.1f})" if aqi is not None and approx is not None else "Нет данных по вашей точке.",
                f"Время: {now_str}",
                "",
                "Ближайшие 4 точки:"
            ]
            for d, name, pm in closest4:
                lines.append(f"  • {name}: PM2.5 {pm:.1f}, AQI {pm25_to_aqi(pm)} ({d:.1f} км)")
            lines.append("")
            web_url = os.getenv("SMART_HEALTH_WEB_URL", "").strip().rstrip("/")
            if web_url:
                lines.append(f"Карта (ваш район): {web_url}?lat={lat:.4f}&lon={lon:.4f}")
            else:
                lines.append("Карта и детали: откройте сайт в браузере.")
            text = "\n".join(lines)
            if send_telegram(bot_token, str(chat_id), text):
                conn = db.get_connection()
                try:
                    db.set_subscriber_last_sent(conn, str(chat_id))
                finally:
                    conn.close()


def main() -> None:
    load_dotenv()
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip().strip("\r\n")
    api_base = os.getenv("SMART_HEALTH_API_BASE", "http://127.0.0.1:8080").strip()
    if not bot_token:
        print("TELEGRAM_BOT_TOKEN not set in .env. Exiting.")
        return

    import db
    conn = db.get_connection()
    db.init_db(conn)
    conn.close()

    # Background thread: minute updates
    t = threading.Thread(target=run_updates_loop, args=(bot_token, api_base), daemon=True)
    t.start()

    # Poll for commands
    offset = None
    print("Telegram bot running. Commands: /start, /register, /link <user> <pass>, /status; send location to set.")
    while True:
        updates = get_updates(bot_token, offset)
        for u in updates:
            try:
                offset = u.get("update_id", 0) + 1
                msg = u.get("message") or u.get("edited_message")
                if not msg:
                    continue
                chat_id = str(msg.get("chat", {}).get("id", ""))
                text = (msg.get("text") or "").strip()
                if text and text in _BUTTON_ACTIONS:
                    text = _BUTTON_ACTIONS[text]
                location = msg.get("location")
                if text or location:
                    print(f"Bot: chat {chat_id} -> {text or '(location)'}")

                conn = db.get_connection()
                try:
                    if text and chat_id in _chat_sessions:
                        if text == "/stop":
                            _chat_sessions.pop(chat_id, None)
                            send_telegram(bot_token, chat_id, "Чат завершён. Чтобы снова открыть чат — нажмите «💬 Чат».", reply_markup=_main_keyboard_json())
                            conn.close()
                            continue
                        session = _chat_sessions[chat_id]
                        session["messages"].append({"role": "user", "content": text})
                        if len(session["messages"]) > MAX_CHAT_HISTORY:
                            session["messages"] = session["messages"][-MAX_CHAT_HISTORY:]
                        reply = _call_openai_chat(session["messages"], session["system_prompt"])
                        if reply:
                            session["messages"].append({"role": "assistant", "content": reply})
                            send_telegram(bot_token, chat_id, reply, reply_markup=_exit_chat_keyboard_json())
                        else:
                            send_telegram(bot_token, chat_id, "Ответ временно недоступен. Напишите /stop или нажмите «Выйти из чата».", reply_markup=_exit_chat_keyboard_json())
                        conn.close()
                        continue

                    if location and chat_id:
                        try:
                            lat = float(location.get("latitude"))
                            lon = float(location.get("longitude"))
                        except (TypeError, ValueError):
                            send_telegram(bot_token, chat_id, "Не удалось сохранить координаты.")
                            continue
                        user = db.get_user_by_telegram_chat_id(conn, chat_id)
                        if user:
                            db.set_user_location(conn, user["username"], lat, lon)
                            send_telegram(bot_token, chat_id, "✅ Местоположение сохранено. Обновления по вашему интервалу (/interval). Порог: /threshold on|off.", reply_markup=_main_keyboard_json())
                        else:
                            db.upsert_telegram_subscriber(conn, chat_id, lat, lon)
                            send_telegram(bot_token, chat_id, "✅ Готово. Обновления по интервалу (без аккаунта — только интервал). Кнопка «⏱ Интервал» — как часто. Для порога и профиля: /register или /link.", reply_markup=_main_keyboard_json())

                    elif text == "/start":
                        send_telegram(
                            bot_token,
                            chat_id,
                            "Smart Health Alerts (Almaty)\n\n"
                            "• Нажмите «📍 Геолокация» или отправьте гео — получайте AQI по интервалу.\n"
                            "• «📊 Статус» — настройки и текущий AQI.\n"
                            "• «⏱ Интервал» / «🔔 Порог» — как часто и только при превышении порога.\n"
                            "• «🔗 Вход / Регистрация» — привязать аккаунт или зарегистрироваться.\n"
                            "• /register логин пароль Имя Фамилия — новая учётная запись.\n"
                            "• /link логин пароль — привязать аккаунт с сайта.",
                            reply_markup=_main_keyboard_json(),
                        )
                    elif text == "/chat":
                        api_key = os.environ.get("OPENAI_API_KEY", "").strip()
                        if not api_key:
                            send_telegram(bot_token, chat_id, "Чат недоступен: не настроен OPENAI_API_KEY в .env.")
                            continue
                        context = _get_chat_context(conn, chat_id, api_base)
                        system_prompt = _chat_system_prompt(context)
                        _chat_sessions[chat_id] = {"messages": [], "system_prompt": system_prompt}
                        welcome = "Чат открыт. Чтобы выйти: напишите /stop или нажмите кнопку «Выйти из чата» ниже."
                        send_telegram(bot_token, chat_id, welcome, reply_markup=_exit_chat_keyboard_json())
                        first_reply = _call_openai_chat(
                            [{"role": "user", "content": "[User opened the chat. Say a short hello and ask how you can help. Mention you can answer questions about air quality and their area. One short paragraph.]"}],
                            system_prompt,
                        )
                        if first_reply:
                            _chat_sessions[chat_id]["messages"] = [
                                {"role": "user", "content": "[Opened chat]"},
                                {"role": "assistant", "content": first_reply},
                            ]
                            send_telegram(bot_token, chat_id, first_reply, reply_markup=_exit_chat_keyboard_json())
                        else:
                            send_telegram(bot_token, chat_id, "Не удалось подключиться к модели. Попробуйте позже или /stop.", reply_markup=_exit_chat_keyboard_json())
                    elif text == "_interval_hint":
                        send_telegram(bot_token, chat_id, "Интервал обновлений (мин): 1, 10, 30, 60, 360, 720.\nНапишите: /interval 60 (или другое число из списка).")
                    elif text == "_threshold_hint":
                        send_telegram(bot_token, chat_id, "Порог: присылать только при превышении AQI по вашей чувствительности.\nНапишите: /threshold on или /threshold off")
                    elif text == "_link_hint":
                        send_telegram(bot_token, chat_id, "Привязать аккаунт с сайта: /link логин пароль\nРегистрация в боте: /register логин пароль Имя Фамилия [группа] [чувствительность]")
                    elif text.startswith("/register "):
                        # /register логин пароль Имя Фамилия [группа] [чувствительность] — как на сайте
                        parts = text[9:].strip().split()
                        if len(parts) < 4:
                            send_telegram(bot_token, chat_id, "Использование: /register логин пароль Имя Фамилия [группа] [чувствительность]. Группа: children|elderly|asthma|general. Чувствительность: high|medium|low.")
                            continue
                        username = parts[0].strip().lower()
                        password = parts[1]
                        first_name = parts[2].strip()
                        last_name = parts[3].strip() if len(parts) > 3 else ""
                        user_group = "general"
                        sensitivity = "medium"
                        if len(parts) >= 5:
                            g = parts[4].strip().lower()
                            user_group = g if g in ALLOWED_GROUPS else "general"
                        if len(parts) >= 6:
                            s = parts[5].strip().lower()
                            sensitivity = s if s in ALLOWED_SENSITIVITY else "medium"
                        if not username or not password or not first_name:
                            send_telegram(bot_token, chat_id, "Использование: /register логин пароль Имя Фамилия [группа] [чувствительность]")
                            continue
                        if db.get_user_by_username(conn, username):
                            send_telegram(bot_token, chat_id, "Такой логин уже занят. Выберите другой или /link логин пароль для входа.")
                            continue
                        try:
                            password_hash = db.hash_password(password)
                            db.create_user(conn, username=username, password_hash=password_hash, first_name=first_name, last_name=last_name, user_group=user_group, sensitivity=sensitivity)
                            db.set_telegram_chat_id(conn, username, chat_id)
                            send_telegram(
                                bot_token,
                                chat_id,
                                f"✅ Регистрация прошла. Аккаунт {username} привязан. Отправьте геолокацию для обновлений AQI. /threshold on|off — порог по чувствительности."
                            )
                        except Exception:
                            send_telegram(bot_token, chat_id, "Ошибка регистрации. Попробуйте другой логин.")
                    elif text.startswith("/link "):
                        parts = text[6:].strip().split(None, 1)
                        username = (parts[0] or "").strip().lower()
                        password = (parts[1] or "").strip() if len(parts) > 1 else ""
                        if not username or not password:
                            send_telegram(bot_token, chat_id, "Использование: /link ваш_логин ваш_пароль")
                            continue
                        user = db.get_user_by_username(conn, username)
                        if not user or not db.verify_password(password, user.get("password_hash") or ""):
                            send_telegram(bot_token, chat_id, "Неверный логин или пароль.")
                            continue
                        db.set_telegram_chat_id(conn, username, chat_id)
                        send_telegram(
                            bot_token,
                            chat_id,
                            f"✅ Аккаунт @{username} привязан. Отправьте геолокацию, чтобы получать обновления AQI."
                        )
                    elif text == "/status":
                        sub = db.get_subscriber_by_chat_id(conn, chat_id)
                        if not sub:
                            send_telegram(bot_token, chat_id, "Отправьте геолокацию для обновлений по интервалу. /register или /link — для профиля и порога.")
                            continue
                        lat, lon = sub.get("default_lat"), sub.get("default_lon")
                        loc = f"{lat:.4f}, {lon:.4f}" if lat is not None and lon is not None else "не задано"
                        interval = sub.get("update_interval_minutes") or 60
                        area_block = _current_area_status(lat, lon, api_base) if lat is not None and lon is not None else ""
                        if sub.get("username") is None:
                            send_telegram(bot_token, chat_id, f"Без аккаунта: только по интервалу.\nЛокация: {loc}\nИнтервал: {interval} мин.\nДля имени и порога: /register или /link.{area_block}")
                        else:
                            th_only = sub.get("alert_only_when_threshold") or 0
                            name = f"{sub.get('first_name') or ''} {sub.get('last_name') or ''}".strip() or sub.get("username", "")
                            send_telegram(
                                bot_token,
                                chat_id,
                                f"Профиль: {name}\n"
                                f"Чувствительность: {sub.get('sensitivity') or 'medium'}\n"
                                f"Группа: {sub.get('user_group') or 'general'}\n"
                                f"Локация: {loc}\n"
                                f"Интервал: {interval} мин\n"
                                f"Только при превышении порога: {'да' if th_only else 'нет'}"
                                f"{area_block}"
                            )
                    elif text.startswith("/interval "):
                        if not db.get_subscriber_by_chat_id(conn, chat_id):
                            send_telegram(bot_token, chat_id, "Сначала отправьте геолокацию.")
                            continue
                        part = text[9:].strip()
                        allowed = (1, 10, 30, 60, 360, 720)
                        try:
                            m = int(part)
                            if m in allowed:
                                db.set_subscriber_interval(conn, chat_id, m)
                                send_telegram(bot_token, chat_id, f"✅ Интервал обновлений: {m} мин.")
                            else:
                                send_telegram(bot_token, chat_id, f"Допустимые значения: {', '.join(map(str, allowed))} мин.")
                        except ValueError:
                            send_telegram(bot_token, chat_id, "Использование: /interval 1|10|30|60|360|720")
                    elif text.startswith("/threshold "):
                        if not db.get_user_by_telegram_chat_id(conn, chat_id):
                            send_telegram(bot_token, chat_id, "Порог доступен только с аккаунтом. /register или /link логин пароль.")
                            continue
                        part = text[10:].strip().lower()
                        if part in ("on", "1", "yes", "да"):
                            db.set_subscriber_threshold(conn, chat_id, True)
                            send_telegram(bot_token, chat_id, "✅ Присылать только при превышении порога по вашей чувствительности.")
                        elif part in ("off", "0", "no", "нет"):
                            db.set_subscriber_threshold(conn, chat_id, False)
                            send_telegram(bot_token, chat_id, "✅ Присылать по интервалу (всегда).")
                        else:
                            send_telegram(bot_token, chat_id, "Использование: /threshold on|off")
                    elif text == "/unlink":
                        db.unlink_telegram(conn, chat_id)
                        send_telegram(bot_token, chat_id, "Отвязано. Отправьте геолокацию снова для обновлений по интервалу или /link / /register для аккаунта.")
                finally:
                    conn.close()
            except Exception as e:
                print(f"Bot handle message error: {e}")

        time.sleep(0.5)


if __name__ == "__main__":
    main()
