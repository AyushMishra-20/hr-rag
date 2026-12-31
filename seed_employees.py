"""Create and seed the fictional Nimbus Tech Pvt. Ltd. SQLite employee database.

Usage:
    python -m seed_employees
"""
from contextlib import closing
import os
import sqlite3

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "hr_data.db")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS employees (
    employee_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    department TEXT NOT NULL,
    grade TEXT,
    type TEXT NOT NULL CHECK (type IN ('full_time', 'intern')),
    status TEXT NOT NULL CHECK (status IN ('confirmed', 'probation', 'active')),
    joining_date TEXT NOT NULL,
    grade_since TEXT,
    on_pip INTEGER NOT NULL DEFAULT 0 CHECK (on_pip IN (0, 1)),
    manager_id TEXT REFERENCES employees(employee_id),
    casual_leave_taken REAL NOT NULL DEFAULT 0 CHECK (casual_leave_taken >= 0),
    casual_leave_balance REAL NOT NULL DEFAULT 0 CHECK (casual_leave_balance >= 0),
    sick_leave_taken REAL NOT NULL DEFAULT 0 CHECK (sick_leave_taken >= 0),
    sick_leave_balance REAL NOT NULL DEFAULT 0 CHECK (sick_leave_balance >= 0),
    earned_leave_taken REAL NOT NULL DEFAULT 0 CHECK (earned_leave_taken >= 0),
    earned_leave_balance REAL NOT NULL DEFAULT 0 CHECK (earned_leave_balance >= 0),
    intern_leave_taken REAL NOT NULL DEFAULT 0 CHECK (intern_leave_taken >= 0),
    intern_leave_balance REAL NOT NULL DEFAULT 0 CHECK (intern_leave_balance >= 0),
    performance_rating REAL CHECK (performance_rating IS NULL OR (performance_rating >= 1.0 AND performance_rating <= 5.0)),
    monthly_salary INTEGER NOT NULL CHECK (monthly_salary > 0),
    CHECK (
        (type = 'intern' AND grade IS NULL AND grade_since IS NULL AND on_pip = 0
         AND status = 'active'
         AND casual_leave_taken = 0 AND casual_leave_balance = 0
         AND sick_leave_taken = 0 AND sick_leave_balance = 0
         AND earned_leave_taken = 0 AND earned_leave_balance = 0
         AND performance_rating IS NULL)
        OR
        (type = 'full_time' AND grade IN ('G1','G2','G3','G4','G5','G6','G7')
         AND grade_since IS NOT NULL
         AND status IN ('confirmed', 'probation')
         AND intern_leave_taken = 0 AND intern_leave_balance = 0)
    ),
    CHECK (
        status != 'probation'
        OR (earned_leave_taken = 0 AND earned_leave_balance = 0 AND performance_rating IS NULL)
    )
);

