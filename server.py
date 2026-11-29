#!/usr/bin/env python3
"""ParkShare local web server and SQLite database (parkshare.db)."""

from datetime import date, timedelta
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import threading
import uuid
from urllib.parse import urlparse

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("DB_PATH", str(BASE_DIR / "parkshare.db")))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
DB_LOCK = threading.Lock()
PLATFORM_FEE_RATE = 0.10


def offset_date(days_from_today: int) -> str:
    return (date.today() + timedelta(days=days_from_today)).isoformat()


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
                    role TEXT NOT NULL CHECK (role IN ('owner', 'driver')),
                    neighborhood TEXT NOT NULL DEFAULT '',
                    vehicle TEXT NOT NULL DEFAULT '',
                    joined_at TEXT NOT NULL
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
                conn.execute("DELETE FROM bookings")
                conn.execute("DELETE FROM parking_lots")
                conn.execute("DELETE FROM profiles")

            for u in users:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO profiles (id, full_name, email, role, neighborhood, vehicle, joined_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        u["id"],
                        u["name"],
                        u["email"].lower(),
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
    return {
        "id": row["id"],
        "name": row["full_name"],
        "email": row["email"],
        "role": row["role"],
        "neighborhood": row["neighborhood"],
        "vehicle": row["vehicle"],
        "joinedAt": row["joined_at"],
    }


def row_to_listing(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "ownerId": row["owner_id"],
        "ownerName": row["owner_name"],
        "title": row["title"],
        "address": row["address"],
        "neighborhood": row["neighborhood"],
        "hourlyPrice": float(row["hourly_price"]),
        "availableFrom": row["available_from"],
        "availableTo": row["available_to"],
        "is24Hours": bool(row["is_24_hours"]),
        "capacity": int(row["capacity"]),
        "vehicleSize": row["vehicle_size"],
        "features": json.loads(row["features_json"] or "[]"),
        "description": row["description"],
        "instructions": row["instructions"],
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


class ParkShareHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(BASE_DIR), **kwargs)

    def log_message(self, format, *args):
        # Keep console clean while still logging requests
        super().log_message(format, *args)

    def _send_json(self, status_code: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _get_current_user_id(self) -> str:
        return (self.headers.get("X-User-Id") or "").strip()

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/state":
            return self.handle_get_state()
        if parsed.path == "/api/health":
            return self._send_json(HTTPStatus.OK, {"ok": True, "database": str(DB_PATH.name)})
        if parsed.path in ("/download-ppt", "/ParkShare_Review1_Presentation.pptx"):
            ppt_path = BASE_DIR / "ParkShare_Review1_Presentation.pptx"
            if not ppt_path.exists():
                return self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Presentation file not found."})
            data = ppt_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header(
                "Content-Type",
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            )
            self.send_header(
                "Content-Disposition",
                'attachment; filename="ParkShare_Review1_Presentation.pptx"',
            )
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        return super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            body = self._read_json_body()
        except Exception:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Invalid JSON body."})

        if parsed.path == "/api/seed":
            seed_database(body, force_reset=False)
            return self.handle_get_state()
        if parsed.path == "/api/reset":
            seed_database(body, force_reset=True)
            return self.handle_get_state()
        if parsed.path == "/api/signup":
            return self.handle_signup(body)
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

    def handle_get_state(self):
        current_user_id = self._get_current_user_id()
        with DB_LOCK:
            conn = get_connection()
            try:
                users = [
                    row_to_user(r)
                    for r in conn.execute("SELECT * FROM profiles ORDER BY joined_at ASC, full_name ASC").fetchall()
                ]
                listings = [
                    row_to_listing(r)
                    for r in conn.execute(
                        """
                        SELECT * FROM parking_lots
                        WHERE status = 'approved' OR owner_id = ?
                        ORDER BY created_at DESC
                        """,
                        (current_user_id,),
                    ).fetchall()
                ]
                bookings = [
                    row_to_booking(r)
                    for r in conn.execute("SELECT * FROM bookings ORDER BY created_at DESC, rowid DESC").fetchall()
                ]
            finally:
                conn.close()

        return self._send_json(
            HTTPStatus.OK,
            {"ok": True, "users": users, "listings": listings, "bookings": bookings},
        )

    def handle_signup(self, body: dict):
        name = str(body.get("name") or "").strip()
        email = str(body.get("email") or "").strip().lower()
        role = "owner" if body.get("role") == "owner" else "driver"
        neighborhood = str(body.get("neighborhood") or "").strip()
        vehicle = str(body.get("vehicle") or "").strip()

        if not name or not email:
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Please enter your name and email address."})

        with DB_LOCK:
            conn = get_connection()
            try:
                existing = conn.execute("SELECT * FROM profiles WHERE lower(email) = ?", (email,)).fetchone()
                if existing:
                    return self._send_json(HTTPStatus.OK, {"ok": True, "user": row_to_user(existing), "existed": True})

                new_id = f"{role}-{uuid.uuid4().hex[:8]}"
                joined_at = offset_date(0)
                conn.execute(
                    """
                    INSERT INTO profiles (id, full_name, email, role, neighborhood, vehicle, joined_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (new_id, name, email, role, neighborhood, vehicle, joined_at),
                )
                conn.commit()
                created = conn.execute("SELECT * FROM profiles WHERE id = ?", (new_id,)).fetchone()
                return self._send_json(HTTPStatus.CREATED, {"ok": True, "user": row_to_user(created), "existed": False})
            finally:
                conn.close()

    def handle_create_listing(self, body: dict):
        owner_id = self._get_current_user_id()
        with DB_LOCK:
            conn = get_connection()
            try:
                owner = conn.execute("SELECT * FROM profiles WHERE id = ?", (owner_id,)).fetchone()
                if not owner or owner["role"] != "owner":
                    return self._send_json(
                        HTTPStatus.FORBIDDEN,
                        {"ok": False, "error": "Please sign up or switch to an Owner account to list a space."},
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

                if hourly_price <= 0 or capacity < 1:
                    return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Price must be > ₹0 and capacity >= 1."})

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
                        json.dumps(body.get("photos") or []),
                    ),
                )
                conn.commit()
                created = conn.execute("SELECT * FROM parking_lots WHERE id = ?", (lot_id,)).fetchone()
                return self._send_json(HTTPStatus.CREATED, {"ok": True, "listing": row_to_listing(created)})
            finally:
                conn.close()

    def handle_update_listing(self, lot_id: str, body: dict):
        user_id = self._get_current_user_id()
        with DB_LOCK:
            conn = get_connection()
            try:
                lot = conn.execute("SELECT * FROM parking_lots WHERE id = ?", (lot_id,)).fetchone()
                if not lot:
                    return self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Listing not found."})
                if lot["owner_id"] != user_id:
                    return self._send_json(
                        HTTPStatus.FORBIDDEN,
                        {"ok": False, "error": "Owners can manage only their own listings."},
                    )

                title = str(body.get("title", lot["title"])).strip()
                address = str(body.get("address", lot["address"])).strip()
                hourly_price = round_currency(body.get("hourlyPrice", lot["hourly_price"]))
                capacity = int(body.get("capacity", lot["capacity"]))
                is_24h = bool(body.get("is24Hours", lot["is_24_hours"]))
                avail_from = "00:00" if is_24h else str(body.get("availableFrom", lot["available_from"]))
                avail_to = "23:59" if is_24h else str(body.get("availableTo", lot["available_to"]))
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
                    WHERE id = ?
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
                    ),
                )
                conn.commit()
                updated = conn.execute("SELECT * FROM parking_lots WHERE id = ?", (lot_id,)).fetchone()
                return self._send_json(HTTPStatus.OK, {"ok": True, "listing": row_to_listing(updated)})
            finally:
                conn.close()

    def handle_delete_listing(self, lot_id: str):
        user_id = self._get_current_user_id()
        with DB_LOCK:
            conn = get_connection()
            try:
                lot = conn.execute("SELECT * FROM parking_lots WHERE id = ?", (lot_id,)).fetchone()
                if not lot:
                    return self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Listing not found."})
                if lot["owner_id"] != user_id:
                    return self._send_json(
                        HTTPStatus.FORBIDDEN,
                        {"ok": False, "error": "Owners can delete only their own listings."},
                    )
                conn.execute("DELETE FROM parking_lots WHERE id = ?", (lot_id,))
                conn.commit()
                return self._send_json(HTTPStatus.OK, {"ok": True})
            finally:
                conn.close()

    def handle_create_booking(self, body: dict):
        driver_id = self._get_current_user_id()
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
                driver = conn.execute("SELECT * FROM profiles WHERE id = ?", (driver_id,)).fetchone()
                if not driver:
                    conn.rollback()
                    return self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "Please sign in to request a booking."})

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
                vehicle_note = str(body.get("vehicleNote") or driver["vehicle"] or "Standard Passenger Car").strip()
                payment_method = str(body.get("paymentMethod") or "Demo Wallet (Simulated)")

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
        user_id = self._get_current_user_id()
        next_status = str(body.get("status") or "").strip()
        if next_status not in ("pending", "approved", "declined", "cancelled", "completed"):
            return self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Invalid booking status."})

        with DB_LOCK:
            conn = get_connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                booking = conn.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
                if not booking:
                    conn.rollback()
                    return self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Booking not found."})

                is_driver = booking["driver_id"] == user_id
                is_owner = booking["owner_id"] == user_id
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
