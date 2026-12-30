# -*- coding: utf-8 -*-
"""Flask-приложение дашборда результатов работы компании (с ролями и входом по паролю)."""
import calendar
import datetime as dt
import hashlib
import hmac
import json
import os
import secrets
import threading
import time

from flask import Flask, g, jsonify, redirect, request, session, send_from_directory

import auth
import sections
import storage

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(storage.DATA_DIR, "cache")
os.makedirs(CACHE_DIR, exist_ok=True)

app = Flask(__name__, static_folder="static", static_url_path="/static")
app.config.update(
    JSON_AS_ASCII=False,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=dt.timedelta(days=7),
    MAX_CONTENT_LENGTH=2 * 1024 * 1024,
)


def _secret_key():
    k = os.environ.get("DASHBOARD_SECRET_KEY", "").strip()
    if len(k) >= 32:
        return k
    k = secrets.token_hex(32)
    env_path = os.path.join(BASE_DIR, ".env")
    try:
        txt = open(env_path, encoding="utf-8-sig").read() if os.path.exists(env_path) else ""
        lines = [l for l in txt.splitlines() if not l.startswith("DASHBOARD_SECRET_KEY=")]
        lines.append(f"DASHBOARD_SECRET_KEY={k}")
        with open(env_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    except Exception:
        pass
    return k


app.secret_key = _secret_key()

# Создание стартовых пользователей при первом старте (пароли только в data/initial_users.json с правами 0600)
_SEED_PATH = auth.seed_initial_users()

MEM_CACHE = {}
CACHE_LOCK = threading.Lock()
CACHE_TTL = 600  # секунд
APP_CACHE_VER = "10"

_LOGIN_FAILS = {}
_LOGIN_LOCK = threading.Lock()


def _parse_date(s, default):
    try:
        return dt.date.fromisoformat(s)
    except Exception:
        return default


def _public_paths(path):
    return path in ("/login", "/api/health") or path.startswith("/static/") or (path == "/api/auth/login" and request.method == "POST")


@app.before_request
def _check_auth_and_csrf():
    path = request.path
    # защита от CSRF с внешних сайтов по Fetch Metadata
    if request.method in ("POST", "PUT", "DELETE") and request.headers.get("Sec-Fetch-Site") == "cross-site":
        return jsonify({"error": "Запрос с чужого сайта заблокирован"}), 403

    if _public_paths(path):
        return None

    uid = session.get("user_id")
    u = auth.get_user(uid) if uid else None
    if not u or not u.get("active"):
        session.clear()
        if path.startswith("/api/"):
            return jsonify({"error": "Требуется вход", "auth_required": True}), 401
        return redirect("/login")
    g.user = u

    if request.method in ("POST", "PUT", "DELETE") and path not in ("/api/auth/logout",):
        tok = request.headers.get("X-CSRF-Token", "")
        expected = session.get("csrf", "")
        if not tok or not expected or not hmac.compare_digest(tok, expected):
            return jsonify({"error": "Ошибка CSRF-токена — обновите страницу и попробуйте снова"}), 403
    return None


def _me_payload(u):
    csrf = session.get("csrf")
    if not csrf:
        csrf = secrets.token_urlsafe(24)
        session["csrf"] = csrf
    allowed_sections = None if u["role"] in ("admin", "director") else [u["section_id"]]
    return {
        "user": u,
        "csrf_token": csrf,
        "allowed_sections": allowed_sections,
        "can_edit_manual": u["role"] in ("admin", "section"),
        "can_manage_users": u["role"] == "admin",
    }


# --- Auth endpoints ---

@app.get("/login")
def login_page():
    if session.get("user_id") and auth.get_user(session["user_id"]):
        return redirect("/")
    return send_from_directory(app.static_folder, "login.html")


@app.post("/api/auth/login")
def api_login():
    body = request.get_json(force=True, silent=True) or {}
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")
    ip = request.remote_addr or "?"
    key = (ip, username.lower())
    now = time.time()
    with _LOGIN_LOCK:
        fails = [t for t in _LOGIN_FAILS.get(key, []) if now - t < 300]
        if len(fails) >= 5:
            wait = int(300 - (now - fails[0]) + 1)
            return jsonify({"error": f"Слишком много неверных попыток. Повторите через {wait} с."}), 429
    u = auth.verify_login(username, password)
    if not u:
        with _LOGIN_LOCK:
            _LOGIN_FAILS.setdefault(key, []).append(now)
        return jsonify({"error": "Неверный логин или пароль (или учётная запись отключена)"}), 401
    with _LOGIN_LOCK:
        _LOGIN_FAILS.pop(key, None)
    session.clear()
    session["user_id"] = u["id"]
    session["csrf"] = secrets.token_urlsafe(24)
    session.permanent = True
    return jsonify(_me_payload(u))


@app.post("/api/auth/logout")
def api_logout():
    session.clear()
    return jsonify({"ok": True})


@app.get("/api/auth/me")
def api_me():
    return jsonify(_me_payload(g.user))


@app.get("/api/users")
def api_users_get():
    if not g.user or g.user["role"] != "admin":
        return jsonify({"error": "Управление пользователями доступно только Администратору"}), 403
    return jsonify({"users": auth.list_users()})


@app.post("/api/users")
def api_users_post():
    if not g.user or g.user["role"] != "admin":
        return jsonify({"error": "Управление пользователями доступно только Администратору"}), 403
    body = request.get_json(force=True, silent=True) or {}
    try:
        if body.get("id"):
            uid = int(body["id"])
            u = auth.update_user(
                uid,
                full_name=body.get("full_name"),
                role=body.get("role"),
                section_id=body.get("section_id"),
                active=body.get("active"),
                new_password=body.get("new_password") or None,
                actor_id=g.user["id"],
            )
            return jsonify({"ok": True, "updated": u, "users": auth.list_users()})
        u = auth.create_user(
            body.get("username"),
            body.get("password"),
            body.get("role"),
            body.get("section_id") or "",
            body.get("full_name") or "",
        )
        return jsonify({"ok": True, "created": u, "created_password": body.get("password"), "users": auth.list_users()})
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


# --- Dashboard & data endpoints ---

def get_dashboard_payload(d1, d2, force_refresh=False):
    ver = storage.get_version()
    key = f"{APP_CACHE_VER}_{d1.isoformat()}_{d2.isoformat()}_{ver}"
    h = hashlib.md5(key.encode()).hexdigest()
    cache_file = os.path.join(CACHE_DIR, f"{h}.json")
    now = time.time()

    with CACHE_LOCK:
        hit = MEM_CACHE.get(key)
        if not force_refresh and hit and now - hit[0] < CACHE_TTL:
            payload = dict(hit[1])
            payload["meta"] = dict(payload["meta"], cached=True, cache_age_sec=int(now - hit[0]))
            return payload

    if not force_refresh and os.path.exists(cache_file):
        try:
            age = now - os.path.getmtime(cache_file)
            if age < CACHE_TTL:
                with open(cache_file, encoding="utf-8") as f:
                    payload = json.load(f)
                with CACHE_LOCK:
                    MEM_CACHE[key] = (now, payload)
                payload = dict(payload)
                payload["meta"] = dict(payload["meta"], cached=True, cache_age_sec=int(age))
                return payload
        except Exception:
            pass

    raw = sections.build_all_sections(d1, d2)
    ordered = [raw[sid] for sid, _, _, _ in sections.SECTIONS_META if sid != "overview" and sid in raw]

    prev_last = dt.date(d1.year, d1.month, 1) - dt.timedelta(days=1)
    p1 = dt.date(prev_last.year, prev_last.month, 1)
    p2 = min(prev_last, p1 + dt.timedelta(days=(d2 - d1).days))

    payload = {
        "meta": {
            "from": d1.isoformat(),
            "to": d2.isoformat(),
            "prev_from": p1.isoformat(),
            "prev_to": p2.isoformat(),
            "days": (d2 - d1).days + 1,
            "month_days": calendar.monthrange(d2.year, d2.month)[1],
            "generated_at": dt.datetime.now(sections.LOCAL_TZ).strftime("%d.%m.%Y %H:%M:%S"),
            "cached": False,
            "cache_age_sec": 0,
        },
        "sections": ordered,
        "sections_map": {s["id"]: s for s in ordered},
    }
    try:
        tmp = cache_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp, cache_file)
    except Exception:
        pass
    with CACHE_LOCK:
        MEM_CACHE[key] = (now, payload)
    return payload


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/api/health")
def health():
    return jsonify({"ok": True, "time": dt.datetime.now(sections.LOCAL_TZ).isoformat(), "version": "tco-roles-v2"})


