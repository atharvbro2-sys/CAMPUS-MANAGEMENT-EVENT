# Campus Event Registration & Ticketing Hub

A full-stack web application built as an undergraduate **B.Tech Computer Science & Engineering** mini-project for **Internet and Web Technology (IWT)**.

Campus Event Hub replaces scattered Google Forms, WhatsApp forwards, and manual attendance sheets with one centralized platform where students discover campus events, register with real-time seat tracking, and receive unique printable digital tickets.

---

## Problem Statement

Traditional college event management relies on disconnected tools, causing:
- No centralized portal for discovering upcoming events.
- Duplicate registrations and manual participant tracking errors.
- Absence of automated, verifiable digital ticket generation.
- Difficulty enforcing maximum hall or laboratory capacities.
- Extra overhead for organizers coordinating lists and admins approving events.

## Objectives

1. Provide a clean, responsive portal for event discovery, search, and category filtering.
2. Implement secure authentication and role-based dashboards for **Students**, **Organizers**, and **Administrators**.
3. Prevent duplicate registrations and capacity overbooking using SQLite constraints and atomic transactions.
4. Generate unique digital entry tickets (`CEH-YYYY-XXXXXXXX`) that automatically invalidate on cancellation.
5. Support event CRUD with validated poster uploads, admin approval workflows, and CSV participant export.

---

## Technology Stack

| Layer | Technology |
|---|---|
| **Frontend** | HTML5, CSS3 (custom responsive design system), Vanilla JavaScript, inline SVG icons |
| **Backend** | Python 3.12, Flask 3.1.3 |
| **Templates** | Jinja2 3.1.6 |
| **Database** | SQLite (with foreign keys, `UNIQUE` constraints, and `BEGIN IMMEDIATE` transactions) |
| **Security & Media** | Werkzeug 3.1.8 (salted password hashing), Pillow 12.2.0 (image upload verification), session CSRF tokens |

---

## Key Features

### Public Pages
- **Homepage** (`/`): Hero banner, featured upcoming events, category browsing, platform highlights, live database statistics, and footer.
- **Explore Events** (`/events`): Live search by name/venue/description, category filter pills, timeframe & sorting controls.
- **Event Details** (`/events/<id>`): Full event description, poster, schedule, organizer info, live seat availability bar, and registration action.
- **About** (`/about`): Project overview, problem statement, solution architecture, and technology stack.
- **Login & Student Signup** (`/login`, `/signup`): Secure authentication with role-based redirect and password visibility toggles.

### Student Portal
- **Dashboard** (`/student/dashboard`): Registration summary cards, recent registrations table, and upcoming event recommendations.
- **My Digital Tickets** (`/student/tickets`): Styled printable digital tickets with unique Ticket ID, deterministic SVG verification code, copy ID button, and Valid/Invalid filtering.
- **My Registrations** (`/student/registrations`): Complete history of confirmed and cancelled registrations with one-click cancellation.
- **Profile** (`/student/profile`): Update name, phone, department, and change password securely.

### Organizer Portal
- **Dashboard** (`/organizer/dashboard`): Total events, registrations, upcoming approved events, pending approvals, and capacity fill-rate bars.
- **Create Event** (`/organizer/events/create`): Full event creation form with validated poster upload (PNG/JPG/JPEG/WEBP, max 5 MB, live preview).
- **Manage Events** (`/organizer/events`): Edit, cancel, or delete events owned exclusively by the logged-in organizer.
- **Registered Participants** (`/organizer/participants`): Filter by event, search by student or ticket code, and export participant lists as **CSV**.

### Admin Portal
- **Dashboard** (`/admin/dashboard`): Platform KPIs (users, students, organizers, events, active registrations, pending approvals), category distribution, and recent activity.
- **Event Approval Queue** (`/admin/approvals`): Dedicated review panel to approve or reject pending events.
- **Manage Events** (`/admin/events`): Filter by status and approve, reject, edit, cancel, or delete any event.
- **Manage Users** (`/admin/users`): View/search all accounts, create new organizer accounts, activate/deactivate accounts, and remove non-admin users.

---

## Project Folder Structure

```text
Campus_Event_Hub/
├── app.py                  # Main Flask application, routes, RBAC, CSRF, ticketing
├── database.py             # SQLite schema initialization & sample seed data
├── requirements.txt        # Python dependencies
├── README.md               # Project documentation
├── database.db             # SQLite database (auto-initialized)
├── instance/
│   └── .secret_key         # Auto-generated Flask session secret key (ignored from git)
├── templates/
│   ├── base.html           # Public layout template
│   ├── dashboard_base.html # Sidebar layout for Student/Organizer/Admin portals
│   ├── index.html          # Homepage
│   ├── login.html          # Login page
│   ├── signup.html         # Student signup page
│   ├── events.html         # Events listing with search & filters
│   ├── event_details.html  # Single event details & registration
│   ├── about.html          # About page
│   ├── errors/             # Custom 403, 404, 500 pages
│   ├── student/            # Student dashboard, tickets, registrations, profile
│   ├── organizer/          # Organizer dashboard, create/edit/manage events, participants
│   └── admin/              # Admin dashboard, users, events, approvals
├── static/
│   ├── css/style.css       # Custom responsive design system (#172554 / #6366F1)
│   ├── js/script.js        # Interactivity, previews, confirmations, printing
│   └── images/event_posters/ # Generated & uploaded event poster images
└── tests/
    └── test_app.py         # Automated end-to-end verification suite
```

