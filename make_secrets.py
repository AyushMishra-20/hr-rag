"""Generate Streamlit Community Cloud secrets TOML from local users.json.

Prints only salted password hashes (never plaintext passwords or your live API key).

Usage:
    python -m make_secrets
"""
import json
import os
from auth import DEFAULT_DEMO_EMPLOYEE_IDS, DEFAULT_USERS_PATH, load_users


def _toml_str(value):
    return json.dumps("" if value is None else str(value))


def format_secrets_toml(users, max_questions=10):
    """Format Streamlit secrets TOML for hosted demo deployment."""
    lines = [
        "# Paste into Streamlit Community Cloud: App settings -> Secrets",
        "# Or save locally to .streamlit/secrets.toml (gitignored).",
        'GEMINI_API_KEY = "your-gemini-api-key"',
        "HOSTED_DEMO = true",
        f"MAX_QUESTIONS_PER_SESSION = {int(max_questions)}",
    ]

    for username in sorted(users.keys()):
        record = users[username]
        emp_id = record.get("employee_id") or DEFAULT_DEMO_EMPLOYEE_IDS.get(username)
        lines.extend([
            "",
            f"[users.{username}]",
            f"employee_id = {_toml_str(emp_id)}",
            f"display_name = {_toml_str(record['display_name'])}",
            f"type = {_toml_str(record['type'])}",
            f"grade = {_toml_str(record.get('grade'))}",
            f"status = {_toml_str(record['status'])}",
            f"role = {_toml_str(record.get('role', 'employee'))}",
            f"salt = {_toml_str(record['salt'])}",
            f"password_hash = {_toml_str(record['password_hash'])}",
        ])

    return "\n".join(lines) + "\n"


def main():
    if not os.path.exists(DEFAULT_USERS_PATH):
        raise SystemExit(
            "users.json was not found. Run `python -m setup_users` first."
        )
    users = load_users(DEFAULT_USERS_PATH)
    print(format_secrets_toml(users), end="")


if __name__ == "__main__":
    main()
