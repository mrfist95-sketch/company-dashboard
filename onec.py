# -*- coding: utf-8 -*-
"""HTTP-клиент к сервисам mcp-1c баз 1С и нормализация единиц/веса/объёма."""
import base64
import concurrent.futures
import datetime as dt
import json
import os
import re
import time
import threading
import urllib.error
import urllib.request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DEFAULT_URLS = {
    "MNF": "http://10.0.142.119:10699/ManufakWork/hs/mcp-1c",
    "KAMIN": "http://10.0.1.4:80/maind/hs/mcp-1c",
    "UT": "http://10.0.142.119:10699/UT_RC_Work/hs/mcp-1c",
    "UNF": "http://10.0.142.119:10699/UNF_RC_Work/hs/mcp-1c",
    "SUH": "http://10.0.142.119:10699/KaminCrackers_Boy/hs/mcp-1c",
    "UNFPZ": "http://10.0.142.119:10699/UNFPZavod/hs/mcp-1c",
}


def load_dotenv():
    path = os.path.join(BASE_DIR, ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


load_dotenv()


def _creds(key):
    if key == "UNFPZ":
        user = os.environ.get("UNFPZ_HTTP_USER") or os.environ.get("TCO_UNF_HTTP_USER")
        pwd = os.environ.get("UNFPZ_HTTP_PASSWORD") or os.environ.get("TCO_UNF_HTTP_PASSWORD")
        url = os.environ.get("UNFPZ_HTTP_URL", DEFAULT_URLS["UNFPZ"])
    else:
        user = os.environ.get(f"TCO_{key}_HTTP_USER")
        pwd = os.environ.get(f"TCO_{key}_HTTP_PASSWORD")
        url = os.environ.get(f"TCO_{key}_HTTP_URL") or DEFAULT_URLS.get(key)
    return url, user, pwd


_QCACHE = {}
_QCACHE_LOCK = threading.Lock()
_QCACHE_TTL = 600


def query(key, sql, timeout=120, retries=3):
    """Выполняет запрос ВЫБРАТЬ -> (rows: list[dict], truncated: bool). Кэш в памяти 10 минут."""
    cache_k = (key, sql, timeout)
    now = time.time()
    with _QCACHE_LOCK:
        hit = _QCACHE.get(cache_k)
        if hit and now - hit[0] < _QCACHE_TTL:
            return hit[1], hit[2]
    url, user, pwd = _creds(key)
    if not url or not user or not pwd:
        raise RuntimeError(f"Не заданы параметры подключения для базы {key}")
    auth = "Basic " + base64.b64encode(f"{user}:{pwd}".encode("utf-8")).decode("ascii")
    body = json.dumps({"query": sql, "limit": 1000}, ensure_ascii=False).encode("utf-8")
    last_err = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(
                url.rstrip("/") + "/query",
                data=body,
                method="POST",
                headers={
                    "Authorization": auth,
                    "Content-Type": "application/json; charset=utf-8",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8-sig"))
            cols = data["columns"]
            rows = [dict(zip(cols, r)) for r in data["rows"]]
            tr = bool(data.get("truncated"))
            with _QCACHE_LOCK:
                if len(_QCACHE) > 1500:
                    _QCACHE.clear()
                _QCACHE[cache_k] = (time.time(), rows, tr)
            return rows, tr
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", "replace")[:300]
            except Exception:
                pass
            last_err = RuntimeError(f"1С {key} HTTP {e.code}: {detail or e.reason}")
            if e.code in (400, 401, 403, 404):
                raise last_err
        except Exception as e:
            last_err = e
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"1С {key}: {last_err}")


def lit(d, end=False):
    return "ДАТАВРЕМЯ(%d,%d,%d,%s)" % (
        d.year, d.month, d.day, "23,59,59" if end else "0,0,0",
    )


def qstr(s):
    return '"%s"' % str(s).replace('"', '""')


def in_list(values):
    vals = sorted({v for v in values if v is not None and str(v).strip() != ""})
    if not vals:
        return '("")'
    return "(" + ", ".join(qstr(v) for v in vals) + ")"


def _chunks(d1, d2, step_days):
    cur = d1
    while cur <= d2:
        end = min(cur + dt.timedelta(days=step_days - 1), d2)
        yield cur, end
        cur = end + dt.timedelta(days=1)


def query_chunked(key, tpl, d1, d2, step_days=7, max_workers=4):
    """Выполняет tpl с плейсхолдерами {D1} и {D2} кусками дат; при усечении дробит кусок на дни.
    Куски выполняются параллельно и склеиваются (агрегацию между кусками делает вызывающий)."""
    chunks = list(_chunks(d1, d2, step_days))

    def run_one(c1, c2):
        sql = tpl.format(D1=lit(c1), D2=lit(c2, True))
        rows, tr = query(key, sql)
        if tr or len(rows) >= 1000:
            if (c2 - c1).days == 0:
                raise RuntimeError(f"{key}: усечённый ответ за день {c1} — сузьте группировку")
            out = []
            for day in range((c2 - c1).days + 1):
                dd = c1 + dt.timedelta(days=day)
                r2, t2 = query(key, tpl.format(D1=lit(dd), D2=lit(dd, True)))
                if t2 or len(r2) >= 1000:
                    raise RuntimeError(f"{key}: усечённый ответ за день {dd}")
                out.extend(r2)
            return out
        return rows

    out = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = [ex.submit(run_one, a, b) for a, b in chunks]
        for f in futs:
            out.extend(f.result())
    return out


def fnum(v):
    if v is None or v == "":
        return 0.0
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def txt(v):
    return ("" if v is None else str(v)).strip()


# --- Пересчёт объёма и веса из базовой единицы и наименования ---

_L_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:литр[а-я]*|л)(?![а-яё])", re.IGNORECASE)
_ML_RE = re.compile(r"(\d{2,4})\s*мл\b", re.IGNORECASE)
_DAL_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*дал\b", re.IGNORECASE)
_KG_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*кг\b", re.IGNORECASE)
_G_RE = re.compile(r"(\d{2,4})\s*(?:гр|г)\b", re.IGNORECASE)
_GROUP_VOL_RE = re.compile(r"^\s*(\d+[.,]\d+)\s*(?:стекло|банка|пэт)", re.IGNORECASE)


def volume_liters(name, unit, qty, coef=1.0, group=""):
    """Литраж строки продаж/выпуска. Для базовой ед. 'л'/'кг' жидкости — количество, иначе из названия."""
    u = txt(unit).lower()
    base_qty = fnum(qty) * (fnum(coef) or 1.0)
    if u == "л" or u.startswith("литр"):
        return base_qty
    if u == "дал":
        return base_qty * 10.0
    if u in ("мл",):
        return base_qty / 1000.0
    # Для штучной тары ищем объём упаковки в наименовании (или в группе тары)
    s = txt(name)
    m = _DAL_RE.search(s)
    if m:
        return base_qty * float(m.group(1).replace(",", ".")) * 10.0
    m = _L_RE.search(s)
    if m:
        return base_qty * float(m.group(1).replace(",", "."))
    m = _ML_RE.search(s)
    if m:
        return base_qty * float(m.group(1).replace(",", ".")) / 1000.0
    m = _GROUP_VOL_RE.match(txt(group))
    if m:
        return base_qty * float(m.group(1).replace(",", "."))
    if u in ("кг", "килограмм"):
        return base_qty  # условный пересчёт веса пива/воды (1 кг ≈ 1 л)
    return 0.0


def weight_kg(name, unit, qty, coef=1.0):
    """Вес строки в кг: по базовой единице либо по весу упаковки из наименования (для шт/упак)."""
    u = txt(unit).lower()
    base_qty = fnum(qty) * (fnum(coef) or 1.0)
    if u == "кг" or u.startswith("килограмм"):
        return base_qty
    if u in ("г", "гр", "грамм"):
        return base_qty / 1000.0
    if u in ("т", "тонна", "тонны"):
        return base_qty * 1000.0
    if u in ("л", "литр"):
        return base_qty  # условно для пива/воды
    s = txt(name)
    m = _KG_RE.search(s)
    if m:
        return base_qty * float(m.group(1).replace(",", "."))
    m = _G_RE.search(s)
    if m:
        return base_qty * float(m.group(1).replace(",", ".")) / 1000.0
    return 0.0
