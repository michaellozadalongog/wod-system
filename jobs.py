"""Scheduled jobs. In Docker these run automatically from scheduler.py.
Manual use:  python jobs.py weekly | monthly | backup | restore <file-or-s3-key>
"""
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import db
from app import invoice_run

BACKUP_DIR = Path(os.getenv("BACKUP_DIR", "backups"))
BUCKET = os.getenv("BACKUP_BUCKET", "")          # optional S3 bucket for off-site copies
SITE = os.getenv("SITE_ID", "default")            # folder per business inside the bucket


def weekly():
    import marketing
    for name, n in marketing.weekly_all().items():
        print(f"{name}: {n} content pieces planned for the week")


def marketing_tick():
    import marketing
    print(marketing.every_10_min())


def alerts():
    import emergency
    print("alerts:", emergency.poll_alerts())


def reports():
    import marketing
    print("reports:", marketing.monthly_reports())


def monthly():
    print(invoice_run())


def backup():
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    dest = BACKUP_DIR / f"wod-{datetime.now():%Y%m%d-%H%M}.db"
    src, out = sqlite3.connect(db.DB_PATH), sqlite3.connect(dest)
    src.backup(out)  # safe online copy even while the app is writing
    out.close(); src.close()
    for old in sorted(BACKUP_DIR.glob("wod-*.db"))[:-30]:
        old.unlink()
    print("local backup ->", dest)
    if BUCKET:
        import boto3
        key = f"{SITE}/{dest.name}"
        boto3.client("s3").upload_file(str(dest), BUCKET, key, ExtraArgs={"ServerSideEncryption": "AES256"})
        print(f"off-site backup -> s3://{BUCKET}/{key}")


def restore(name):
    path = Path(name)
    if not path.exists() and BUCKET:
        import boto3
        path = BACKUP_DIR / Path(name).name
        boto3.client("s3").download_file(BUCKET, name if "/" in name else f"{SITE}/{name}", str(path))
    src, out = sqlite3.connect(path), sqlite3.connect(db.DB_PATH)
    src.backup(out)
    out.close(); src.close()
    print("restored", path, "->", db.DB_PATH, "(restart the app)")


if __name__ == "__main__":
    db.init()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "weekly"
    if cmd == "restore":
        restore(sys.argv[2])
    else:
        {"weekly": weekly, "monthly": monthly, "backup": backup, "tick": marketing_tick, "reports": reports, "alerts": alerts}[cmd]()