@app.get("/api/dashboard")
def api_dashboard():
    today = sections.today_local()
    d1 = _parse_date(request.args.get("from", ""), dt.date(today.year, today.month, 1))
    d2 = _parse_date(request.args.get("to", ""), today)
    if d2 < d1:
        d1, d2 = d2, d1
    force = request.args.get("refresh") == "1"
    full = get_dashboard_payload(d1, d2, force)
    payload = {"meta": dict(full["meta"]), "sections": []}

    u = g.user
    if u["role"] == "section":
        payload["sections"] = [s for s in full["sections"] if s["id"] == u["section_id"]]
    else:
        payload["sections"] = full["sections"]
    return jsonify(payload)


@app.get("/api/meta")
def api_meta():
    u = g.user
    all_meta = [{"id": s[0], "title": s[1], "short": s[2], "icon": s[3]} for s in sections.SECTIONS_META]
    if u["role"] == "section":
        all_meta = [m for m in all_meta if m["id"] == u["section_id"]]
    return jsonify({
        "sections": all_meta,
        "today": sections.today_local().isoformat(),
        "current_month_start": dt.date(sections.today_local().year, sections.today_local().month, 1).isoformat(),
    })


@app.get("/api/manual")
def api_manual_get():
    if g.user["role"] == "director":
        return jsonify({"error": "Роль Директор — режим просмотра, ввод данных недоступен"}), 403
    month = request.args.get("month") or sections.today_local().strftime("%Y-%m")
    plans = storage.get_plans_map(month)
    yplans = storage.get_plans_map("year")
    pman = storage.get_period_manual(month)
    gman = storage.get_json("manual:global", {}) or {}

    if g.user["role"] == "section":
        allowed = sections.section_allowed_edit_keys(g.user["section_id"])
        plans = {k: v for k, v in plans.items() if sections.edit_key_allowed("plan", k, allowed)}
        yplans = {k: v for k, v in yplans.items() if sections.edit_key_allowed("year_plan", k, allowed)}
        pman = {k: v for k, v in pman.items() if sections.edit_key_allowed("period", k, allowed)}
        gman = {k: v for k, v in gman.items() if sections.edit_key_allowed("global", k, allowed) or k in allowed["lists"]}

    return jsonify({
        "month": month, "plans": plans, "year_plans": yplans, "period_manual": pman, "global_manual": gman,
    })


