#!/usr/bin/env python3
"""ParkShare local web server and SQLite database (parkshare.db)."""

import base64
from datetime import date, datetime, timedelta, timezone
import hashlib
import hmac
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
from urllib.parse import unquote, urlparse
import uuid

BASE_DIR = Path(__file__).resolve().parent


def load_dotenv_file(env_path: Path) -> None:
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
    except OSError:
        pass


load_dotenv_file(BASE_DIR / ".env")

DB_PATH = Path(os.environ.get("DB_PATH", str(BASE_DIR / "parkshare.db")))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
DB_LOCK = threading.Lock()
PLATFORM_FEE_RATE = 0.10

SESSION_COOKIE_NAME = "parkshare_session"
SESSION_TTL_DAYS = 7
PBKDF2_ITERATIONS = 200_000
MAX_REQUEST_BYTES = 8 * 1024 * 1024
MAX_PHOTO_BYTES = 2 * 1024 * 1024
MAX_PHOTOS_PER_LOT = 6
ALLOWED_PAYMENT_METHODS = ("Demo Wallet (Simulated)", "Pay at Gate (Simulated)")
ALLOW_DEMO_RESET = os.environ.get(
    "PARKSHARE_ALLOW_RESET",
    "false" if "PORT" in os.environ else "true",
).strip().lower() in ("1", "true", "yes")
LOGIN_MAX_ATTEMPTS = max(3, int(os.environ.get("PARKSHARE_LOGIN_MAX_ATTEMPTS", "5")))
LOGIN_WINDOW_SECONDS = max(30, int(os.environ.get("PARKSHARE_LOGIN_WINDOW_SECONDS", "300")))
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
RASTER_DATA_URI_RE = re.compile(r"^data:image/(png|jpeg|jpg|webp|gif);base64,([A-Za-z0-9+/=\s]+)$", re.IGNORECASE)
COMMON_WEAK_PASSWORDS = {
    "password@1", "password@123", "password#1", "admin@123", "welcome@1",
    "qwerty@123", "12345678a!", "parkshare@1", "parkshare#1", "test@1234",
}


def get_seed_password() -> str:
    configured = os.environ.get("PARKSHARE_DEMO_PASSWORD", "").strip()
    if configured:
        return configured
    return secrets.token_urlsafe(12) + "Aa1!"


