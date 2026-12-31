"""Isolated offline tests for HR-admin confirmed salary changes (temp SQLite DB only)."""
from contextlib import closing
import json
import os
import sqlite3
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import admin  # noqa: E402
import app  # noqa: E402
import employee_db  # noqa: E402
import router  # noqa: E402
import seed_employees  # noqa: E402

HR_ADMIN = {
    "username": "hr_admin",
    "employee_id": "EMP001",
    "type": "full_time",
    "grade": "G7",
    "status": "confirmed",
    "role": "hr_admin",
}

NON_ADMINS = [
    None,
    {"username": "intern", "employee_id": "EMP027", "type": "intern", "grade": None, "status": "active", "role": "employee"},
    {"username": "probation_emp", "employee_id": "EMP021", "type": "full_time", "grade": "G3", "status": "probation", "role": "employee"},
    {"username": "g4_emp", "employee_id": "EMP006", "type": "full_time", "grade": "G4", "status": "confirmed", "role": "employee"},
    {"username": "g6_emp", "employee_id": "EMP002", "type": "full_time", "grade": "G6", "status": "confirmed", "role": "employee"},
]


class TestSalaryChangeWorkflow(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "hr_data.db")
        self.log_dir = os.path.join(self.tmpdir.name, "logs")
        seed_employees.seed_employees(self.db_path, reset=True)

    def tearDown(self):
        self.tmpdir.cleanup()

    def _salary_of(self, emp_id):
        with closing(sqlite3.connect(self.db_path)) as conn:
            return conn.execute(
                "SELECT monthly_salary FROM employees WHERE employee_id = ?", (emp_id,)
            ).fetchone()[0]

    def test_non_admins_cannot_preview_apply_or_read_audit(self):
        preview = employee_db.preview_salary_change(
            HR_ADMIN, employee_id="EMP006", amount_change=5000, hosted_demo=False, db_path=self.db_path
        )
        self.assertEqual(preview["status"], "preview")
        before = self._salary_of("EMP006")

        for user in NON_ADMINS:
            with self.subTest(user=user):
                with self.assertRaises(PermissionError):
                    employee_db.preview_salary_change(
                        user, employee_id="EMP006", new_salary=120000, hosted_demo=False, db_path=self.db_path
                    )
                with self.assertRaises(PermissionError):
                    employee_db.apply_salary_change(
                        user, preview, hosted_demo=False, db_path=self.db_path
                    )
                with self.assertRaises(PermissionError):
                    employee_db.list_salary_audit(user, db_path=self.db_path)

        self.assertEqual(self._salary_of("EMP006"), before)

    def test_hosted_demo_disables_preview_and_apply_even_for_hr_admin(self):
        preview = employee_db.preview_salary_change(
            HR_ADMIN, employee_id="EMP006", amount_change=5000, hosted_demo=False, db_path=self.db_path
        )
        with self.assertRaises(PermissionError):
            employee_db.preview_salary_change(
                HR_ADMIN, employee_id="EMP006", amount_change=5000, hosted_demo=True, db_path=self.db_path
            )
        with self.assertRaises(PermissionError):
            employee_db.apply_salary_change(
                HR_ADMIN, preview, hosted_demo=True, db_path=self.db_path
            )
        self.assertEqual(self._salary_of("EMP006"), 108000)

    def test_python_calculates_new_salary_amount_and_percentage_without_writing(self):
        # Explicit new salary
        p1 = employee_db.preview_salary_change(
            HR_ADMIN, employee_id="EMP006", new_salary=120000, hosted_demo=False, db_path=self.db_path
        )
        self.assertEqual(p1["current_salary"], 108000)
        self.assertEqual(p1["new_salary"], 120000)
        self.assertEqual(p1["difference"], 12000)

        # Fixed raise & cut
        p2 = employee_db.preview_salary_change(
            HR_ADMIN, employee_id="EMP006", amount_change=5000, hosted_demo=False, db_path=self.db_path
        )
        self.assertEqual(p2["new_salary"], 113000)
        self.assertEqual(p2["difference"], 5000)

        p3 = employee_db.preview_salary_change(
            HR_ADMIN, employee_id="EMP006", amount_change=-8000, hosted_demo=False, db_path=self.db_path
        )
        self.assertEqual(p3["new_salary"], 100000)
        self.assertEqual(p3["difference"], -8000)

        # Percentage raise & cut
        p4 = employee_db.preview_salary_change(
            HR_ADMIN, employee_id="EMP006", percent_change=10, hosted_demo=False, db_path=self.db_path
        )
        self.assertEqual(p4["new_salary"], 118800)
        self.assertEqual(p4["difference"], 10800)

        # Preview must never modify the DB.
        self.assertEqual(self._salary_of("EMP006"), 108000)

    def test_ambiguous_name_missing_amount_and_conflicting_inputs_ask_first(self):
        multi = employee_db.preview_salary_change(
            HR_ADMIN, name="a", new_salary=100000, hosted_demo=False, db_path=self.db_path
        )
        self.assertEqual(multi["status"], "needs_clarification")
        self.assertGreater(len(multi["candidates"]), 1)

        missing_amt = employee_db.preview_salary_change(
            HR_ADMIN, employee_id="EMP006", hosted_demo=False, db_path=self.db_path
        )
        self.assertEqual(missing_amt["status"], "needs_clarification")

        both_amt = employee_db.preview_salary_change(
            HR_ADMIN, employee_id="EMP006", new_salary=120000, percent_change=10, hosted_demo=False, db_path=self.db_path
        )
        self.assertEqual(both_amt["status"], "needs_clarification")

        self.assertEqual(self._salary_of("EMP006"), 108000)

    def test_rejects_zero_negative_and_unchanged_salaries(self):
        for kwargs in (
            {"new_salary": 0},
            {"new_salary": -5000},
            {"amount_change": -200000},
            {"percent_change": -100},
            {"percent_change": -150},
            {"new_salary": 108000},
        ):
            with self.subTest(kwargs=kwargs):
                res = employee_db.preview_salary_change(
                    HR_ADMIN, employee_id="EMP006", hosted_demo=False, db_path=self.db_path, **kwargs
                )
                self.assertEqual(res["status"], "invalid")

        with self.assertRaises(ValueError):
            employee_db.apply_salary_change(
                HR_ADMIN,
                {
                    "confirmation_id": "bad-token",
                    "employee_id": "EMP006",
                    "current_salary": 108000,
                    "new_salary": 0,
                    "requested_by": "hr_admin",
                },
                hosted_demo=False,
                db_path=self.db_path,
            )
        self.assertEqual(self._salary_of("EMP006"), 108000)

    def test_double_click_and_duplicate_confirmation_execute_only_once(self):
        preview = employee_db.preview_salary_change(
            HR_ADMIN, employee_id="EMP006", percent_change=10, hosted_demo=False, db_path=self.db_path
        )
        state = {"pending_salary_change": dict(preview), "messages": []}

        first = app.confirm_salary_change(state, HR_ADMIN, hosted_demo=False, db_path=self.db_path)
        second = app.confirm_salary_change(state, HR_ADMIN, hosted_demo=False, db_path=self.db_path)

        self.assertEqual(first["role"], "assistant")
        self.assertEqual(second["role"], "error")
        self.assertEqual(self._salary_of("EMP006"), 118800)

        # Even bypassing session_state and calling apply_salary_change directly twice fails.
        with self.assertRaises(RuntimeError):
            employee_db.apply_salary_change(HR_ADMIN, preview, hosted_demo=False, db_path=self.db_path)

        audit = employee_db.list_salary_audit(HR_ADMIN, db_path=self.db_path)
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0]["employee_id"], "EMP006")
        self.assertEqual(audit[0]["changed_by"], "hr_admin")
        self.assertEqual(audit[0]["old_salary"], 108000)
        self.assertEqual(audit[0]["new_salary"], 118800)
        self.assertEqual(audit[0]["difference"], 10800)

    def test_stale_preview_fails_if_salary_changed_in_between(self):
        preview = employee_db.preview_salary_change(
            HR_ADMIN, employee_id="EMP006", amount_change=5000, hosted_demo=False, db_path=self.db_path
        )
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("UPDATE employees SET monthly_salary = 115000 WHERE employee_id = 'EMP006'")

        with self.assertRaises(RuntimeError) as ctx:
            employee_db.apply_salary_change(HR_ADMIN, preview, hosted_demo=False, db_path=self.db_path)
        self.assertIn("changed since the preview", str(ctx.exception).lower())
        self.assertEqual(self._salary_of("EMP006"), 115000)
        self.assertEqual(employee_db.list_salary_audit(HR_ADMIN, db_path=self.db_path), [])

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("app.route_and_answer")
    def test_typed_yes_and_expiry_events_never_execute_pending_change(self, mock_route):
        preview = employee_db.preview_salary_change(
            HR_ADMIN, employee_id="EMP006", amount_change=5000, hosted_demo=False, db_path=self.db_path
        )
        mock_route.return_value = {
            "answer": "This information was not found in the HR policies. Please contact HR.",
            "citations": [],
            "sources": [],
            "found": False,
            "contains_employee_data": False,
        }

        # Typed "yes" expires pending confirmation without touching DB.
        state = {"pending_salary_change": dict(preview), "messages": [], "user": HR_ADMIN}
        app.ask_assistant(
            "yes", [], client=MagicMock(), user=HR_ADMIN, log_dir=self.log_dir,
            db_path=self.db_path, hosted_demo=False, session_state=state,
        )
        self.assertNotIn("pending_salary_change", state)
        self.assertEqual(self._salary_of("EMP006"), 108000)

        # Cancel expires pending confirmation.
        state = {"pending_salary_change": dict(preview), "messages": [], "user": HR_ADMIN}
        app.cancel_salary_change(state)
        self.assertNotIn("pending_salary_change", state)

        # Clear chat expires pending confirmation.
        state = {"pending_salary_change": dict(preview), "messages": [{"role": "user", "content": "hi"}], "user": HR_ADMIN}
        app.reset_chat(state)
        self.assertNotIn("pending_salary_change", state)

        # Logout / user switch expires pending confirmation.
        state = {"pending_salary_change": dict(preview), "messages": [], "user": HR_ADMIN}
        app.logout_user(state)
        self.assertNotIn("pending_salary_change", state)
        self.assertEqual(self._salary_of("EMP006"), 108000)

    def test_router_salary_change_only_previews_and_logs_no_salaries(self):
        client = MagicMock()
        client.models.generate_content.return_value = types.SimpleNamespace(
            text=json.dumps({
                "route": "salary_change",
                "salary_change": {"employee_id": "EMP006", "percent_change": 10},
            })
        )

        res = router.route_and_answer(
            "Give EMP006 a 10% raise",
            user=HR_ADMIN,
            client=client,
            db_path=self.db_path,
            hosted_demo=False,
        )

        self.assertEqual(res["route"], "salary_change")
        self.assertTrue(res["contains_employee_data"])
        self.assertIsNotNone(res["pending_salary_change"])
        self.assertIn("Vikram Rao", res["answer"])
        self.assertIn("EMP006", res["answer"])
        self.assertIn("Engineering", res["answer"])
        self.assertIn("108,000", res["answer"])
        self.assertIn("118,800", res["answer"])
        self.assertIn("+INR 10,800", res["answer"])
        # Still unchanged in DB!
        self.assertEqual(self._salary_of("EMP006"), 108000)

        # Feedback on preview must be redacted so no salaries hit log files.
        app.safe_log_feedback(
            HR_ADMIN,
            {"question": "Give EMP006 a 10% raise", "content": res["answer"], "citations": [], "contains_employee_data": True},
            "up",
            log_dir=self.log_dir,
        )
        raw_fb = json.dumps(admin.read_feedback(HR_ADMIN, log_dir=self.log_dir))
        self.assertNotIn("108,000", raw_fb)
        self.assertNotIn("118,800", raw_fb)

    def test_ensure_db_ready_adds_salary_audit_without_wiping_employees(self):
        legacy_path = os.path.join(self.tmpdir.name, "no_audit.db")
        seed_employees.seed_employees(legacy_path, reset=True)
        with closing(sqlite3.connect(legacy_path)) as conn, conn:
            conn.execute("DROP TABLE salary_audit")
            conn.execute("UPDATE employees SET monthly_salary = 111111 WHERE employee_id = 'EMP006'")

        info = seed_employees.ensure_db_ready(legacy_path)
        self.assertFalse(info["seeded"])
        with closing(sqlite3.connect(legacy_path)) as conn:
            tables = {
                r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            salary = conn.execute(
                "SELECT monthly_salary FROM employees WHERE employee_id = 'EMP006'"
            ).fetchone()[0]
        self.assertIn("salary_audit", tables)
        self.assertEqual(salary, 111111)

    def test_reset_and_ensure_db_ready_succeed_after_salary_change(self):
        # Confirm a salary change so salary_audit holds a foreign-key reference to EMP006.
        preview = employee_db.preview_salary_change(
            HR_ADMIN, employee_id="EMP006", percent_change=10, hosted_demo=False, db_path=self.db_path
        )
        employee_db.apply_salary_change(HR_ADMIN, preview, hosted_demo=False, db_path=self.db_path)
        self.assertEqual(self._salary_of("EMP006"), 118800)
        self.assertEqual(len(employee_db.list_salary_audit(HR_ADMIN, db_path=self.db_path)), 1)

        # Reset must succeed with foreign keys enabled and clear demo audit history.
        count = seed_employees.seed_employees(self.db_path, reset=True)
        self.assertEqual(count, 30)
        self.assertEqual(self._salary_of("EMP006"), 108000)
        self.assertEqual(employee_db.list_salary_audit(HR_ADMIN, db_path=self.db_path), [])

        # Simulate outdated schema that also has a salary_audit row referencing employees.
        legacy_path = os.path.join(self.tmpdir.name, "legacy_with_audit.db")
        with closing(sqlite3.connect(legacy_path)) as conn, conn:
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("CREATE TABLE employees (employee_id TEXT PRIMARY KEY, name TEXT)")
            conn.execute(
                """
                CREATE TABLE salary_audit (
                    audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    confirmation_id TEXT NOT NULL UNIQUE,
                    employee_id TEXT NOT NULL REFERENCES employees(employee_id)
                )
                """
            )
            conn.execute("INSERT INTO employees VALUES ('EMP006', 'Vikram Rao')")
            conn.execute("INSERT INTO salary_audit (confirmation_id, employee_id) VALUES ('tok1', 'EMP006')")

        info = seed_employees.ensure_db_ready(legacy_path)
        self.assertTrue(info["seeded"])
        self.assertEqual(info["employee_count"], 30)
        self.assertEqual(employee_db.list_salary_audit(HR_ADMIN, db_path=legacy_path), [])

        # Non-reset seed on a DB with existing audit rows must also not fail FK checks.
        preview2 = employee_db.preview_salary_change(
            HR_ADMIN, employee_id="EMP006", amount_change=5000, hosted_demo=False, db_path=self.db_path
        )
        employee_db.apply_salary_change(HR_ADMIN, preview2, hosted_demo=False, db_path=self.db_path)
        seed_employees.seed_employees(self.db_path, reset=False)
        self.assertEqual(self._salary_of("EMP006"), 113000)
        self.assertEqual(len(employee_db.list_salary_audit(HR_ADMIN, db_path=self.db_path)), 1)


if __name__ == "__main__":
    unittest.main()
