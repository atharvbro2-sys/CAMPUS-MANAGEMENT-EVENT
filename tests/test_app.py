"""
tests/test_app.py - Automated end-to-end test suite verifying all 20 required
functional, authorization, and security scenarios for Campus Event Hub.
Uses an isolated temporary SQLite database so the live database.db is untouched.
"""

import io
import os
import re
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, timedelta

from PIL import Image

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from app import create_app  # noqa: E402


def extract_csrf(html_text):
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html_text)
    if not match:
        raise AssertionError("CSRF token input not found in response HTML")
    return match.group(1)


def make_test_png():
    buf = io.BytesIO()
    Image.new("RGB", (64, 36), (99, 102, 241)).save(buf, format="PNG")
    buf.seek(0)
    return buf


class CampusEventHubTests(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp_dir.name, "test_campus.db")
        self.app = create_app(db_path=self.db_path)
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp_dir.cleanup()

    def _get_csrf(self, path="/login"):
        resp = self.client.get(path)
        self.assertEqual(resp.status_code, 200)
        return extract_csrf(resp.get_data(as_text=True))

    def _signup(self, name, email, password="Password123", phone="9876543210", dept="CSE"):
        token = self._get_csrf("/signup")
        return self.client.post(
            "/signup",
            data={
                "csrf_token": token,
                "name": name,
                "email": email,
                "phone": phone,
                "department": dept,
                "password": password,
                "confirm_password": password,
            },
            follow_redirects=True,
        )

    def _login(self, email, password):
        token = self._get_csrf("/login")
        return self.client.post(
            "/login",
            data={"csrf_token": token, "email": email, "password": password},
            follow_redirects=True,
        )

    def _logout(self):
        token = self._get_csrf("/")
        return self.client.post(
            "/logout",
            data={"csrf_token": token},
            follow_redirects=True,
        )

    def _query(self, sql, params=()):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    def _execute(self, sql, params=()):
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def test_01_public_pages_and_links(self):
        for route in ["/", "/about", "/events", "/login", "/signup"]:
            r = self.client.get(route)
            self.assertEqual(r.status_code, 200, f"Route {route} failed")

        home_html = self.client.get("/").get_data(as_text=True)
        self.assertIn("Discover. Register. Experience Campus Life.", home_html)
        self.assertIn("CodeFest 2026", home_html)
        self.assertIn("Annual Cultural Fest", home_html)

    def test_02_signup_duplicate_email_login_logout(self):
        # 1. Student signup works
        r = self._signup("Test Student", "student1@example.edu")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Account created successfully", r.get_data(as_text=True))

        # 2. Duplicate email is rejected
        token = self._get_csrf("/signup")
        r_dup = self.client.post(
            "/signup",
            data={
                "csrf_token": token,
                "name": "Duplicate User",
                "email": "student1@example.edu",
                "password": "Password123",
                "confirm_password": "Password123",
            },
            follow_redirects=False,
        )
        self.assertEqual(r_dup.status_code, 409)
        self.assertIn("already exists", r_dup.get_data(as_text=True))

        # 4. Invalid login is rejected
        token = self._get_csrf("/login")
        r_bad = self.client.post(
            "/login",
            data={
                "csrf_token": token,
                "email": "student1@example.edu",
                "password": "WrongPassword",
            },
            follow_redirects=False,
        )
        self.assertEqual(r_bad.status_code, 401)
        self.assertIn("Invalid email address or password", r_bad.get_data(as_text=True))

        # 3. Valid login works
        r_ok = self._login("student1@example.edu", "Password123")
        self.assertEqual(r_ok.status_code, 200)
        self.assertIn("Welcome back, Test Student!", r_ok.get_data(as_text=True))

        # Verify password is hashed in DB (never plaintext)
        user_row = self._query("SELECT password_hash, role FROM users WHERE email = ?", ("student1@example.edu",))[0]
        self.assertNotEqual(user_row["password_hash"], "Password123")
        self.assertEqual(user_row["role"], "student")

        # 5. Logout works
        r_out = self._logout()
        self.assertEqual(r_out.status_code, 200)
        self.assertIn("logged out safely", r_out.get_data(as_text=True))
        # Protected route redirects to login
        r_dash = self.client.get("/student/dashboard", follow_redirects=False)
        self.assertEqual(r_dash.status_code, 302)
        self.assertIn("/login", r_dash.headers["Location"])

    def test_03_events_search_filter_and_details(self):
        # 6. Events displayed correctly (5 approved, 1 pending hidden)
        r_all = self.client.get("/events")
        html = r_all.get_data(as_text=True)
        self.assertIn("CodeFest 2026", html)
        self.assertIn("Inter-College Cricket Tournament", html)
        self.assertNotIn("AI &amp; Cloud Architecture Seminar", html)

        # 7. Event search & category filter work
        r_search = self.client.get("/events?q=Cricket")
        s_html = r_search.get_data(as_text=True)
        self.assertIn("Inter-College Cricket Tournament", s_html)
        self.assertNotIn("CodeFest 2026", s_html)

        r_cat = self.client.get("/events?category=Workshop")
        c_html = r_cat.get_data(as_text=True)
        self.assertIn("Web Development Workshop", c_html)
        self.assertNotIn("Annual Cultural Fest", c_html)

    def test_04_registration_duplicate_capacity_ticket_cancel(self):
        # Create a second student to test capacity=1 block
        self._signup("Student One", "s1@example.edu")
        self._signup("Student Two", "s2@example.edu")

        event = self._query("SELECT id FROM events WHERE title = 'CodeFest 2026'")[0]
        event_id = event["id"]
        # Restrict capacity to 1 for capacity check
        self._execute("UPDATE events SET capacity = 1 WHERE id = ?", (event_id,))

        # 8. Student One registers successfully
        self._login("s1@example.edu", "Password123")
        token = self._get_csrf(f"/events/{event_id}")
        r_reg = self.client.post(
            f"/events/{event_id}/register",
            data={"csrf_token": token},
            follow_redirects=True,
        )
        html = r_reg.get_data(as_text=True)
        self.assertEqual(r_reg.status_code, 200)
        self.assertIn("Registration confirmed!", html)

        # 11 & 12. Ticket is generated & visible in student dashboard/tickets
        ticket_rows = self._query("SELECT * FROM tickets")
        self.assertEqual(len(ticket_rows), 1)
        ticket_code = ticket_rows[0]["ticket_code"]
        self.assertTrue(ticket_code.startswith("CEH-"))
        self.assertEqual(ticket_rows[0]["ticket_status"], "valid")
        self.assertIn(ticket_code, html)

        dash_html = self.client.get("/student/dashboard").get_data(as_text=True)
        self.assertIn(ticket_code, dash_html)

        # 9. Duplicate registration prevented
        token = self._get_csrf(f"/events/{event_id}")
        r_dup = self.client.post(
            f"/events/{event_id}/register",
            data={"csrf_token": token},
            follow_redirects=True,
        )
        self.assertIn("already registered", r_dup.get_data(as_text=True))
        self.assertEqual(len(self._query("SELECT * FROM tickets")), 1)

        # 10. Capacity full blocks Student Two
        self._logout()
        self._login("s2@example.edu", "Password123")
        token = self._get_csrf(f"/events/{event_id}")
        r_full = self.client.post(
            f"/events/{event_id}/register",
            data={"csrf_token": token},
            follow_redirects=True,
        )
        self.assertIn("maximum capacity", r_full.get_data(as_text=True))
        self.assertEqual(len(self._query("SELECT * FROM registrations WHERE status = 'confirmed'")), 1)

        # 13 & 14. Student One cancels -> registration cancelled & ticket invalid & seat freed
        self._logout()
        self._login("s1@example.edu", "Password123")
        reg_id = self._query("SELECT id FROM registrations")[0]["id"]
        token = self._get_csrf("/student/registrations")
        r_cancel = self.client.post(
            f"/student/registrations/{reg_id}/cancel",
            data={"csrf_token": token},
            follow_redirects=True,
        )
        self.assertIn("ticket is now invalid", r_cancel.get_data(as_text=True))

        updated_reg = self._query("SELECT status FROM registrations WHERE id = ?", (reg_id,))[0]
        updated_tkt = self._query("SELECT ticket_status FROM tickets WHERE registration_id = ?", (reg_id,))[0]
        self.assertEqual(updated_reg["status"], "cancelled")
        self.assertEqual(updated_tkt["ticket_status"], "invalid")

        # Now Student Two CAN register because the seat was freed!
        self._logout()
        self._login("s2@example.edu", "Password123")
        token = self._get_csrf(f"/events/{event_id}")
        r_freed = self.client.post(
            f"/events/{event_id}/register",
            data={"csrf_token": token},
            follow_redirects=True,
        )
        self.assertIn("Registration confirmed!", r_freed.get_data(as_text=True))

    def test_05_student_profile_update_and_rbac(self):
        self._signup("Profile Student", "prof@example.edu")
        self._login("prof@example.edu", "Password123")

        token = self._get_csrf("/student/profile")
        r_upd = self.client.post(
            "/student/profile",
            data={
                "csrf_token": token,
                "action": "profile",
                "name": "Updated Student Name",
                "phone": "9998887776",
                "department": "IT",
            },
            follow_redirects=True,
        )
        self.assertIn("Profile updated successfully", r_upd.get_data(as_text=True))
        row = self._query("SELECT name, department FROM users WHERE email = ?", ("prof@example.edu",))[0]
        self.assertEqual(row["name"], "Updated Student Name")
        self.assertEqual(row["department"], "IT")

        # 19. Student CANNOT access admin or organizer pages
        self.assertEqual(self.client.get("/admin/dashboard").status_code, 403)
        self.assertEqual(self.client.get("/admin/users").status_code, 403)
        self.assertEqual(self.client.get("/admin/events").status_code, 403)
        self.assertEqual(self.client.get("/organizer/dashboard").status_code, 403)

    def test_06_organizer_crud_ownership_and_csv_export(self):
        self._login("organizer.tech@campushub.edu", "Organizer@2026")

        # 15. Organizer can create an event with validated poster upload
        token = self._get_csrf("/organizer/events/create")
        future_date = (date.today() + timedelta(days=20)).isoformat()
        r_create = self.client.post(
            "/organizer/events/create",
            data={
                "csrf_token": token,
                "title": "Spring Robotics Expo",
                "category": "Technical",
                "capacity": "75",
                "event_date": future_date,
                "event_time": "11:00",
                "venue": "Engineering Block C",
                "description": "An exciting showcase of autonomous bots, drones, and IoT prototypes built by students.",
                "poster": (make_test_png(), "robotics.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(r_create.status_code, 200)
        self.assertIn("submitted for administrator approval", r_create.get_data(as_text=True))

        created = self._query("SELECT * FROM events WHERE title = 'Spring Robotics Expo'")[0]
        self.assertEqual(created["status"], "pending")
        created_poster = created["poster"]

        # 16. Organizer can edit their own event
        token = self._get_csrf(f"/organizer/events/{created['id']}/edit")
        r_edit = self.client.post(
            f"/organizer/events/{created['id']}/edit",
            data={
                "csrf_token": token,
                "title": "Spring Robotics Expo 2027",
                "category": "Technical",
                "capacity": "90",
                "event_date": future_date,
                "event_time": "11:30",
                "venue": "Engineering Block C Hall",
                "description": "Updated description for the autonomous bots, drones, and IoT showcase event.",
            },
            follow_redirects=True,
        )
        self.assertIn("updated successfully", r_edit.get_data(as_text=True))
        self.assertEqual(
            self._query("SELECT capacity FROM events WHERE id = ?", (created["id"],))[0]["capacity"],
            90,
        )

        # CSV export endpoint returns text/csv
        r_csv = self.client.get("/organizer/participants/export")
        self.assertEqual(r_csv.status_code, 200)
        self.assertIn("text/csv", r_csv.content_type)

        # 17. Organizer CANNOT edit or cancel another organizer's event
        cultural_ev = self._query("SELECT id FROM events WHERE title = 'Annual Cultural Fest'")[0]
        self.assertEqual(self.client.get(f"/organizer/events/{cultural_ev['id']}/edit").status_code, 403)
        token = self._get_csrf("/organizer/events")
        r_forbidden = self.client.post(
            f"/organizer/events/{cultural_ev['id']}/cancel",
            data={"csrf_token": token},
        )
        self.assertEqual(r_forbidden.status_code, 403)

        # Clean up uploaded test image file from static folder
        poster_path = os.path.join(self.app.config["UPLOAD_FOLDER"], created_poster)
        if created_poster and os.path.exists(poster_path):
            os.remove(poster_path)

    def test_07_admin_approval_event_and_user_management(self):
        # 18. Admin dashboard, approvals, manage events, create organizer
        self._login("admin@campushub.edu", "Admin@2026")
        for route in ["/admin/dashboard", "/admin/approvals", "/admin/events", "/admin/users"]:
            self.assertEqual(self.client.get(route).status_code, 200)

        # Pending event approval workflow
        pending = self._query("SELECT id FROM events WHERE status = 'pending'")[0]
        token = self._get_csrf("/admin/approvals")
        r_app = self.client.post(
            f"/admin/events/{pending['id']}/status",
            data={"csrf_token": token, "status": "approved"},
            follow_redirects=True,
        )
        self.assertIn("Approved", r_app.get_data(as_text=True))
        self.assertEqual(
            self._query("SELECT status FROM events WHERE id = ?", (pending["id"],))[0]["status"],
            "approved",
        )

        # Now approved event shows up publicly
        events_html = self.client.get("/events").get_data(as_text=True)
        self.assertIn("AI &amp; Cloud Architecture Seminar", events_html)

        # Admin can create an organizer account
        token = self._get_csrf("/admin/users")
        r_org = self.client.post(
            "/admin/users/create-organizer",
            data={
                "csrf_token": token,
                "name": "Robotics Club Lead",
                "email": "robotics@campushub.edu",
                "phone": "9000000099",
                "department": "Mechanical",
                "password": "OrgPass123",
            },
            follow_redirects=True,
        )
        self.assertIn("Organizer account created", r_org.get_data(as_text=True))
        self.assertEqual(
            self._query("SELECT role FROM users WHERE email = ?", ("robotics@campushub.edu",))[0]["role"],
            "organizer",
        )

        # Admin can edit any event
        ev_any = self._query("SELECT id FROM events LIMIT 1")[0]
        self.assertEqual(self.client.get(f"/admin/events/{ev_any['id']}/edit").status_code, 200)

    def test_08_csrf_blocks_tampered_post(self):
        r = self.client.post(
            "/login",
            data={"csrf_token": "invalid-token", "email": "admin@campushub.edu", "password": "Admin@2026"},
            follow_redirects=True,
        )
        self.assertIn("security token was invalid", r.get_data(as_text=True))
        self.assertNotIn("Platform Administration Overview", r.get_data(as_text=True))

    def test_09_404_error_page(self):
        r = self.client.get("/events/999999")
        self.assertEqual(r.status_code, 404)
        self.assertIn("Page Not Found", r.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
