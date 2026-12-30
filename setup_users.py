"""Interactive setup script that creates gitignored users.json with hashed passwords.

Run once before launching app.py:
    python setup_users.py
"""
import getpass
import json
from auth import DEFAULT_USERS_PATH, hash_password

DEMO_PROFILES = {
    "probation_emp": {
        "employee_id": "EMP021",
        "display_name": "Full-time Employee (Probation)",
        "type": "full_time",
        "grade": "G3",
        "status": "probation",
        "role": "employee",
    },
    "g4_emp": {
        "employee_id": "EMP006",
        "display_name": "Confirmed G4 Employee",
        "type": "full_time",
        "grade": "G4",
        "status": "confirmed",
        "role": "employee",
    },
    "g6_emp": {
        "employee_id": "EMP002",
        "display_name": "Confirmed G6 Employee",
        "type": "full_time",
        "grade": "G6",
        "status": "confirmed",
        "role": "employee",
    },
    "intern": {
        "employee_id": "EMP027",
        "display_name": "Intern",
        "type": "intern",
        "grade": None,
        "status": "active",
        "role": "employee",
    },
    "hr_admin": {
        "employee_id": "EMP001",
        "display_name": "HR Admin",
        "type": "full_time",
        "grade": "G7",
        "status": "confirmed",
        "role": "hr_admin",
    },
}


def prompt_password(username, display_name):
    """Prompt securely until a non-empty confirmed password is entered."""
    while True:
        password = getpass.getpass(f"Set password for {username} ({display_name}): ")
        if not password:
            print("Password cannot be empty.")
            continue
        confirm = getpass.getpass(f"Confirm password for {username}: ")
        if password != confirm:
            print("Passwords did not match. Try again.")
            continue
        return password


def main():
    users = {}
    print("Setting up demo users. Passwords are salted and hashed into users.json.\n")
    for username, profile in DEMO_PROFILES.items():
        password = prompt_password(username, profile["display_name"])
        salt, password_hash = hash_password(password)
        users[username] = {
            **profile,
            "salt": salt,
            "password_hash": password_hash,
        }

    with open(DEFAULT_USERS_PATH, "w", encoding="utf-8") as f:
        json.dump(users, f, indent=2)
    print(f"\nSaved {len(users)} hashed demo users to {DEFAULT_USERS_PATH}")


if __name__ == "__main__":
    main()
