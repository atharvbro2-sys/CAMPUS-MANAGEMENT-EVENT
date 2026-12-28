"""
app.py - Main Flask application for Campus Event Registration & Ticketing Hub.
Provides public pages, authentication, role-based dashboards (Student, Organizer, Admin),
CRUD event management, atomic capacity-safe event registration, and digital ticketing.
"""

import csv
import hashlib
import io
import os
import re
import secrets
import sqlite3
import uuid
from datetime import date, datetime
from functools import wraps

from flask import (
    Flask,
    Response,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from PIL import Image, UnidentifiedImageError
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from database import DEFAULT_DB_PATH, get_db_connection, init_db

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
INSTANCE_DIR = os.path.join(BASE_DIR, "instance")
UPLOAD_FOLDER = os.path.join(BASE_DIR, "static", "images", "event_posters")
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
ALLOWED_CATEGORIES = ["Technical", "Cultural", "Workshop", "Sports", "Seminar", "Other"]
MAX_UPLOAD_MB = 5
EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def load_or_create_secret_key():
    """
    Load SECRET_KEY from environment variable or persist a random dev key
    inside instance/.secret_key so sessions survive server restarts without
    hardcoding secrets in source code.
    """
    env_key = os.environ.get("SECRET_KEY")
    if env_key:
        return env_key

    os.makedirs(INSTANCE_DIR, exist_ok=True)
    key_file = os.path.join(INSTANCE_DIR, ".secret_key")
    if os.path.exists(key_file):
        with open(key_file, "r", encoding="utf-8") as fh:
            existing = fh.read().strip()
            if existing:
                return existing

    new_key = secrets.token_hex(32)
    with open(key_file, "w", encoding="utf-8") as fh:
        fh.write(new_key)
    return new_key


def create_app(db_path=None):
    """Application factory so both CLI runs and automated tests stay isolated."""
    app = Flask(__name__)
    app.config["SECRET_KEY"] = load_or_create_secret_key()
    app.config["DB_PATH"] = db_path or DEFAULT_DB_PATH
    app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_MB * 1024 * 1024
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    init_db(app.config["DB_PATH"])

    def db():
        return get_db_connection(app.config["DB_PATH"])

    # ------------------------------------------------------------------
    # CSRF Protection & Template Helpers
    # ------------------------------------------------------------------
    def get_csrf_token():
        if "csrf_token" not in session:
            session["csrf_token"] = secrets.token_hex(24)
        return session["csrf_token"]

    @app.before_request
    def protect_against_csrf():
        if request.method == "POST":
            token = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
            session_token = session.get("csrf_token")
            if not session_token or not token or not secrets.compare_digest(token, session_token):
                flash("Your session expired or the security token was invalid. Please try again.", "danger")
                return redirect(request.referrer or url_for("index"))

    def format_event_date(date_str):
        try:
            return datetime.strptime(date_str, "%Y-%m-%d").strftime("%d %b %Y")
        except (TypeError, ValueError):
            return date_str or ""

    def format_event_time(time_str):
        try:
            return datetime.strptime(time_str, "%H:%M").strftime("%I:%M %p")
        except (TypeError, ValueError):
            return time_str or ""

    def format_timestamp(ts_str):
        if not ts_str:
            return ""
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                return datetime.strptime(str(ts_str)[:19], fmt).strftime("%d %b %Y, %I:%M %p")
            except ValueError:
                continue
        return str(ts_str)

    def ticket_qr_matrix(ticket_code, size=11):
        """
        Generate a deterministic 11x11 visual pattern grid from a ticket code hash
        for crisp offline digital ticket display (no external image service required).
        """
        digest = hashlib.sha256(str(ticket_code).encode("utf-8")).digest()
        bits = "".join(f"{b:08b}" for b in digest)
        matrix = []
        idx = 0
        for r in range(size):
            row = []
            for c in range(size):
                # Corner finder-style markers
                in_tl = r < 3 and c < 3
                in_tr = r < 3 and c >= size - 3
                in_bl = r >= size - 3 and c < 3
                if in_tl or in_tr or in_bl:
                    rr = r if r < 3 else r - (size - 3)
                    cc = c if c < 3 else c - (size - 3)
                    cell = (rr in (0, 2) or cc in (0, 2)) or (rr == 1 and cc == 1)
                else:
                    cell = bits[idx % len(bits)] == "1"
                    idx += 1
                row.append(1 if cell else 0)
            matrix.append(row)
        return matrix

    @app.context_processor
    def inject_globals():
        current_user = None
        if "user_id" in session:
            conn = db()
            try:
                current_user = conn.execute(
                    "SELECT id, name, email, phone, department, role, is_active FROM users WHERE id = ?",
                    (session["user_id"],),
                ).fetchone()
                if current_user is None or current_user["is_active"] == 0:
                    session.clear()
                    current_user = None
            finally:
                conn.close()

        return {
            "csrf_token": get_csrf_token,
            "current_user": current_user,
            "categories": ALLOWED_CATEGORIES,
            "today_iso": date.today().isoformat(),
            "current_year": date.today().year,
            "fmt_date": format_event_date,
            "fmt_time": format_event_time,
            "fmt_ts": format_timestamp,
            "ticket_qr_matrix": ticket_qr_matrix,
        }

    # ------------------------------------------------------------------
    # Authentication & Authorization Decorators
    # ------------------------------------------------------------------
    def login_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if "user_id" not in session:
                flash("Please sign in to access that page.", "warning")
                return redirect(url_for("login", next=request.path))
            conn = db()
            try:
                user = conn.execute(
                    "SELECT id, is_active, role FROM users WHERE id = ?",
                    (session["user_id"],),
                ).fetchone()
            finally:
                conn.close()
            if not user or not user["is_active"]:
                session.clear()
                flash("Your account is unavailable or deactivated. Contact the administrator.", "danger")
                return redirect(url_for("login"))
            return view(*args, **kwargs)

        return wrapped

    def role_required(*allowed_roles):
        def decorator(view):
            @wraps(view)
            def wrapped(*args, **kwargs):
                if "user_id" not in session:
                    flash("Please sign in to continue.", "warning")
                    return redirect(url_for("login", next=request.path))
                conn = db()
                try:
                    user = conn.execute(
                        "SELECT id, role, is_active FROM users WHERE id = ?",
                        (session["user_id"],),
                    ).fetchone()
                finally:
                    conn.close()
                if not user or not user["is_active"]:
                    session.clear()
                    flash("Your account is unavailable or deactivated.", "danger")
                    return redirect(url_for("login"))
                if user["role"] not in allowed_roles:
                    abort(403)
                return view(*args, **kwargs)

            return wrapped

        return decorator

    def dashboard_url_for(role):
        if role == "admin":
            return url_for("admin_dashboard")
        if role == "organizer":
            return url_for("organizer_dashboard")
        return url_for("student_dashboard")

    # ------------------------------------------------------------------
    # Validation & File Upload Helpers
    # ------------------------------------------------------------------
    def allowed_file(filename):
        return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS

    def save_poster_upload(file_storage):
        """
        Validate extension and image integrity with Pillow, then store under a
        UUID-prefixed filename. Returns (filename, error_message).
        """
        if not file_storage or not file_storage.filename:
            return None, None

        original = secure_filename(file_storage.filename)
        if not original or not allowed_file(original):
            return None, "Invalid poster file type. Allowed formats: PNG, JPG, JPEG, WEBP."

        ext = original.rsplit(".", 1)[1].lower()
        try:
            # Verify actual image content (not just file extension)
            img = Image.open(file_storage.stream)
            img.verify()
            file_storage.stream.seek(0)
        except (UnidentifiedImageError, OSError, SyntaxError):
            return None, "Uploaded file is not a valid image."

        filename = f"{uuid.uuid4().hex}.{ext}"
        save_path = os.path.join(app.config["UPLOAD_FOLDER"], filename)
        file_storage.save(save_path)
        return filename, None

    def delete_poster_if_custom(poster_name):
        """Safely delete user-uploaded poster files without touching built-in sample assets."""
        built_in = {
            "codefest.png",
            "cultural_fest.png",
            "web_workshop.png",
            "cricket_tournament.png",
            "hackathon.png",
            "ai_seminar.png",
        }
        if poster_name and poster_name not in built_in:
            target = os.path.join(app.config["UPLOAD_FOLDER"], os.path.basename(poster_name))
            if os.path.exists(target):
                try:
                    os.remove(target)
                except OSError:
                    pass

    def validate_event_form(form_data):
        title = form_data.get("title", "").strip()
        description = form_data.get("description", "").strip()
        category = form_data.get("category", "").strip()
        event_date = form_data.get("event_date", "").strip()
        event_time = form_data.get("event_time", "").strip()
        venue = form_data.get("venue", "").strip()
        capacity_raw = form_data.get("capacity", "").strip()

        errors = []
        if len(title) < 3 or len(title) > 120:
            errors.append("Event title must be between 3 and 120 characters.")
        if len(description) < 20:
            errors.append("Event description must be at least 20 characters long.")
        if category not in ALLOWED_CATEGORIES:
            errors.append("Please select a valid event category.")
        try:
            datetime.strptime(event_date, "%Y-%m-%d")
        except ValueError:
            errors.append("Please provide a valid event date (YYYY-MM-DD).")
        try:
            datetime.strptime(event_time, "%H:%M")
        except ValueError:
            errors.append("Please provide a valid event time (HH:MM).")
        if len(venue) < 2 or len(venue) > 160:
            errors.append("Please provide a valid venue name.")
        try:
            capacity = int(capacity_raw)
            if capacity < 1 or capacity > 10000:
                errors.append("Capacity must be a whole number between 1 and 10,000.")
        except ValueError:
            capacity = 0
            errors.append("Capacity must be a valid whole number.")

        cleaned = {
            "title": title,
            "description": description,
            "category": category,
            "event_date": event_date,
            "event_time": event_time,
            "venue": venue,
            "capacity": capacity,
        }
        return cleaned, errors

    def generate_ticket_code(conn):
        """Generate a unique human-readable ticket code such as CEH-2026-A1B2C3D4."""
        year = date.today().year
        while True:
            code = f"CEH-{year}-{uuid.uuid4().hex[:8].upper()}"
            exists = conn.execute(
                "SELECT 1 FROM tickets WHERE ticket_code = ?", (code,)
            ).fetchone()
            if not exists:
                return code

    def fetch_event_with_counts(conn, event_id):
        return conn.execute(
            """
            SELECT e.*,
                   u.name AS organizer_name,
                   u.email AS organizer_email,
                   u.department AS organizer_department,
                   COUNT(CASE WHEN r.status = 'confirmed' THEN 1 END) AS registered_count
            FROM events e
            JOIN users u ON u.id = e.organizer_id
            LEFT JOIN registrations r ON r.event_id = e.id
            WHERE e.id = ?
            GROUP BY e.id
            """,
            (event_id,),
        ).fetchone()

    def is_safe_redirect(target):
        return bool(target and target.startswith("/") and not target.startswith("//"))

    # ------------------------------------------------------------------
    # PUBLIC PAGES
    # ------------------------------------------------------------------
    @app.route("/")
    def index():
        conn = db()
        try:
            today = date.today().isoformat()
            featured_events = conn.execute(
                """
                SELECT e.*,
                       u.name AS organizer_name,
                       COUNT(CASE WHEN r.status = 'confirmed' THEN 1 END) AS registered_count
                FROM events e
                JOIN users u ON u.id = e.organizer_id
                LEFT JOIN registrations r ON r.event_id = e.id
                WHERE e.status = 'approved' AND e.event_date >= ?
                GROUP BY e.id
                ORDER BY e.event_date ASC, e.event_time ASC
                LIMIT 4
                """,
                (today,),
            ).fetchall()

            stats = {
                "total_events": conn.execute(
                    "SELECT COUNT(*) FROM events WHERE status = 'approved'"
                ).fetchone()[0],
                "total_students": conn.execute(
                    "SELECT COUNT(*) FROM users WHERE role = 'student'"
                ).fetchone()[0],
                "total_registrations": conn.execute(
                    "SELECT COUNT(*) FROM registrations WHERE status = 'confirmed'"
                ).fetchone()[0],
                "total_organizers": conn.execute(
                    "SELECT COUNT(*) FROM users WHERE role = 'organizer'"
                ).fetchone()[0],
            }

            category_counts_rows = conn.execute(
                """
                SELECT category, COUNT(*) AS cnt
                FROM events
                WHERE status = 'approved'
                GROUP BY category
                """
            ).fetchall()
            category_counts = {row["category"]: row["cnt"] for row in category_counts_rows}
        finally:
            conn.close()

        return render_template(
            "index.html",
            featured_events=featured_events,
            stats=stats,
            category_counts=category_counts,
        )

    @app.route("/about")
    def about():
        return render_template("about.html")

    @app.route("/events")
    def events():
        search = request.args.get("q", "").strip()
        category = request.args.get("category", "").strip()
        timeframe = request.args.get("timeframe", "upcoming").strip()
        sort_by = request.args.get("sort", "soonest").strip()

        conditions = ["e.status = 'approved'"]
        params = []

        if search:
            conditions.append("(e.title LIKE ? OR e.description LIKE ? OR e.venue LIKE ?)")
            like_term = f"%{search}%"
            params.extend([like_term, like_term, like_term])

        if category and category in ALLOWED_CATEGORIES:
            conditions.append("e.category = ?")
            params.append(category)

        if timeframe == "upcoming":
            conditions.append("e.event_date >= ?")
            params.append(date.today().isoformat())

        order_map = {
            "soonest": "e.event_date ASC, e.event_time ASC",
            "newest": "e.created_at DESC",
            "popular": "registered_count DESC, e.event_date ASC",
            "title": "e.title ASC",
        }
        order_clause = order_map.get(sort_by, order_map["soonest"])

        sql = f"""
            SELECT e.*,
                   u.name AS organizer_name,
                   COUNT(CASE WHEN r.status = 'confirmed' THEN 1 END) AS registered_count
            FROM events e
            JOIN users u ON u.id = e.organizer_id
            LEFT JOIN registrations r ON r.event_id = e.id
            WHERE {' AND '.join(conditions)}
            GROUP BY e.id
            ORDER BY {order_clause}
        """

        conn = db()
        try:
            events_list = conn.execute(sql, params).fetchall()
            registered_event_ids = set()
            if session.get("role") == "student" and "user_id" in session:
                rows = conn.execute(
                    "SELECT event_id FROM registrations WHERE user_id = ? AND status = 'confirmed'",
                    (session["user_id"],),
                ).fetchall()
                registered_event_ids = {r["event_id"] for r in rows}
        finally:
            conn.close()

        return render_template(
            "events.html",
            events=events_list,
            search=search,
            selected_category=category,
            timeframe=timeframe,
            sort_by=sort_by,
            registered_event_ids=registered_event_ids,
        )

    @app.route("/events/<int:event_id>")
    def event_details(event_id):
        conn = db()
        try:
            event = fetch_event_with_counts(conn, event_id)
            if not event:
                abort(404)

            # Hide unapproved/rejected events from public visitors & unrelated users
            viewer_role = session.get("role")
            viewer_id = session.get("user_id")
            if event["status"] != "approved":
                is_owner = viewer_role == "organizer" and viewer_id == event["organizer_id"]
                is_admin = viewer_role == "admin"
                if not (is_owner or is_admin):
                    # Also allow students who already registered for a cancelled event to see its status
                    has_reg = False
                    if viewer_id:
                        has_reg = (
                            conn.execute(
                                "SELECT 1 FROM registrations WHERE user_id = ? AND event_id = ?",
                                (viewer_id, event_id),
                            ).fetchone()
                            is not None
                        )
                    if not has_reg:
                        abort(404)

            user_registration = None
            user_ticket = None
            if viewer_id and viewer_role == "student":
                user_registration = conn.execute(
                    "SELECT * FROM registrations WHERE user_id = ? AND event_id = ?",
                    (viewer_id, event_id),
                ).fetchone()
                if user_registration:
                    user_ticket = conn.execute(
                        """
                        SELECT * FROM tickets
                        WHERE registration_id = ?
                        ORDER BY id DESC LIMIT 1
                        """,
                        (user_registration["id"],),
                    ).fetchone()

            related_events = conn.execute(
                """
                SELECT e.*,
                       COUNT(CASE WHEN r.status = 'confirmed' THEN 1 END) AS registered_count
                FROM events e
                LEFT JOIN registrations r ON r.event_id = e.id
                WHERE e.status = 'approved' AND e.category = ? AND e.id != ? AND e.event_date >= ?
                GROUP BY e.id
                ORDER BY e.event_date ASC
                LIMIT 3
                """,
                (event["category"], event_id, date.today().isoformat()),
            ).fetchall()
        finally:
            conn.close()

        seats_left = max(0, event["capacity"] - event["registered_count"])
        is_past = event["event_date"] < date.today().isoformat()
        is_open = event["status"] == "approved" and not is_past

        return render_template(
            "event_details.html",
            event=event,
            seats_left=seats_left,
            is_past=is_past,
            is_open=is_open,
            user_registration=user_registration,
            user_ticket=user_ticket,
            related_events=related_events,
        )

    # ------------------------------------------------------------------
    # AUTHENTICATION
    # ------------------------------------------------------------------
    @app.route("/signup", methods=["GET", "POST"])
    def signup():
        if "user_id" in session:
            return redirect(dashboard_url_for(session.get("role", "student")))

        form_data = {"name": "", "email": "", "phone": "", "department": ""}
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            email = request.form.get("email", "").strip().lower()
            phone = request.form.get("phone", "").strip()
            department = request.form.get("department", "").strip()
            password = request.form.get("password", "")
            confirm_password = request.form.get("confirm_password", "")
            form_data = {"name": name, "email": email, "phone": phone, "department": department}

            errors = []
            if len(name) < 2 or len(name) > 100:
                errors.append("Full name must be between 2 and 100 characters.")
            if not EMAIL_REGEX.match(email):
                errors.append("Please enter a valid email address.")
            if phone and not re.match(r"^[0-9+\-\s]{7,15}$", phone):
                errors.append("Please enter a valid phone number.")
            if len(password) < 6:
                errors.append("Password must be at least 6 characters long.")
            if password != confirm_password:
                errors.append("Passwords do not match.")

            if errors:
                for err in errors:
                    flash(err, "danger")
                return render_template("signup.html", form_data=form_data), 400

            conn = db()
            try:
                # Never trust any role submitted from the form; public signup is strictly 'student'.
                conn.execute(
                    """
                    INSERT INTO users (name, email, password_hash, phone, department, role, is_active)
                    VALUES (?, ?, ?, ?, ?, 'student', 1)
                    """,
                    (name, email, generate_password_hash(password), phone, department),
                )
                conn.commit()
                flash("Account created successfully! Please sign in with your credentials.", "success")
                return redirect(url_for("login"))
            except sqlite3.IntegrityError:
                flash("An account with that email address already exists.", "danger")
                return render_template("signup.html", form_data=form_data), 409
            finally:
                conn.close()

        return render_template("signup.html", form_data=form_data)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if "user_id" in session:
            return redirect(dashboard_url_for(session.get("role", "student")))

        email_prefill = ""
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")
            next_url = request.form.get("next", "")
            email_prefill = email

            if not email or not password:
                flash("Please enter both your email address and password.", "danger")
                return render_template("login.html", email_prefill=email_prefill, next_url=next_url), 400

            conn = db()
            try:
                user = conn.execute(
                    "SELECT * FROM users WHERE email = ?", (email,)
                ).fetchone()
            finally:
                conn.close()

            if user is None or not check_password_hash(user["password_hash"], password):
                flash("Invalid email address or password.", "danger")
                return render_template("login.html", email_prefill=email_prefill, next_url=next_url), 401

            if user["is_active"] == 0:
                flash("Your account has been deactivated. Please contact the administrator.", "danger")
                return render_template("login.html", email_prefill=email_prefill, next_url=next_url), 403

            # Regenerate session cleanly after authentication
            csrf_keep = session.get("csrf_token") or secrets.token_hex(24)
            session.clear()
            session["csrf_token"] = csrf_keep
            session["user_id"] = user["id"]
            session["user_name"] = user["name"]
            session["user_email"] = user["email"]
            session["role"] = user["role"]

            flash(f"Welcome back, {user['name']}!", "success")
            if is_safe_redirect(next_url):
                return redirect(next_url)
            return redirect(dashboard_url_for(user["role"]))

        next_url = request.args.get("next", "")
        return render_template("login.html", email_prefill=email_prefill, next_url=next_url)

    @app.route("/logout", methods=["POST", "GET"])
    def logout():
        if request.method == "POST":
            session.clear()
            flash("You have been logged out safely.", "info")
        return redirect(url_for("index"))

    # ------------------------------------------------------------------
    # STUDENT ROUTES
    # ------------------------------------------------------------------
    @app.route("/student/dashboard")
    @role_required("student")
    def student_dashboard():
        user_id = session["user_id"]
        today = date.today().isoformat()
        conn = db()
        try:
            stats = {
                "total_registrations": conn.execute(
                    "SELECT COUNT(*) FROM registrations WHERE user_id = ?", (user_id,)
                ).fetchone()[0],
                "active_registrations": conn.execute(
                    """
                    SELECT COUNT(*)
                    FROM registrations r
                    JOIN events e ON e.id = r.event_id
                    WHERE r.user_id = ? AND r.status = 'confirmed' AND e.status = 'approved' AND e.event_date >= ?
                    """,
                    (user_id, today),
                ).fetchone()[0],
                "valid_tickets": conn.execute(
                    """
                    SELECT COUNT(*)
                    FROM tickets t
                    JOIN registrations r ON r.id = t.registration_id
                    WHERE r.user_id = ? AND t.ticket_status = 'valid'
                    """,
                    (user_id,),
                ).fetchone()[0],
                "cancelled_registrations": conn.execute(
                    "SELECT COUNT(*) FROM registrations WHERE user_id = ? AND status = 'cancelled'",
                    (user_id,),
                ).fetchone()[0],
            }

            recent_registrations = conn.execute(
                """
                SELECT r.id AS reg_id,
                       r.status AS reg_status,
                       r.registration_date,
                       e.id AS event_id,
                       e.title,
                       e.category,
                       e.event_date,
                       e.event_time,
                       e.venue,
                       e.status AS event_status,
                       (
                           SELECT t.ticket_code FROM tickets t
                           WHERE t.registration_id = r.id
                           ORDER BY t.id DESC LIMIT 1
                       ) AS ticket_code,
                       (
                           SELECT t.ticket_status FROM tickets t
                           WHERE t.registration_id = r.id
                           ORDER BY t.id DESC LIMIT 1
                       ) AS ticket_status
                FROM registrations r
                JOIN events e ON e.id = r.event_id
                WHERE r.user_id = ?
                ORDER BY r.registration_date DESC, r.id DESC
                LIMIT 5
                """,
                (user_id,),
            ).fetchall()

            upcoming_events = conn.execute(
                """
                SELECT e.*,
                       COUNT(CASE WHEN r.status = 'confirmed' THEN 1 END) AS registered_count
                FROM events e
                LEFT JOIN registrations r ON r.event_id = e.id
                WHERE e.status = 'approved' AND e.event_date >= ?
                GROUP BY e.id
                ORDER BY e.event_date ASC, e.event_time ASC
                LIMIT 3
                """,
                (today,),
            ).fetchall()
        finally:
            conn.close()

        return render_template(
            "student/dashboard.html",
            stats=stats,
            recent_registrations=recent_registrations,
            upcoming_events=upcoming_events,
        )

    @app.route("/events/<int:event_id>/register", methods=["POST"])
    @role_required("student")
    def register_event(event_id):
        """
        Atomic transaction-safe registration:
        Uses BEGIN IMMEDIATE in SQLite to prevent race-condition overbooking.
        """
        user_id = session["user_id"]
        conn = sqlite3.connect(app.config["DB_PATH"], timeout=15.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")

        try:
            conn.execute("BEGIN IMMEDIATE")

            event = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
            if not event:
                conn.execute("ROLLBACK")
                abort(404)

            if event["status"] != "approved":
                conn.execute("ROLLBACK")
                flash("Registration is not open for this event.", "warning")
                return redirect(url_for("event_details", event_id=event_id))

            if event["event_date"] < date.today().isoformat():
                conn.execute("ROLLBACK")
                flash("This event has already ended. Registration is closed.", "warning")
                return redirect(url_for("event_details", event_id=event_id))

            existing = conn.execute(
                "SELECT * FROM registrations WHERE user_id = ? AND event_id = ?",
                (user_id, event_id),
            ).fetchone()

            if existing and existing["status"] == "confirmed":
                conn.execute("ROLLBACK")
                flash("You are already registered for this event.", "info")
                return redirect(url_for("event_details", event_id=event_id))

            active_count = conn.execute(
                "SELECT COUNT(*) FROM registrations WHERE event_id = ? AND status = 'confirmed'",
                (event_id,),
            ).fetchone()[0]

            if active_count >= event["capacity"]:
                conn.execute("ROLLBACK")
                flash("Sorry, this event has reached maximum capacity.", "danger")
                return redirect(url_for("event_details", event_id=event_id))

            if existing and existing["status"] == "cancelled":
                # Re-activate existing row cleanly to respect UNIQUE(user_id, event_id)
                conn.execute(
                    """
                    UPDATE registrations
                    SET status = 'confirmed', registration_date = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (existing["id"],),
                )
                reg_id = existing["id"]
                # Ensure old tickets stay invalid before issuing a brand-new ticket
                conn.execute(
                    "UPDATE tickets SET ticket_status = 'invalid' WHERE registration_id = ?",
                    (reg_id,),
                )
            else:
                cur = conn.execute(
                    """
                    INSERT INTO registrations (user_id, event_id, status)
                    VALUES (?, ?, 'confirmed')
                    """,
                    (user_id, event_id),
                )
                reg_id = cur.lastrowid

            ticket_code = generate_ticket_code(conn)
            conn.execute(
                """
                INSERT INTO tickets (registration_id, ticket_code, ticket_status)
                VALUES (?, ?, 'valid')
                """,
                (reg_id, ticket_code),
            )

            conn.execute("COMMIT")
            flash(
                f"Registration confirmed! Your digital ticket {ticket_code} has been generated.",
                "success",
            )
            return redirect(url_for("student_tickets"))
        except sqlite3.IntegrityError:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            flash("You are already registered for this event.", "warning")
            return redirect(url_for("event_details", event_id=event_id))
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    @app.route("/student/registrations/<int:reg_id>/cancel", methods=["POST"])
    @role_required("student")
    def cancel_registration(reg_id):
        user_id = session["user_id"]
        conn = sqlite3.connect(app.config["DB_PATH"], timeout=15.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")

        try:
            conn.execute("BEGIN IMMEDIATE")
            reg = conn.execute(
                """
                SELECT r.*, e.title
                FROM registrations r
                JOIN events e ON e.id = r.event_id
                WHERE r.id = ?
                """,
                (reg_id,),
            ).fetchone()

            if not reg:
                conn.execute("ROLLBACK")
                abort(404)

            if reg["user_id"] != user_id:
                conn.execute("ROLLBACK")
                abort(403)

            if reg["status"] == "cancelled":
                conn.execute("ROLLBACK")
                flash("This registration was already cancelled.", "info")
                return redirect(request.referrer or url_for("student_registrations"))

            conn.execute(
                "UPDATE registrations SET status = 'cancelled' WHERE id = ?",
                (reg_id,),
            )
            conn.execute(
                "UPDATE tickets SET ticket_status = 'invalid' WHERE registration_id = ?",
                (reg_id,),
            )
            conn.execute("COMMIT")
            flash(
                f"Your registration for '{reg['title']}' has been cancelled and the ticket is now invalid.",
                "info",
            )
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

        return redirect(request.referrer or url_for("student_registrations"))

    @app.route("/student/tickets")
    @role_required("student")
    def student_tickets():
        user_id = session["user_id"]
        filter_status = request.args.get("status", "all").strip()

        conditions = ["r.user_id = ?"]
        params = [user_id]
        if filter_status in ("valid", "invalid"):
            conditions.append("t.ticket_status = ?")
            params.append(filter_status)

        conn = db()
        try:
            tickets = conn.execute(
                f"""
                SELECT t.id AS ticket_id,
                       t.ticket_code,
                       t.ticket_status,
                       t.generated_at,
                       r.id AS reg_id,
                       r.status AS reg_status,
                       r.registration_date,
                       u.name AS student_name,
                       u.email AS student_email,
                       e.id AS event_id,
                       e.title AS event_title,
                       e.category,
                       e.event_date,
                       e.event_time,
                       e.venue,
                       e.poster,
                       e.status AS event_status
                FROM tickets t
                JOIN registrations r ON r.id = t.registration_id
                JOIN users u ON u.id = r.user_id
                JOIN events e ON e.id = r.event_id
                WHERE {' AND '.join(conditions)}
                ORDER BY t.id DESC
                """,
                params,
            ).fetchall()
        finally:
            conn.close()

        return render_template(
            "student/my_tickets.html",
            tickets=tickets,
            filter_status=filter_status,
        )

    @app.route("/student/registrations")
    @role_required("student")
    def student_registrations():
        user_id = session["user_id"]
        conn = db()
        try:
            registrations = conn.execute(
                """
                SELECT r.id AS reg_id,
                       r.status AS reg_status,
                       r.registration_date,
                       e.id AS event_id,
                       e.title,
                       e.category,
                       e.event_date,
                       e.event_time,
                       e.venue,
                       e.status AS event_status,
                       e.poster,
                       (
                           SELECT t.ticket_code FROM tickets t
                           WHERE t.registration_id = r.id
                           ORDER BY t.id DESC LIMIT 1
                       ) AS ticket_code,
                       (
                           SELECT t.ticket_status FROM tickets t
                           WHERE t.registration_id = r.id
                           ORDER BY t.id DESC LIMIT 1
                       ) AS ticket_status
                FROM registrations r
                JOIN events e ON e.id = r.event_id
                WHERE r.user_id = ?
                ORDER BY r.registration_date DESC, r.id DESC
                """,
                (user_id,),
            ).fetchall()
        finally:
            conn.close()

        return render_template("student/my_registrations.html", registrations=registrations)

    @app.route("/student/profile", methods=["GET", "POST"])
    @role_required("student")
    def student_profile():
        user_id = session["user_id"]
        conn = db()
        try:
            if request.method == "POST":
                action = request.form.get("action", "profile")
                if action == "profile":
                    name = request.form.get("name", "").strip()
                    phone = request.form.get("phone", "").strip()
                    department = request.form.get("department", "").strip()
                    if len(name) < 2 or len(name) > 100:
                        flash("Name must be between 2 and 100 characters.", "danger")
                    elif phone and not re.match(r"^[0-9+\-\s]{7,15}$", phone):
                        flash("Please enter a valid phone number.", "danger")
                    else:
                        conn.execute(
                            "UPDATE users SET name = ?, phone = ?, department = ? WHERE id = ?",
                            (name, phone, department, user_id),
                        )
                        conn.commit()
                        session["user_name"] = name
                        flash("Profile updated successfully.", "success")
                elif action == "password":
                    current_pw = request.form.get("current_password", "")
                    new_pw = request.form.get("new_password", "")
                    confirm_pw = request.form.get("confirm_password", "")
                    user_row = conn.execute(
                        "SELECT password_hash FROM users WHERE id = ?", (user_id,)
                    ).fetchone()
                    if not check_password_hash(user_row["password_hash"], current_pw):
                        flash("Current password is incorrect.", "danger")
                    elif len(new_pw) < 6:
                        flash("New password must be at least 6 characters long.", "danger")
                    elif new_pw != confirm_pw:
                        flash("New passwords do not match.", "danger")
                    else:
                        conn.execute(
                            "UPDATE users SET password_hash = ? WHERE id = ?",
                            (generate_password_hash(new_pw), user_id),
                        )
                        conn.commit()
                        flash("Password changed successfully.", "success")

            user = conn.execute(
                "SELECT id, name, email, phone, department, role, created_at FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            reg_count = conn.execute(
                "SELECT COUNT(*) FROM registrations WHERE user_id = ? AND status = 'confirmed'",
                (user_id,),
            ).fetchone()[0]
        finally:
            conn.close()

        return render_template("student/profile.html", user=user, active_reg_count=reg_count)

    # ------------------------------------------------------------------
    # ORGANIZER ROUTES
    # ------------------------------------------------------------------
    @app.route("/organizer/dashboard")
    @role_required("organizer")
    def organizer_dashboard():
        org_id = session["user_id"]
        today = date.today().isoformat()
        conn = db()
        try:
            stats = {
                "total_events": conn.execute(
                    "SELECT COUNT(*) FROM events WHERE organizer_id = ?", (org_id,)
                ).fetchone()[0],
                "total_registrations": conn.execute(
                    """
                    SELECT COUNT(*)
                    FROM registrations r
                    JOIN events e ON e.id = r.event_id
                    WHERE e.organizer_id = ? AND r.status = 'confirmed'
                    """,
                    (org_id,),
                ).fetchone()[0],
                "upcoming_events": conn.execute(
                    """
                    SELECT COUNT(*)
                    FROM events
                    WHERE organizer_id = ? AND status = 'approved' AND event_date >= ?
                    """,
                    (org_id, today),
                ).fetchone()[0],
                "pending_events": conn.execute(
                    "SELECT COUNT(*) FROM events WHERE organizer_id = ? AND status = 'pending'",
                    (org_id,),
                ).fetchone()[0],
            }

            events_list = conn.execute(
                """
                SELECT e.*,
                       COUNT(CASE WHEN r.status = 'confirmed' THEN 1 END) AS registered_count
                FROM events e
                LEFT JOIN registrations r ON r.event_id = e.id
                WHERE e.organizer_id = ?
                GROUP BY e.id
                ORDER BY e.event_date ASC, e.id DESC
                """,
                (org_id,),
            ).fetchall()
        finally:
            conn.close()

        return render_template("organizer/dashboard.html", stats=stats, events=events_list)

    @app.route("/organizer/events/create", methods=["GET", "POST"])
    @role_required("organizer")
    def organizer_create_event():
        form_data = {
            "title": "",
            "description": "",
            "category": "Technical",
            "event_date": "",
            "event_time": "10:00",
            "venue": "",
            "capacity": 100,
        }
        if request.method == "POST":
            cleaned, errors = validate_event_form(request.form)
            form_data = cleaned

            poster_file = request.files.get("poster")
            poster_filename, upload_err = save_poster_upload(poster_file)
            if upload_err:
                errors.append(upload_err)

            if errors:
                if poster_filename:
                    delete_poster_if_custom(poster_filename)
                for err in errors:
                    flash(err, "danger")
                return render_template("organizer/create_event.html", form_data=form_data), 400

            conn = db()
            try:
                conn.execute(
                    """
                    INSERT INTO events (
                        title, description, category, poster, event_date, event_time,
                        venue, capacity, organizer_id, status
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')
                    """,
                    (
                        cleaned["title"],
                        cleaned["description"],
                        cleaned["category"],
                        poster_filename or "",
                        cleaned["event_date"],
                        cleaned["event_time"],
                        cleaned["venue"],
                        cleaned["capacity"],
                        session["user_id"],
                    ),
                )
                conn.commit()
            finally:
                conn.close()

            flash(
                "Event created successfully and submitted for administrator approval!",
                "success",
            )
            return redirect(url_for("organizer_manage_events"))

        return render_template("organizer/create_event.html", form_data=form_data)

    @app.route("/organizer/events")
    @role_required("organizer")
    def organizer_manage_events():
        org_id = session["user_id"]
        conn = db()
        try:
            events_list = conn.execute(
                """
                SELECT e.*,
                       COUNT(CASE WHEN r.status = 'confirmed' THEN 1 END) AS registered_count
                FROM events e
                LEFT JOIN registrations r ON r.event_id = e.id
                WHERE e.organizer_id = ?
                GROUP BY e.id
                ORDER BY e.created_at DESC, e.id DESC
                """,
                (org_id,),
            ).fetchall()
        finally:
            conn.close()

        return render_template("organizer/manage_events.html", events=events_list)

    @app.route("/organizer/events/<int:event_id>/edit", methods=["GET", "POST"])
    @role_required("organizer")
    def organizer_edit_event(event_id):
        conn = db()
        try:
            event = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
            if not event:
                abort(404)
            if event["organizer_id"] != session["user_id"]:
                abort(403)

            if request.method == "POST":
                cleaned, errors = validate_event_form(request.form)
                current_active = conn.execute(
                    "SELECT COUNT(*) FROM registrations WHERE event_id = ? AND status = 'confirmed'",
                    (event_id,),
                ).fetchone()[0]
                if cleaned["capacity"] and cleaned["capacity"] < current_active:
                    errors.append(
                        f"Capacity cannot be lower than current active registrations ({current_active})."
                    )

                poster_filename, upload_err = save_poster_upload(request.files.get("poster"))
                if upload_err:
                    errors.append(upload_err)

                if errors:
                    if poster_filename:
                        delete_poster_if_custom(poster_filename)
                    for err in errors:
                        flash(err, "danger")
                    return render_template(
                        "organizer/edit_event.html",
                        event=event,
                        form_data=cleaned,
                        is_admin_edit=False,
                    ), 400

                final_poster = poster_filename if poster_filename else event["poster"]
                conn.execute(
                    """
                    UPDATE events
                    SET title = ?, description = ?, category = ?, poster = ?,
                        event_date = ?, event_time = ?, venue = ?, capacity = ?
                    WHERE id = ?
                    """,
                    (
                        cleaned["title"],
                        cleaned["description"],
                        cleaned["category"],
                        final_poster,
                        cleaned["event_date"],
                        cleaned["event_time"],
                        cleaned["venue"],
                        cleaned["capacity"],
                        event_id,
                    ),
                )
                conn.commit()
                if poster_filename and event["poster"]:
                    delete_poster_if_custom(event["poster"])
                flash("Event details updated successfully.", "success")
                return redirect(url_for("organizer_manage_events"))

            form_data = dict(event)
        finally:
            conn.close()

        return render_template(
            "organizer/edit_event.html",
            event=event,
            form_data=form_data,
            is_admin_edit=False,
        )

    @app.route("/organizer/events/<int:event_id>/cancel", methods=["POST"])
    @role_required("organizer")
    def organizer_cancel_event(event_id):
        conn = db()
        try:
            event = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
            if not event:
                abort(404)
            if event["organizer_id"] != session["user_id"]:
                abort(403)

            conn.execute("UPDATE events SET status = 'cancelled' WHERE id = ?", (event_id,))
            conn.execute(
                """
                UPDATE tickets SET ticket_status = 'invalid'
                WHERE registration_id IN (SELECT id FROM registrations WHERE event_id = ?)
                """,
                (event_id,),
            )
            conn.commit()
            flash(f"Event '{event['title']}' has been cancelled and issued tickets invalidated.", "info")
        finally:
            conn.close()

        return redirect(url_for("organizer_manage_events"))

    @app.route("/organizer/events/<int:event_id>/delete", methods=["POST"])
    @role_required("organizer")
    def organizer_delete_event(event_id):
        conn = db()
        try:
            event = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
            if not event:
                abort(404)
            if event["organizer_id"] != session["user_id"]:
                abort(403)

            poster = event["poster"]
            conn.execute("DELETE FROM events WHERE id = ?", (event_id,))
            conn.commit()
            delete_poster_if_custom(poster)
            flash(f"Event '{event['title']}' deleted permanently.", "info")
        finally:
            conn.close()

        return redirect(url_for("organizer_manage_events"))

    @app.route("/organizer/participants")
    @role_required("organizer")
    def organizer_participants():
        org_id = session["user_id"]
        event_id_param = request.args.get("event_id", "").strip()
        search = request.args.get("q", "").strip()
        conn = db()
        try:
            my_events = conn.execute(
                "SELECT id, title, event_date, capacity, status FROM events WHERE organizer_id = ? ORDER BY event_date ASC",
                (org_id,),
            ).fetchall()

            selected_event = None
            conditions = ["e.organizer_id = ?"]
            params = [org_id]

            if event_id_param.isdigit():
                eid = int(event_id_param)
                selected_event = conn.execute(
                    "SELECT * FROM events WHERE id = ? AND organizer_id = ?",
                    (eid, org_id),
                ).fetchone()
                if not selected_event:
                    abort(403)
                conditions.append("e.id = ?")
                params.append(eid)

            if search:
                conditions.append("(u.name LIKE ? OR u.email LIKE ? OR t.ticket_code LIKE ?)")
                like = f"%{search}%"
                params.extend([like, like, like])

            participants = conn.execute(
                f"""
                SELECT r.id AS reg_id,
                       r.status AS reg_status,
                       r.registration_date,
                       u.name AS student_name,
                       u.email AS student_email,
                       u.phone AS student_phone,
                       u.department AS student_department,
                       e.id AS event_id,
                       e.title AS event_title,
                       e.event_date,
                       t.ticket_code,
                       t.ticket_status
                FROM registrations r
                JOIN users u ON u.id = r.user_id
                JOIN events e ON e.id = r.event_id
                LEFT JOIN tickets t ON t.id = (
                    SELECT MAX(id) FROM tickets WHERE registration_id = r.id
                )
                WHERE {' AND '.join(conditions)}
                ORDER BY r.registration_date DESC, r.id DESC
                """,
                params,
            ).fetchall()
        finally:
            conn.close()

        return render_template(
            "organizer/participants.html",
            my_events=my_events,
            selected_event=selected_event,
            participants=participants,
            search=search,
        )

    @app.route("/organizer/participants/export")
    @role_required("organizer")
    def organizer_export_participants():
        org_id = session["user_id"]
        event_id_param = request.args.get("event_id", "").strip()
        conditions = ["e.organizer_id = ?"]
        params = [org_id]
        filename = "campus_hub_participants.csv"

        conn = db()
        try:
            if event_id_param.isdigit():
                eid = int(event_id_param)
                ev = conn.execute(
                    "SELECT id, title FROM events WHERE id = ? AND organizer_id = ?",
                    (eid, org_id),
                ).fetchone()
                if not ev:
                    abort(403)
                conditions.append("e.id = ?")
                params.append(eid)
                safe_title = re.sub(r"[^a-zA-Z0-9_-]+", "_", ev["title"]).strip("_")
                filename = f"{safe_title}_participants.csv"

            rows = conn.execute(
                f"""
                SELECT e.title AS event_title,
                       e.event_date,
                       u.name AS student_name,
                       u.email AS student_email,
                       u.phone AS student_phone,
                       u.department AS student_department,
                       r.status AS registration_status,
                       r.registration_date,
                       COALESCE(t.ticket_code, '') AS ticket_code,
                       COALESCE(t.ticket_status, '') AS ticket_status
                FROM registrations r
                JOIN users u ON u.id = r.user_id
                JOIN events e ON e.id = r.event_id
                LEFT JOIN tickets t ON t.id = (
                    SELECT MAX(id) FROM tickets WHERE registration_id = r.id
                )
                WHERE {' AND '.join(conditions)}
                ORDER BY e.title ASC, u.name ASC
                """,
                params,
            ).fetchall()
        finally:
            conn.close()

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(
            [
                "Event",
                "Event Date",
                "Student Name",
                "Email",
                "Phone",
                "Department",
                "Registration Status",
                "Registered At",
                "Ticket Code",
                "Ticket Status",
            ]
        )
        for row in rows:
            writer.writerow(list(row))

        return Response(
            output.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    # ------------------------------------------------------------------
    # ADMIN ROUTES
    # ------------------------------------------------------------------
    @app.route("/admin/dashboard")
    @role_required("admin")
    def admin_dashboard():
        conn = db()
        try:
            stats = {
                "total_users": conn.execute("SELECT COUNT(*) FROM users").fetchone()[0],
                "total_students": conn.execute(
                    "SELECT COUNT(*) FROM users WHERE role = 'student'"
                ).fetchone()[0],
                "total_organizers": conn.execute(
                    "SELECT COUNT(*) FROM users WHERE role = 'organizer'"
                ).fetchone()[0],
                "total_events": conn.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                "total_registrations": conn.execute(
                    "SELECT COUNT(*) FROM registrations WHERE status = 'confirmed'"
                ).fetchone()[0],
                "pending_approvals": conn.execute(
                    "SELECT COUNT(*) FROM events WHERE status = 'pending'"
                ).fetchone()[0],
            }

            pending_events = conn.execute(
                """
                SELECT e.*, u.name AS organizer_name
                FROM events e
                JOIN users u ON u.id = e.organizer_id
                WHERE e.status = 'pending'
                ORDER BY e.created_at ASC
                LIMIT 5
                """
            ).fetchall()

            category_stats = conn.execute(
                """
                SELECT e.category,
                       COUNT(DISTINCT e.id) AS event_count,
                       COUNT(CASE WHEN r.status = 'confirmed' THEN 1 END) AS reg_count
                FROM events e
                LEFT JOIN registrations r ON r.event_id = e.id
                GROUP BY e.category
                ORDER BY event_count DESC
                """
            ).fetchall()

            recent_registrations = conn.execute(
                """
                SELECT r.registration_date,
                       r.status,
                       u.name AS student_name,
                       e.title AS event_title,
                       e.category
                FROM registrations r
                JOIN users u ON u.id = r.user_id
                JOIN events e ON e.id = r.event_id
                ORDER BY r.registration_date DESC, r.id DESC
                LIMIT 6
                """
            ).fetchall()
        finally:
            conn.close()

        return render_template(
            "admin/dashboard.html",
            stats=stats,
            pending_events=pending_events,
            category_stats=category_stats,
            recent_registrations=recent_registrations,
        )

    @app.route("/admin/users")
    @role_required("admin")
    def admin_users():
        role_filter = request.args.get("role", "all").strip()
        search = request.args.get("q", "").strip()

        conditions = ["1=1"]
        params = []
        if role_filter in ("student", "organizer", "admin"):
            conditions.append("u.role = ?")
            params.append(role_filter)
        if search:
            conditions.append("(u.name LIKE ? OR u.email LIKE ? OR u.department LIKE ?)")
            like = f"%{search}%"
            params.extend([like, like, like])

        conn = db()
        try:
            users = conn.execute(
                f"""
                SELECT u.id, u.name, u.email, u.phone, u.department, u.role, u.is_active, u.created_at,
                       (SELECT COUNT(*) FROM registrations r WHERE r.user_id = u.id AND r.status = 'confirmed') AS reg_count,
                       (SELECT COUNT(*) FROM events e WHERE e.organizer_id = u.id) AS event_count
                FROM users u
                WHERE {' AND '.join(conditions)}
                ORDER BY
                    CASE u.role WHEN 'admin' THEN 1 WHEN 'organizer' THEN 2 ELSE 3 END,
                    u.created_at DESC
                """,
                params,
            ).fetchall()
        finally:
            conn.close()

        return render_template(
            "admin/users.html",
            users=users,
            role_filter=role_filter,
            search=search,
        )

    @app.route("/admin/users/create-organizer", methods=["POST"])
    @role_required("admin")
    def admin_create_organizer():
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        department = request.form.get("department", "").strip()
        password = request.form.get("password", "")

        if len(name) < 2 or not EMAIL_REGEX.match(email) or len(password) < 6:
            flash(
                "Please provide a valid name, email address, and password (minimum 6 characters).",
                "danger",
            )
            return redirect(url_for("admin_users"))

        conn = db()
        try:
            conn.execute(
                """
                INSERT INTO users (name, email, password_hash, phone, department, role, is_active)
                VALUES (?, ?, ?, ?, ?, 'organizer', 1)
                """,
                (name, email, generate_password_hash(password), phone, department),
            )
            conn.commit()
            flash(f"Organizer account created for {name}.", "success")
        except sqlite3.IntegrityError:
            flash("An account with that email address already exists.", "danger")
        finally:
            conn.close()

        return redirect(url_for("admin_users", role="organizer"))

    @app.route("/admin/users/<int:user_id>/toggle", methods=["POST"])
    @role_required("admin")
    def admin_toggle_user(user_id):
        if user_id == session["user_id"]:
            flash("You cannot deactivate your own administrator account.", "warning")
            return redirect(url_for("admin_users"))

        conn = db()
        try:
            user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if not user:
                abort(404)
            new_state = 0 if user["is_active"] else 1
            conn.execute("UPDATE users SET is_active = ? WHERE id = ?", (new_state, user_id))
            conn.commit()
            state_label = "activated" if new_state else "deactivated"
            flash(f"User '{user['name']}' has been {state_label}.", "info")
        finally:
            conn.close()

        return redirect(request.referrer or url_for("admin_users"))

    @app.route("/admin/users/<int:user_id>/delete", methods=["POST"])
    @role_required("admin")
    def admin_delete_user(user_id):
        if user_id == session["user_id"]:
            flash("You cannot delete your own administrator account.", "warning")
            return redirect(url_for("admin_users"))

        conn = db()
        try:
            user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if not user:
                abort(404)
            if user["role"] == "admin":
                flash("Administrator accounts cannot be deleted from this panel.", "warning")
                return redirect(url_for("admin_users"))
            conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            conn.commit()
            flash(f"Account '{user['name']}' deleted successfully.", "info")
        finally:
            conn.close()

        return redirect(url_for("admin_users"))

    @app.route("/admin/events")
    @role_required("admin")
    def admin_events():
        status_filter = request.args.get("status", "all").strip()
        search = request.args.get("q", "").strip()

        conditions = ["1=1"]
        params = []
        if status_filter in ("pending", "approved", "rejected", "cancelled"):
            conditions.append("e.status = ?")
            params.append(status_filter)
        if search:
            conditions.append("(e.title LIKE ? OR u.name LIKE ? OR e.category LIKE ?)")
            like = f"%{search}%"
            params.extend([like, like, like])

        conn = db()
        try:
            events_list = conn.execute(
                f"""
                SELECT e.*,
                       u.name AS organizer_name,
                       u.email AS organizer_email,
                       COUNT(CASE WHEN r.status = 'confirmed' THEN 1 END) AS registered_count
                FROM events e
                JOIN users u ON u.id = e.organizer_id
                LEFT JOIN registrations r ON r.event_id = e.id
                WHERE {' AND '.join(conditions)}
                GROUP BY e.id
                ORDER BY
                    CASE e.status WHEN 'pending' THEN 1 WHEN 'approved' THEN 2 WHEN 'rejected' THEN 3 ELSE 4 END,
                    e.event_date ASC
                """,
                params,
            ).fetchall()
        finally:
            conn.close()

        return render_template(
            "admin/events.html",
            events=events_list,
            status_filter=status_filter,
            search=search,
        )

    @app.route("/admin/approvals")
    @role_required("admin")
    def admin_approvals():
        conn = db()
        try:
            pending_events = conn.execute(
                """
                SELECT e.*,
                       u.name AS organizer_name,
                       u.email AS organizer_email,
                       u.department AS organizer_department
                FROM events e
                JOIN users u ON u.id = e.organizer_id
                WHERE e.status = 'pending'
                ORDER BY e.created_at ASC
                """
            ).fetchall()
        finally:
            conn.close()

        return render_template("admin/approvals.html", events=pending_events)

    @app.route("/admin/events/<int:event_id>/status", methods=["POST"])
    @role_required("admin")
    def admin_update_event_status(event_id):
        new_status = request.form.get("status", "").strip()
        if new_status not in ("approved", "rejected", "cancelled", "pending"):
            flash("Invalid event status requested.", "danger")
            return redirect(request.referrer or url_for("admin_events"))

        conn = db()
        try:
            event = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
            if not event:
                abort(404)
            conn.execute("UPDATE events SET status = ? WHERE id = ?", (new_status, event_id))
            if new_status in ("cancelled", "rejected"):
                conn.execute(
                    """
                    UPDATE tickets SET ticket_status = 'invalid'
                    WHERE registration_id IN (SELECT id FROM registrations WHERE event_id = ?)
                    """,
                    (event_id,),
                )
            conn.commit()
            flash(f"Event '{event['title']}' status updated to {new_status.title()}.", "success")
        finally:
            conn.close()

        return redirect(request.referrer or url_for("admin_events"))

    @app.route("/admin/events/<int:event_id>/edit", methods=["GET", "POST"])
    @role_required("admin")
    def admin_edit_event(event_id):
        conn = db()
        try:
            event = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
            if not event:
                abort(404)

            if request.method == "POST":
                cleaned, errors = validate_event_form(request.form)
                current_active = conn.execute(
                    "SELECT COUNT(*) FROM registrations WHERE event_id = ? AND status = 'confirmed'",
                    (event_id,),
                ).fetchone()[0]
                if cleaned["capacity"] and cleaned["capacity"] < current_active:
                    errors.append(
                        f"Capacity cannot be lower than current active registrations ({current_active})."
                    )

                poster_filename, upload_err = save_poster_upload(request.files.get("poster"))
                if upload_err:
                    errors.append(upload_err)

                if errors:
                    if poster_filename:
                        delete_poster_if_custom(poster_filename)
                    for err in errors:
                        flash(err, "danger")
                    return render_template(
                        "organizer/edit_event.html",
                        event=event,
                        form_data=cleaned,
                        is_admin_edit=True,
                    ), 400

                final_poster = poster_filename if poster_filename else event["poster"]
                conn.execute(
                    """
                    UPDATE events
                    SET title = ?, description = ?, category = ?, poster = ?,
                        event_date = ?, event_time = ?, venue = ?, capacity = ?
                    WHERE id = ?
                    """,
                    (
                        cleaned["title"],
                        cleaned["description"],
                        cleaned["category"],
                        final_poster,
                        cleaned["event_date"],
                        cleaned["event_time"],
                        cleaned["venue"],
                        cleaned["capacity"],
                        event_id,
                    ),
                )
                conn.commit()
                if poster_filename and event["poster"]:
                    delete_poster_if_custom(event["poster"])
                flash("Event updated successfully by administrator.", "success")
                return redirect(url_for("admin_events"))

            form_data = dict(event)
        finally:
            conn.close()

        return render_template(
            "organizer/edit_event.html",
            event=event,
            form_data=form_data,
            is_admin_edit=True,
        )

    @app.route("/admin/events/<int:event_id>/delete", methods=["POST"])
    @role_required("admin")
    def admin_delete_event(event_id):
        conn = db()
        try:
            event = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
            if not event:
                abort(404)
            poster = event["poster"]
            conn.execute("DELETE FROM events WHERE id = ?", (event_id,))
            conn.commit()
            delete_poster_if_custom(poster)
            flash(f"Event '{event['title']}' has been deleted.", "info")
        finally:
            conn.close()

        return redirect(url_for("admin_events"))

    # ------------------------------------------------------------------
    # ERROR HANDLERS
    # ------------------------------------------------------------------
    @app.errorhandler(403)
    def forbidden(_error):
        return render_template("errors/403.html"), 403

    @app.errorhandler(404)
    def not_found(_error):
        return render_template("errors/404.html"), 404

    @app.errorhandler(413)
    def file_too_large(_error):
        flash(f"Uploaded file is too large. Maximum allowed size is {MAX_UPLOAD_MB} MB.", "danger")
        return redirect(request.referrer or url_for("index"))

    @app.errorhandler(500)
    def server_error(_error):
        return render_template("errors/500.html"), 500

    return app


app = create_app()

if __name__ == "__main__":
    print("=" * 60)
    print(" Campus Event Registration & Ticketing Hub")
    print(" Running at: http://127.0.0.1:5000")
    print("=" * 60)
    app.run(debug=True, host="127.0.0.1", port=5000)
