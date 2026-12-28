"""
database.py - SQLite database schema, connection helper, and seed initialization
for Campus Event Registration & Ticketing Hub.
"""

import os
import sqlite3
from datetime import date, timedelta
from werkzeug.security import generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "database.db")


def get_db_connection(db_path=None):
    """
    Create and return a SQLite connection with dictionary-like row access
    and foreign key enforcement enabled.
    """
    target_path = db_path or DEFAULT_DB_PATH
    conn = sqlite3.connect(target_path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path=None):
    """
    Create database tables with proper constraints and foreign keys,
    then seed default accounts and sample upcoming events if missing.
    Safe to run multiple times (idempotent).
    """
    conn = get_db_connection(db_path)
    try:
        cursor = conn.cursor()

        # 1. USERS TABLE
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                phone TEXT DEFAULT '',
                department TEXT DEFAULT '',
                role TEXT NOT NULL CHECK(role IN ('student', 'organizer', 'admin')) DEFAULT 'student',
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """
        )

        # 2. EVENTS TABLE
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                category TEXT NOT NULL CHECK(category IN ('Technical', 'Cultural', 'Workshop', 'Sports', 'Seminar', 'Other')),
                poster TEXT DEFAULT '',
                event_date TEXT NOT NULL,
                event_time TEXT NOT NULL,
                venue TEXT NOT NULL,
                capacity INTEGER NOT NULL CHECK(capacity > 0),
                organizer_id INTEGER NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('pending', 'approved', 'rejected', 'cancelled')) DEFAULT 'pending',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (organizer_id) REFERENCES users(id) ON DELETE CASCADE
            );
            """
        )

        # 3. REGISTRATIONS TABLE
        # UNIQUE(user_id, event_id) prevents duplicate registration rows at the database level.
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS registrations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                event_id INTEGER NOT NULL,
                registration_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                status TEXT NOT NULL CHECK(status IN ('confirmed', 'cancelled')) DEFAULT 'confirmed',
                UNIQUE(user_id, event_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (event_id) REFERENCES events(id) ON DELETE CASCADE
            );
            """
        )

        # 4. TICKETS TABLE
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS tickets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                registration_id INTEGER NOT NULL,
                ticket_code TEXT UNIQUE NOT NULL,
                ticket_status TEXT NOT NULL CHECK(ticket_status IN ('valid', 'invalid')) DEFAULT 'valid',
                generated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (registration_id) REFERENCES registrations(id) ON DELETE CASCADE
            );
            """
        )

        # Helpful indexes for search and dashboard queries
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_events_status_date ON events(status, event_date);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_events_category ON events(category);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_events_organizer ON events(organizer_id);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_registrations_event ON registrations(event_id, status);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_registrations_user ON registrations(user_id, status);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_tickets_registration ON tickets(registration_id);")

        conn.commit()
        seed_default_data(conn)
    finally:
        conn.close()


