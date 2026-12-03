"""Outcomes: what owners actually buy — saved time, more leads, higher sales.
Hours saved are ESTIMATES (minutes per task below, editable); leads and sales are counted from real records."""
from fastapi import APIRouter, Depends, Request

import db

router = APIRouter()
MINUTES = {  # typical time an owner/staffer would spend doing it by hand
    "review replies drafted": ("SELECT COUNT(*) n FROM reviews WHERE client_id=? AND created >= datetime('now', ?)", 5),
    "posts & captions drafted": ("SELECT COUNT(*) n FROM content WHERE client_id=? AND created >= datetime('now', ?)", 15),
    "Google posts drafted": ("SELECT COUNT(*) n FROM posts WHERE client_id=? AND created >= datetime('now', ?)", 15),
    "video scripts written": ("SELECT COUNT(*) n FROM scripts WHERE client_id=? AND created >= datetime('now', ?)", 45),
    "chat questions answered": ("SELECT COUNT(*) n FROM chats WHERE client_id=? AND role='assistant' AND created >= datetime('now', ?)", 3),
    "bookings taken automatically": ("SELECT COUNT(*) n FROM bookings WHERE client_id=? AND created >= datetime('now', ?)", 6),
    "texts & emails sent": ("SELECT COUNT(*) n FROM messages WHERE client_id=? AND status IN ('sent','log-only') AND created >= datetime('now', ?)", 2),
    "ad campaigns written": ("SELECT COUNT(*) n FROM ads WHERE client_id=? AND created >= datetime('now', ?)", 40),
}


def admin_dep(request: Request):
    from app import admin
    admin(request.headers.get("authorization", ""))


def outcomes(cid, days=30):
    span = f"-{int(days)} days"
    tasks, minutes = [], 0
    for label, (sql, mins) in MINUTES.items():
        try:
            n = db.row(sql, (cid, span))["n"]
        except Exception:  # noqa: BLE001  (table not created yet)
            n = 0
        if n:
            tasks.append({"task": label, "count": n, "minutes": n * mins})
            minutes += n * mins
    leads = db.rows("SELECT source, COUNT(*) n FROM leads WHERE client_id=? AND created >= datetime('now', ?) GROUP BY source", (cid, span))
    new_customers = db.row("SELECT COUNT(*) n FROM customers WHERE client_id=? AND created >= datetime('now', ?)", (cid, span))["n"]
    online = db.row("SELECT COALESCE(SUM(amount),0) s, COUNT(*) n FROM ledger WHERE client_id=? AND category='online payment' "
                    "AND date >= date('now', ?)", (cid, span))
    square = db.row("SELECT COALESCE(SUM(amount),0) s, COUNT(*) n FROM ledger WHERE client_id=? AND category='square sale' "
                    "AND date >= date('now', ?)", (cid, span))
    bookings = db.row("SELECT COUNT(*) n FROM bookings WHERE client_id=? AND status='booked' AND created >= datetime('now', ?)", (cid, span))["n"]
    reviews_req = db.row("SELECT COUNT(*) n FROM review_requests WHERE client_id=? AND status='sent' AND created >= datetime('now', ?)", (cid, span))["n"]
    return {
        "days": days,
        "time": {"hours_saved_estimate": round(minutes / 60, 1), "tasks": tasks,
                 "note": "Estimate: count of automated tasks × typical minutes each"},
        "leads": {"total": sum(x["n"] for x in leads), "by_source": {x["source"]: x["n"] for x in leads},
                  "new_customers": new_customers, "review_requests_sent": reviews_req},
        "sales": {"online_payments": round(online["s"], 2), "online_orders": online["n"], "bookings": bookings,
                  "square_sales": round(square["s"], 2), "square_payments": square["n"]},
    }


@router.get("/api/clients/{cid}/outcomes", dependencies=[Depends(admin_dep)])
def get_outcomes(cid: int, days: int = 30):
    return outcomes(cid, max(1, min(days, 365)))