---

## Database Schema

Four normalized SQLite tables with `PRAGMA foreign_keys = ON`:

1. **`users`**: `id`, `name`, `email` (UNIQUE), `password_hash`, `phone`, `department`, `role` (`student` / `organizer` / `admin`), `is_active`, `created_at`
2. **`events`**: `id`, `title`, `description`, `category`, `poster`, `event_date`, `event_time`, `venue`, `capacity`, `organizer_id` (FK → `users.id`), `status` (`pending` / `approved` / `rejected` / `cancelled`), `created_at`
3. **`registrations`**: `id`, `user_id` (FK → `users.id`), `event_id` (FK → `events.id`), `registration_date`, `status` (`confirmed` / `cancelled`), **`UNIQUE(user_id, event_id)`**
4. **`tickets`**: `id`, `registration_id` (FK → `registrations.id`), `ticket_code` (UNIQUE), `ticket_status` (`valid` / `invalid`), `generated_at`

---

## Windows Development Setup (PowerShell)

### 1. Check / Install Python
- Verify Python installation in PowerShell:
  ```powershell
  python --version
  ```
- If Python is missing, download **Python 3.12** from https://www.python.org/downloads/windows/.
- During installation, check **"Add Python to PATH"** before clicking Install Now.
- Restart PowerShell and confirm `python --version` and `python -m pip --version`.

> **Note for this machine:** Python 3.12.6 is installed at `C:\Users\admin\AppData\Local\Programs\Python\Python312\python.exe`, and a pre-configured virtual environment already exists inside `Campus_Event_Hub\venv`.

### 2. VS Code Setup
1. Open VS Code and install the official **Python** extension (`ms-python.python`).
2. Open the `Campus_Event_Hub` folder in VS Code.
3. Press `Ctrl+Shift+P` → **Python: Select Interpreter** → choose `.\venv\Scripts\python.exe`.

### 3. Virtual Environment & Dependencies
From inside `Campus_Event_Hub`:

```powershell
# (Only needed if setting up on a new computer)
python -m venv venv

# Activate the virtual environment
.\venv\Scripts\Activate.ps1

# Install dependencies
python -m pip install -r requirements.txt
```

*(If PowerShell blocks script activation, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, or run commands directly using `.\venv\Scripts\python.exe`.)*

### 4. Initialize Database & Run the Application
```powershell
python database.py
python app.py
```

Open your browser and visit: **http://127.0.0.1:5000**

### 5. Run Automated Tests
```powershell
python tests\test_app.py
```

---

## Demo Login Credentials

> **Security Note:** Public admin registration is intentionally disabled. These seeded accounts are strictly for academic demonstration and evaluation.

| Role | Email | Password |
|---|---|---|
| **Admin** | `admin@campushub.edu` | `Admin@2026` |
| **Organizer (Tech Club)** | `organizer.tech@campushub.edu` | `Organizer@2026` |
| **Organizer (Cultural & Sports)** | `organizer.culture@campushub.edu` | `Organizer@2026` |
| **Student** | *Register freely via `/signup`* | *Chosen by student* |

---

## Sample Events Included

1. **CodeFest 2026** — Technical (Approved, Auditorium Block A, 120 seats)
2. **Annual Cultural Fest** — Cultural (Approved, Open Air Amphitheatre, 300 seats)
3. **Web Development Workshop** — Workshop (Approved, Computer Science Lab 3, 60 seats)
4. **Inter-College Cricket Tournament** — Sports (Approved, Main University Cricket Ground, 150 seats)
5. **Tech Innovation Hackathon** — Technical (Approved, Innovation & Incubation Center, 100 seats)
6. **AI & Cloud Architecture Seminar** — Seminar (Pending Approval — ready for Admin review demo)

*(All sample event dates are dynamically seeded relative to today so they always appear as upcoming events.)*

---

## Security Highlights

- Salted password hashing via Werkzeug (`generate_password_hash` / `check_password_hash`).
- Session-based authentication with `HttpOnly` and `SameSite=Lax` cookies.
- Server-side CSRF token validation on all `POST` requests.
- Role-based access control (`@role_required`) blocking unauthorized dashboard access with `403 Forbidden`.
- Strict ownership checks preventing organizers from editing, cancelling, or deleting another organizer's events.
- Parameterized SQL queries everywhere (protection against SQL injection).
- Safe image upload handling (extension whitelist, 5 MB limit, Pillow integrity check, UUID filenames).
- Atomic `BEGIN IMMEDIATE` SQLite transaction preventing race-condition overbooking.

---

## Limitations & Future Scope

**Current Limitations:**
- Uses local SQLite storage and Flask's built-in development server (best suited for demos and small-to-medium campus deployments).
- Digital ticket verification grid is generated deterministically offline without a camera-based QR scanner app.
- No live SMTP email notifications or online payment gateway integration (all sample campus events are free).

**Future Scope:**
- Real scannable QR code generation and mobile check-in scanner for event gates.
- Automated email/SMS ticket delivery and event reminders.
- Paid event ticketing with payment gateway integration.
- Certificate generation for attendees after event completion.
- Migration to PostgreSQL with Gunicorn/Nginx for production hosting.