def seed_default_data(conn):
    """
    Seed a secure default admin account, demo organizer accounts,
    and realistic upcoming campus events. Never seeds personal student data.
    """
    cursor = conn.cursor()

    # Default Admin account (not exposed via public signup)
    admin_email = "admin@campushub.edu"
    cursor.execute("SELECT id FROM users WHERE email = ?", (admin_email,))
    if cursor.fetchone() is None:
        cursor.execute(
            """
            INSERT INTO users (name, email, password_hash, phone, department, role, is_active)
            VALUES (?, ?, ?, ?, ?, 'admin', 1)
            """,
            (
                "Campus Hub Admin",
                admin_email,
                generate_password_hash("Admin@2026"),
                "0000000000",
                "Administration",
            ),
        )

    # Demo Organizer 1: Technical Club
    tech_org_email = "organizer.tech@campushub.edu"
    cursor.execute("SELECT id FROM users WHERE email = ?", (tech_org_email,))
    tech_org = cursor.fetchone()
    if tech_org is None:
        cursor.execute(
            """
            INSERT INTO users (name, email, password_hash, phone, department, role, is_active)
            VALUES (?, ?, ?, ?, ?, 'organizer', 1)
            """,
            (
                "Tech Club Coordinator",
                tech_org_email,
                generate_password_hash("Organizer@2026"),
                "9000000001",
                "Computer Science & Engineering",
            ),
        )
        tech_org_id = cursor.lastrowid
    else:
        tech_org_id = tech_org["id"]

    # Demo Organizer 2: Cultural & Sports Committee
    culture_org_email = "organizer.culture@campushub.edu"
    cursor.execute("SELECT id FROM users WHERE email = ?", (culture_org_email,))
    culture_org = cursor.fetchone()
    if culture_org is None:
        cursor.execute(
            """
            INSERT INTO users (name, email, password_hash, phone, department, role, is_active)
            VALUES (?, ?, ?, ?, ?, 'organizer', 1)
            """,
            (
                "Cultural & Sports Committee",
                culture_org_email,
                generate_password_hash("Organizer@2026"),
                "9000000002",
                "Student Affairs",
            ),
        )
        culture_org_id = cursor.lastrowid
    else:
        culture_org_id = culture_org["id"]

    # Seed sample events only when events table is empty
    cursor.execute("SELECT COUNT(*) AS count FROM events")
    if cursor.fetchone()["count"] == 0:
        today = date.today()
        sample_events = [
            (
                "CodeFest 2026",
                (
                    "Put your algorithmic thinking and problem-solving speed to the test in our "
                    "flagship inter-branch competitive programming contest. Participants will tackle "
                    "five progressive coding challenges covering data structures, dynamic programming, "
                    "and graph algorithms across three intense hours.\n\n"
                    "Top performers receive certificates of excellence, campus trophies, and fast-track "
                    "entry into the regional programming finals. Laptops with C++, Java, or Python "
                    "compilers are permitted; internet access is restricted to the judge portal."
                ),
                "Technical",
                "codefest.png",
                (today + timedelta(days=10)).isoformat(),
                "09:30",
                "Auditorium Block A",
                120,
                tech_org_id,
                "approved",
            ),
            (
                "Annual Cultural Fest",
                (
                    "Celebrate creativity, music, dance, theatre, and campus talent at our biggest "
                    "cultural gathering of the academic year. Enjoy classical and western band "
                    "performances, solo and group dance showcases, street plays, and an open-air "
                    "finale concert under the evening lights.\n\n"
                    "Food stalls and art exhibition booths curated by student clubs will remain open "
                    "throughout the evening. Present your digital ticket at Gate 2 for seamless entry."
                ),
                "Cultural",
                "cultural_fest.png",
                (today + timedelta(days=18)).isoformat(),
                "16:00",
                "Open Air Amphitheatre",
                300,
                culture_org_id,
                "approved",
            ),
            (
                "Web Development Workshop",
                (
                    "A hands-on full-stack bootcamp designed for B.Tech students eager to build and "
                    "deploy real-world web applications. Learn semantic HTML5, responsive CSS3 layouts, "
                    "interactive JavaScript DOM patterns, Flask routing, Jinja2 templating, and SQLite "
                    "database integration from scratch.\n\n"
                    "By the end of the session, every attendee will have built a functional mini web "
                    "app ready for their GitHub portfolio. Bring your laptop and power adapter."
                ),
                "Workshop",
                "web_workshop.png",
                (today + timedelta(days=14)).isoformat(),
                "10:00",
                "Computer Science Lab 3",
                60,
                tech_org_id,
                "approved",
            ),
            (
                "Inter-College Cricket Tournament",
                (
                    "Cheer for your department or step onto the pitch in this thrilling T20 knock-out "
                    "tournament featuring college teams from across the city. Matches follow standard "
                    "university cricket rules with qualified umpires, live scoreboard updates, and "
                    "evening floodlight semi-finals.\n\n"
                    "Spectators and student supporters can reserve their free stadium pass here to "
                    "guarantee seating in the main pavilion."
                ),
                "Sports",
                "cricket_tournament.png",
                (today + timedelta(days=25)).isoformat(),
                "14:00",
                "Main University Cricket Ground",
                150,
                culture_org_id,
                "approved",
            ),
            (
                "Tech Innovation Hackathon",
                (
                    "Collaborate in teams of 2 to 4 over a 24-hour sprint to design prototypes that "
                    "solve real campus and community challenges. Mentors from industry and faculty "
                    "will guide teams across software engineering, UI/UX design, IoT, and AI tracks.\n\n"
                    "Meals, refreshments, Wi-Fi, and dedicated workspace tables are provided for all "
                    "registered participants. Final project demos will be judged live on Day 2."
                ),
                "Technical",
                "hackathon.png",
                (today + timedelta(days=32)).isoformat(),
                "09:00",
                "Innovation & Incubation Center",
                100,
                tech_org_id,
                "approved",
            ),
            (
                "AI & Cloud Architecture Seminar",
                (
                    "An expert talk covering practical cloud-native architecture, containerized "
                    "microservices, and modern generative AI deployment patterns for undergraduate "
                    "engineers. Includes a live architecture walkthrough and open Q&A session "
                    "focused on internship readiness and capstone project design."
                ),
                "Seminar",
                "ai_seminar.png",
                (today + timedelta(days=28)).isoformat(),
                "11:00",
                "Seminar Hall B",
                80,
                tech_org_id,
                "pending",
            ),
        ]

        cursor.executemany(
            """
            INSERT INTO events (
                title, description, category, poster, event_date, event_time,
                venue, capacity, organizer_id, status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            sample_events,
        )

    conn.commit()


if __name__ == "__main__":
    init_db()
    print(f"Database initialized successfully at: {DEFAULT_DB_PATH}")
