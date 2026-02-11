from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import ssl
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
REGISTRATIONS_FILE = DATA_DIR / "registrations.jsonl"
USERS_FILE = DATA_DIR / "users.json"

OPENAQ_BASE = "https://api.openaq.org/v3"
PM25_PARAMETER_ID = 2
DEFAULT_LAT = 43.238949
DEFAULT_LON = 76.889709
DEFAULT_RADIUS_M = 25_000
DEFAULT_LIMIT = 12
MAX_OBS_AGE_HOURS = 24
CACHE_TTL_SECONDS = 180

ALLOWED_GROUPS = {"children", "elderly", "asthma", "general"}
ALLOWED_SENSITIVITY = {"high", "medium", "low"}
MIN_PASSWORD_LENGTH = 8

_snapshot_cache: dict[str, Any] = {
    "key": None,
    "expires_at": 0.0,
    "payload": None,
}
_cache_lock = threading.Lock()
_users_lock = threading.Lock()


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
        value = value.strip().strip("\"'")
        if key and key not in os.environ:
            os.environ[key] = value


def to_int(value: Any, default: int | None = None) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def to_float(value: Any, default: float | None = None) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def normalize_name(value: Any) -> str:
    text = str(value or "").strip()
    return " ".join(text.split())


def normalize_username(value: Any) -> str:
    raw = str(value or "").strip().lower()
    return "".join(ch for ch in raw if ch.isalnum() or ch in ("_", "-", "."))


def read_json_body(handler: SimpleHTTPRequestHandler) -> dict[str, Any]:
    content_length = to_int(handler.headers.get("Content-Length"), 0) or 0
    if content_length <= 0:
        return {}

    raw = handler.rfile.read(content_length)
    if not raw:
        return {}

    try:
        payload = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as err:
        raise ValueError(f"Invalid JSON payload: {err}") from err

    if not isinstance(payload, dict):
        raise ValueError("JSON payload must be an object")
    return payload


def build_ssl_context() -> ssl.SSLContext | None:
    if os.getenv("SMART_HEALTH_SKIP_SSL_VERIFY", "").strip().lower() in {"1", "true", "yes"}:
        return ssl._create_unverified_context()
    return ssl.create_default_context()