class SlidingWindowRateLimiter:
    def __init__(self, max_attempts: int, window_seconds: int):
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._attempts = {}

    def _prune(self, key: str, now: float):
        cutoff = now - self.window_seconds
        entries = [ts for ts in self._attempts.get(key, []) if ts > cutoff]
        if entries:
            self._attempts[key] = entries
        else:
            self._attempts.pop(key, None)
        return entries

    def check_blocked(self, key: str):
        now = time.monotonic()
        with self._lock:
            entries = self._prune(key, now)
            if len(entries) >= self.max_attempts:
                retry_after = max(1, int(self.window_seconds - (now - entries[0])))
                return True, retry_after
            return False, 0

    def record_failure(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            entries = self._prune(key, now)
            entries.append(now)
            self._attempts[key] = entries

    def clear(self, key: str) -> None:
        with self._lock:
            self._attempts.pop(key, None)


LOGIN_RATE_LIMITER = SlidingWindowRateLimiter(LOGIN_MAX_ATTEMPTS, LOGIN_WINDOW_SECONDS)
IP_RATE_LIMITER = SlidingWindowRateLimiter(LOGIN_MAX_ATTEMPTS * 3, LOGIN_WINDOW_SECONDS)


def offset_date(days_from_today: int) -> str:
    return (date.today() + timedelta(days=days_from_today)).isoformat()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def time_to_minutes(time_str: str):
    if not isinstance(time_str, str) or ":" not in time_str:
        return None
    parts = time_str.split(":")
    try:
        return int(parts[0]) * 60 + int(parts[1])
    except (ValueError, IndexError):
        return None


def round_currency(val: float) -> float:
    return round(float(val) + 1e-9, 2)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    if not password or not stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iterations = int(parts[1])
        salt = bytes.fromhex(parts[2])
        expected = bytes.fromhex(parts[3])
    except ValueError:
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(candidate, expected)


def validate_password_strength(password: str):
    if not isinstance(password, str) or len(password) < 8:
        return "Password must be at least 8 characters long."
    if len(password) > 128:
        return "Password must not exceed 128 characters."
    if password.lower() in COMMON_WEAK_PASSWORDS:
        return "Please choose a less common password."
    if not re.search(r"[A-Z]", password):
        return "Password must include at least one uppercase letter."
    if not re.search(r"[a-z]", password):
        return "Password must include at least one lowercase letter."
    if not re.search(r"[0-9]", password):
        return "Password must include at least one number."
    if not re.search(r"[^A-Za-z0-9]", password):
        return "Password must include at least one special character (e.g., !@#$%)."
    return None


def is_valid_raster_bytes(fmt: str, raw: bytes) -> bool:
    if fmt == "png":
        return raw.startswith(b"\x89PNG\r\n\x1a\n")
    if fmt in ("jpeg", "jpg"):
        return raw.startswith(b"\xff\xd8\xff")
    if fmt == "gif":
        return raw.startswith(b"GIF87a") or raw.startswith(b"GIF89a")
    if fmt == "webp":
        return len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"
    return False


def sanitize_photos(raw_photos):
    if raw_photos is None:
        return True, []
    if not isinstance(raw_photos, list):
        return False, "Photos must be a list of valid images."
    if len(raw_photos) > MAX_PHOTOS_PER_LOT:
        return False, f"You can attach up to {MAX_PHOTOS_PER_LOT} photos per listing."

    cleaned = []
    for item in raw_photos:
        if not isinstance(item, str):
            return False, "Invalid photo format."
        url = item.strip()
        if not url:
            continue

        m = RASTER_DATA_URI_RE.match(url)
        if m:
            fmt = m.group(1).lower()
            b64_payload = re.sub(r"\s+", "", m.group(2))
            try:
                decoded = base64.b64decode(b64_payload, validate=True)
            except Exception:
                return False, "Uploaded photo contains invalid base64 image data."
            if len(decoded) > MAX_PHOTO_BYTES:
                return False, "Each uploaded photo must be 2 MB or smaller."
            if not is_valid_raster_bytes(fmt, decoded):
                return False, "Uploaded file content does not match its declared image type."
            cleaned.append(f"data:image/{'jpeg' if fmt == 'jpg' else fmt};base64,{b64_payload}")
            continue

        if url.lower().startswith("data:image/svg+xml;charset=utf-8,"):
            if len(url) > 32768:
                return False, "Preset SVG illustration exceeds size limit."
            svg_body = unquote(url.split(",", 1)[1]).lower()
            dangerous_tokens = ("<script", "javascript:", "<foreignobject", "<iframe", "<object", "<embed", "xlink:href", "onload=", "onerror=", "onclick=")
            if "<svg" not in svg_body or any(tok in svg_body for tok in dangerous_tokens):
                return False, "Unsafe SVG image content rejected."
            cleaned.append(url)
            continue

        return False, "Only PNG, JPEG, WebP, GIF uploads or built-in sample photos are permitted."

    return True, cleaned


def mask_address(address: str, neighborhood: str) -> str:
    area = (neighborhood or "").strip()
    if not area and address:
        parts = [p.strip() for p in address.split(",") if p.strip()]
        area = parts[-1] if len(parts) > 1 else "Local neighborhood"
    return f"{area or 'Neighborhood'} area (exact address shared after booking approval)"


def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def init_db() -> None:
    with DB_LOCK:
        conn = get_connection()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS profiles (
                    id TEXT PRIMARY KEY,
                    full_name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL DEFAULT '',
                    role TEXT NOT NULL CHECK (role IN ('owner', 'driver')),
                    neighborhood TEXT NOT NULL DEFAULT '',
                    vehicle TEXT NOT NULL DEFAULT '',
                    joined_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS parking_lots (
                    id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
                    owner_name TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    address TEXT NOT NULL,
                    neighborhood TEXT NOT NULL DEFAULT '',
                    hourly_price REAL NOT NULL CHECK (hourly_price > 0),
                    available_from TEXT NOT NULL DEFAULT '07:00',
                    available_to TEXT NOT NULL DEFAULT '21:00',
                    is_24_hours INTEGER NOT NULL DEFAULT 0,
                    capacity INTEGER NOT NULL DEFAULT 1 CHECK (capacity >= 1),
                    vehicle_size TEXT NOT NULL DEFAULT 'Any Standard Vehicle',
                    features_json TEXT NOT NULL DEFAULT '[]',
                    description TEXT NOT NULL DEFAULT '',
                    instructions TEXT NOT NULL DEFAULT '',
                    photos_json TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'approved' CHECK (status IN ('approved', 'pending', 'paused')),
                    rating REAL NOT NULL DEFAULT 5.0,
                    review_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                );

                CREATE TABLE IF NOT EXISTS bookings (
                    id TEXT PRIMARY KEY,
                    booking_code TEXT NOT NULL UNIQUE,
                    lot_id TEXT NOT NULL REFERENCES parking_lots(id) ON DELETE CASCADE,
                    driver_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
                    driver_name TEXT NOT NULL DEFAULT '',
                    owner_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
                    booking_date TEXT NOT NULL,
                    start_time TEXT NOT NULL,
                    end_time TEXT NOT NULL,
                    hours REAL NOT NULL CHECK (hours >= 0.5),
                    hourly_price REAL NOT NULL CHECK (hourly_price > 0),
                    gross_total REAL NOT NULL CHECK (gross_total > 0),
                    platform_fee REAL NOT NULL CHECK (platform_fee >= 0),
                    owner_earnings REAL NOT NULL CHECK (owner_earnings >= 0),
                    vehicle_note TEXT NOT NULL DEFAULT '',
                    payment_method TEXT NOT NULL DEFAULT 'Demo Wallet (Simulated)',
                    payment_status TEXT NOT NULL DEFAULT 'simulated' CHECK (payment_status = 'simulated'),
                    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'declined', 'cancelled', 'completed')),
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
                CREATE INDEX IF NOT EXISTS idx_lots_owner ON parking_lots(owner_id);
                CREATE INDEX IF NOT EXISTS idx_lots_status ON parking_lots(status);
                CREATE INDEX IF NOT EXISTS idx_bookings_lot_date ON bookings(lot_id, booking_date);
                CREATE INDEX IF NOT EXISTS idx_bookings_driver ON bookings(driver_id);
                CREATE INDEX IF NOT EXISTS idx_bookings_owner ON bookings(owner_id);
                """
            )

            # Non-destructive migration for existing parkshare.db files created before password_hash
            cols = [r["name"] for r in conn.execute("PRAGMA table_info(profiles)").fetchall()]
            if "password_hash" not in cols:
                conn.execute("ALTER TABLE profiles ADD COLUMN password_hash TEXT NOT NULL DEFAULT ''")

            # Backfill missing password hashes for pre-existing demo sample profiles
            unhashed = conn.execute("SELECT id FROM profiles WHERE password_hash = ''").fetchall()
            if unhashed:
                demo_hash = hash_password(get_seed_password())
                for row in unhashed:
                    conn.execute("UPDATE profiles SET password_hash = ? WHERE id = ?", (demo_hash, row["id"]))

            conn.commit()
        finally:
            conn.close()


def seed_database(payload: dict, force_reset: bool = False) -> None:
    users = payload.get("users", [])
    listings = payload.get("listings", [])
    bookings = payload.get("bookings", [])

    with DB_LOCK:
        conn = get_connection()
        try:
            existing_count = conn.execute("SELECT COUNT(*) FROM profiles").fetchone()[0]
            if existing_count > 0 and not force_reset:
                return

            conn.execute("BEGIN IMMEDIATE")
            if force_reset:
                conn.execute("DELETE FROM sessions")
                conn.execute("DELETE FROM bookings")
                conn.execute("DELETE FROM parking_lots")
                conn.execute("DELETE FROM profiles")

            demo_hash = hash_password(get_seed_password())
            for u in users:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO profiles (
                        id, full_name, email, password_hash, role, neighborhood, vehicle, joined_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        u["id"],
                        u["name"],
                        u["email"].lower(),
                        demo_hash,
                        "owner" if u.get("role") == "owner" else "driver",
                        u.get("neighborhood", ""),
                        u.get("vehicle", ""),
                        u.get("joinedAt", offset_date(0)),
                    ),
                )

            user_names = {u["id"]: u["name"] for u in users}
            for s in listings:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO parking_lots (
                        id, owner_id, owner_name, title, address, neighborhood,
                        hourly_price, available_from, available_to, is_24_hours,
                        capacity, vehicle_size, features_json, description,
                        instructions, photos_json, status, rating, review_count
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        s["id"],
                        s["ownerId"],
                        s.get("ownerName") or user_names.get(s["ownerId"], "Local Host"),
                        s["title"],
                        s["address"],
                        s.get("neighborhood", ""),
                        float(s["hourlyPrice"]),
                        s.get("availableFrom", "07:00"),
                        s.get("availableTo", "21:00"),
                        1 if s.get("is24Hours") else 0,
                        int(s.get("capacity", 1)),
                        s.get("vehicleSize", "Any Standard Vehicle"),
                        json.dumps(s.get("features", [])),
                        s.get("description", ""),
                        s.get("instructions", ""),
                        json.dumps(s.get("photos", [])),
                        s.get("status", "approved"),
                        float(s.get("rating", 5.0)),
                        int(s.get("reviewCount", 0)),
                    ),
                )

            for b in bookings:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO bookings (
                        id, booking_code, lot_id, driver_id, driver_name, owner_id,
                        booking_date, start_time, end_time, hours, hourly_price,
                        gross_total, platform_fee, owner_earnings, vehicle_note,
                        payment_method, payment_status, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'simulated', ?, ?)
                    """,
                    (
                        b["id"],
                        b.get("bookingCode", b["id"]),
                        b["spaceId"],
                        b["driverId"],
                        b.get("driverName") or user_names.get(b["driverId"], "Driver"),
                        b["ownerId"],
                        b["date"],
                        b["startTime"],
                        b["endTime"],
                        float(b["hours"]),
                        float(b["hourlyPrice"]),
                        float(b["grossTotal"]),
                        float(b["platformFee"]),
                        float(b["ownerEarnings"]),
                        b.get("vehicleNote", "Standard Passenger Car"),
                        b.get("paymentMethod", "Demo Wallet (Simulated)"),
                        b.get("status", "pending"),
                        b.get("createdAt", offset_date(0)),
                    ),
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def row_to_user(row: sqlite3.Row) -> dict:
    # Never include password_hash in serialized responses
    return {
        "id": row["id"],
        "name": row["full_name"],
        "email": row["email"],
        "role": row["role"],
        "neighborhood": row["neighborhood"],
        "vehicle": row["vehicle"],
        "joinedAt": row["joined_at"],
    }


def row_to_listing(row: sqlite3.Row, include_private: bool = False) -> dict:
    data = {
        "id": row["id"],
        "ownerId": row["owner_id"],
        "ownerName": row["owner_name"],
        "title": row["title"],
        "address": row["address"] if include_private else mask_address(row["address"], row["neighborhood"]),
        "addressExact": bool(include_private),
        "neighborhood": row["neighborhood"],
        "hourlyPrice": float(row["hourly_price"]),
        "availableFrom": row["available_from"],
        "availableTo": row["available_to"],
        "is24Hours": bool(row["is_24_hours"]),
        "capacity": int(row["capacity"]),
        "vehicleSize": row["vehicle_size"],
        "features": json.loads(row["features_json"] or "[]"),
        "description": row["description"],
        "instructions": row["instructions"] if include_private else "",
        "photos": json.loads(row["photos_json"] or "[]"),
        "status": row["status"],
        "rating": float(row["rating"]),
        "reviewCount": int(row["review_count"]),
    }
    return data


def row_to_booking(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "bookingCode": row["booking_code"],
        "spaceId": row["lot_id"],
        "driverId": row["driver_id"],
        "driverName": row["driver_name"],
        "ownerId": row["owner_id"],
        "date": row["booking_date"],
        "startTime": row["start_time"],
        "endTime": row["end_time"],
        "hours": float(row["hours"]),
        "hourlyPrice": float(row["hourly_price"]),
        "grossTotal": float(row["gross_total"]),
        "platformFee": float(row["platform_fee"]),
        "ownerEarnings": float(row["owner_earnings"]),
        "vehicleNote": row["vehicle_note"],
        "paymentMethod": row["payment_method"],
        "paymentStatus": row["payment_status"],
        "status": row["status"],
        "createdAt": row["created_at"],
    }


def create_session_row(conn: sqlite3.Connection, user_id: str) -> str:
    raw_token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    expires = now + timedelta(days=SESSION_TTL_DAYS)
    conn.execute(
        """
        INSERT INTO sessions (token_hash, user_id, created_at, expires_at)
        VALUES (?, ?, ?, ?)
        """,
        (hash_session_token(raw_token), user_id, now.isoformat(), expires.isoformat()),
    )
    return raw_token


class ParkShareHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(BASE_DIR), **kwargs)

    def log_message(self, format, *args):
        super().log_message(format, *args)

    def _send_json(self, status_code: int, payload: dict, extra_headers=None) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        if length > MAX_REQUEST_BYTES:
            raise ValueError("Payload too large")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _client_ip(self) -> str:
        return self.client_address[0] if getattr(self, "client_address", None) else "127.0.0.1"

    def _extract_session_token(self) -> str:
        cookie_header = self.headers.get("Cookie") or ""
        if cookie_header:
            cookie = SimpleCookie()
            try:
                cookie.load(cookie_header)
                if SESSION_COOKIE_NAME in cookie:
                    return cookie[SESSION_COOKIE_NAME].value.strip()
            except Exception:
                pass
        auth_header = (self.headers.get("Authorization") or "").strip()
        if auth_header.lower().startswith("bearer "):
            return auth_header[7:].strip()
        return ""

    def _get_authenticated_user(self, conn: sqlite3.Connection):
        token = self._extract_session_token()
        if not token:
            return None
        row = conn.execute(
            """
            SELECT p.*, s.expires_at
            FROM sessions s
            JOIN profiles p ON p.id = s.user_id
            WHERE s.token_hash = ?
            """,
            (hash_session_token(token),),
        ).fetchone()
        if not row:
            return None
        if row["expires_at"] <= utc_now_iso():
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_session_token(token),))
            conn.commit()
            return None
        return row

    def _build_session_cookie_header(self, token: str, clear: bool = False):
        if clear:
            return (
                "Set-Cookie",
                f"{SESSION_COOKIE_NAME}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0",
            )
        max_age = SESSION_TTL_DAYS * 24 * 60 * 60
        return (
            "Set-Cookie",
            f"{SESSION_COOKIE_NAME}={token}; HttpOnly; SameSite=Lax; Path=/; Max-Age={max_age}",
        )

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/state":
            return self.handle_get_state()
        if parsed.path == "/api/profile":
            return self.handle_get_profile()
        if parsed.path == "/api/health":
            return self._send_json(HTTPStatus.OK, {"ok": True, "database": str(DB_PATH.name)})
        return super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            body = self._read_json_body()
        except ValueError:
            return self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"ok": False, "error": "Request payload exceeds 8 MB limit."})
        except Exception:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Invalid JSON body."})

        if parsed.path == "/api/seed":
            seed_database(body, force_reset=False)
            return self.handle_get_state()
        if parsed.path == "/api/reset":
            return self.handle_reset_demo(body)
        if parsed.path in ("/api/signup", "/api/register"):
            return self.handle_signup(body)
        if parsed.path == "/api/login":
            return self.handle_login(body)
        if parsed.path == "/api/logout":
            return self.handle_logout()
        if parsed.path == "/api/password/change":
            return self.handle_change_password(body)
        if parsed.path == "/api/listings":
            return self.handle_create_listing(body)
        if parsed.path == "/api/bookings":
            return self.handle_create_booking(body)

        return self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Endpoint not found."})

    def do_PATCH(self):
        parsed = urlparse(self.path)
        try:
            body = self._read_json_body()
        except Exception:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Invalid JSON body."})

        if parsed.path.startswith("/api/listings/"):
            lot_id = parsed.path[len("/api/listings/") :]
            return self.handle_update_listing(lot_id, body)
        if parsed.path.startswith("/api/bookings/"):
            booking_id = parsed.path[len("/api/bookings/") :]
            return self.handle_update_booking(booking_id, body)

        return self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Endpoint not found."})

    def do_DELETE(self):
        parsed = urlparse(self.path)
        if parsed.path.startswith("/api/listings/"):
            lot_id = parsed.path[len("/api/listings/") :]
            return self.handle_delete_listing(lot_id)
        return self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Endpoint not found."})

    def handle_get_profile(self):
        with DB_LOCK:
            conn = get_connection()
            try:
                user = self._get_authenticated_user(conn)
                if not user:
                    return self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "Authentication required."})
                return self._send_json(HTTPStatus.OK, {"ok": True, "user": row_to_user(user)})
            finally:
                conn.close()

    def handle_get_state(self, extra_headers=None):
        with DB_LOCK:
            conn = get_connection()
            try:
                auth_user = self._get_authenticated_user(conn)
                user_id = auth_user["id"] if auth_user else ""
                current_user = row_to_user(auth_user) if auth_user else None

                # Only return the authenticated user's own profile (never expose other users)
                users = [current_user] if current_user else []

                # Drivers/visitors see approved listings; owners also see their own paused/pending listings
                lot_rows = conn.execute(
                    """
                    SELECT * FROM parking_lots
                    WHERE status = 'approved' OR (owner_id = ? AND ? <> '')
                    ORDER BY created_at DESC, rowid DESC
                    """,
                    (user_id, user_id),
                ).fetchall()

                # Arrival instructions are private to the lot owner or drivers with an approved booking
                approved_lot_ids = set()
                if user_id:
                    approved_rows = conn.execute(
                        "SELECT DISTINCT lot_id FROM bookings WHERE driver_id = ? AND status IN ('approved', 'completed')",
                        (user_id,),
                    ).fetchall()
                    approved_lot_ids = {r["lot_id"] for r in approved_rows}

                listings = [
                    row_to_listing(
                        r,
                        include_private=(bool(user_id) and (r["owner_id"] == user_id or r["id"] in approved_lot_ids)),
                    )
                    for r in lot_rows
                ]

                # Bookings are strictly private to the participating driver or lot owner
                bookings = []
                if user_id:
                    bookings = [
                        row_to_booking(r)
                        for r in conn.execute(
                            """
                            SELECT * FROM bookings
                            WHERE driver_id = ? OR owner_id = ?
                            ORDER BY created_at DESC, rowid DESC
                            """,
                            (user_id, user_id),
                        ).fetchall()
                    ]

                # Anonymized time windows (no driver PII) for live spot availability checks
                occupied_slots = [
                    {
                        "spaceId": r["lot_id"],
                        "date": r["booking_date"],
                        "startTime": r["start_time"],
                        "endTime": r["end_time"],
                        "status": r["status"],
                    }
                    for r in conn.execute(
                        """
                        SELECT lot_id, booking_date, start_time, end_time, status
                        FROM bookings
                        WHERE status IN ('pending', 'approved')
                        """
                    ).fetchall()
                ]
            finally:
                conn.close()

        return self._send_json(
            HTTPStatus.OK,
            {
                "ok": True,
                "currentUser": current_user,
                "users": users,
                "listings": listings,
                "bookings": bookings,
                "occupiedSlots": occupied_slots,
            },
            extra_headers=extra_headers,
        )

    def handle_signup(self, body: dict):
        name = str(body.get("name") or "").strip()
        email = str(body.get("email") or "").strip().lower()
        password = str(body.get("password") or "")
        role = body.get("role")
        neighborhood = str(body.get("neighborhood") or "").strip()
        vehicle = str(body.get("vehicle") or "").strip()

        if not name or not email:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Please enter your name and email address."})
        if not EMAIL_RE.match(email):
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Please enter a valid email address."})
        if role not in ("owner", "driver"):
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Please choose whether you are signing up as a driver or parking owner."})

        pw_err = validate_password_strength(password)
        if pw_err:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": pw_err})

        with DB_LOCK:
            conn = get_connection()
            try:
                existing = conn.execute("SELECT id FROM profiles WHERE lower(email) = ?", (email,)).fetchone()
                if existing:
                    return self._send_json(
                        HTTPStatus.CONFLICT,
                        {"ok": False, "error": "An account with this email address already exists. Please log in instead."},
                    )

                new_id = f"{role}-{uuid.uuid4().hex[:8]}"
                joined_at = offset_date(0)
                pw_hash = hash_password(password)
                conn.execute(
                    """
                    INSERT INTO profiles (id, full_name, email, password_hash, role, neighborhood, vehicle, joined_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (new_id, name, email, pw_hash, role, neighborhood, vehicle, joined_at),
                )
                token = create_session_row(conn, new_id)
                conn.commit()
                created = conn.execute("SELECT * FROM profiles WHERE id = ?", (new_id,)).fetchone()
                return self._send_json(
                    HTTPStatus.CREATED,
                    {"ok": True, "user": row_to_user(created)},
                    extra_headers=[self._build_session_cookie_header(token)],
                )
            except sqlite3.IntegrityError:
                conn.rollback()
                return self._send_json(
                    HTTPStatus.CONFLICT,
                    {"ok": False, "error": "An account with this email address already exists. Please log in instead."},
                )
            finally:
                conn.close()

    def handle_reset_demo(self, body: dict):
        if not ALLOW_DEMO_RESET:
            return self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Sample data reset is disabled in this environment."})
        with DB_LOCK:
            conn = get_connection()
            try:
                user = self._get_authenticated_user(conn)
            finally:
                conn.close()
        if not user:
            return self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "Please log in before resetting sample data."})
        seed_database(body, force_reset=True)
        return self.handle_get_state(extra_headers=[self._build_session_cookie_header("", clear=True)])

    def handle_login(self, body: dict):
        email = str(body.get("email") or "").strip().lower()
        password = str(body.get("password") or "")
        generic_err = "Invalid email or password. Please check your credentials and try again."

        if not email or not password:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Please enter both email and password."})

        client_ip = self._client_ip()
        acct_key = f"{client_ip}:{email}"
        ip_blocked, ip_retry = IP_RATE_LIMITER.check_blocked(client_ip)
        acct_blocked, acct_retry = LOGIN_RATE_LIMITER.check_blocked(acct_key)
        if ip_blocked or acct_blocked:
            retry_after = max(ip_retry, acct_retry)
            return self._send_json(
                HTTPStatus.TOO_MANY_REQUESTS,
                {"ok": False, "error": f"Too many failed login attempts. Please wait {retry_after} seconds and try again."},
                extra_headers=[("Retry-After", str(retry_after))],
            )

        with DB_LOCK:
            conn = get_connection()
            try:
                user = conn.execute("SELECT * FROM profiles WHERE lower(email) = ?", (email,)).fetchone()
                if not user or not verify_password(password, user["password_hash"]):
                    LOGIN_RATE_LIMITER.record_failure(acct_key)
                    IP_RATE_LIMITER.record_failure(client_ip)
                    return self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": generic_err})

                LOGIN_RATE_LIMITER.clear(acct_key)
                token = create_session_row(conn, user["id"])
                conn.commit()
                return self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "user": row_to_user(user)},
                    extra_headers=[self._build_session_cookie_header(token)],
                )
            finally:
                conn.close()

    def handle_logout(self):
        token = self._extract_session_token()
        with DB_LOCK:
            conn = get_connection()
            try:
                if token:
                    conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_session_token(token),))
                    conn.commit()
            finally:
                conn.close()
        return self._send_json(
            HTTPStatus.OK,
            {"ok": True},
            extra_headers=[self._build_session_cookie_header("", clear=True)],
        )

    def handle_change_password(self, body: dict):
        current_pw = str(body.get("currentPassword") or "")
        new_pw = str(body.get("newPassword") or "")

        pw_err = validate_password_strength(new_pw)
        if pw_err:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": pw_err})

        with DB_LOCK:
            conn = get_connection()
            try:
                user = self._get_authenticated_user(conn)
                if not user:
                    return self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "Please log in first."})
                cp_key = f"cp:{self._client_ip()}:{user['id']}"
                cp_blocked, cp_retry = LOGIN_RATE_LIMITER.check_blocked(cp_key)
                if cp_blocked:
                    return self._send_json(
                        HTTPStatus.TOO_MANY_REQUESTS,
                        {"ok": False, "error": f"Too many incorrect password attempts. Please wait {cp_retry} seconds."},
                        extra_headers=[("Retry-After", str(cp_retry))],
                    )
                if not verify_password(current_pw, user["password_hash"]):
                    LOGIN_RATE_LIMITER.record_failure(cp_key)
                    return self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "Current password is incorrect."})

                LOGIN_RATE_LIMITER.clear(cp_key)

                conn.execute("UPDATE profiles SET password_hash = ? WHERE id = ?", (hash_password(new_pw), user["id"]))
                conn.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))
                new_token = create_session_row(conn, user["id"])
                conn.commit()
                return self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "message": "Password updated successfully."},
                    extra_headers=[self._build_session_cookie_header(new_token)],
                )
            finally:
                conn.close()

    def handle_create_listing(self, body: dict):
        with DB_LOCK:
            conn = get_connection()
            try:
                owner = self._get_authenticated_user(conn)
                if not owner:
                    return self._send_json(
                        HTTPStatus.UNAUTHORIZED,
                        {"ok": False, "error": "Please log in or sign up as an Owner to list a space."},
                    )
                if owner["role"] != "owner":
                    return self._send_json(
                        HTTPStatus.FORBIDDEN,
                        {"ok": False, "error": "Only parking-space Owner accounts can create listings."},
                    )

                title = str(body.get("title") or "").strip()
                address = str(body.get("address") or "").strip()
                if not title or not address:
                    return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Title and street address are required."})

                try:
                    hourly_price = round_currency(body.get("hourlyPrice"))
                    capacity = int(body.get("capacity"))
                except (TypeError, ValueError):
                    return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Valid hourly price and capacity are required."})

                if hourly_price <= 0 or hourly_price > 50000 or capacity < 1 or capacity > 50:
                    return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Price must be ₹1–₹50,000 and capacity 1–50."})

                photos_ok, sanitized_photos = sanitize_photos(body.get("photos"))
                if not photos_ok:
                    return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": sanitized_photos})

                is_24h = bool(body.get("is24Hours"))
                avail_from = "00:00" if is_24h else str(body.get("availableFrom") or "07:00")
                avail_to = "23:59" if is_24h else str(body.get("availableTo") or "21:00")
                if not is_24h and (time_to_minutes(avail_to) or 0) <= (time_to_minutes(avail_from) or 0):
                    return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Closing time must be after opening time."})

                lot_id = f"space-{uuid.uuid4().hex[:8]}"
                neighborhood = str(body.get("neighborhood") or address.split(",")[-1] or "Local Area").strip()
                conn.execute(
                    """
                    INSERT INTO parking_lots (
                        id, owner_id, owner_name, title, address, neighborhood,
                        hourly_price, available_from, available_to, is_24_hours,
                        capacity, vehicle_size, features_json, description,
                        instructions, photos_json, status, rating, review_count
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'approved', 5.0, 0)
                    """,
                    (
                        lot_id,
                        owner["id"],
                        owner["full_name"],
                        title,
                        address,
                        neighborhood,
                        hourly_price,
                        avail_from,
                        avail_to,
                        1 if is_24h else 0,
                        capacity,
                        str(body.get("vehicleSize") or "Any Standard Vehicle"),
                        json.dumps(body.get("features") or []),
                        str(body.get("description") or "Convenient private parking space shared on ParkShare.").strip(),
                        str(body.get("instructions") or "Arrival instructions visible upon approval.").strip(),
                        json.dumps(sanitized_photos),
                    ),
                )
                conn.commit()
                created = conn.execute("SELECT * FROM parking_lots WHERE id = ?", (lot_id,)).fetchone()
                return self._send_json(HTTPStatus.CREATED, {"ok": True, "listing": row_to_listing(created, include_private=True)})
            finally:
                conn.close()

    def handle_update_listing(self, lot_id: str, body: dict):
        with DB_LOCK:
            conn = get_connection()
            try:
                user = self._get_authenticated_user(conn)
                if not user:
                    return self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "Authentication required."})

                lot = conn.execute("SELECT * FROM parking_lots WHERE id = ?", (lot_id,)).fetchone()
                if not lot:
                    return self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Listing not found."})
                if lot["owner_id"] != user["id"]:
                    return self._send_json(
                        HTTPStatus.FORBIDDEN,
                        {"ok": False, "error": "Owners can manage only their own listings."},
                    )

                title = str(body.get("title", lot["title"])).strip()
                address = str(body.get("address", lot["address"])).strip()
                if not title or not address:
                    return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Title and address are required."})
                hourly_price = round_currency(body.get("hourlyPrice", lot["hourly_price"]))
                capacity = int(body.get("capacity", lot["capacity"]))
                if hourly_price <= 0 or hourly_price > 50000 or capacity < 1 or capacity > 50:
                    return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Price must be ₹1–₹50,000 and capacity 1–50."})

                photos_ok, sanitized_photos = sanitize_photos(body.get("photos"))
                if not photos_ok:
                    return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": sanitized_photos})
                is_24h = bool(body.get("is24Hours", lot["is_24_hours"]))
                avail_from = "00:00" if is_24h else str(body.get("availableFrom", lot["available_from"]))
                avail_to = "23:59" if is_24h else str(body.get("availableTo", lot["available_to"]))
                if not is_24h and (time_to_minutes(avail_to) or 0) <= (time_to_minutes(avail_from) or 0):
                    return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Closing time must be after opening time."})
                instructions = str(body.get("instructions", lot["instructions"])).strip()
                status = str(body.get("status", lot["status"]))
                if status not in ("approved", "pending", "paused"):
                    status = lot["status"]

                conn.execute(
                    """
                    UPDATE parking_lots
                    SET title = ?, address = ?, hourly_price = ?, capacity = ?,
                        is_24_hours = ?, available_from = ?, available_to = ?,
                        instructions = ?, status = ?
                    WHERE id = ? AND owner_id = ?
                    """,
                    (
                        title,
                        address,
                        hourly_price,
                        capacity,
                        1 if is_24h else 0,
                        avail_from,
                        avail_to,
                        instructions,
                        status,
                        lot_id,
                        user["id"],
                    ),
                )
                conn.commit()
                updated = conn.execute("SELECT * FROM parking_lots WHERE id = ?", (lot_id,)).fetchone()
                return self._send_json(HTTPStatus.OK, {"ok": True, "listing": row_to_listing(updated, include_private=True)})
            finally:
                conn.close()

    def handle_delete_listing(self, lot_id: str):
        with DB_LOCK:
            conn = get_connection()
            try:
                user = self._get_authenticated_user(conn)
                if not user:
                    return self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "Authentication required."})

                lot = conn.execute("SELECT * FROM parking_lots WHERE id = ?", (lot_id,)).fetchone()
                if not lot:
                    return self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Listing not found."})
                if lot["owner_id"] != user["id"]:
                    return self._send_json(
                        HTTPStatus.FORBIDDEN,
                        {"ok": False, "error": "Owners can delete only their own listings."},
                    )
                conn.execute("DELETE FROM parking_lots WHERE id = ? AND owner_id = ?", (lot_id, user["id"]))
                conn.commit()
                return self._send_json(HTTPStatus.OK, {"ok": True})
            finally:
                conn.close()

    def handle_create_booking(self, body: dict):
        lot_id = str(body.get("spaceId") or "").strip()
        booking_date = str(body.get("date") or "").strip()
        start_time = str(body.get("startTime") or "").strip()
        end_time = str(body.get("endTime") or "").strip()

        req_start = time_to_minutes(start_time)
        req_end = time_to_minutes(end_time)
        if not booking_date or req_start is None or req_end is None or req_end <= req_start:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "End time must be after start time."})

        hours = round_currency((req_end - req_start) / 60.0)
        if hours < 0.5:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Minimum booking duration is 30 minutes."})

        with DB_LOCK:
            conn = get_connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                driver = self._get_authenticated_user(conn)
                if not driver:
                    conn.rollback()
                    return self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "Please log in or sign up to request a booking."})

                lot = conn.execute("SELECT * FROM parking_lots WHERE id = ?", (lot_id,)).fetchone()
                if not lot:
                    conn.rollback()
                    return self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Parking space not found."})
                if lot["status"] != "approved":
                    conn.rollback()
                    return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "This parking space is not currently approved for bookings."})

                if not lot["is_24_hours"]:
                    avail_start = time_to_minutes(lot["available_from"])
                    avail_end = time_to_minutes(lot["available_to"])
                    if req_start < avail_start or req_end > avail_end:
                        conn.rollback()
                        return self._send_json(
                            HTTPStatus.BAD_REQUEST,
                            {"ok": False, "error": f"Requested time is outside available hours ({lot['available_from']} – {lot['available_to']})."},
                        )

                existing_slots = conn.execute(
                    """
                    SELECT start_time, end_time FROM bookings
                    WHERE lot_id = ? AND booking_date = ? AND status IN ('pending', 'approved')
                    """,
                    (lot_id, booking_date),
                ).fetchall()

                overlap_count = 0
                for s in existing_slots:
                    b_start = time_to_minutes(s["start_time"])
                    b_end = time_to_minutes(s["end_time"])
                    if req_start < b_end and req_end > b_start:
                        overlap_count += 1

                if overlap_count >= int(lot["capacity"]):
                    conn.rollback()
                    return self._send_json(
                        HTTPStatus.CONFLICT,
                        {"ok": False, "error": "Double booking prevented: all spots for this space are already booked or pending for that time window."},
                    )

                hourly_price = float(lot["hourly_price"])
                gross_total = round_currency(hours * hourly_price)
                platform_fee = round_currency(gross_total * PLATFORM_FEE_RATE)
                owner_earnings = round_currency(gross_total - platform_fee)

                booking_id = f"bk-{uuid.uuid4().hex[:8]}"
                booking_code = f"BK-{uuid.uuid4().hex[:4].upper()}"
                vehicle_note = str(body.get("vehicleNote") or driver["vehicle"] or "Standard Passenger Car").strip()[:120]
                raw_method = str(body.get("paymentMethod") or "Demo Wallet (Simulated)")
                payment_method = raw_method if raw_method in ALLOWED_PAYMENT_METHODS else ALLOWED_PAYMENT_METHODS[0]

                conn.execute(
                    """
                    INSERT INTO bookings (
                        id, booking_code, lot_id, driver_id, driver_name, owner_id,
                        booking_date, start_time, end_time, hours, hourly_price,
                        gross_total, platform_fee, owner_earnings, vehicle_note,
                        payment_method, payment_status, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'simulated', 'pending', ?)
                    """,
                    (
                        booking_id,
                        booking_code,
                        lot_id,
                        driver["id"],
                        driver["full_name"],
                        lot["owner_id"],
                        booking_date,
                        start_time,
                        end_time,
                        hours,
                        hourly_price,
                        gross_total,
                        platform_fee,
                        owner_earnings,
                        vehicle_note,
                        payment_method,
                        offset_date(0),
                    ),
                )
                conn.commit()
                created = conn.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
                return self._send_json(HTTPStatus.CREATED, {"ok": True, "booking": row_to_booking(created)})
            except Exception as exc:
                conn.rollback()
                return self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(exc)})
            finally:
                conn.close()

    def handle_update_booking(self, booking_id: str, body: dict):
        next_status = str(body.get("status") or "").strip()
        if next_status not in ("pending", "approved", "declined", "cancelled", "completed"):
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Invalid booking status."})

        with DB_LOCK:
            conn = get_connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                user = self._get_authenticated_user(conn)
                if not user:
                    conn.rollback()
                    return self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "Authentication required."})

                booking = conn.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
                if not booking:
                    conn.rollback()
                    return self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Booking not found."})

                is_driver = booking["driver_id"] == user["id"]
                is_owner = booking["owner_id"] == user["id"]
                if not is_driver and not is_owner:
                    conn.rollback()
                    return self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Not authorized to update this booking."})

                if is_driver and not is_owner and next_status != "cancelled":
                    conn.rollback()
                    return self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Drivers can only cancel their own bookings."})

                if next_status == "approved" and booking["status"] != "approved":
                    lot = conn.execute("SELECT capacity FROM parking_lots WHERE id = ?", (booking["lot_id"],)).fetchone()
                    req_start = time_to_minutes(booking["start_time"])
                    req_end = time_to_minutes(booking["end_time"])
                    approved_slots = conn.execute(
                        """
                        SELECT start_time, end_time FROM bookings
                        WHERE lot_id = ? AND booking_date = ? AND status = 'approved' AND id <> ?
                        """,
                        (booking["lot_id"], booking["booking_date"], booking_id),
                    ).fetchall()
                    overlap = sum(
                        1
                        for s in approved_slots
                        if req_start < time_to_minutes(s["end_time"]) and req_end > time_to_minutes(s["start_time"])
                    )
                    if overlap >= int(lot["capacity"]):
                        conn.rollback()
                        return self._send_json(
                            HTTPStatus.CONFLICT,
                            {"ok": False, "error": "Cannot approve: capacity is already full for this date and time."},
                        )

                conn.execute("UPDATE bookings SET status = ? WHERE id = ?", (next_status, booking_id))
                conn.commit()
                updated = conn.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
                return self._send_json(HTTPStatus.OK, {"ok": True, "booking": row_to_booking(updated)})
            finally:
                conn.close()


def run_server(port: int = 4173, host: str = "127.0.0.1"):
    init_db()
    server = ThreadingHTTPServer((host, port), ParkShareHandler)
    print(f"ParkShare local SQLite server running at http://{host}:{port}/ (DB: {DB_PATH})", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "4173"))
    host = os.environ.get("HOST", "0.0.0.0" if "PORT" in os.environ else "127.0.0.1")
    run_server(port, host)
