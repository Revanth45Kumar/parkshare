#!/usr/bin/env python3
"""ParkShare local web server and SQLite database (parkshare.db)."""

import argparse
import base64
from datetime import date, datetime, timedelta, timezone
import getpass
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
import socket
import sqlite3
import sys
import threading
import time
import traceback
from urllib.parse import unquote, urlparse
import uuid
from zoneinfo import ZoneInfo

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


def env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


IS_PRODUCTION = bool(os.environ.get("RENDER")) or os.environ.get("PARKSHARE_ENV", "").strip().lower() == "production"

DB_PATH = Path(os.environ.get("DB_PATH", str(BASE_DIR / "parkshare.db")))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
PLATFORM_FEE_RATE = 0.10

SESSION_COOKIE_NAME = "ps_session"
SESSION_TTL_DAYS = 7
PBKDF2_ITERATIONS = 200_000
DUMMY_HASH = "pbkdf2_sha256$200000$" + ("00" * 16) + "$" + ("00" * 32)

MAX_JSON_BYTES = 64 * 1024
MAX_LISTING_JSON_BYTES = 3 * 1024 * 1024
MAX_PHOTO_BYTES = 600 * 1024
MAX_PHOTOS_PER_LOT = 4
ALLOWED_PAYMENT_METHODS = ("Demo Wallet (Simulated)", "Pay at Gate (Simulated)")
STATIC_ALLOWLIST = {"index.html", "styles.css", "data.js", "store.js", "app.js", "terms.html"}
TERMS_VERSION = os.environ.get("PARKSHARE_TERMS_VERSION", "1.0").strip() or "1.0"
MAX_PENDING_PER_DRIVER = 3
MAX_ACTIVE_PER_DRIVER = 10

BUSINESS_TZ_NAME = os.environ.get("PARKSHARE_TZ", "Asia/Kolkata").strip() or "Asia/Kolkata"
try:
    BUSINESS_TZ = ZoneInfo(BUSINESS_TZ_NAME)
except Exception:
    BUSINESS_TZ = timezone(timedelta(hours=5, minutes=30), name="IST")

TRUST_PROXY = env_bool("PARKSHARE_TRUST_PROXY", bool(os.environ.get("RENDER")))
ENABLE_DEMO_SEED = env_bool("PARKSHARE_ENABLE_DEMO_SEED", not IS_PRODUCTION)
ENABLE_RESET = env_bool("PARKSHARE_ENABLE_RESET", not IS_PRODUCTION)
SECURE_COOKIES = env_bool("PARKSHARE_SECURE_COOKIES", IS_PRODUCTION)
LISTING_DEFAULT_STATUS = os.environ.get("PARKSHARE_LISTING_DEFAULT_STATUS", "approved").strip().lower()
if LISTING_DEFAULT_STATUS not in ("approved", "pending", "paused"):
    LISTING_DEFAULT_STATUS = "approved"

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
TIME_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
DATE_YYYYMMDD_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
RASTER_DATA_URI_RE = re.compile(r"^data:image/(png|jpeg|jpg|webp|gif);base64,([A-Za-z0-9+/=\s]+)$", re.IGNORECASE)


def business_now() -> datetime:
    return datetime.now(BUSINESS_TZ)


def business_today() -> date:
    return business_now().date()


def offset_date(days_from_today: int) -> str:
    return (business_today() + timedelta(days=days_from_today)).isoformat()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def email_hash_prefix(email: str) -> str:
    return hashlib.sha256((email or "").strip().lower().encode("utf-8")).hexdigest()[:12]


def audit(event: str, **fields) -> None:
    record = {"ts": utc_now_iso(), "event": event}
    record.update(fields)
    try:
        print(json.dumps(record, separators=(",", ":")), file=sys.stderr, flush=True)
    except Exception:
        pass


class BadRequestError(ValueError):
    pass


class PayloadTooLargeError(ValueError):
    pass


def time_to_minutes(time_str: str):
    if not isinstance(time_str, str):
        return None
    m = TIME_HHMM_RE.match(time_str.strip())
    if not m:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def round_currency(val: float) -> float:
    return round(float(val) + 1e-9, 2)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    if not password or not stored_hash:
        hashlib.pbkdf2_hmac("sha256", b"dummy", b"0" * 16, PBKDF2_ITERATIONS)
        return False
    parts = stored_hash.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        hashlib.pbkdf2_hmac("sha256", b"dummy", b"0" * 16, PBKDF2_ITERATIONS)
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
    if not isinstance(password, str) or len(password) < 8 or len(password) > 128:
        return "Password must be between 8 and 128 characters long."
    return None