CREATE TABLE IF NOT EXISTS salary_audit (
    audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
    confirmation_id TEXT NOT NULL UNIQUE,
    employee_id TEXT NOT NULL REFERENCES employees(employee_id),
    employee_name TEXT NOT NULL,
    changed_by TEXT NOT NULL,
    changed_at TEXT NOT NULL,
    old_salary INTEGER NOT NULL,
    new_salary INTEGER NOT NULL,
    difference INTEGER NOT NULL
);
"""

# 30 fictional employees consistent with Leave Policy, Grade Policy, and Promotion Policy
# (reference date for probation/intern completed months: 2026-12-30).
# Columns: (employee_id, name, department, grade, type, status, joining_date, grade_since,
#           on_pip, manager_id, cl_taken, cl_bal, sl_taken, sl_bal, el_taken, el_bal,
#           il_taken, il_bal, rating, monthly_salary)
EMPLOYEES = [
    # --- Confirmed Full-Time (20): G7 down to G1 ---
    # G7 (Leadership)
    ("EMP001", "Meera Nair", "HR", "G7", "full_time", "confirmed", "2020-03-01", "2023-04-01", 0, None, 3, 9, 2, 8, 6, 28, 0, 0, 4.7, 305000),
    # G6 (Manager / Principal)
    ("EMP002", "Arjun Mehta", "Engineering", "G6", "full_time", "confirmed", "2021-02-15", "2023-04-01", 0, "EMP001", 4, 8, 1, 9, 8, 22, 0, 0, 4.6, 215000),
    ("EMP003", "Priya Kapoor", "Product", "G6", "full_time", "confirmed", "2021-07-01", "2024-04-01", 0, "EMP001", 5, 7, 3, 7, 5, 25, 0, 0, 4.3, 205000),
    # G5 (Lead)
    ("EMP004", "Rohan Kulkarni", "Engineering", "G5", "full_time", "confirmed", "2022-05-10", "2023-04-01", 0, "EMP002", 6, 6, 2, 8, 7, 20, 0, 0, 4.4, 152000),
    ("EMP005", "Sneha Iyer", "Finance", "G5", "full_time", "confirmed", "2022-09-01", "2025-01-15", 0, "EMP001", 4, 8, 4, 6, 6, 18, 0, 0, 4.1, 145000),
    # G4 (Senior Engineer / Senior Analyst)
    ("EMP006", "Vikram Rao", "Engineering", "G4", "full_time", "confirmed", "2024-06-15", "2024-06-15", 0, "EMP004", 5, 7, 2, 8, 4, 14, 0, 0, 4.2, 108000),
    ("EMP007", "Ananya Deshmukh", "Product", "G4", "full_time", "confirmed", "2023-08-20", "2023-08-20", 0, "EMP003", 7, 5, 3, 7, 9, 19, 0, 0, 4.5, 112000),
    ("EMP008", "Karthik Menon", "Sales", "G4", "full_time", "confirmed", "2023-11-01", "2024-04-01", 0, "EMP001", 6, 6, 1, 9, 8, 16, 0, 0, 3.9, 102000),
    ("EMP009", "Divya Sharma", "HR", "G4", "full_time", "confirmed", "2024-01-10", "2024-01-10", 0, "EMP001", 3, 9, 2, 8, 5, 13, 0, 0, 4.0, 98000),
    # G3 (Engineer / Analyst)
    ("EMP010", "Siddharth Joshi", "Engineering", "G3", "full_time", "confirmed", "2024-09-02", "2024-09-02", 0, "EMP004", 8, 4, 4, 6, 6, 12, 0, 0, 4.1, 74000),
    ("EMP011", "Neha Verma", "Engineering", "G3", "full_time", "confirmed", "2025-01-15", "2025-01-15", 0, "EMP004", 5, 7, 3, 7, 4, 11, 0, 0, 3.8, 72000),
    ("EMP012", "Rahul Bansal", "Finance", "G3", "full_time", "confirmed", "2024-10-14", "2024-10-14", 0, "EMP005", 4, 8, 1, 9, 5, 13, 0, 0, 4.3, 70000),
    ("EMP013", "Sneha Iyer", "Sales", "G3", "full_time", "confirmed", "2025-02-01", "2025-02-01", 1, "EMP008", 6, 6, 2, 8, 3, 12, 0, 0, 3.6, 68000),
    ("EMP014", "Aditya Singh", "Product", "G3", "full_time", "confirmed", "2024-12-01", "2024-12-01", 0, "EMP003", 7, 5, 3, 7, 6, 10, 0, 0, 4.0, 75000),
    # G2 (Senior Associate)
    ("EMP015", "Kavya Reddy", "HR", "G2", "full_time", "confirmed", "2025-03-10", "2025-03-10", 0, "EMP009", 4, 8, 2, 8, 4, 8, 0, 0, 3.9, 52000),
    ("EMP016", "Manish Tiwari", "Finance", "G2", "full_time", "confirmed", "2025-04-01", "2025-04-01", 0, "EMP005", 5, 7, 4, 6, 3, 9, 0, 0, 3.7, 54000),
    ("EMP017", "Ishita Chatterjee", "Sales", "G2", "full_time", "confirmed", "2025-05-05", "2025-05-05", 0, "EMP008", 6, 6, 1, 9, 2, 9, 0, 0, 4.2, 50000),
    # G1 (Associate)
    ("EMP018", "Tanvi Jain", "HR", "G1", "full_time", "confirmed", "2025-06-02", "2025-06-02", 0, "EMP009", 3, 9, 2, 8, 2, 7, 0, 0, 3.5, 39000),
    ("EMP019", "Nikhil Gupta", "Sales", "G1", "full_time", "confirmed", "2025-06-16", "2025-06-16", 0, "EMP008", 5, 7, 3, 7, 3, 6, 0, 0, 3.4, 38000),
    ("EMP020", "Riya Malhotra", "Finance", "G1", "full_time", "confirmed", "2025-06-20", "2025-06-20", 0, "EMP005", 4, 8, 1, 9, 1, 8, 0, 0, 3.8, 40000),

    # --- Probation Full-Time (6): 1-5 completed months, 1 CL + 1 SL/month, 0 EL, NULL rating ---
    ("EMP021", "Karan Bhatia", "Engineering", "G3", "full_time", "probation", "2026-08-10", "2026-08-10", 0, "EMP004", 1, 3, 1, 3, 0, 0, 0, 0, None, 69000),
    ("EMP022", "Aisha Khan", "Product", "G3", "full_time", "probation", "2026-07-15", "2026-07-15", 0, "EMP003", 2, 3, 1, 4, 0, 0, 0, 0, None, 71000),
    ("EMP023", "Devansh Agrawal", "Engineering", "G2", "full_time", "probation", "2026-09-05", "2026-09-05", 0, "EMP006", 1, 2, 0, 3, 0, 0, 0, 0, None, 51000),
    ("EMP024", "Shruti Mishra", "HR", "G2", "full_time", "probation", "2026-10-01", "2026-10-01", 0, "EMP009", 0, 2, 1, 1, 0, 0, 0, 0, None, 49000),
    ("EMP025", "Varun Saxena", "Sales", "G1", "full_time", "probation", "2026-11-01", "2026-11-01", 0, "EMP008", 0, 1, 0, 1, 0, 0, 0, 0, None, 36000),
    ("EMP026", "Meghna Bose", "Finance", "G1", "full_time", "probation", "2026-09-20", "2026-09-20", 0, "EMP005", 1, 2, 1, 2, 0, 0, 0, 0, None, 37000),

    # --- Interns (4): grade NULL, grade_since NULL, on_pip 0, status active ---
    ("EMP027", "Aarav Sethi", "Engineering", None, "intern", "active", "2026-08-15", None, 0, "EMP006", 0, 0, 0, 0, 0, 0, 1, 3, None, 25000),
    ("EMP028", "Diya Krishnan", "Product", None, "intern", "active", "2026-09-10", None, 0, "EMP007", 0, 0, 0, 0, 0, 0, 1, 2, None, 22000),
    ("EMP029", "Harshvardhan Roy", "HR", None, "intern", "active", "2026-10-05", None, 0, "EMP009", 0, 0, 0, 0, 0, 0, 0, 2, None, 20000),
    ("EMP030", "Sanya Arora", "Sales", None, "intern", "active", "2026-11-01", None, 0, "EMP008", 0, 0, 0, 0, 0, 0, 0, 1, None, 18000),
]


def seed_employees(db_path=DEFAULT_DB_PATH, reset=False):
    """Create the employees table and seed all 30 fictional employees."""
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute("PRAGMA foreign_keys = ON;")
        if reset:
            # Drop child table first so foreign key checks remain enabled cleanly.
            conn.execute("DROP TABLE IF EXISTS salary_audit;")
            conn.execute("DROP TABLE IF EXISTS employees;")
        conn.executescript(SCHEMA_SQL)
        insert_verb = "INSERT OR REPLACE" if reset else "INSERT OR IGNORE"
        conn.executemany(
            f"""
            {insert_verb} INTO employees (
                employee_id, name, department, grade, type, status, joining_date,
                grade_since, on_pip, manager_id,
                casual_leave_taken, casual_leave_balance,
                sick_leave_taken, sick_leave_balance,
                earned_leave_taken, earned_leave_balance,
                intern_leave_taken, intern_leave_balance,
                performance_rating, monthly_salary
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            EMPLOYEES,
        )
    return len(EMPLOYEES)


