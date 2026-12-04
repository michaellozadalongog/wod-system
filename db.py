import json
import os
import sqlite3


def _load_env(path=".env"):
    """Reads KEY=VALUE lines from .env when running without Docker (e.g. on a Mac). Real env vars win."""
    if not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        if v:
            os.environ.setdefault(k.strip(), v)


_load_env()

DB_PATH = os.getenv("WOD_DB", "wod.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS clients(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, industry TEXT, city TEXT, phone TEXT,
  website TEXT, tone TEXT DEFAULT 'friendly, local, professional', services TEXT,
  hours TEXT DEFAULT '{"mon":["09:00","17:00"],"tue":["09:00","17:00"],"wed":["09:00","17:00"],"thu":["09:00","17:00"],"fri":["09:00","17:00"]}',
  slot_minutes INTEGER DEFAULT 60, faq TEXT, monthly_fee REAL DEFAULT 0,
  public_key TEXT UNIQUE, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS reviews(
  id INTEGER PRIMARY KEY, client_id INTEGER, author TEXT, rating INTEGER, text TEXT,
  draft TEXT, status TEXT DEFAULT 'draft', created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS posts(
  id INTEGER PRIMARY KEY, client_id INTEGER, topic TEXT, draft TEXT,
  status TEXT DEFAULT 'draft', created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS ads(
  id INTEGER PRIMARY KEY, client_id INTEGER, platform TEXT, goal TEXT, draft TEXT,
  status TEXT DEFAULT 'draft', created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS chats(
  id INTEGER PRIMARY KEY, client_id INTEGER, session TEXT, role TEXT, content TEXT,
  created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS leads(
  id INTEGER PRIMARY KEY, client_id INTEGER, name TEXT, contact TEXT, note TEXT,
  source TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS bookings(
  id INTEGER PRIMARY KEY, client_id INTEGER, name TEXT, contact TEXT, service TEXT,
  start TEXT, status TEXT DEFAULT 'booked', created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS interviews(
  id INTEGER PRIMARY KEY, session TEXT UNIQUE, answers TEXT DEFAULT '[]', summary TEXT,
  status TEXT DEFAULT 'open', created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS ledger(
  id INTEGER PRIMARY KEY, client_id INTEGER, kind TEXT CHECK(kind IN ('income','expense')),
  amount REAL, category TEXT, memo TEXT, date TEXT DEFAULT (date('now')));
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY, action TEXT, detail TEXT, ip TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
"""


def conn():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    return c


def init():
    with conn() as c:
        c.executescript(SCHEMA)


def rows(sql, args=()):
    with conn() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def row(sql, args=()):
    r = rows(sql, args)
    return r[0] if r else None


def run(sql, args=()):
    with conn() as c:
        cur = c.execute(sql, args)
        return cur.lastrowid


def audit(action, detail="", ip=""):
    run("INSERT INTO audit(action,detail,ip) VALUES(?,?,?)", (action, json.dumps(detail)[:2000], ip))