def fetch_openaq(path: str, api_key: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    query = urlencode(params or {}, doseq=True)
    url = f"{OPENAQ_BASE}{path}"
    if query:
        url = f"{url}?{query}"

    request = Request(
        url,
        method="GET",
        headers={"Accept": "application/json", "X-API-Key": api_key},
    )

    with urlopen(request, timeout=25, context=build_ssl_context()) as response:
        body = response.read().decode("utf-8")
    return json.loads(body)


def extract_sensor_id(row: dict[str, Any]) -> int | None:
    for key in ("sensorsId", "sensorId", "sensor_id", "sensors_id", "id"):
        sid = to_int(row.get(key))
        if sid is not None:
            return sid
    return None


def parse_observed_at(row: dict[str, Any]) -> str | None:
    dt = row.get("datetime")
    if not isinstance(dt, dict):
        return None
    local = dt.get("local")
    if isinstance(local, str) and local:
        return local
    utc = dt.get("utc")
    if isinstance(utc, str) and utc:
        return utc
    return None


def is_recent_observation(observed_at: str | None, max_age_hours: int = MAX_OBS_AGE_HOURS) -> bool:
    if not observed_at:
        return False
    candidate = observed_at.replace("Z", "+00:00") if observed_at.endswith("Z") else observed_at
    try:
        measured_at = datetime.fromisoformat(candidate)
    except ValueError:
        return False
    if measured_at.tzinfo is None:
        measured_at = measured_at.replace(tzinfo=timezone.utc)
    age_seconds = (datetime.now(timezone.utc) - measured_at.astimezone(timezone.utc)).total_seconds()
    return age_seconds <= max_age_hours * 3600


def parse_pm25_sensor(location: dict[str, Any]) -> dict[str, Any] | None:
    sensors = location.get("sensors")
    if not isinstance(sensors, list):
        return None
    for sensor in sensors:
        if not isinstance(sensor, dict):
            continue
        parameter = sensor.get("parameter")
        parameter_name = ""
        parameter_id = None
        if isinstance(parameter, dict):
            parameter_name = str(parameter.get("name", "")).lower()
            parameter_id = to_int(parameter.get("id"))
        if parameter_id == PM25_PARAMETER_ID or parameter_name == "pm25":
            return sensor
    return None


def fetch_locations_near_coords(
    api_key: str,
    *,
    latitude: float,
    longitude: float,
    radius_m: int,
    limit: int,
) -> list[dict[str, Any]]:
    data = fetch_openaq(
        "/locations",
        api_key,
        {
            "coordinates": f"{latitude},{longitude}",
            "radius": str(radius_m),
            "limit": "100",
            "page": "1",
            "parameters_id": str(PM25_PARAMETER_ID),
        },
    )

    results = data.get("results")
    if not isinstance(results, list):
        return []

    candidates: list[dict[str, Any]] = []
    for location in results:
        if not isinstance(location, dict):
            continue
        coordinates = location.get("coordinates")
        if not isinstance(coordinates, dict):
            continue
        lat = to_float(coordinates.get("latitude"))
        lon = to_float(coordinates.get("longitude"))
        if lat is None or lon is None:
            continue
        if parse_pm25_sensor(location) is None:
            continue
        candidates.append(location)

    candidates.sort(key=lambda item: float(item.get("distance") or 1e12))
    return candidates[:limit]


def fetch_latest_pm25(api_key: str, location: dict[str, Any]) -> dict[str, Any] | None:
    location_id = to_int(location.get("id"))
    if location_id is None:
        return None

    sensor = parse_pm25_sensor(location)
    if sensor is None:
        return None
    sensor_id = extract_sensor_id(sensor)

    latest = fetch_openaq(f"/locations/{location_id}/latest", api_key, {"limit": "100"})
    rows = latest.get("results")
    if not isinstance(rows, list):
        return None

    candidate_rows: list[dict[str, Any]] = [row for row in rows if isinstance(row, dict)]
    chosen: dict[str, Any] | None = None
    if sensor_id is not None:
        for row in candidate_rows:
            if extract_sensor_id(row) == sensor_id:
                chosen = row
                break
    if chosen is None:
        for row in candidate_rows:
            if str(row.get("parameter") or "").lower() == "pm25":
                chosen = row
                break
    if chosen is None and candidate_rows:
        chosen = candidate_rows[0]
    if chosen is None:
        return None

    value = to_float(chosen.get("value"))
    if value is None or value < 0:
        return None

    coordinates = location.get("coordinates")
    if not isinstance(coordinates, dict):
        return None
    lat = to_float(coordinates.get("latitude"))
    lon = to_float(coordinates.get("longitude"))
    if lat is None or lon is None:
        return None

    observed_at = parse_observed_at(chosen)
    if not is_recent_observation(observed_at):
        return None

    return {
        "id": f"loc-{location_id}",
        "locationId": location_id,
        "name": str(location.get("name") or f"Location {location_id}"),
        "lat": lat,
        "lon": lon,
        "pm25": value,
        "observedAt": observed_at,
    }


def build_snapshot(
    api_key: str,
    *,
    latitude: float,
    longitude: float,
    radius_m: int,
    limit: int,
) -> dict[str, Any]:
    locations = fetch_locations_near_coords(
        api_key,
        latitude=latitude,
        longitude=longitude,
        radius_m=radius_m,
        limit=limit,
    )

    points: list[dict[str, Any]] = []
    if locations:
        max_workers = min(8, len(locations))
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = [executor.submit(fetch_latest_pm25, api_key, location) for location in locations]
            for future in as_completed(futures):
                try:
                    point = future.result()
                except (HTTPError, URLError, TimeoutError):
                    point = None
                if point is not None:
                    points.append(point)

    if len(points) < 3:
        raise RuntimeError("OpenAQ returned too few fresh PM2.5 points near the requested location")

    points.sort(key=lambda point: point["pm25"], reverse=True)
    city_name = "Almaty" if abs(latitude - DEFAULT_LAT) < 0.01 and abs(longitude - DEFAULT_LON) < 0.01 else "User location"
    return {
        "provider": "openaq",
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "city": {"name": city_name, "lat": latitude, "lon": longitude},
        "points": points,
    }


def get_snapshot_with_cache(
    api_key: str,
    *,
    latitude: float,
    longitude: float,
    radius_m: int,
    limit: int,
) -> dict[str, Any]:
    cache_key = f"{round(latitude, 4)}:{round(longitude, 4)}:{radius_m}:{limit}"
    now = time.time()
    with _cache_lock:
        if (
            _snapshot_cache.get("key") == cache_key
            and isinstance(_snapshot_cache.get("payload"), dict)
            and float(_snapshot_cache.get("expires_at") or 0.0) > now
        ):
            return _snapshot_cache["payload"]

    snapshot = build_snapshot(
        api_key=api_key,
        latitude=latitude,
        longitude=longitude,
        radius_m=radius_m,
        limit=limit,
    )
    with _cache_lock:
        _snapshot_cache["key"] = cache_key
        _snapshot_cache["expires_at"] = now + CACHE_TTL_SECONDS
        _snapshot_cache["payload"] = snapshot
    return snapshot


def save_registration(record: dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with REGISTRATIONS_FILE.open("a", encoding="utf-8") as file:
        file.write(json.dumps(record, ensure_ascii=False) + "\n")


def load_users() -> dict[str, Any]:
    if not USERS_FILE.exists():
        return {}
    try:
        data = json.loads(USERS_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def save_users(users: dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    USERS_FILE.write_text(json.dumps(users, ensure_ascii=False, indent=2), encoding="utf-8")


def hash_password(password: str, salt_hex: str | None = None) -> str:
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 210_000)
    return f"{salt.hex()}${digest.hex()}"


def verify_password(password: str, packed_hash: str) -> bool:
    parts = packed_hash.split("$", 1)
    if len(parts) != 2:
        return False
    expected = hash_password(password, salt_hex=parts[0]).split("$", 1)[1]
    return hmac.compare_digest(parts[1], expected)


def serialize_profile(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "username": user.get("username", ""),
        "firstName": user.get("firstName", ""),
        "lastName": user.get("lastName", ""),
        "userGroup": user.get("userGroup", "general"),
        "sensitivity": user.get("sensitivity", "medium"),
    }


def format_telegram_message(payload: dict[str, Any]) -> str:
    user = payload.get("user") if isinstance(payload.get("user"), dict) else {}
    alert = payload.get("alert") if isinstance(payload.get("alert"), dict) else {}
    full_name = normalize_name(f"{user.get('firstName', '')} {user.get('lastName', '')}") or "Пользователь"
    group = normalize_name(user.get("userGroup", "")) or "unknown"
    sensitivity = normalize_name(user.get("sensitivity", "")) or "unknown"
    district = normalize_name(alert.get("district", "")) or "Город"
    pm25 = normalize_name(alert.get("pm25", "")) or "--"
    risk = normalize_name(alert.get("risk", "")) or "Риск"
    recommendation = normalize_name(alert.get("recommendation", "")) or "Соблюдайте осторожность"
    alert_time = normalize_name(alert.get("time", "")) or "--:--"
    return (
        "Smart Health Alert\n"
        f"Пользователь: {full_name}\n"
        f"Группа: {group} | Чувствительность: {sensitivity}\n"
        f"Локация: {district}\n"
        f"PM2.5: {pm25} | Риск: {risk}\n"
        f"Рекомендация: {recommendation}\n"
        f"Время: {alert_time}"
    )


def send_telegram_message(bot_token: str, chat_id: str, text: str) -> dict[str, Any]:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = urlencode(
        {"chat_id": chat_id, "text": text, "disable_web_page_preview": "true"}
    ).encode("utf-8")
    request = Request(
        url,
        data=payload,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urlopen(request, timeout=25, context=build_ssl_context()) as response:
        body = response.read().decode("utf-8")
    data = json.loads(body)
    if not bool(data.get("ok")):
        raise RuntimeError(f"Telegram API error: {data}")
    return data


class AppHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(BASE_DIR), **kwargs)

    def guess_type(self, path: str) -> str:
        ctype = super().guess_type(path)
        if ctype in {"application/javascript", "text/javascript"}:
            return f"{ctype}; charset=utf-8"
        if ctype.startswith("text/") and "charset=" not in ctype:
            return f"{ctype}; charset=utf-8"
        return ctype

    def send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            self.send_json(200, {"ok": True})
            return
        if parsed.path == "/api/air-quality":
            self.handle_air_quality(parsed.query)
            return
        if parsed.path == "/":
            self.path = "/index.html"
        super().do_GET()

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/register":
            self.handle_register()
            return
        if parsed.path == "/api/login":
            self.handle_login()
            return
        if parsed.path == "/api/profile":
            self.handle_profile_update()
            return
        if parsed.path == "/api/notify":
            self.handle_notify()
            return
        self.send_json(404, {"error": "Unknown API endpoint"})

    def handle_air_quality(self, raw_query: str) -> None:
        api_key = os.getenv("OPENAQ_API_KEY", "").strip()
        if not api_key:
            self.send_json(
                500,
                {
                    "error": "OPENAQ_API_KEY is not configured on server",
                    "hint": "Set OPENAQ_API_KEY in smart_health_alerts/.env or environment.",
                },
            )
            return

        params = parse_qs(raw_query)
        radius = to_int(params.get("radius", [DEFAULT_RADIUS_M])[0], DEFAULT_RADIUS_M)
        limit = to_int(params.get("limit", [DEFAULT_LIMIT])[0], DEFAULT_LIMIT)
        latitude = to_float(params.get("lat", [DEFAULT_LAT])[0], DEFAULT_LAT) or DEFAULT_LAT
        longitude = to_float(params.get("lon", [DEFAULT_LON])[0], DEFAULT_LON) or DEFAULT_LON

        radius = max(5_000, min(radius or DEFAULT_RADIUS_M, 25_000))
        limit = max(3, min(limit or DEFAULT_LIMIT, 20))
        latitude = max(-90.0, min(latitude, 90.0))
        longitude = max(-180.0, min(longitude, 180.0))

        try:
            snapshot = get_snapshot_with_cache(
                api_key=api_key,
                latitude=latitude,
                longitude=longitude,
                radius_m=radius,
                limit=limit,
            )
            self.send_json(200, snapshot)
        except HTTPError as err:
            details = err.read().decode("utf-8", errors="replace")
            self.send_json(502, {"error": f"OpenAQ HTTP {err.code}", "details": details[:260]})
        except (URLError, TimeoutError) as err:
            self.send_json(502, {"error": "OpenAQ network error", "details": str(err)})
        except RuntimeError as err:
            self.send_json(502, {"error": "OpenAQ data error", "details": str(err)})
        except Exception as err:  # pragma: no cover
            self.send_json(500, {"error": "Internal server error", "details": str(err)})

    def handle_register(self) -> None:
        try:
            payload = read_json_body(self)
        except ValueError as err:
            self.send_json(400, {"error": str(err)})
            return

        username = normalize_username(payload.get("username"))
        password = str(payload.get("password") or "")
        first_name = normalize_name(payload.get("firstName"))
        last_name = normalize_name(payload.get("lastName"))
        user_group = str(payload.get("userGroup") or "").strip()
        sensitivity = str(payload.get("sensitivity") or "").strip()

        if not username or len(username) < 3:
            self.send_json(400, {"error": "username must be at least 3 characters"})
            return
        if len(password) < MIN_PASSWORD_LENGTH:
            self.send_json(400, {"error": f"password must be at least {MIN_PASSWORD_LENGTH} characters"})
            return
        if not first_name or not last_name:
            self.send_json(400, {"error": "firstName and lastName are required"})
            return
        if user_group not in ALLOWED_GROUPS:
            self.send_json(400, {"error": "Invalid userGroup"})
            return
        if sensitivity not in ALLOWED_SENSITIVITY:
            self.send_json(400, {"error": "Invalid sensitivity"})
            return

        with _users_lock:
            users = load_users()
            if username in users:
                self.send_json(409, {"error": "username already exists"})
                return
            profile = {
                "username": username,
                "firstName": first_name,
                "lastName": last_name,
                "userGroup": user_group,
                "sensitivity": sensitivity,
                "passwordHash": hash_password(password),
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "updatedAt": datetime.now(timezone.utc).isoformat(),
            }
            users[username] = profile
            save_users(users)

        save_registration(
            {
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "username": username,
                "firstName": first_name,
                "lastName": last_name,
                "userGroup": user_group,
                "sensitivity": sensitivity,
                "source": "web",
            }
        )
        self.send_json(201, {"ok": True, "profile": serialize_profile(profile)})

    def handle_login(self) -> None:
        try:
            payload = read_json_body(self)
        except ValueError as err:
            self.send_json(400, {"error": str(err)})
            return

        username = normalize_username(payload.get("username"))
        password = str(payload.get("password") or "")
        if not username or not password:
            self.send_json(400, {"error": "username and password are required"})
            return

        with _users_lock:
            users = load_users()
            user = users.get(username)

        if not isinstance(user, dict):
            self.send_json(401, {"error": "invalid credentials"})
            return
        if not verify_password(password, str(user.get("passwordHash") or "")):
            self.send_json(401, {"error": "invalid credentials"})
            return
        self.send_json(200, {"ok": True, "profile": serialize_profile(user)})

    def handle_profile_update(self) -> None:
        try:
            payload = read_json_body(self)
        except ValueError as err:
            self.send_json(400, {"error": str(err)})
            return

        username = normalize_username(payload.get("username"))
        password = str(payload.get("password") or "")
        first_name = normalize_name(payload.get("firstName"))
        last_name = normalize_name(payload.get("lastName"))
        user_group = str(payload.get("userGroup") or "").strip()
        sensitivity = str(payload.get("sensitivity") or "").strip()
        new_password = str(payload.get("newPassword") or "")

        if not username or not password:
            self.send_json(400, {"error": "username and password are required"})
            return
        if not first_name or not last_name:
            self.send_json(400, {"error": "firstName and lastName are required"})
            return
        if user_group not in ALLOWED_GROUPS:
            self.send_json(400, {"error": "Invalid userGroup"})
            return
        if sensitivity not in ALLOWED_SENSITIVITY:
            self.send_json(400, {"error": "Invalid sensitivity"})
            return
        if new_password and len(new_password) < MIN_PASSWORD_LENGTH:
            self.send_json(400, {"error": f"newPassword must be at least {MIN_PASSWORD_LENGTH} characters"})
            return

        with _users_lock:
            users = load_users()
            user = users.get(username)
            if not isinstance(user, dict):
                self.send_json(401, {"error": "invalid credentials"})
                return
            if not verify_password(password, str(user.get("passwordHash") or "")):
                self.send_json(401, {"error": "invalid credentials"})
                return

            user["firstName"] = first_name
            user["lastName"] = last_name
            user["userGroup"] = user_group
            user["sensitivity"] = sensitivity
            user["updatedAt"] = datetime.now(timezone.utc).isoformat()
            if new_password:
                user["passwordHash"] = hash_password(new_password)
            users[username] = user
            save_users(users)

        self.send_json(200, {"ok": True, "profile": serialize_profile(user)})

    def handle_notify(self) -> None:
        try:
            payload = read_json_body(self)
        except ValueError as err:
            self.send_json(400, {"error": str(err)})
            return

        channel = str(payload.get("channel") or "").strip().lower()
        if channel == "push":
            self.send_json(200, {"ok": True, "mode": "client"})
            return
        if channel != "telegram":
            self.send_json(400, {"error": "Unsupported channel"})
            return

        bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        if not bot_token or not chat_id:
            self.send_json(
                501,
                {
                    "error": "Telegram is not configured",
                    "hint": "Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in smart_health_alerts/.env",
                },
            )
            return

        try:
            telegram_response = send_telegram_message(bot_token=bot_token, chat_id=chat_id, text=format_telegram_message(payload))
            self.send_json(200, {"ok": True, "telegram": telegram_response.get("result")})
        except HTTPError as err:
            details = err.read().decode("utf-8", errors="replace")
            self.send_json(502, {"error": f"Telegram HTTP {err.code}", "details": details[:240]})
        except (URLError, TimeoutError) as err:
            self.send_json(502, {"error": "Telegram network error", "details": str(err)})
        except Exception as err:
            self.send_json(500, {"error": "Telegram send failed", "details": str(err)})


def main() -> None:
    load_dotenv()
    port = to_int(os.getenv("SMART_HEALTH_PORT"), 8080) or 8080
    host = os.getenv("SMART_HEALTH_HOST", "127.0.0.1")

    server = ThreadingHTTPServer((host, port), AppHandler)
    print(f"Smart Health Alerts server: http://{host}:{port}")
    print("Endpoints: /api/health, /api/air-quality, /api/register, /api/login, /api/profile, /api/notify")
    server.serve_forever()


if __name__ == "__main__":
    main()