REQUIRED_COLUMNS = {"grade_since", "on_pip"}


def ensure_db_ready(db_path=DEFAULT_DB_PATH):
    """Create, upgrade if schema is outdated, and seed hr_data.db on startup."""
    needs_reset = False
    if os.path.exists(db_path):
        try:
            with closing(sqlite3.connect(db_path)) as conn:
                row = conn.execute(
                    "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='employees'"
                ).fetchone()
                if row and row[0] == 1:
                    cols = {
                        c[1] for c in conn.execute("PRAGMA table_info(employees)").fetchall()
                    }
                    if not REQUIRED_COLUMNS.issubset(cols):
                        needs_reset = True
                    else:
                        # Ensure auxiliary tables (e.g. salary_audit) exist without wiping data.
                        conn.executescript(SCHEMA_SQL)
                        count = conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0]
                        if count > 0:
                            return {"seeded": False, "employee_count": count}
        except sqlite3.Error:
            needs_reset = True

    count = seed_employees(db_path=db_path, reset=needs_reset)
    return {"seeded": True, "employee_count": count}


def main():
    count = seed_employees(DEFAULT_DB_PATH, reset=True)
    print(f"Seeded {count} fictional employees into {DEFAULT_DB_PATH}")


if __name__ == "__main__":
    main()
