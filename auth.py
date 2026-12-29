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


def load_users(path=DEFAULT_USERS_PATH):
    """Load demo users and password hashes from JSON."""
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def sanitize_user(username, record):
    """Return user profile fields only (never salt or password_hash)."""
    return {
        "username": username,
        "display_name": record["display_name"],
        "type": record["type"],
        "grade": record.get("grade"),
        "status": record["status"],
        "role": record.get("role", "employee"),
    }


def authenticate(username, password, path=DEFAULT_USERS_PATH):
    """Return sanitized user profile if credentials match, otherwise None."""
    if not username or not password or not os.path.exists(path):
        return None
    users = load_users(path)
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
