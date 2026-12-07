"""Set a new password for an existing account (for a user who forgot theirs).

The new password is asked for twice at a prompt, so it never appears in the shell history.
Every session of the account ends (its token_version is raised), as after a password change.
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import ValidationError

from app.database import SessionLocal
from app.models.user import User
from app.schemas.user import PasswordChange
from app.utils.security import get_password_hash


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("email", help="Email address of an existing account")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        account = db.query(User).filter(User.email == args.email.strip().lower()).first()
        if account is None:
            parser.error(f"No account found for {args.email!r}")
        password = getpass.getpass("New password: ")
        if getpass.getpass("Repeat it: ") != password:
            parser.error("The passwords do not match")
        try:
            # Same rules as the app: 6-72 characters, at most 72 bytes.
            PasswordChange(current_password="-", new_password=password)
        except ValidationError as exc:
            parser.error(exc.errors()[0]["msg"])
        account.password_hash = get_password_hash(password)
        account.token_version = (account.token_version or 0) + 1
        db.commit()
        print(f"Password reset for {account.email}; its existing sessions have ended.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
