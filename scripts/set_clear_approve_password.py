"""Set (or reset) a user's "clear approve" password in a tenant DB.

The password lets that portal user modify an APPROVED daily attendance record
(Modify button on View Attendance). It is stored bcrypt-hashed in clear_approve.

Usage (from the repo root):
    .venv/bin/python scripts/set_clear_approve_password.py <tenant_db> <user_id>
    .venv/bin/python scripts/set_clear_approve_password.py <tenant_db> <user_id> --disable

The password is asked for interactively, so it never lands in shell history.
"""
import argparse
import getpass
import os
import re
import sys

import pymysql
from dotenv import load_dotenv
from passlib.context import CryptContext

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tenant_db")
    ap.add_argument("user_id", type=int)
    ap.add_argument("--disable", action="store_true", help="deactivate the user's row")
    args = ap.parse_args()

    if not re.fullmatch(r"[A-Za-z0-9_]+", args.tenant_db):
        sys.exit("invalid database name")

    load_dotenv("env/database.env")
    load_dotenv(".env")
    conn = pymysql.connect(
        host=os.getenv("DATABASE_HOST"),
        port=int(os.getenv("DATABASE_PORT") or 3306),
        user=os.getenv("DATABASE_USER"),
        password=os.getenv("DATABASE_PASSWORD"),
        database=args.tenant_db,
    )
    try:
        cur = conn.cursor()
        cur.execute("SELECT email_id FROM user_mst WHERE user_id = %s", (args.user_id,))
        user = cur.fetchone()
        if not user:
            sys.exit(f"user_id {args.user_id} not found in {args.tenant_db}.user_mst")

        if args.disable:
            cur.execute("UPDATE clear_approve SET active = 0 WHERE user_id = %s", (args.user_id,))
            conn.commit()
            print(f"clear_approve disabled for {user[0]}")
            return

        pw = getpass.getpass(f"Clear-approve password for {user[0]}: ")
        if len(pw) < 4:
            sys.exit("password too short")
        if pw != getpass.getpass("Repeat: "):
            sys.exit("passwords do not match")
        # One active row per user: update it if there is one, else add one.
        cur.execute(
            "UPDATE clear_approve SET password = %s WHERE user_id = %s AND active = 1",
            (pwd_context.hash(pw), args.user_id),
        )
        if cur.rowcount == 0:
            cur.execute(
                "INSERT INTO clear_approve (user_id, password, active) VALUES (%s, %s, 1)",
                (args.user_id, pwd_context.hash(pw)),
            )
        conn.commit()
        print(f"clear_approve password set for {user[0]} in {args.tenant_db}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
