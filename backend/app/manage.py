import argparse
from getpass import getpass
import os

from psycopg import connect, errors
from psycopg.rows import dict_row

from .auth import password_hash
from .db import initialize


def main():
    parser = argparse.ArgumentParser(description="Create a LabShelf login")
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--role", required=True, choices=["student", "manager"])
    args = parser.parse_args()
    if not args.name.strip() or "@" not in args.email.strip():
        parser.error("Supply a display name and a valid email.")
    password = getpass("Password (at least 12 characters): ")
    if len(password) < 12 or password != getpass("Confirm password: "):
        parser.error("Passwords must match and contain at least 12 characters.")
    try:
        with connect(os.environ["DATABASE_URL"], row_factory=dict_row) as conn:
            initialize(conn, demo=False)
            conn.execute("INSERT INTO accounts (email, display_name, role, password_hash) VALUES (%s,%s,%s,%s)",
                         (args.email.casefold().strip(), args.name.strip(), args.role, password_hash.hash(password)))
    except errors.UniqueViolation:
        parser.error("That email is already registered.")
    print("Account created.")


if __name__ == "__main__":
    main()
