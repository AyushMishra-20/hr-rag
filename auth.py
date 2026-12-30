"""Demo authentication and section-level access control helpers."""
import hashlib
import hmac
import json
import os
import secrets

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_USERS_PATH = os.path.join(BASE_DIR, "users.json")
DEFAULT_RULES_PATH = os.path.join(BASE_DIR, "access_rules.json")
PBKDF2_ITERATIONS = 200_000

# Backwards-compatible mapping so existing users.json / st.secrets link cleanly to hr_data.db.
DEFAULT_DEMO_EMPLOYEE_IDS = {
    "hr_admin": "EMP001",
    "g6_emp": "EMP002",
    "g4_emp": "EMP006",
    "probation_emp": "EMP021",
    "intern": "EMP027",
}


def hash_password(password, salt=None):
    """Hash a password with PBKDF2-HMAC-SHA256 and a random per-user salt."""
    salt_bytes = bytes.fromhex(salt) if salt else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt_bytes,
        PBKDF2_ITERATIONS,
    )
    return salt_bytes.hex(), digest.hex()


def verify_password(password, salt_hex, expected_hash_hex):
    """Verify a password in constant time against a stored salt and hex digest."""
    if not password or not salt_hex or not expected_hash_hex:
        return False
    try:
        _, actual_hash = hash_password(password, salt=salt_hex)
    except ValueError:
        return False
    return hmac.compare_digest(actual_hash, expected_hash_hex)


def normalize_user_record(record, username=None):
    """Normalize TOML/JSON user fields (empty or 'none' grade becomes None)."""
    normalized = dict(record)
    grade = normalized.get("grade")
    if grade is None or (isinstance(grade, str) and grade.strip().lower() in ("", "none", "null")):
        normalized["grade"] = None
    emp_id = normalized.get("employee_id")
    if isinstance(emp_id, str) and not emp_id.strip():
        emp_id = None
    if not emp_id and username in DEFAULT_DEMO_EMPLOYEE_IDS:
        emp_id = DEFAULT_DEMO_EMPLOYEE_IDS[username]
    if emp_id:
        normalized["employee_id"] = emp_id
    return normalized


def load_users(path=DEFAULT_USERS_PATH, fallback_users=None):
    """Load demo users from users.json, falling back to secrets only if file is absent."""
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return {u: normalize_user_record(rec, username=u) for u, rec in json.load(f).items()}
    if fallback_users is not None:
        return {u: normalize_user_record(rec, username=u) for u, rec in fallback_users.items()}
    raise FileNotFoundError(f"Users file not found: {path}")


def sanitize_user(username, record):
    """Return user profile fields only (never salt or password_hash)."""
    normalized = normalize_user_record(record, username=username)
    profile = {
        "username": username,
        "display_name": normalized["display_name"],
        "type": normalized["type"],
        "grade": normalized.get("grade"),
        "status": normalized["status"],
        "role": normalized.get("role", "employee"),
    }
    if normalized.get("employee_id"):
        profile["employee_id"] = normalized["employee_id"]
    return profile


def authenticate(username, password, path=DEFAULT_USERS_PATH, fallback_users=None):
    """Return sanitized user profile if credentials match, otherwise None."""
    if not username or not password:
        return None
    if not os.path.exists(path) and fallback_users is None:
        return None
    users = load_users(path=path, fallback_users=fallback_users)
    record = users.get(username)
    if not record:
        return None
    if not verify_password(password, record.get("salt", ""), record.get("password_hash", "")):
        return None
    return sanitize_user(username, record)


def load_access_rules(path=DEFAULT_RULES_PATH):
    """Load section-ID to access-rule mapping from access_rules.json."""
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def is_allowed(section_id, user, rules):
    """Check whether a user may access a section ID (fail-closed if unlisted)."""
    if user.get("role") == "hr_admin":
        return True

    rule = rules.get(section_id)
    if not rule:
        return False
    # New or changed sections stay hidden from non-HR users until reviewed.
    if rule.get("pending_review") or rule.get("hr_only"):
        return False
    if rule.get("allow_all"):
        return True
    if "types" in rule and user.get("type") not in rule["types"]:
        return False
    if "statuses" in rule and user.get("status") not in rule["statuses"]:
        return False
    if "grades" in rule and user.get("grade") not in rule["grades"]:
        return False
    return True


def get_allowed_ids(user, rules=None):
    """Return allowed section IDs for user, or None for unfiltered full access."""
    if user is None or user.get("role") == "hr_admin":
        return None
    if rules is None:
        rules = load_access_rules()
    return sorted(
        section_id for section_id in rules if is_allowed(section_id, user, rules)
    )


def format_user_profile(user):
    """Format type, grade, and status cleanly for prompts and UI display."""
    grade = user.get("grade") or "N/A"
    return f"type={user.get('type')}, grade={grade}, status={user.get('status')}"