def _clean_value(v):
    if v is None:
        return None
    if isinstance(v, str):
        s = v.strip().replace(" ", "").replace(",", ".")
        if s == "":
            return None
        try:
            return float(s)
        except ValueError:
            return v.strip()
    if isinstance(v, (int, float)):
        return float(v)
    return v


@app.post("/api/manual")
def api_manual_post():
    if g.user["role"] == "director":
        return jsonify({"error": "Роль Директор — режим просмотра, изменение планов запрещено"}), 403
    body = request.get_json(force=True, silent=True) or {}

    if g.user["role"] == "section":
        allowed = sections.section_allowed_edit_keys(g.user["section_id"])
        checks = [
            ("plan", body.get("plans")), ("year_plan", body.get("year_plans")),
            ("period", body.get("period_manual")), ("global", body.get("global_manual")),
        ]
        for kind, mapping in checks:
            for k in (mapping or {}).keys():
                if kind == "global" and k in allowed["lists"]:
                    continue
                if not sections.edit_key_allowed(kind, k, allowed):
                    return jsonify({"error": f"Нет прав изменять показатель «{k}» чужого раздела"}), 403
        for lk in (body.get("lists") or {}).keys():
            if lk not in allowed["lists"]:
                return jsonify({"error": "Нет прав изменять этот список"}), 403

    month = str(body.get("month") or sections.today_local().strftime("%Y-%m"))
    if len(month) != 7 or month[4] != "-":
        return jsonify({"error": "Некорректный месяц (нужен YYYY-MM)"}), 400
    try:
        dt.date.fromisoformat(month + "-01")
    except ValueError:
        return jsonify({"error": "Некорректный месяц"}), 400

    if body.get("plans") is not None:
        cleaned = {k: _clean_value(v) for k, v in (body["plans"] or {}).items()}
        storage.set_plans_bulk(month, cleaned)
    if body.get("year_plans") is not None:
        cleaned = {k: _clean_value(v) for k, v in (body["year_plans"] or {}).items()}
        storage.set_plans_bulk("year", cleaned)
    if body.get("period_manual") is not None:
        cleaned = {}
        for k, v in (body["period_manual"] or {}).items():
            if isinstance(v, str) and k.endswith("note"):
                cleaned[k] = v.strip() or None
            else:
                cv = _clean_value(v)
                if isinstance(cv, str):
                    cleaned[k] = None
                else:
                    cleaned[k] = cv
        storage.set_period_manual(month, cleaned)
    gm = body.get("global_manual")
    lists = body.get("lists")
    if gm is not None or lists is not None:
        cur = storage.get_json("manual:global", {}) or {}
        if gm:
            for k, v in gm.items():
                cv = _clean_value(v)
                if cv is None or isinstance(cv, str):
                    cur.pop(k, None)
                else:
                    cur[k] = cv
        if lists:
            for lk, lv in lists.items():
                if lk not in ("kabaki_list", "hr_directions"):
                    continue
                if isinstance(lv, list):
                    clean_list = []
                    for item in lv:
                        s = str(item).strip().replace("|", "/")
                        if s and s not in clean_list:
                            clean_list.append(s)
                    if clean_list:
                        cur[lk] = clean_list
                    else:
                        cur.pop(lk, None)
        storage.set_json("manual:global", cur)
    return jsonify({"ok": True, "month": month})


if __name__ == "__main__":
    port = int(os.environ.get("DASHBOARD_PORT", "8090"))
    print(f"Дашборд запущен: http://localhost:{port} (в сети: http://0.0.0.0:{port})")
    app.run(host="0.0.0.0", port=port, threaded=True, debug=False)
