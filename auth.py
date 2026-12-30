# -*- coding: utf-8 -*-
"""Пользователи, роли и хеширование паролей для дашборда (SQLite + PBKDF2-HMAC-SHA256)."""
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import stat
import threading

import storage

ROLE_LABELS = {
    "admin": "Админ",
    "director": "Директор",
    "section": "Раздел",
}

SECTION_LOGIN_SLUGS = {
    "retail": "retail",
    "opt": "opt",
    "meat": "meat",
    "sotka": "sotka",
    "direct": "direct",
    "suh": "suh",
    "mnf": "mnf",
    "co2": "co2",
    "comm_opt": "comm_opt",
    "kabaki": "horeca",
    "it": "it",
    "econ": "econ",
    "hr": "hr",
}

USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.\-]{2,32}$")
PBKDF2_ITERS = 200_000
_lock = threading.Lock()


def _hash_password(password, salt_hex):
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), PBKDF2_ITERS
    ).hex()


def _public_row(row):
    if row is None:
        return None
    (uid, username, full_name, _ph, _salt, role, section_id, active, created_at) = row
    import sections
    sec_title = ""
    if section_id:
        sec_title = next((m[1] for m in sections.SECTIONS_META if m[0] == section_id), section_id)
    return {
        "id": uid,
        "username": username,
        "full_name": full_name or "",
        "role": role,
        "role_label": ROLE_LABELS.get(role, role),
        "section_id": section_id or "",
        "section_title": sec_title,
        "active": bool(active),
        "created_at": created_at,
    }


_COLS = "id, username, full_name, password_hash, salt, role, section_id, active, created_at"


def list_users():
    with _lock:
        c = storage._conn()
        try:
            rows = c.execute(f"SELECT {_COLS} FROM users ORDER BY id").fetchall()
        finally:
            c.close()
    return [_public_row(r) for r in rows]


def get_user(uid):
    with _lock:
        c = storage._conn()
        try:
            row = c.execute(f"SELECT {_COLS} FROM users WHERE id = ?", (uid,)).fetchone()
        finally:
            c.close()
    return _public_row(row)


def _active_admin_count(exclude_id=None):
    c = storage._conn()
    try:
        if exclude_id is not None:
            row = c.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND active=1 AND id<>?", (exclude_id,)).fetchone()
        else:
            row = c.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND active=1").fetchone()
        return row[0]
    finally:
        c.close()


def _validate_role_section(role, section_id):
    import sections
    if role not in ("admin", "director", "section"):
        raise ValueError("Неизвестная роль")
    if role == "section":
        valid_ids = {m[0] for m in sections.SECTIONS_META if m[0] != "overview"}
        if section_id not in valid_ids:
            raise ValueError("Для роли раздела нужно выбрать корректный раздел")
        return section_id
    return ""


def create_user(username, password, role, section_id="", full_name=""):
    username = (username or "").strip()
    if not USERNAME_RE.match(username):
        raise ValueError("Логин: 2–32 символа (латиница, цифры, точка, дефис, подчёркивание)")
    if not password or len(password) < 8:
        raise ValueError("Пароль должен быть не короче 8 символов")
    section_id = _validate_role_section(role, section_id)
    salt = secrets.token_hex(16)
    ph = _hash_password(password, salt)
    now = dt.datetime.now().isoformat(timespec="seconds")
    with _lock:
        c = storage._conn()
        try:
            cur = c.execute(
                "INSERT INTO users (username, full_name, password_hash, salt, role, section_id, active, created_at) "
                "VALUES (?,?,?,?,?,?,1,?)",
                (username, (full_name or "").strip(), ph, salt, role, section_id, now),
            )
            uid = cur.lastrowid
            c.commit()
        except sqlite3.IntegrityError:
            raise ValueError(f"Пользователь с логином «{username}» уже существует")
        finally:
            c.close()
    return get_user(uid)