def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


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

    def record_attempt(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            entries = self._prune(key, now)
            entries.append(now)
            self._attempts[key] = entries

    def clear(self, key: str) -> None:
        with self._lock:
            self._attempts.pop(key, None)


LOGIN_RATE_LIMITER = SlidingWindowRateLimiter(8, 300)
SIGNUP_RATE_LIMITER = SlidingWindowRateLimiter(10, 3600)
PW_CHANGE_RATE_LIMITER = SlidingWindowRateLimiter(5, 600)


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
                return False, "Each uploaded photo must be 600 KB or smaller."
            if not is_valid_raster_bytes(fmt, decoded):
                return False, "Uploaded file content does not match its declared image type."
            cleaned.append(f"data:image/{'jpeg' if fmt == 'jpg' else fmt};base64,{b64_payload}")
            continue

        if url.lower().startswith("data:image/svg+xml;charset=utf-8,"):
            if len(url) > 32768:
                return False, "Preset SVG illustration exceeds size limit."
            svg_body = unquote(url.split(",", 1)[1]).lower()
            if (
                "<svg" not in svg_body
                or "<script" in svg_body
                or "foreignobject" in svg_body
                or "href" in svg_body
                or re.search(r"\bon[a-z]+\s*=", svg_body)
            ):
                return False, "Unsafe SVG image content rejected."
            cleaned.append(url)
            continue

        return False, "Only PNG, JPEG, WebP, GIF uploads (<=600 KB) or script-free preset SVGs are permitted."

    return True, cleaned


def peak_concurrent_bookings(intervals: list, req_start: int, req_end: int) -> int:
    """Compute peak concurrent reservations within half-open [req_start, req_end)."""
    events = []
    for s, e in intervals:
        cs = max(s, req_start)
        ce = min(e, req_end)
        if cs < ce:
            events.append((cs, 1))
            events.append((ce, -1))
    events.sort(key=lambda x: (x[0], x[1]))
    curr = 0
    peak = 0
    for _t, delta in events:
        curr += delta
        if curr > peak:
            peak = curr
    return peak


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def init_db() -> None:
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
                joined_at TEXT NOT NULL,
                terms_version TEXT NOT NULL DEFAULT '',
                terms_accepted_at TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                profile_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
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

            CREATE INDEX IF NOT EXISTS idx_lots_owner ON parking_lots(owner_id);
            CREATE INDEX IF NOT EXISTS idx_lots_status ON parking_lots(status);
            CREATE INDEX IF NOT EXISTS idx_bookings_lot_date ON bookings(lot_id, booking_date);
            CREATE INDEX IF NOT EXISTS idx_bookings_driver ON bookings(driver_id);
            CREATE INDEX IF NOT EXISTS idx_bookings_owner ON bookings(owner_id);
            """
        )

        # Repeatable ALTER TABLE migrations for profiles
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(profiles)").fetchall()]
        if "password_hash" not in cols:
            conn.execute("ALTER TABLE profiles ADD COLUMN password_hash TEXT NOT NULL DEFAULT ''")
        if "terms_version" not in cols:
            conn.execute("ALTER TABLE profiles ADD COLUMN terms_version TEXT NOT NULL DEFAULT ''")
        if "terms_accepted_at" not in cols:
            conn.execute("ALTER TABLE profiles ADD COLUMN terms_accepted_at TEXT NOT NULL DEFAULT ''")

        # Migrate old sessions table if it used user_id instead of profile_id
        sess_cols = [r["name"] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()]
        if "profile_id" not in sess_cols and "user_id" in sess_cols:
            conn.executescript(
                """
                DROP TABLE IF EXISTS sessions;
                CREATE TABLE sessions (
                    token_hash TEXT PRIMARY KEY,
                    profile_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_sessions_profile ON sessions(profile_id);
                """
            )
        else:
            conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_profile ON sessions(profile_id)")

        conn.commit()
    finally:
        conn.close()


def seed_database(payload: dict, force_reset: bool = False):
    if not isinstance(payload, dict):
        return False, "Invalid seed payload."
    users = payload.get("users")
    listings = payload.get("listings")
    bookings = payload.get("bookings")
    if not isinstance(users, list) or not isinstance(listings, list) or not isinstance(bookings, list):
        return False, "Seed payload must contain users, listings, and bookings lists."
    if len(users) > 50 or len(listings) > 100 or len(bookings) > 200:
        return False, "Seed payload exceeds maximum allowed size."

    demo_pw = os.environ.get("PARKSHARE_DEMO_PASSWORD", "").strip()
    if not demo_pw:
        demo_pw = secrets.token_urlsafe(12) + "Aa1!"
    print(f"[ParkShare Seed] Demo user password: {demo_pw}", file=sys.stderr, flush=True)
    demo_hash = hash_password(demo_pw)

    conn = get_connection()
    try:
        existing_count = conn.execute("SELECT COUNT(*) FROM profiles").fetchone()[0]
        if existing_count > 0 and not force_reset:
            return True, None

        conn.execute("BEGIN IMMEDIATE")
        if force_reset:
            conn.execute("DELETE FROM sessions")
            conn.execute("DELETE FROM bookings")
            conn.execute("DELETE FROM parking_lots")
            conn.execute("DELETE FROM profiles")

        user_map = {}
        for u in users:
            if not isinstance(u, dict):
                raise ValueError("Invalid user entry.")
            uid = str(u.get("id") or "")
            name = str(u.get("name") or "").strip()[:80]
            email = str(u.get("email") or "").strip().lower()[:120]
            role = u.get("role")
            if not SAFE_ID_RE.match(uid) or not name or not EMAIL_RE.match(email) or role not in ("owner", "driver"):
                raise ValueError("Invalid user fields in seed payload.")
            user_map[uid] = name
            conn.execute(
                """
                INSERT INTO profiles (id, full_name, email, password_hash, role, neighborhood, vehicle, joined_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uid,
                    name,
                    email,
                    demo_hash,
                    role,
                    str(u.get("neighborhood") or "")[:80],
                    str(u.get("vehicle") or "")[:80],
                    str(u.get("joinedAt") or offset_date(0))[:20],
                ),
            )

        lot_map = {}
        for s in listings:
            if not isinstance(s, dict):
                raise ValueError("Invalid listing entry.")
            sid = str(s.get("id") or "")
            oid = str(s.get("ownerId") or "")
            title = str(s.get("title") or "").strip()[:120]
            address = str(s.get("address") or "").strip()[:200]
            status = s.get("status", "approved")
            if not SAFE_ID_RE.match(sid) or oid not in user_map or not title or not address or status not in ("approved", "pending", "paused"):
                raise ValueError("Invalid listing fields in seed payload.")
            hp = round_currency(s.get("hourlyPrice", 0))
            cap = int(s.get("capacity", 1))
            if hp < 1 or hp > 10000 or cap < 1 or cap > 100:
                raise ValueError("Invalid listing price or capacity.")
            photos_ok, clean_photos = sanitize_photos(s.get("photos"))
            if not photos_ok:
                raise ValueError(clean_photos)
            lot_map[sid] = (oid, hp)
            conn.execute(
                """
                INSERT INTO parking_lots (
                    id, owner_id, owner_name, title, address, neighborhood,
                    hourly_price, available_from, available_to, is_24_hours,
                    capacity, vehicle_size, features_json, description,
                    instructions, photos_json, status, rating, review_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    oid,
                    user_map[oid],
                    title,
                    address,
                    str(s.get("neighborhood") or "")[:80],
                    hp,
                    str(s.get("availableFrom") or "07:00")[:5],
                    str(s.get("availableTo") or "21:00")[:5],
                    1 if s.get("is24Hours") else 0,
                    cap,
                    str(s.get("vehicleSize") or "Any Standard Vehicle")[:60],
                    json.dumps([str(f)[:40] for f in (s.get("features") or [])[:12]]),
                    str(s.get("description") or "")[:1000],
                    str(s.get("instructions") or "")[:500],
                    json.dumps(clean_photos),
                    status,
                    float(s.get("rating", 5.0)),
                    int(s.get("reviewCount", 0)),
                ),
            )

        for b in bookings:
            if not isinstance(b, dict):
                raise ValueError("Invalid booking entry.")
            bid = str(b.get("id") or "")
            sid = str(b.get("spaceId") or "")
            did = str(b.get("driverId") or "")
            bdate = str(b.get("date") or "")
            st = str(b.get("startTime") or "")
            et = str(b.get("endTime") or "")
            bstatus = b.get("status", "pending")
            if (
                not SAFE_ID_RE.match(bid)
                or sid not in lot_map
                or did not in user_map
                or not DATE_YYYYMMDD_RE.match(bdate)
                or bstatus not in ("pending", "approved", "declined", "cancelled", "completed")
            ):
                raise ValueError("Invalid booking fields in seed payload.")
            s_m = time_to_minutes(st)
            e_m = time_to_minutes(et)
            if s_m is None or e_m is None or e_m - s_m < 30:
                raise ValueError("Invalid booking time window in seed payload.")
            oid, lot_price = lot_map[sid]
            hours = round_currency((e_m - s_m) / 60.0)
            gross = round_currency(hours * lot_price)
            fee = round_currency(gross * PLATFORM_FEE_RATE)
            net = round_currency(gross - fee)
            pm = str(b.get("paymentMethod") or ALLOWED_PAYMENT_METHODS[0])
            if pm not in ALLOWED_PAYMENT_METHODS:
                pm = ALLOWED_PAYMENT_METHODS[0]
            conn.execute(
                """
                INSERT INTO bookings (
                    id, booking_code, lot_id, driver_id, driver_name, owner_id,
                    booking_date, start_time, end_time, hours, hourly_price,
                    gross_total, platform_fee, owner_earnings, vehicle_note,
                    payment_method, payment_status, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'simulated', ?, ?)
                """,
                (
                    bid,
                    str(b.get("bookingCode") or bid)[:20],
                    sid,
                    did,
                    user_map[did],
                    oid,
                    bdate,
                    st,
                    et,
                    hours,
                    lot_price,
                    gross,
                    fee,
                    net,
                    str(b.get("vehicleNote") or "Standard Passenger Car")[:120],
                    pm,
                    bstatus,
                    str(b.get("createdAt") or offset_date(0))[:20],
                ),
            )
        conn.commit()
        return True, None
    except ValueError as ve:
        conn.rollback()
        return False, str(ve)
    except Exception:
        conn.rollback()
        traceback.print_exc(file=sys.stderr)
        return False, "Failed to seed database."
    finally:
        conn.close()


def row_to_user(row: sqlite3.Row, include_private: bool = False) -> dict:
    data = {
        "id": row["id"],
        "name": row["full_name"],
        "role": row["role"],
        "neighborhood": row["neighborhood"],
        "joinedAt": row["joined_at"],
    }
    if include_private:
        data["email"] = row["email"]
        data["vehicle"] = row["vehicle"]
    return data


def row_to_listing(row: sqlite3.Row, include_private: bool = False) -> dict:
    area = (row["neighborhood"] or "").strip() or "Local neighborhood"
    return {
        "id": row["id"],
        "ownerId": row["owner_id"],
        "ownerName": row["owner_name"],
        "title": row["title"],
        "address": row["address"] if include_private else area,
        "addressHidden": not include_private,
        "neighborhood": row["neighborhood"],
        "hourlyPrice": float(row["hourly_price"]),
        "availableFrom": row["available_from"],
        "availableTo": row["available_to"],
        "is24Hours": bool(row["is_24_hours"]),
        "capacity": int(row["capacity"]),
        "vehicleSize": row["vehicle_size"],
        "features": json.loads(row["features_json"] or "[]"),
        "description": row["description"],
        "instructions": row["instructions"] if include_private else "Arrival instructions are shared after booking approval.",
        "photos": json.loads(row["photos_json"] or "[]"),
        "status": row["status"],
        "rating": float(row["rating"]),
        "reviewCount": int(row["review_count"]),
    }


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


def create_session_row(conn: sqlite3.Connection, profile_id: str) -> str:
    raw_token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    expires = now + timedelta(days=SESSION_TTL_DAYS)
    conn.execute(
        """
        INSERT INTO sessions (token_hash, profile_id, created_at, expires_at)
        VALUES (?, ?, ?, ?)
        """,
        (hash_session_token(raw_token), profile_id, now.isoformat(), expires.isoformat()),
    )
    return raw_token


def validate_listing_fields(fields: dict):
    title = str(fields.get("title") or "").strip()
    address = str(fields.get("address") or "").strip()
    neighborhood = str(fields.get("neighborhood") or "").strip()
    if not title or len(title) > 120:
        return False, "Title is required and must be 120 characters or fewer.", None
    if not address or len(address) > 200:
        return False, "Address is required and must be 200 characters or fewer.", None
    if len(neighborhood) > 80:
        return False, "Neighborhood must be 80 characters or fewer.", None

    try:
        hourly_price = round_currency(fields.get("hourlyPrice"))
        capacity = int(fields.get("capacity"))
    except (TypeError, ValueError):
        return False, "Valid hourly price and capacity are required.", None

    if hourly_price < 1 or hourly_price > 10000:
        return False, "Hourly price must be between ₹1 and ₹10,000.", None
    if capacity < 1 or capacity > 100:
        return False, "Capacity must be between 1 and 100 spots.", None

    is_24h = fields.get("is24Hours")
    if not isinstance(is_24h, bool):
        is_24h = bool(is_24h)
    avail_from = "00:00" if is_24h else str(fields.get("availableFrom") or "07:00").strip()
    avail_to = "23:59" if is_24h else str(fields.get("availableTo") or "21:00").strip()
    s_m = time_to_minutes(avail_from)
    e_m = time_to_minutes(avail_to)
    if s_m is None or e_m is None or (not is_24h and e_m <= s_m):
        return False, "Valid HH:MM opening and closing times are required (closing after opening).", None

    raw_features = fields.get("features") or []
    if not isinstance(raw_features, list) or len(raw_features) > 12:
        return False, "Features must be a list of at most 12 labels.", None
    features = [str(f).strip()[:40] for f in raw_features if str(f).strip()]

    description = str(fields.get("description") or "").strip()
    instructions = str(fields.get("instructions") or "").strip()
    if len(description) > 1000:
        return False, "Description must be 1000 characters or fewer.", None
    if len(instructions) > 500:
        return False, "Instructions must be 500 characters or fewer.", None

    photos_ok, sanitized_photos = sanitize_photos(fields.get("photos"))
    if not photos_ok:
        return False, sanitized_photos, None

    vehicle_size = str(fields.get("vehicleSize") or "Any Standard Vehicle").strip()[:60]

    return True, None, {
        "title": title,
        "address": address,
        "neighborhood": neighborhood or (address.split(",")[-1].strip()[:80] if "," in address else "Local Area"),
        "hourlyPrice": hourly_price,
        "capacity": capacity,
        "is24Hours": is_24h,
        "availableFrom": avail_from,
        "availableTo": avail_to,
        "vehicleSize": vehicle_size,
        "features": features,
        "description": description or "Convenient private parking space shared on ParkShare.",
        "instructions": instructions or "Arrival instructions visible upon approval.",
        "photos": sanitized_photos,
    }


class ParkShareHandler(SimpleHTTPRequestHandler):
    timeout = 20

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(BASE_DIR), **kwargs)

    def handle(self):
        try:
            super().handle()
        except (socket.timeout, TimeoutError, ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
            self.close_connection = True

    def log_message(self, format, *args):
        super().log_message(format, *args)

    def _send_json(self, status_code: int, payload: dict, extra_headers=None) -> None:
        code_int = int(status_code)
        if code_int in (401, 403, 429):
            audit(
                "denied",
                status=code_int,
                method=getattr(self, "command", ""),
                path=urlparse(getattr(self, "path", "")).path,
                ip=self._client_ip(),
            )
        body = json.dumps(payload).encode("utf-8")
        try:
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
        except (socket.timeout, TimeoutError, ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
            self.close_connection = True

    def _read_json_body(self, max_bytes: int = MAX_JSON_BYTES) -> dict:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None or raw_len.strip() == "":
            return {}
        try:
            length = int(raw_len.strip())
        except ValueError:
            raise BadRequestError("Invalid Content-Length header.")
        if length < 0:
            raise BadRequestError("Invalid Content-Length header.")
        if length == 0:
            return {}
        if length > max_bytes:
            raise PayloadTooLargeError("Payload too large")
        raw = self.rfile.read(length)
        if len(raw) < length:
            raise BadRequestError("Incomplete request body.")
        return json.loads(raw.decode("utf-8"))

    def _client_ip(self) -> str:
        if TRUST_PROXY:
            xff = (self.headers.get("X-Forwarded-For") or "").strip()
            if xff:
                parts = [p.strip() for p in xff.split(",") if p.strip()]
                if parts:
                    return parts[-1]
        return self.client_address[0] if getattr(self, "client_address", None) else "127.0.0.1"

    def _check_csrf_and_json_headers(self, require_json: bool = True):
        sec_fetch = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sec_fetch == "cross-site":
            return HTTPStatus.FORBIDDEN, "Cross-site requests are forbidden."

        origin = (self.headers.get("Origin") or "").strip()
        host = (self.headers.get("Host") or "").strip()
        if origin:
            origin_host = urlparse(origin).netloc
            if not host or origin_host.lower() != host.lower():
                return HTTPStatus.FORBIDDEN, "Cross-origin request rejected."

        if require_json:
            ct = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ct != "application/json":
                return HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Content-Type must be application/json."

        return None, None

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
        return ""

    def _get_authenticated_user(self, conn: sqlite3.Connection):
        token = self._extract_session_token()
        if not token:
            return None
        row = conn.execute(
            """
            SELECT p.*, s.expires_at
            FROM sessions s
            JOIN profiles p ON p.id = s.profile_id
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
        sec_flag = "; Secure" if SECURE_COOKIES else ""
        if clear:
            return (
                "Set-Cookie",
                f"{SESSION_COOKIE_NAME}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0{sec_flag}",
            )
        max_age = SESSION_TTL_DAYS * 24 * 60 * 60
        return (
            "Set-Cookie",
            f"{SESSION_COOKIE_NAME}={token}; HttpOnly; SameSite=Lax; Path=/; Max-Age={max_age}{sec_flag}",
        )

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/state":
            return self.handle_get_state()
        if parsed.path == "/api/profile":
            return self.handle_get_profile()
        if parsed.path == "/api/health":
            return self._send_json(
                HTTPStatus.OK,
                {"ok": True, "database": str(DB_PATH.name), "demoSeed": ENABLE_DEMO_SEED},
            )

        if parsed.path == "/":
            rel_path = "index.html"
        elif parsed.path == "/terms":
            rel_path = "terms.html"
        else:
            rel_path = parsed.path.lstrip("/")
        if rel_path in STATIC_ALLOWLIST and (BASE_DIR / rel_path).is_file():
            self.path = "/" + rel_path
            return super().do_GET()

        return self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Not found."})

    def do_POST(self):
        parsed = urlparse(self.path)
        err_status, err_msg = self._check_csrf_and_json_headers(require_json=True)
        if err_status:
            return self._send_json(err_status, {"ok": False, "error": err_msg})

        max_bytes = MAX_LISTING_JSON_BYTES if parsed.path == "/api/listings" else MAX_JSON_BYTES
        try:
            body = self._read_json_body(max_bytes=max_bytes)
        except PayloadTooLargeError:
            return self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"ok": False, "error": "Request payload too large."})
        except (socket.timeout, TimeoutError, ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
            self.close_connection = True
            return
        except BadRequestError as br:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(br)})
        except Exception:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Invalid JSON body."})

        if parsed.path == "/api/seed":
            if not ENABLE_DEMO_SEED:
                return self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Demo seed is disabled."})
            ok, seed_err = seed_database(body, force_reset=False)
            if not ok:
                return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": seed_err})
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
        err_status, err_msg = self._check_csrf_and_json_headers(require_json=True)
        if err_status:
            return self._send_json(err_status, {"ok": False, "error": err_msg})

        max_bytes = MAX_LISTING_JSON_BYTES if parsed.path.startswith("/api/listings/") else MAX_JSON_BYTES
        try:
            body = self._read_json_body(max_bytes=max_bytes)
        except PayloadTooLargeError:
            return self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"ok": False, "error": "Request payload too large."})
        except (socket.timeout, TimeoutError, ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
            self.close_connection = True
            return
        except BadRequestError as br:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(br)})
        except Exception:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Invalid JSON body."})

        if parsed.path.startswith("/api/listings/"):
            lot_id = parsed.path[len("/api/listings/"):]
            return self.handle_update_listing(lot_id, body)
        if parsed.path.startswith("/api/bookings/"):
            booking_id = parsed.path[len("/api/bookings/"):]
            return self.handle_update_booking(booking_id, body)

        return self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Endpoint not found."})

    def do_DELETE(self):
        parsed = urlparse(self.path)
        err_status, err_msg = self._check_csrf_and_json_headers(require_json=False)
        if err_status:
            return self._send_json(err_status, {"ok": False, "error": err_msg})

        if parsed.path.startswith("/api/listings/"):
            lot_id = parsed.path[len("/api/listings/"):]
            return self.handle_delete_listing(lot_id)
        return self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Endpoint not found."})

    def handle_get_profile(self):
        conn = get_connection()
        try:
            user = self._get_authenticated_user(conn)
            if not user:
                return self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "Authentication required."})
            return self._send_json(HTTPStatus.OK, {"ok": True, "user": row_to_user(user, include_private=True)})
        except Exception:
            traceback.print_exc(file=sys.stderr)
            return self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": "Internal server error."})
        finally:
            conn.close()

    def handle_get_state(self, extra_headers=None):
        conn = get_connection()
        try:
            auth_user = self._get_authenticated_user(conn)
            user_id = auth_user["id"] if auth_user else ""
            me = row_to_user(auth_user, include_private=True) if auth_user else None

            lot_rows = conn.execute(
                """
                SELECT * FROM parking_lots
                WHERE status = 'approved' OR (owner_id = ? AND ? <> '')
                ORDER BY created_at DESC, rowid DESC
                """,
                (user_id, user_id),
            ).fetchall()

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

            counterpart_ids = {r["owner_id"] for r in lot_rows}
            for b in bookings:
                counterpart_ids.add(b["driverId"])
                counterpart_ids.add(b["ownerId"])
            counterpart_ids.discard(user_id)

            users = [me] if me else []
            if counterpart_ids:
                placeholders = ",".join("?" for _ in counterpart_ids)
                for r in conn.execute(
                    f"SELECT * FROM profiles WHERE id IN ({placeholders})",
                    tuple(counterpart_ids),
                ).fetchall():
                    users.append(row_to_user(r, include_private=False))

            occupied = [
                {
                    "spaceId": r["lot_id"],
                    "date": r["booking_date"],
                    "startTime": r["start_time"],
                    "endTime": r["end_time"],
                }
                for r in conn.execute(
                    """
                    SELECT lot_id, booking_date, start_time, end_time
                    FROM bookings
                    WHERE status IN ('pending', 'approved')
                    """
                ).fetchall()
            ]
        except Exception:
            traceback.print_exc(file=sys.stderr)
            return self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": "Internal server error."})
        finally:
            conn.close()

        return self._send_json(
            HTTPStatus.OK,
            {
                "ok": True,
                "me": me,
                "users": users,
                "listings": listings,
                "bookings": bookings,
                "occupied": occupied,
            },
            extra_headers=extra_headers,
        )

    def handle_reset_demo(self, body: dict):
        if not ENABLE_RESET:
            return self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Sample data reset is disabled."})
        conn = get_connection()
        try:
            user = self._get_authenticated_user(conn)
        finally:
            conn.close()
        if not user:
            return self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "Authentication required."})
        ok, seed_err = seed_database(body, force_reset=True)
        if not ok:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": seed_err})
        return self.handle_get_state(extra_headers=[self._build_session_cookie_header("", clear=True)])

    def handle_signup(self, body: dict):
        client_ip = self._client_ip()
        blocked, retry_after = SIGNUP_RATE_LIMITER.check_blocked(client_ip)
        if blocked:
            return self._send_json(
                HTTPStatus.TOO_MANY_REQUESTS,
                {"ok": False, "error": f"Too many registration attempts. Please wait {retry_after} seconds."},
                extra_headers=[("Retry-After", str(retry_after))],
            )
        SIGNUP_RATE_LIMITER.record_attempt(client_ip)

        name = str(body.get("name") or "").strip()[:80]
        email = str(body.get("email") or "").strip().lower()[:120]
        password = str(body.get("password") or "")
        role = body.get("role")
        neighborhood = str(body.get("neighborhood") or "").strip()[:80]
        vehicle = str(body.get("vehicle") or "").strip()[:80]

        if not name or not email:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Please enter your name and email address."})
        if not EMAIL_RE.match(email):
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Please enter a valid email address."})
        if role not in ("owner", "driver"):
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Please choose driver or owner."})
        if body.get("acceptTerms") is not True:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "You must confirm you are 18+ and agree to the Terms to create an account."})

        pw_err = validate_password_strength(password)
        if pw_err:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": pw_err})

        conn = get_connection()
        try:
            existing = conn.execute("SELECT id FROM profiles WHERE lower(email) = ?", (email,)).fetchone()
            if existing:
                return self._send_json(
                    HTTPStatus.CONFLICT,
                    {"ok": False, "error": "An account with this email address already exists."},
                )

            new_id = f"{role}-{uuid.uuid4().hex[:8]}"
            joined_at = offset_date(0)
            terms_accepted_at = utc_now_iso()
            pw_hash = hash_password(password)
            conn.execute(
                """
                INSERT INTO profiles (id, full_name, email, password_hash, role, neighborhood, vehicle, joined_at, terms_version, terms_accepted_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (new_id, name, email, pw_hash, role, neighborhood, vehicle, joined_at, TERMS_VERSION, terms_accepted_at),
            )
            token = create_session_row(conn, new_id)
            conn.commit()
            created = conn.execute("SELECT * FROM profiles WHERE id = ?", (new_id,)).fetchone()
            audit("signup", userId=new_id, role=role, ip=client_ip, termsVersion=TERMS_VERSION)
            return self._send_json(
                HTTPStatus.CREATED,
                {"ok": True, "user": row_to_user(created, include_private=True)},
                extra_headers=[self._build_session_cookie_header(token)],
            )
        except sqlite3.IntegrityError:
            conn.rollback()
            return self._send_json(
                HTTPStatus.CONFLICT,
                {"ok": False, "error": "An account with this email address already exists."},
            )
        except Exception:
            conn.rollback()
            traceback.print_exc(file=sys.stderr)
            return self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": "Internal server error."})
        finally:
            conn.close()

    def handle_login(self, body: dict):
        email = str(body.get("email") or "").strip().lower()
        password = str(body.get("password") or "")
        generic_err = "Incorrect email or password."

        if not email or not password:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Please enter both email and password."})

        client_ip = self._client_ip()
        acct_key = f"{client_ip}:{email}"
        blocked, retry_after = LOGIN_RATE_LIMITER.check_blocked(acct_key)
        if blocked:
            return self._send_json(
                HTTPStatus.TOO_MANY_REQUESTS,
                {"ok": False, "error": f"Too many failed login attempts. Please wait {retry_after} seconds."},
                extra_headers=[("Retry-After", str(retry_after))],
            )

        conn = get_connection()
        try:
            user = conn.execute("SELECT * FROM profiles WHERE lower(email) = ?", (email,)).fetchone()
            stored_hash = user["password_hash"] if user else DUMMY_HASH
            if not verify_password(password, stored_hash) or not user:
                LOGIN_RATE_LIMITER.record_attempt(acct_key)
                audit("login_failed", emailHash=email_hash_prefix(email), ip=client_ip)
                return self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": generic_err})

            LOGIN_RATE_LIMITER.clear(acct_key)
            token = create_session_row(conn, user["id"])
            conn.commit()
            audit("login", userId=user["id"], role=user["role"], ip=client_ip)
            return self._send_json(
                HTTPStatus.OK,
                {"ok": True, "user": row_to_user(user, include_private=True)},
                extra_headers=[self._build_session_cookie_header(token)],
            )
        except Exception:
            traceback.print_exc(file=sys.stderr)
            return self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": "Internal server error."})
        finally:
            conn.close()

    def handle_logout(self):
        token = self._extract_session_token()
        conn = get_connection()
        try:
            if token:
                conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_session_token(token),))
                conn.commit()
        except Exception:
            traceback.print_exc(file=sys.stderr)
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

        conn = get_connection()
        try:
            user = self._get_authenticated_user(conn)
            if not user:
                return self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "Authentication required."})

            cp_key = f"{self._client_ip()}:{user['id']}"
            blocked, retry_after = PW_CHANGE_RATE_LIMITER.check_blocked(cp_key)
            if blocked:
                return self._send_json(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    {"ok": False, "error": f"Too many password change attempts. Please wait {retry_after} seconds."},
                    extra_headers=[("Retry-After", str(retry_after))],
                )

            if not verify_password(current_pw, user["password_hash"]):
                PW_CHANGE_RATE_LIMITER.record_attempt(cp_key)
                return self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "Current password is incorrect."})

            PW_CHANGE_RATE_LIMITER.clear(cp_key)
            conn.execute("UPDATE profiles SET password_hash = ? WHERE id = ?", (hash_password(new_pw), user["id"]))
            conn.execute("DELETE FROM sessions WHERE profile_id = ?", (user["id"],))
            new_token = create_session_row(conn, user["id"])
            conn.commit()
            audit("password_changed", userId=user["id"], ip=self._client_ip())
            return self._send_json(
                HTTPStatus.OK,
                {"ok": True, "message": "Password updated successfully."},
                extra_headers=[self._build_session_cookie_header(new_token)],
            )
        except Exception:
            conn.rollback()
            traceback.print_exc(file=sys.stderr)
            return self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": "Internal server error."})
        finally:
            conn.close()

    def handle_create_listing(self, body: dict):
        conn = get_connection()
        try:
            owner = self._get_authenticated_user(conn)
            if not owner:
                return self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "Authentication required."})
            if owner["role"] != "owner":
                return self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Only owner accounts can create listings."})

            ok, err, clean = validate_listing_fields(body)
            if not ok:
                return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": err})

            lot_id = f"space-{uuid.uuid4().hex[:8]}"
            conn.execute(
                """
                INSERT INTO parking_lots (
                    id, owner_id, owner_name, title, address, neighborhood,
                    hourly_price, available_from, available_to, is_24_hours,
                    capacity, vehicle_size, features_json, description,
                    instructions, photos_json, status, rating, review_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 5.0, 0)
                """,
                (
                    lot_id,
                    owner["id"],
                    owner["full_name"],
                    clean["title"],
                    clean["address"],
                    clean["neighborhood"],
                    clean["hourlyPrice"],
                    clean["availableFrom"],
                    clean["availableTo"],
                    1 if clean["is24Hours"] else 0,
                    clean["capacity"],
                    clean["vehicleSize"],
                    json.dumps(clean["features"]),
                    clean["description"],
                    clean["instructions"],
                    json.dumps(clean["photos"]),
                    LISTING_DEFAULT_STATUS,
                ),
            )
            conn.commit()
            created = conn.execute("SELECT * FROM parking_lots WHERE id = ?", (lot_id,)).fetchone()
            audit("listing_created", listingId=lot_id, ownerId=owner["id"], ip=self._client_ip())
            return self._send_json(HTTPStatus.CREATED, {"ok": True, "listing": row_to_listing(created, include_private=True)})
        except Exception:
            conn.rollback()
            traceback.print_exc(file=sys.stderr)
            return self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": "Internal server error."})
        finally:
            conn.close()

    def handle_update_listing(self, lot_id: str, body: dict):
        conn = get_connection()
        try:
            user = self._get_authenticated_user(conn)
            if not user:
                return self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "Authentication required."})

            lot = conn.execute("SELECT * FROM parking_lots WHERE id = ?", (lot_id,)).fetchone()
            if not lot or lot["owner_id"] != user["id"]:
                return self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Listing not found."})

            merged = {
                "title": body.get("title", lot["title"]),
                "address": body.get("address", lot["address"]),
                "neighborhood": body.get("neighborhood", lot["neighborhood"]),
                "hourlyPrice": body.get("hourlyPrice", lot["hourly_price"]),
                "capacity": body.get("capacity", lot["capacity"]),
                "is24Hours": body.get("is24Hours", bool(lot["is_24_hours"])),
                "availableFrom": body.get("availableFrom", lot["available_from"]),
                "availableTo": body.get("availableTo", lot["available_to"]),
                "vehicleSize": body.get("vehicleSize", lot["vehicle_size"]),
                "features": body.get("features", json.loads(lot["features_json"] or "[]")),
                "description": body.get("description", lot["description"]),
                "instructions": body.get("instructions", lot["instructions"]),
                "photos": body.get("photos", json.loads(lot["photos_json"] or "[]")),
            }
            ok, err, clean = validate_listing_fields(merged)
            if not ok:
                return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": err})

            next_status = lot["status"]
            if "status" in body and body["status"] != lot["status"]:
                req_status = str(body["status"])
                if {lot["status"], req_status} == {"approved", "paused"}:
                    next_status = req_status
                else:
                    return self._send_json(
                        HTTPStatus.CONFLICT,
                        {"ok": False, "error": "Owners may only toggle listing status between approved and paused."},
                    )

            conn.execute(
                """
                UPDATE parking_lots
                SET title = ?, address = ?, neighborhood = ?, hourly_price = ?, capacity = ?,
                    is_24_hours = ?, available_from = ?, available_to = ?,
                    vehicle_size = ?, features_json = ?, description = ?,
                    instructions = ?, photos_json = ?, status = ?
                WHERE id = ? AND owner_id = ?
                """,
                (
                    clean["title"],
                    clean["address"],
                    clean["neighborhood"],
                    clean["hourlyPrice"],
                    clean["capacity"],
                    1 if clean["is24Hours"] else 0,
                    clean["availableFrom"],
                    clean["availableTo"],
                    clean["vehicleSize"],
                    json.dumps(clean["features"]),
                    clean["description"],
                    clean["instructions"],
                    json.dumps(clean["photos"]),
                    next_status,
                    lot_id,
                    user["id"],
                ),
            )
            conn.commit()
            updated = conn.execute("SELECT * FROM parking_lots WHERE id = ?", (lot_id,)).fetchone()
            audit("listing_updated", listingId=lot_id, ownerId=user["id"], status=next_status, ip=self._client_ip())
            return self._send_json(HTTPStatus.OK, {"ok": True, "listing": row_to_listing(updated, include_private=True)})
        except Exception:
            conn.rollback()
            traceback.print_exc(file=sys.stderr)
            return self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": "Internal server error."})
        finally:
            conn.close()

    def handle_delete_listing(self, lot_id: str):
        conn = get_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            user = self._get_authenticated_user(conn)
            if not user:
                conn.rollback()
                return self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "Authentication required."})

            lot = conn.execute("SELECT * FROM parking_lots WHERE id = ?", (lot_id,)).fetchone()
            if not lot or lot["owner_id"] != user["id"]:
                conn.rollback()
                return self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Listing not found."})

            today_str = offset_date(0)
            active_future = conn.execute(
                """
                SELECT COUNT(*) FROM bookings
                WHERE lot_id = ? AND status IN ('pending', 'approved') AND booking_date >= ?
                """,
                (lot_id, today_str),
            ).fetchone()[0]
            if active_future > 0:
                conn.rollback()
                return self._send_json(
                    HTTPStatus.CONFLICT,
                    {"ok": False, "error": "Cannot delete listing with pending or approved bookings dated today or later."},
                )

            conn.execute("DELETE FROM parking_lots WHERE id = ? AND owner_id = ?", (lot_id, user["id"]))
            conn.commit()
            audit("listing_deleted", listingId=lot_id, ownerId=user["id"], ip=self._client_ip())
            return self._send_json(HTTPStatus.OK, {"ok": True})
        except Exception:
            conn.rollback()
            traceback.print_exc(file=sys.stderr)
            return self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": "Internal server error."})
        finally:
            conn.close()

    def handle_create_booking(self, body: dict):
        lot_id = str(body.get("spaceId") or "").strip()
        booking_date = str(body.get("date") or "").strip()
        start_time = str(body.get("startTime") or "").strip()
        end_time = str(body.get("endTime") or "").strip()

        if not DATE_YYYYMMDD_RE.match(booking_date):
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Date must be in YYYY-MM-DD format."})
        try:
            parsed_date = date.fromisoformat(booking_date)
        except ValueError:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Invalid calendar date."})

        now_biz = business_now()
        today = now_biz.date()
        if parsed_date < today or parsed_date > today + timedelta(days=180):
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Booking date must be from today up to 180 days ahead."})

        req_start = time_to_minutes(start_time)
        req_end = time_to_minutes(end_time)
        if req_start is None or req_end is None or req_end <= req_start:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Valid HH:MM start and end times are required."})
        if req_end - req_start < 30:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Minimum booking duration is 30 minutes."})
        if parsed_date == today and req_start <= (now_biz.hour * 60 + now_biz.minute):
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Booking start time today has already passed."})

        payment_method = str(body.get("paymentMethod") or ALLOWED_PAYMENT_METHODS[0])
        if payment_method not in ALLOWED_PAYMENT_METHODS:
            return self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"ok": False, "error": "Payment method must be Demo Wallet (Simulated) or Pay at Gate (Simulated)."},
            )

        hours = round_currency((req_end - req_start) / 60.0)

        conn = get_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            driver = self._get_authenticated_user(conn)
            if not driver:
                conn.rollback()
                return self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "Authentication required."})
            if driver["role"] != "driver":
                conn.rollback()
                return self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Only driver accounts can create bookings."})

            lot = conn.execute("SELECT * FROM parking_lots WHERE id = ?", (lot_id,)).fetchone()
            if not lot:
                conn.rollback()
                return self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Parking space not found."})
            if lot["owner_id"] == driver["id"]:
                conn.rollback()
                return self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "Owners cannot book their own listing."})
            if lot["status"] != "approved":
                conn.rollback()
                return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "This parking space is not approved for bookings."})

            if not lot["is_24_hours"]:
                avail_start = time_to_minutes(lot["available_from"])
                avail_end = time_to_minutes(lot["available_to"])
                if req_start < avail_start or req_end > avail_end:
                    conn.rollback()
                    return self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"ok": False, "error": f"Requested time is outside available hours ({lot['available_from']} – {lot['available_to']})."},
                    )

            pending_count = conn.execute(
                "SELECT COUNT(*) FROM bookings WHERE driver_id = ? AND status = 'pending'",
                (driver["id"],),
            ).fetchone()[0]
            if pending_count >= MAX_PENDING_PER_DRIVER:
                conn.rollback()
                return self._send_json(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    {"ok": False, "error": f"You can have at most {MAX_PENDING_PER_DRIVER} pending booking requests at a time."},
                )

            active_count = conn.execute(
                """
                SELECT COUNT(*) FROM bookings
                WHERE driver_id = ? AND status IN ('pending', 'approved') AND booking_date >= ?
                """,
                (driver["id"], today.isoformat()),
            ).fetchone()[0]
            if active_count >= MAX_ACTIVE_PER_DRIVER:
                conn.rollback()
                return self._send_json(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    {"ok": False, "error": f"You can have at most {MAX_ACTIVE_PER_DRIVER} active bookings (today or later) at a time."},
                )

            existing_rows = conn.execute(
                """
                SELECT start_time, end_time FROM bookings
                WHERE lot_id = ? AND booking_date = ? AND status IN ('pending', 'approved')
                """,
                (lot_id, booking_date),
            ).fetchall()
            intervals = [(time_to_minutes(r["start_time"]), time_to_minutes(r["end_time"])) for r in existing_rows]
            peak_used = peak_concurrent_bookings(intervals, req_start, req_end)
            if peak_used >= int(lot["capacity"]):
                conn.rollback()
                return self._send_json(
                    HTTPStatus.CONFLICT,
                    {"ok": False, "error": "Double booking prevented: peak capacity is full for that time window."},
                )

            hourly_price = float(lot["hourly_price"])
            gross_total = round_currency(hours * hourly_price)
            platform_fee = round_currency(gross_total * PLATFORM_FEE_RATE)
            owner_earnings = round_currency(gross_total - platform_fee)
            vehicle_note = str(body.get("vehicleNote") or driver["vehicle"] or "Standard Passenger Car").strip()[:120]

            booking_id = f"bk-{uuid.uuid4().hex[:8]}"
            created_row = None
            for _ in range(5):
                booking_code = f"BK-{secrets.token_hex(3).upper()}"
                try:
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
                    created_row = conn.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
                    break
                except sqlite3.IntegrityError:
                    booking_id = f"bk-{uuid.uuid4().hex[:8]}"
                    continue

            if not created_row:
                conn.rollback()
                return self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": "Could not allocate booking code."})

            conn.commit()
            audit("booking_created", bookingId=booking_id, lotId=lot_id, driverId=driver["id"], date=booking_date, ip=self._client_ip())
            return self._send_json(HTTPStatus.CREATED, {"ok": True, "booking": row_to_booking(created_row)})
        except Exception:
            conn.rollback()
            traceback.print_exc(file=sys.stderr)
            return self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": "Internal server error."})
        finally:
            conn.close()

    def handle_update_booking(self, booking_id: str, body: dict):
        next_status = str(body.get("status") or "").strip()
        if next_status not in ("pending", "approved", "declined", "cancelled", "completed"):
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Invalid booking status."})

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
                return self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Booking not found."})

            curr = booking["status"]
            allowed_next = set()
            if is_owner:
                if curr == "pending":
                    allowed_next.update(("approved", "declined"))
                elif curr == "approved":
                    allowed_next.update(("completed", "cancelled"))
            if is_driver and curr in ("pending", "approved"):
                allowed_next.add("cancelled")

            if next_status not in allowed_next:
                conn.rollback()
                return self._send_json(
                    HTTPStatus.CONFLICT,
                    {"ok": False, "error": f"Invalid status transition from '{curr}' to '{next_status}'."},
                )

            if next_status == "approved":
                lot = conn.execute("SELECT capacity FROM parking_lots WHERE id = ?", (booking["lot_id"],)).fetchone()
                req_start = time_to_minutes(booking["start_time"])
                req_end = time_to_minutes(booking["end_time"])
                active_rows = conn.execute(
                    """
                    SELECT start_time, end_time FROM bookings
                    WHERE lot_id = ? AND booking_date = ? AND status IN ('pending', 'approved') AND id <> ?
                    """,
                    (booking["lot_id"], booking["booking_date"], booking_id),
                ).fetchall()
                intervals = [(time_to_minutes(r["start_time"]), time_to_minutes(r["end_time"])) for r in active_rows]
                if peak_concurrent_bookings(intervals, req_start, req_end) >= int(lot["capacity"]):
                    conn.rollback()
                    return self._send_json(
                        HTTPStatus.CONFLICT,
                        {"ok": False, "error": "Cannot approve: peak capacity is full for this date and time."},
                    )

            if next_status == "completed":
                end_mins = time_to_minutes(booking["end_time"])
                bdate = date.fromisoformat(booking["booking_date"])
                end_dt = datetime(bdate.year, bdate.month, bdate.day, end_mins // 60, end_mins % 60, tzinfo=BUSINESS_TZ)
                if business_now() < end_dt:
                    conn.rollback()
                    return self._send_json(
                        HTTPStatus.CONFLICT,
                        {"ok": False, "error": "Bookings can only be marked completed after their end time."},
                    )

            conn.execute("UPDATE bookings SET status = ? WHERE id = ?", (next_status, booking_id))
            conn.commit()
            updated = conn.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
            audit("booking_status", bookingId=booking_id, actorId=user["id"], fromStatus=curr, toStatus=next_status, ip=self._client_ip())
            return self._send_json(HTTPStatus.OK, {"ok": True, "booking": row_to_booking(updated)})
        except Exception:
            conn.rollback()
            traceback.print_exc(file=sys.stderr)
            return self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": "Internal server error."})
        finally:
            conn.close()


def cli_set_password(email: str) -> int:
    clean_email = email.strip().lower()
    if not EMAIL_RE.match(clean_email):
        print("Invalid email address.", file=sys.stderr)
        return 1
    pw = getpass.getpass(f"New password for {clean_email}: ")
    pw_err = validate_password_strength(pw)
    if pw_err:
        print(pw_err, file=sys.stderr)
        return 1
    confirm = getpass.getpass("Confirm new password: ")
    if pw != confirm:
        print("Passwords do not match.", file=sys.stderr)
        return 1

    init_db()
    conn = get_connection()
    try:
        user = conn.execute("SELECT id FROM profiles WHERE lower(email) = ?", (clean_email,)).fetchone()
        if not user:
            print("No account found for that email.", file=sys.stderr)
            return 1
        conn.execute("UPDATE profiles SET password_hash = ? WHERE id = ?", (hash_password(pw), user["id"]))
        conn.execute("DELETE FROM sessions WHERE profile_id = ?", (user["id"],))
        conn.commit()
        print(f"Password updated and active sessions revoked for {clean_email}.")
        return 0
    finally:
        conn.close()


def run_server(port: int = 4173, host: str = "127.0.0.1"):
    init_db()
    server = ThreadingHTTPServer((host, port), ParkShareHandler)
    print(f"ParkShare local SQLite server running at http://{host}:{port}/ (DB: {DB_PATH})", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ParkShare local SQLite server")
    parser.add_argument("--set-password", metavar="EMAIL", help="Set password for an existing profile")
    args = parser.parse_args()

    if args.set_password:
        sys.exit(cli_set_password(args.set_password))

    port = int(os.environ.get("PORT", "4173"))
    host = os.environ.get("HOST", "0.0.0.0" if "PORT" in os.environ else "127.0.0.1")
    run_server(port, host)
