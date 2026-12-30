# -*- coding: utf-8 -*-
"""Интеграция со статистикой OnSale (проект SalesRemote на внешнем сервере).

Отдельного REST API для чтения статистики в OnSale нет (см. docs/API.md проекта):
данные отдаются серверными страницами /analyst (роль ANALYST, принимает from/to)
и /admin (роль ADMIN, статистика за всё время), которые рендерятся через getGlobalStats.

Этот модуль входит через NextAuth credentials-логин по HTTP и читает готовую страницу:
сначала пробует вытащить точные поля из встроенного JSON (RSC payload Next.js),
запасной вариант — карточки StatCard в HTML.

Требуется указать в .env:
  ONSALE_URL=https://onsale.itinrf.ru
  ONSALE_EMAIL=<логин учётной записи OnSale, лучше с ролью ANALYST>
  ONSALE_PASSWORD=<пароль>
"""
import os
import re
import threading
import time

import requests

_STATE = {"last_attempt": 0.0, "last_error": None, "cache": None, "cache_at": 0.0, "cache_key": None}
_LOCK = threading.Lock()
CACHE_TTL = 300        # 5 минут
FAIL_BACKOFF = 900     # 15 минут после неудачного входа (защита от лимита попыток)


def _parse_money(s):
    if s is None:
        return 0.0
    s = re.sub(r"[^\d,.\-]", "", str(s).replace("\u00a0", "").replace(" ", ""))
    if not s:
        return 0.0
    if "," in s and "." in s:
        s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


def _from_rsc(html, field):
    # В RSC-потоке Next.js кавычки экранированы как \", но бывают и обычные
    m = re.search(r'\\?"' + field + r'\\?"\s*:\s*(-?\d+(?:\.\d+)?)', html)
    return float(m.group(1)) if m else None


def _parse_stats_html(html):
    order_count = _from_rsc(html, "orderCount")
    order_sum = _from_rsc(html, "orderSum")
    paid = _from_rsc(html, "paid")
    debt = _from_rsc(html, "debt")
    overdue = _from_rsc(html, "overdue")

    if order_count is None or order_sum is None:
        cards = re.findall(
            r'text-\[13px\][^"]*"[^>]*>([^<]+)</div>\s*<div[^>]*>([^<]+)</div>',
            html,
        )
        parsed = {label.strip(): val.strip() for label, val in cards}
        if order_count is None:
            order_count = _parse_money(parsed.get("Заказов"))
        if order_sum is None:
            order_sum = _parse_money(parsed.get("Сумма заказов"))
        if paid is None:
            paid = _parse_money(parsed.get("Оплачено"))
        if debt is None:
            debt = _parse_money(parsed.get("Задолженность"))

    by_status = []

    if order_count is None and order_sum is None:
        raise RuntimeError("Не удалось распознать блок статистики на странице OnSale (вёрстка страницы изменилась или нет прав).")

    return {
        "orders": float(order_count or 0.0),
        "sum": float(order_sum or 0.0),
        "paid": float(paid or 0.0),
        "debt": float(debt or 0.0),
        "overdue": float(overdue or 0.0),
        "by_status": by_status,
    }


def fetch_live(d1, d2):
    """-> (result_dict | None, error_message | None). result_dict['period_fixed']=True, если цифры не фильтруются по периоду."""
    base = (os.environ.get("ONSALE_URL") or "https://onsale.itinrf.ru").rstrip("/")
    email = os.environ.get("ONSALE_EMAIL", "").strip()
    pwd = os.environ.get("ONSALE_PASSWORD", "").strip()
    if not email or not pwd:
        return None, "Автоподключение к OnSale не настроено (укажите ONSALE_EMAIL и ONSALE_PASSWORD в .env — лучше учётную запись с ролью «Аналитик»)."

    cred_key = (base, email, pwd)
    now = time.time()
    with _LOCK:
        if _STATE["cache"] is not None and now - _STATE["cache_at"] < CACHE_TTL:
            return _STATE["cache"], None
        if _STATE["last_error"] and now - _STATE["last_attempt"] < FAIL_BACKOFF:
            return None, _STATE["last_error"]
        _STATE["last_attempt"] = now

        try:
            s = requests.Session()
            s.headers.update({"User-Agent": "CompanyDashboard/1.0 (OnSale stats reader)"})
            r = s.get(base + "/api/auth/csrf", timeout=15)
            r.raise_for_status()
            csrf = r.json().get("csrfToken")
            r = s.post(
                base + "/api/auth/callback/credentials",
                data={"email": email, "password": pwd, "csrfToken": csrf, "json": "true"},
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                timeout=20,
                allow_redirects=False,
            )
            if r.status_code not in (200, 302):
                raise RuntimeError(f"OnSale отклонил вход (HTTP {r.status_code}). Проверьте логин/пароль учётной записи.")
            sess = s.get(base + "/api/auth/session", timeout=15).json()
            user = sess.get("user") or {}
            if not user:
                raise RuntimeError("OnSale: сессия не создана (неверный логин или пароль).")

            role = (user.get("role") or "").upper()
            period_fixed = False
            scope_note = ""

            if role == "ADMIN":
                r = s.get(base + "/admin", timeout=30, allow_redirects=False)
                if r.status_code != 200:
                    raise RuntimeError(f"OnSale: страница /admin вернула HTTP {r.status_code}.")
                result = _parse_stats_html(r.text)
                # Попробуем получить данные за конкретный период, если у ADMIN вдруг откроется /analyst
                r2 = s.get(f"{base}/analyst?from={d1.isoformat()}&to={d2.isoformat()}", timeout=30, allow_redirects=False)
                if r2.status_code == 200 and "Аналитика продаж" in r2.text:
                    try:
                        result = _parse_stats_html(r2.text)
                        scope_note = "за выбранный период (роль ADMIN)"
                    except Exception:
                        period_fixed = True
                        scope_note = "за всё время — страница /admin у ADMIN не фильтруется по датам (для фильтрации по датам нужна учётная запись с ролью Аналитик)"
                else:
                    period_fixed = True
                    scope_note = "за всё время — страница /admin у ADMIN не фильтруется по датам (для фильтрации по датам нужна учётная запись с ролью Аналитик)"
            else:
                url = f"{base}/analyst?from={d1.isoformat()}&to={d2.isoformat()}"
                r = s.get(url, timeout=30, allow_redirects=False)
                if r.status_code in (302, 307):
                    loc = r.headers.get("Location", "")
                    raise RuntimeError(f"OnSale не пустил на /analyst (редирект на {loc}). Нужна роль ANALYST у учётной записи (текущая роль: {role or 'неизвестна'}).")
                if r.status_code != 200:
                    raise RuntimeError(f"OnSale: /analyst вернул HTTP {r.status_code}.")
                result = _parse_stats_html(r.text)
                scope_note = f"с сайта OnSale за {d1.strftime('%d.%m.%Y')} — {d2.strftime('%d.%m.%Y')} (учётка с ролью {role or 'ANALYST'})"

            result["period_fixed"] = period_fixed
            result["scope_note"] = scope_note
            _STATE["last_error"] = None
            _STATE["cache"] = result
            _STATE["cache_at"] = time.time()
            return result, None
        except Exception as e:
            _STATE["last_error"] = f"OnSale недоступен: {str(e)[:220]}"
            return None, _STATE["last_error"]
