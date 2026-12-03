"""Runs the scheduled jobs inside Docker (no cron needed). Times are Hawaii time.
  Mon 07:00  weekly post drafts
  1st 08:00  monthly retainers (agency mode only)
  daily 02:30 backup (local + S3 if configured)
  every 10 min: review requests, scheduled posts, approved campaigns, video jobs
  1st 09:00  monthly owner reports
"""
import os
import time
import traceback
from datetime import datetime

os.environ.setdefault("TZ", "Pacific/Honolulu")
time.tzset()

import db  # noqa: E402
import jobs  # noqa: E402

SCHEDULE = [
    ("weekly", lambda d: d.weekday() == 0 and d.strftime("%H:%M") == "07:00", jobs.weekly),
    ("monthly", lambda d: d.day == 1 and d.strftime("%H:%M") == "08:00" and not os.getenv("BUSINESS_NAME"), jobs.monthly),
    ("backup", lambda d: d.strftime("%H:%M") == "02:30", jobs.backup),
    ("marketing", lambda d: d.minute % 10 == 0, jobs.marketing_tick),
    ("alerts", lambda d: d.minute % 5 == 0, jobs.alerts),
    ("reports", lambda d: d.day == 1 and d.strftime("%H:%M") == "09:00", jobs.reports),
]


def main():
    db.init()
    print("scheduler running", datetime.now())
    last = {}
    while True:
        now = datetime.now()
        stamp = now.strftime("%Y-%m-%d %H:%M")
        for name, due, fn in SCHEDULE:
            if due(now) and last.get(name) != stamp:
                last[name] = stamp
                try:
                    print(f"[{stamp}] running {name}")
                    fn()
                    db.audit(f"job.{name}", "ok")
                except Exception:
                    traceback.print_exc()
                    db.audit(f"job.{name}", "failed")
        time.sleep(20)


if __name__ == "__main__":
    main()