def update_user(uid, full_name=None, role=None, section_id=None, active=None, new_password=None, actor_id=None):
    cur_u = get_user(uid)
    if not cur_u:
        raise ValueError("Пользователь не найден")

    new_role = role or cur_u["role"]
    new_section = section_id if section_id is not None else cur_u["section_id"]
    new_section = _validate_role_section(new_role, new_section)
    new_active = cur_u["active"] if active is None else bool(active)

    if uid == actor_id and not new_active:
        raise ValueError("Нельзя деактивировать собственную учётную запись")
    if cur_u["role"] == "admin" and cur_u["active"] and (new_role != "admin" or not new_active):
        if _active_admin_count(exclude_id=uid) == 0:
            raise ValueError("Нельзя убрать или отключить последнего администратора")

    new_full = (full_name if full_name is not None else cur_u["full_name"]).strip()
    ph = salt = None
    if new_password:
        if len(new_password) < 8:
            raise ValueError("Новый пароль должен быть не короче 8 символов")
        salt = secrets.token_hex(16)
        ph = _hash_password(new_password, salt)

    with _lock:
        c = storage._conn()
        try:
            if ph:
                c.execute(
                    "UPDATE users SET full_name=?, role=?, section_id=?, active=?, password_hash=?, salt=? WHERE id=?",
                    (new_full, new_role, new_section, int(new_active), ph, salt, uid),
                )
            else:
                c.execute(
                    "UPDATE users SET full_name=?, role=?, section_id=?, active=? WHERE id=?",
                    (new_full, new_role, new_section, int(new_active), uid),
                )
            c.commit()
        finally:
            c.close()
    return get_user(uid)


def verify_login(username, password):
    uname = (username or "").strip()
    with _lock:
        c = storage._conn()
        try:
            row = c.execute(
                f"SELECT {_COLS} FROM users WHERE username = ? COLLATE NOCASE", (uname,)
            ).fetchone()
        finally:
            c.close()
    if not row:
        # выравнивание времени ответа при несуществующем логине
        _hash_password(password or "", "0" * 32)
        return None
    active = bool(row[7])
    ok = hmac.compare_digest(row[3], _hash_password(password or "", row[4]))
    if not active or not ok:
        return None
    return _public_row(row)


def _gen_password():
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
    return "".join(secrets.choice(alphabet) for _ in range(10))


def seed_initial_users():
    """При пустой таблице users создаёт Админа, Директора и по пользователю на каждый раздел.
    Начальные пароли НЕ пишутся в git и не выводятся в stdout — сохраняются только в data/initial_users.json (0600)."""
    with _lock:
        c = storage._conn()
        try:
            n = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        finally:
            c.close()
    if n > 0:
        return None

    import sections
    created = []
    admin_pwd = os.environ.get("DASHBOARD_ADMIN_PASSWORD") or _gen_password()
    create_user("admin", admin_pwd, "admin", "", "Администратор")
    created.append({"username": "admin", "password": admin_pwd, "role": "admin", "section": "Все разделы"})

    dir_pwd = os.environ.get("DASHBOARD_DIRECTOR_PASSWORD") or _gen_password()
    create_user("director", dir_pwd, "director", "", "Директор")
    created.append({"username": "director", "password": dir_pwd, "role": "director", "section": "Просмотр всех разделов"})

    for sid, title, short, _ico in sections.SECTIONS_META:
        if sid == "overview":
            continue
        login = SECTION_LOGIN_SLUGS.get(sid, sid)
        pwd = _gen_password()
        create_user(login, pwd, "section", sid, f"Руководитель: {short}")
        created.append({"username": login, "password": pwd, "role": "section", "section": title})

    out_path = os.path.join(storage.DATA_DIR, "initial_users.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(created, f, ensure_ascii=False, indent=2)
    try:
        os.chmod(out_path, stat.S_IRUSR | stat.S_IWUSR)
    except Exception:
        pass
    return out_path
