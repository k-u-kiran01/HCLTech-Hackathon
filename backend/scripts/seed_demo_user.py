"""
Idempotent helper to seed the prefilled frontend demo user into `data/codesense.db`.

Usage (from `backend/`):
    python scripts/seed_demo_user.py

Uses the exact same bcrypt password hashing and SQLite CRUD path as POST /api/auth/register.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.auth.security import hash_password
from app.db.crud import create_user, get_user_by_email, get_user_by_username
from app.db.database import SessionLocal, init_db

DEMO_USERNAME = "evaluator"
DEMO_EMAIL = "evaluator@codesense.dev"
DEMO_PASSWORD = "CodeSenseEval2026!"


def main() -> int:
    init_db()
    db = SessionLocal()
    try:
        existing = get_user_by_username(db, DEMO_USERNAME) or get_user_by_email(db, DEMO_EMAIL)
        if existing is not None:
            print(f"Demo user already exists: username={existing.username} email={existing.email} id={existing.user_id}")
            return 0
        user = create_user(
            db,
            username=DEMO_USERNAME,
            email=DEMO_EMAIL,
            password_hash=hash_password(DEMO_PASSWORD),
        )
        print(f"Seeded demo user: username={user.username} email={user.email} id={user.user_id}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
