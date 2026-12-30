# -*- coding: utf-8 -*-
"""Локальное хранилище ручных планов и внешних/заглушечных показателей (SQLite)."""
import calendar
import datetime as dt
import json
import os
import sqlite3
import threading
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "dashboard.db")
os.makedirs(DATA_DIR, exist_ok=True)
_init_c = sqlite3.connect(DB_PATH, timeout=30)
_init_c.execute("PRAGMA journal_mode=WAL")
_init_c.close()

_lock = threading.Lock()
_CACHE_VER_KEY = "manual_version"


def _conn():
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.execute("CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL)")
    c.execute("CREATE TABLE IF NOT EXISTS plans (plan_key TEXT NOT NULL, month TEXT NOT NULL, value REAL NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY (plan_key, month))")
    c.execute("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL COLLATE NOCASE, full_name TEXT NOT NULL DEFAULT '', password_hash TEXT NOT NULL, salt TEXT NOT NULL, role TEXT NOT NULL, section_id TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL)")
    return c


def get_json(key, default=None):
    with _lock:
        c = _conn()
        try:
            row = c.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        finally:
            c.close()
    if row is None:
        return default
    try:
        return json.loads(row[0])
    except Exception:
        return default


def set_json(key, value):
    now = dt.datetime.now().isoformat(timespec="seconds")
    with _lock:
        c = _conn()
        try:
            c.execute(
                "INSERT INTO kv (key, value, updated_at) VALUES (?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (key, json.dumps(value, ensure_ascii=False), now),
            )
            ver = str(time.time())
            c.execute(
                "INSERT INTO kv (key, value, updated_at) VALUES (?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (_CACHE_VER_KEY, json.dumps(ver), now),
            )
            c.commit()
        finally:
            c.close()


def get_version():
    return get_json(_CACHE_VER_KEY, "0")


def months_between(d1, d2):
    cur = dt.date(d1.year, d1.month, 1)
    end = dt.date(d2.year, d2.month, 1)
    while cur <= end:
        yield cur
        cur = dt.date(cur.year + (1 if cur.month == 12 else 0), 1 if cur.month == 12 else cur.month + 1, 1)


def get_plan(plan_key, d1=None, d2=None, month_str=None):
    """Сумма плана за период с пропорцией по дням месяца. Если month_str задан (YYYY-MM) — план месяца."""
    with _lock:
        c = _conn()
        try:
            if month_str:
                row = c.execute("SELECT value FROM plans WHERE plan_key=? AND month=?", (plan_key, month_str)).fetchone()
                return row[0] if row else None
            total = 0.0
            found = False
            for m in months_between(d1, d2):
                dim = calendar.monthrange(m.year, m.month)[1]
                m_start = dt.date(m.year, m.month, 1)
                m_end = dt.date(m.year, m.month, dim)
                a = max(d1, m_start)
                b = min(d2, m_end)
                if b < a:
                    continue
                row = c.execute("SELECT value FROM plans WHERE plan_key=? AND month=?", (plan_key, m.strftime("%Y-%m"))).fetchone()
                if row is not None:
                    found = True
                    total += row[0] * ((b - a).days + 1) / dim
            return total if found else None
        finally:
            c.close()


def get_plans_map(month_str):
    with _lock:
        c = _conn()
        try:
            return {r[0]: r[1] for r in c.execute("SELECT plan_key, value FROM plans WHERE month=?", (month_str,)).fetchall()}
        finally:
            c.close()


def set_plans_bulk(month_str, mapping):
    now = dt.datetime.now().isoformat(timespec="seconds")
    with _lock:
        c = _conn()
        try:
            for k, v in mapping.items():
                if v is None or v == "":
                    c.execute("DELETE FROM plans WHERE plan_key=? AND month=?", (k, month_str))
                else:
                    c.execute(
                        "INSERT INTO plans (plan_key, month, value, updated_at) VALUES (?,?,?,?) "
                        "ON CONFLICT(plan_key, month) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                        (k, month_str, float(v), now),
                    )
            ver = str(time.time())
            c.execute(
                "INSERT INTO kv (key, value, updated_at) VALUES (?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (_CACHE_VER_KEY, json.dumps(ver), now),
            )
            c.commit()
        finally:
            c.close()


def get_period_manual(month_str):
    return get_json(f"manual:{month_str}", {}) or {}


def set_period_manual(month_str, mapping):
    cur = get_period_manual(month_str)
    for k, v in mapping.items():
        if v is None or v == "":
            cur.pop(k, None)
        else:
            cur[k] = v
    set_json(f"manual:{month_str}", cur)
    return cur
