"""Fixed, parameterised SQLite query functions with strict server-side RBAC.

No model-written SQL is ever executed. Permissions are enforced solely using the
authenticated server-side `user` dict, never an ID or role supplied by a prompt or model.
"""
from contextlib import closing, contextmanager
import datetime
import sqlite3
from seed_employees import DEFAULT_DB_PATH

BASE_SELECT = """
SELECT
    e.employee_id,
    e.name,
    e.department,
    e.grade,
    e.type,
    e.status,
    e.joining_date,
    e.grade_since,
    e.on_pip,
    e.manager_id,
    m.name AS manager_name,
    e.casual_leave_taken,
    e.casual_leave_balance,
    e.sick_leave_taken,
    e.sick_leave_balance,
    e.earned_leave_taken,
    e.earned_leave_balance,
    e.intern_leave_taken,
    e.intern_leave_balance,
    e.performance_rating,
    e.monthly_salary
FROM employees e
LEFT JOIN employees m ON e.manager_id = m.employee_id
"""


@contextmanager
def _connect(db_path):
    with closing(sqlite3.connect(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        yield conn


def _is_hr_admin(user):
    return bool(user and user.get("role") == "hr_admin")


def _require_user(user):
    if not user or (not user.get("employee_id") and not _is_hr_admin(user)):
        raise PermissionError("Authenticated employee account required.")


def _require_hr_admin(user, action="view company-wide employee data"):
    if not _is_hr_admin(user):
        raise PermissionError(f"HR admin access required to {action}.")


def _build_filters(department=None, grade=None, emp_type=None, status=None):
    clauses = []
    params = []
    if department:
        clauses.append("LOWER(e.department) = LOWER(?)")
        params.append(department.strip())
    if grade:
        clauses.append("UPPER(e.grade) = UPPER(?)")
        params.append(grade.strip())
    if emp_type:
        clauses.append("LOWER(e.type) = LOWER(?)")
        params.append(emp_type.strip())
    if status:
        clauses.append("LOWER(e.status) = LOWER(?)")
        params.append(status.strip())
    where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    return where_sql, params


def _row_to_dict(row):
    return dict(row)


def get_my_record(user, db_path=DEFAULT_DB_PATH):
    """Return strictly the logged-in user's own employee record (ignores any external ID)."""
    _require_user(user)
    own_id = user.get("employee_id")
    if not own_id:
        raise PermissionError("No employee ID is linked to this account.")
    with _connect(db_path) as conn:
        row = conn.execute(
            BASE_SELECT + " WHERE e.employee_id = ?",
            (own_id,),
        ).fetchone()
    return _row_to_dict(row) if row else None


def lookup_employee(user, employee_id=None, name=None, db_path=DEFAULT_DB_PATH):
    """Look up an employee record. Non-HR users may ONLY view their own record."""
    _require_user(user)
    own_id = (user.get("employee_id") or "").upper()

    if not _is_hr_admin(user):
        own_record = get_my_record(user, db_path=db_path)
        if not own_record:
            raise PermissionError("No employee record found for your account.")
        if employee_id and employee_id.strip().upper() != own_id:
            raise PermissionError("You can only view your own employee record and salary.")
        if name and name.strip().lower() not in own_record["name"].lower():
            raise PermissionError("You can only view your own employee record and salary.")
        return [own_record]

    if not employee_id and not name:
        own_record = get_my_record(user, db_path=db_path)
        return [own_record] if own_record else []

    clauses = []
    params = []
    if employee_id:
        clauses.append("UPPER(e.employee_id) = UPPER(?)")
        params.append(employee_id.strip())
    if name:
        clauses.append("LOWER(e.name) LIKE LOWER(?)")
        params.append(f"%{name.strip()}%")

    with _connect(db_path) as conn:
        rows = conn.execute(
            BASE_SELECT + " WHERE " + " AND ".join(clauses) + " ORDER BY e.employee_id",
            params,
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


def count_employees(
    user, department=None, grade=None, emp_type=None, status=None, db_path=DEFAULT_DB_PATH
):
    """Count employees matching filters (HR admin only)."""
    _require_hr_admin(user, action="view employee headcount")
    where_sql, params = _build_filters(department, grade, emp_type, status)
    with _connect(db_path) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM employees e" + where_sql,
            params,
        ).fetchone()[0]
    return {
        "count": count,
        "filters": {
            k: v for k, v in (
                ("department", department),
                ("grade", grade),
                ("type", emp_type),
                ("status", status),
            ) if v
        },
    }


def list_employees(
    user,
    department=None,
    grade=None,
    emp_type=None,
    status=None,
    limit=30,
    db_path=DEFAULT_DB_PATH,
):
    """List employees matching filters (HR admin only)."""
    _require_hr_admin(user, action="list employees")
    safe_limit = max(1, min(int(limit or 30), 30))
    where_sql, params = _build_filters(department, grade, emp_type, status)
    with _connect(db_path) as conn:
        rows = conn.execute(
            BASE_SELECT + where_sql + " ORDER BY e.employee_id LIMIT ?",
            [*params, safe_limit],
        ).fetchall()
    return [_row_to_dict(r) for r in rows]


def salary_totals(
    user, department=None, grade=None, emp_type=None, status=None, db_path=DEFAULT_DB_PATH
):
    """Return salary aggregates matching filters (HR admin only)."""
    _require_hr_admin(user, action="view salary totals")
    where_sql, params = _build_filters(department, grade, emp_type, status)
    with _connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS count,
                COALESCE(SUM(e.monthly_salary), 0) AS total_monthly_salary,
                ROUND(COALESCE(AVG(e.monthly_salary), 0), 2) AS average_monthly_salary,
                COALESCE(MIN(e.monthly_salary), 0) AS min_monthly_salary,
                COALESCE(MAX(e.monthly_salary), 0) AS max_monthly_salary
            FROM employees e
            """ + where_sql,
            params,
        ).fetchone()
    return {
        **_row_to_dict(row),
        "filters": {
            k: v for k, v in (
                ("department", department),
                ("grade", grade),
                ("type", emp_type),
                ("status", status),
            ) if v
        },
    }


def completed_months(start_date, as_of):
    """Return full completed calendar months between start_date and as_of."""
    if isinstance(start_date, str):
        start_date = datetime.date.fromisoformat(start_date)
    if isinstance(as_of, str):
        as_of = datetime.date.fromisoformat(as_of)
    months = (as_of.year - start_date.year) * 12 + (as_of.month - start_date.month)
    if as_of.day < start_date.day:
        months -= 1
    return max(0, months)


def check_promotion_eligibility(
    user, employee_id=None, name=None, as_of=None, db_path=DEFAULT_DB_PATH
):
    """Deterministically evaluate promotion eligibility under Promotion Policy rules.

    Uses the exact same own-record RBAC as lookup_employee().
    """
    rows = lookup_employee(user, employee_id=employee_id, name=name, db_path=db_path)
    if not rows:
        return []

    if as_of is None:
        eval_date = datetime.date.today()
    elif isinstance(as_of, str):
        eval_date = datetime.date.fromisoformat(as_of)
    else:
        eval_date = as_of

    results = []
    for emp in rows:
        reasons = []
        emp_type = emp.get("type")
        grade = emp.get("grade")
        status = emp.get("status")
        grade_since = emp.get("grade_since")
        rating = emp.get("performance_rating")
        on_pip = bool(emp.get("on_pip"))

        leadership_panel_required = grade in ("G5", "G6")
        required_months = None
        months_in_grade = None

        if emp_type == "intern":
            reasons.append(
                "Interns are not assigned a job grade and are not eligible for promotion under the Promotion Policy."
            )
        elif grade == "G7":
            reasons.append("Already at the highest defined grade (G7).")
        else:
            required_months = 30 if leadership_panel_required else 18
            if status == "probation":
                reasons.append(
                    "Currently on probation (employees on probation are not eligible)."
                )
            if on_pip:
                reasons.append("Currently on a performance improvement plan (PIP).")
            if not grade_since:
                reasons.append(
                    "Current grade start date is missing; cannot verify months in grade."
                )
            else:
                months_in_grade = completed_months(grade_since, eval_date)
                if months_in_grade < required_months:
                    reasons.append(
                        f"Only {months_in_grade} completed month(s) in grade {grade}; "
                        f"requires at least {required_months} months."
                    )
            if rating is None:
                reasons.append(
                    "No annual performance rating is on record (requires 4 or higher out of 5)."
                )
            elif rating < 4.0:
                reasons.append(
                    f"Performance rating is {rating}/5; requires 4 or higher out of 5."
                )

        eligible = len(reasons) == 0
        next_steps = [
            "Reporting manager submits nomination (opens 1 February).",
            "Review committee (department head and HR partner) assesses the nomination.",
        ]
        guarantee_note = (
            "Meeting eligibility criteria does not guarantee promotion. "
            "Manager nomination and review committee assessment are still required."
        )
        if leadership_panel_required:
            next_steps.append("Leadership panel approves promotion to G6 and above.")
            guarantee_note += (
                " Leadership panel approval is also required for promotion to G6 and above."
            )

        results.append({
            "employee_id": emp["employee_id"],
            "name": emp["name"],
            "type": emp_type,
            "grade": grade,
            "status": status,
            "grade_since": grade_since,
            "as_of_date": eval_date.isoformat(),
            "months_in_grade": months_in_grade,
            "required_months": required_months,
            "performance_rating": rating,
            "on_pip": on_pip,
            "leadership_panel_required": leadership_panel_required,
            "eligible": eligible,
            "reasons": reasons,
            "next_steps": next_steps,
            "guarantee_note": guarantee_note,
        })
    return results


def run_employee_query(user, tool_call, db_path=DEFAULT_DB_PATH):
    """Dispatch a structured tool call to a fixed parameterised query function."""
    _require_user(user)
    tool_name = tool_call.get("tool") if isinstance(tool_call, dict) else getattr(tool_call, "tool", None)

    def _get(field, default=None):
        if isinstance(tool_call, dict):
            return tool_call.get(field, default)
        return getattr(tool_call, field, default)

    if tool_name == "my_record":
        rec = get_my_record(user, db_path=db_path)
        return {"tool": tool_name, "data": [rec] if rec else []}
    if tool_name == "lookup_employee":
        rows = lookup_employee(
            user,
            employee_id=_get("employee_id"),
            name=_get("name"),
            db_path=db_path,
        )
        return {"tool": tool_name, "data": rows}
    if tool_name == "count_employees":
        result = count_employees(
            user,
            department=_get("department"),
            grade=_get("grade"),
            emp_type=_get("emp_type"),
            status=_get("status"),
            db_path=db_path,
        )
        return {"tool": tool_name, "data": result}
    if tool_name == "list_employees":
        rows = list_employees(
            user,
            department=_get("department"),
            grade=_get("grade"),
            emp_type=_get("emp_type"),
            status=_get("status"),
            limit=_get("limit") or 30,
            db_path=db_path,
        )
        return {"tool": tool_name, "data": rows}
    if tool_name == "promotion_eligibility":
        rows = check_promotion_eligibility(
            user,
            employee_id=_get("employee_id"),
            name=_get("name"),
            db_path=db_path,
        )
        return {"tool": tool_name, "data": rows}
    if tool_name == "salary_totals":
        result = salary_totals(
            user,
            department=_get("department"),
            grade=_get("grade"),
            emp_type=_get("emp_type"),
            status=_get("status"),
            db_path=db_path,
        )
        return {"tool": tool_name, "data": result}

    raise ValueError(f"Unsupported employee query tool: {tool_name}")
