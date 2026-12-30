# -*- coding: utf-8 -*-
"""
Чистая сырьевая себестоимость продукции Мануфактуры (БП МНФ) — через HTTP-сервис mcp-1c.

Учётная схема 1С (как «Справка-расчёт / Калькуляция себестоимости», ПРАВИЛА_ОТЧЕТА.MD, сверено с
эталонами август/сентябрь 2026): только сырьё — статья 2.1.1 по регистру Хозрасчетный; общее сырьё
подразделения (пустая продукция на 20.01 + закрытие 25 по ст. 2.1.1) распределяется по выпуску ГП и
полуфабрикатов в учётных единицах внутри подразделения; каскад полуфабрикатов счёта 21 (сусло, купаж,
сироп, бутылка ПЭТ 23.01) с партиями прошлых месяцев. Без накладных и НДС. Подробно — calc_month().

  * сервис отдаёт <=1000 строк — выборка режется по неделям, при усечении делится пополам (fetch_chunked);
  * произвольный период: unit_cost_for_period() считает помесячно и усредняет по выпуску;
  * fallback: нет выпуска в месяце -> с/с ближайшего месяца выпуска (метка 'fallback').

Использование:
  python mnf_raw_cost.py --month 2026-06
  python mnf_raw_cost.py --from 2026-05-15 --to 2026-07-10
"""
import os
import sys
import json
import argparse
import datetime
import calendar
import threading
from collections import defaultdict

import urllib.request
import onec as _onec

BEER_NG = "Производство пива"
RAW_ART = "2.1.1"
LIMIT = 1000


def _query(sql):
    return _onec.query("MNF", sql, timeout=300, retries=4)


def _lit(d, end=False):
    return "ДАТАВРЕМЯ(%d,%d,%d,%s)" % (d.year, d.month, d.day, "23,59,59" if end else "0,0,0")


def fetch_chunked(sql_tpl, d1, d2):
    """sql_tpl содержит {D1} и {D2}. Запрос выполняется по дням; если ответ усечён и интервал
    больше суток — делится пополам. Усечение в пределах одного дня -> RuntimeError (сузить запрос)."""
    out = []

    def rec(a, b):
        rows, trunc = _query(sql_tpl.format(D1=_lit(a), D2=_lit(b, True)))
        if trunc or len(rows) >= LIMIT:
            if a == b:
                raise RuntimeError("Усечённый ответ за один день %s — запрос нужно детализировать" % a)
            mid = a + (b - a) // 2
            rec(a, mid)
            rec(mid + datetime.timedelta(days=1), b)
        else:
            out.extend(rows)

    # сначала режем по неделям, чтобы не бить заведомо большие интервалы
    cur = d1
    while cur <= d2:
        end = min(cur + datetime.timedelta(days=6), d2)
        rec(cur, end)
        cur = end + datetime.timedelta(days=1)
    return out


# --- Учётная схема (= типовая калькуляция 1С «Справка-расчёт / Калькуляция себестоимости», ПРАВИЛА_ОТЧЕТА.MD) ---
# Регистр Хозрасчетный. На 20.01: субконто 1 — номенклатурная группа = подразделение («Производство пива» /
# «Производство Б/А напитков»), 2 — статья затрат, 3 — продукция (пусто — общие затраты подразделения).
_VT = "РегистрБухгалтерии.Хозрасчетный.ОборотыДтКт({D1}, {D2}, %s, , ) КАК О"

# сырьё: Дт 20.01 / 23.01 — Кт 10.xx
Q_RAW = """ВЫБРАТЬ О.СчетДт.Код КАК Дт, ПРЕДСТАВЛЕНИЕ(О.СубконтоДт1) КАК НГ, ПРЕДСТАВЛЕНИЕ(О.СубконтоДт2) КАК Ст,
    ПРЕДСТАВЛЕНИЕ(О.СубконтоДт3) КАК Пр, СУММА(О.СуммаОборот) КАК Сум
ИЗ """ + _VT % "" + """
ГДЕ О.СчетДт.Код В ("20.01", "23.01") И О.СчетКт.Код ПОДОБНО "10%"
СГРУППИРОВАТЬ ПО О.СчетДт.Код, ПРЕДСТАВЛЕНИЕ(О.СубконтоДт1), ПРЕДСТАВЛЕНИЕ(О.СубконтоДт2), ПРЕДСТАВЛЕНИЕ(О.СубконтоДт3)"""

# закрытие 25 на 20.01 (статья — субконто Кт1): статья 2.1.1 входит в пул пусто-НГ подразделения
Q_25 = """ВЫБРАТЬ ПРЕДСТАВЛЕНИЕ(О.СубконтоДт1) КАК НГ, ПРЕДСТАВЛЕНИЕ(О.СубконтоКт1) КАК Ст, СУММА(О.СуммаОборот) КАК Сум
ИЗ """ + _VT % "" + """
ГДЕ О.СчетДт.Код = "20.01" И О.СчетКт.Код = "25"
СГРУППИРОВАТЬ ПО ПРЕДСТАВЛЕНИЕ(О.СубконтоДт1), ПРЕДСТАВЛЕНИЕ(О.СубконтоКт1)"""

# выпуск: Дт 43 (ГП) / Дт 21 (полуфабрикаты) — Кт 20.01 / 23.01, количество в учётных единицах
Q_OUT = """ВЫБРАТЬ ПРЕДСТАВЛЕНИЕ(О.Регистратор) КАК Рег, О.Период КАК Пер, О.СчетДт.Код КАК Дт, О.СчетКт.Код КАК Кт,
    ПРЕДСТАВЛЕНИЕ(О.СубконтоДт1) КАК Пр, ПРЕДСТАВЛЕНИЕ(О.СубконтоКт1) КАК НГ, СУММА(О.КоличествоОборотДт) КАК Кол
ИЗ """ + _VT % "Регистратор" + """
ГДЕ О.СчетДт.Код В ("21", "43") И О.СчетКт.Код В ("20.01", "23.01")
СГРУППИРОВАТЬ ПО О.Регистратор, О.Период, О.СчетДт.Код, О.СчетКт.Код, ПРЕДСТАВЛЕНИЕ(О.СубконтоДт1), ПРЕДСТАВЛЕНИЕ(О.СубконтоКт1)"""

# списания полуфабрикатов Дт 20.01 — Кт 21: количество — в записи с пустой продукцией, марка — в стоимостной
Q_WO = """ВЫБРАТЬ ПРЕДСТАВЛЕНИЕ(О.Регистратор) КАК Рег, О.Период КАК Пер, ПРЕДСТАВЛЕНИЕ(О.СубконтоКт1) КАК ПФ,
    ПРЕДСТАВЛЕНИЕ(О.СубконтоДт3) КАК Пр, СУММА(О.КоличествоОборотКт) КАК Кол, СУММА(О.СуммаОборот) КАК Сум
ИЗ """ + _VT % "Регистратор" + """
ГДЕ О.СчетДт.Код = "20.01" И О.СчетКт.Код = "21"
СГРУППИРОВАТЬ ПО О.Регистратор, О.Период, ПРЕДСТАВЛЕНИЕ(О.СубконтоКт1), ПРЕДСТАВЛЕНИЕ(О.СубконтоДт3)"""


SEMI_LOOKBACK = 3           # мес. назад для полуфабриката, списанного из остатков прошлых месяцев
SEMI_ITER = 30              # итерации каскада полуфабрикатов 21 -> 21 (сироп -> купаж)


def _ts(v):
    """Период записи регистра: «01.09.2026 6:00:02» или ISO -> datetime (строки нельзя сравнивать как текст)."""
    v = str(v).strip()
    for fmt in ("%d.%m.%Y %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.datetime.strptime(v, fmt)
        except ValueError:
            pass
    raise ValueError("Неизвестный формат даты: %r" % v)


def _is_syrup(nm):
    return "сироп" in nm.lower()


def _add_use(use, mk, pf, k, share):
    u = use[mk][pf]
    u[0] += k * share                               # из выпуска месяца
    u[1] += k * (1 - share)                         # из остатков прошлых месяцев


def calc_month(y, m, prev_semi=None, detail=False):
    """Сырьевая с/с месяца по учётной схеме 1С. -> dict: unit (ГП -> с/с за учётную ед.), qty (выпуск ГП),
    semi (полуфабрикат -> с/с за ед. варки месяца), pool / base / rate (пул пусто-НГ, база, ставка по
    подразделениям), tn_total (пул всего), unmatched (списания без марки), match_share.
    prev_semi(имя) -> с/с полуфабриката прошлых месяцев или None.
      1. Пул подразделения = сырьё ст. 2.1.1 Дт 20.01 с пустой продукцией + закрытие 25 по ст. 2.1.1.
      2. База = выпуск ГП (Дт 43) + полуфабрикатов (Дт 21) Кт 20.01 в учётных ед. (без бутылки 23.01 и сиропа).
      3. С/с полуфабриката / ГП = (сырьё ст. 2.1.1 своей продукции + ставка × выпуск + переносы
         полуфабрикатов) / выпуск. Сырьё 23.01 (субконто 3 — материал) — на выпуск 23.01 (бутылка ПЭТ).
      4. Перенос = количество списания × с/с донора: в пределах выпуска месяца — по с/с месяца, превышение —
         по с/с прошлых месяцев; варка месяца после всех списаний — списаны остатки прошлых месяцев.
         Сироп — по учётной цене списания (закупочный). Списание без марки — пропорционально остальным
         списаниям того же полуфабриката за месяц.
    detail=True — ещё parts: {продукция: {raw, pool, qty, semi: [[п/ф, из месяца, из прошлых, с/с месяца, с/с прошлых]]}}
    (для примеров методики, в кэш не пишется)."""
    d1 = datetime.date(y, m, 1)
    d2 = datetime.date(y, m, calendar.monthrange(y, m)[1])

    raw, pool, aux = defaultdict(float), defaultdict(float), defaultdict(float)
    for r in fetch_chunked(Q_RAW, d1, d2):
        if not str(r["Ст"]).startswith(RAW_ART):
            continue
        s = float(r["Сум"] or 0)
        if r["Дт"] != "20.01":
            aux[r["НГ"]] += s                      # 23.01: субконто 3 — сам материал (преформа, колпачок)
        elif r["Пр"]:
            raw[r["Пр"]] += s
        else:
            pool[r["НГ"]] += s
    pool25 = defaultdict(float)                    # часть пула из закрытия счёта 25
    for r in fetch_chunked(Q_25, d1, d2):
        if str(r["Ст"]).startswith(RAW_ART):
            pool[r["НГ"]] += float(r["Сум"] or 0)
            pool25[r["НГ"]] += float(r["Сум"] or 0)

    qty, ng, acc = defaultdict(float), {}, {}
    base = defaultdict(float)
    doc_out = defaultdict(lambda: defaultdict(float))
    aux_q = defaultdict(lambda: defaultdict(float))
    ev = defaultdict(list)                         # полуфабрикат -> [(время, 0 выпуск / 1 списание)]
    for r in fetch_chunked(Q_OUT, d1, d2):
        k = float(r["Кол"] or 0)
        if not k:
            continue
        p = r["Пр"]
        qty[p] += k
        ng[p], acc[p] = r["НГ"], r["Дт"]
        ev[p].append((_ts(r["Пер"]), 0))
        if r["Кт"] == "23.01":
            aux_q[r["НГ"]][p] += k
        else:
            doc_out[r["Рег"]][p] += k
            if not _is_syrup(p):
                base[r["НГ"]] += k
    rate = {g: pool[g] / base[g] for g in pool if base.get(g)}
    for g, s in aux.items():
        tq = sum(aux_q[g].values())
        for p, k in aux_q[g].items():
            raw[p] += s * k / tq

    docs = defaultdict(lambda: {"t": None, "q": defaultdict(float), "marks": defaultdict(float)})
    wo, wo_sum = defaultdict(float), defaultdict(float)
    for r in fetch_chunked(Q_WO, d1, d2):
        d = docs[r["Рег"]]
        d["t"] = _ts(r["Пер"])
        k, s = float(r["Кол"] or 0), float(r["Сум"] or 0)
        if k:
            d["q"][r["ПФ"]] += k
            wo[r["ПФ"]] += k
        if r["Пр"] and s:
            d["marks"][r["Пр"]] += s
        wo_sum[r["ПФ"]] += s
    for d in docs.values():
        for pf in d["q"]:
            ev[pf].append((d["t"], 1))

    share = {}                                     # доля списания из выпуска месяца
    for pf, es in ev.items():
        outs = [t for t, kind in es if kind == 0]
        wos = [t for t, kind in es if kind == 1]
        if wos:
            share[pf] = 0.0 if not outs or min(outs) > max(wos) else min(1.0, qty.get(pf, 0.0) / wo[pf])

    # марка списания: стоимостная запись документа, иначе выпуск того же документа
    use = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
    loose = []
    for reg, d in docs.items():
        for pf, k in d["q"].items():
            tg = {mk: s for mk, s in d["marks"].items() if mk != pf} or \
                 {p: v for p, v in doc_out.get(reg, {}).items() if p != pf}
            tot = sum(tg.values())
            if not tot:
                loose.append((reg, pf, k))
                continue
            for mk, s in tg.items():
                _add_use(use, mk, pf, k * s / tot, share[pf])
    unmatched = []
    for reg, pf, k in loose:
        tg = {mk: v[pf][0] + v[pf][1] for mk, v in use.items() if pf in v}
        tot = sum(tg.values())
        if not tot:
            unmatched.append((reg, pf, "", k))
            continue
        for mk, s in tg.items():
            _add_use(use, mk, pf, k * s / tot, share[pf])

    semi_names = [p for p in qty if acc[p] == "21"]

    def own(p):
        return raw.get(p, 0.0) + (0.0 if _is_syrup(p) else rate.get(ng.get(p), 0.0) * qty[p])

    acc_price = {p: wo_sum[p] / wo[p] for p in semi_names if _is_syrup(p) and wo.get(p) and wo_sum.get(p)}
    prev_cache = {}

    def prev(pf):
        if pf not in prev_cache:
            prev_cache[pf] = prev_semi(pf) if prev_semi else None
        return prev_cache[pf]

    def transfer(pf, u):
        kc, kp = u
        pv = prev(pf) if kp else None
        if pv is None:                             # нет прошлых месяцев — с/с месяца, иначе учётная цена
            pv = semi.get(pf, wo_sum[pf] / wo[pf] if wo.get(pf) else 0.0)
        return kc * semi.get(pf, pv) + kp * pv

    semi = {p: own(p) / qty[p] for p in semi_names}
    for _ in range(SEMI_ITER):
        new = {p: acc_price[p] if p in acc_price else
               (own(p) + sum(transfer(pf, u) for pf, u in use[p].items())) / qty[p] for p in semi_names}
        done = all(abs(new[p] - semi[p]) < 1e-10 for p in semi_names)
        semi = new
        if done:
            break

    unit, out_qty = {}, {}
    for p in qty:
        if acc[p] == "43":
            out_qty[p] = qty[p]
            unit[p] = (own(p) + sum(transfer(pf, u) for pf, u in use[p].items())) / qty[p]
    tot_wo = sum(wo.values())
    res = {"unit": unit, "qty": out_qty, "semi": semi, "pool": dict(pool), "base": dict(base), "rate": rate,
            "tn_total": sum(pool.values()), "unmatched": unmatched,
            "match_share": 1 - sum(x[3] for x in unmatched) / tot_wo if tot_wo else 1.0}
    if detail:
        res["parts"] = {p: {"raw": raw.get(p, 0.0), "pool": own(p) - raw.get(p, 0.0), "qty": qty[p],
                            "semi": [[pf, u[0], u[1], semi.get(pf), prev(pf) if u[1] else None]
                                     for pf, u in use[p].items()]} for p in qty}
        res["pool25"] = dict(pool25)
    return res


_cache = {}
_cache_lock = threading.RLock()       # реентерабельный: calc_month под локом дёргает month_data прошлых месяцев (_prev_semi)
CACHE_VERSION = 3           # 3: учётная схема 1С (пул пусто-НГ по выпуску подразделения, регистр Хозрасчетный)
CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "mnf_raw_cost_cache.json")
os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)


def _disk_load():
    try:
        with open(CACHE_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if d.get("_version") == CACHE_VERSION else {"_version": CACHE_VERSION}
    except Exception:
        return {"_version": CACHE_VERSION}


def _prev_semi(y, m):
    """Поиск с/с полуфабриката в SEMI_LOOKBACK предыдущих месяцах (ближайший с выпуском)."""
    def f(name):
        for k in range(1, SEMI_LOOKBACK + 1):
            md = month_data(*_shift(y, m, -k))
            if name in md.get("semi", {}):
                return md["semi"][name]
        return None
    return f


def month_data(y, m):
    """Закрытые месяцы кэшируются на диск (mnf_raw_cost_cache.json); текущий и будущие — нет.
    Тело под локом: параллельные расчёты (сравнение периодов) не должны терять записи
    друг друга при перезаписи файла кэша."""
    if (y, m) in _cache:
        return _cache[(y, m)]
    with _cache_lock:
        if (y, m) in _cache:
            return _cache[(y, m)]
        return _month_data_locked(y, m)


def _month_data_locked(y, m):
    key = "%04d-%02d" % (y, m)
    closed = (y, m) < (datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).date().year, datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).date().month)
    disk = _disk_load() if closed else {}
    if key in disk:
        d = disk[key]
        d["unmatched"] = [tuple(x) for x in d.get("unmatched", [])]
    else:
        import time as _t
        _t0 = _t.time()
        d = calc_month(y, m, _prev_semi(y, m))
        if os.environ.get("TCO_VERBOSE"):
            print("  [МНФ с/с] %s рассчитан за %.0f с" % (key, _t.time() - _t0), file=sys.stderr, flush=True)
        if closed:
            disk[key] = d
            try:
                with open(CACHE_FILE, "w", encoding="utf-8") as f:
                    json.dump(disk, f, ensure_ascii=False)
            except Exception:
                pass
    _cache[(y, m)] = d
    return d


def _shift(y, m, k):
    t = y * 12 + (m - 1) + k
    return t // 12, t % 12 + 1


RAW_MAX_SHIFT = 24          # поиск ближайшего месяца выпуска, мес. в обе стороны (будущие не опрашиваются)


def unit_cost_for_period(d_from, d_to, names=None, max_shift=RAW_MAX_SHIFT, month_fn=None):
    """Сырьевая с/с за единицу за произвольный период.
    По каждому календарному месяцу периода берётся с/с месяца, взвешивание — по выпуску месяца.
    Нет выпуска в месяце -> ближайший месяц с выпуском (до max_shift в обе стороны), флаг fallback.
    Возвращает {имя: {"cost", "fallback", "months"}}; names=None — все продукты месяцев периода."""
    month_data_ = month_fn or month_data
    months = []
    y, m = d_from.year, d_from.month
    while (y, m) <= (d_to.year, d_to.month):
        months.append((y, m))
        y, m = _shift(y, m, 1)
    if names is None:
        names = set()
        for ym in months:
            names |= set(month_data_(*ym)["unit"])
    res = {}
    for nm in sorted(names):
        num = den = 0.0
        fb = False
        used = []
        for ym in months:
            md = month_data_(*ym)
            if nm in md["unit"]:
                w, c, src = md["qty"][nm], md["unit"][nm], ym
            else:
                w = c = src = None
                for k in range(1, max_shift + 1):       # ближайший: сначала раньше, затем позже
                    for sgn in (-1, 1):
                        ym2 = _shift(ym[0], ym[1], sgn * k)
                        if ym2 > (datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).date().year, datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).date().month):
                            continue                      # будущие месяцы не опрашиваем
                        md2 = month_data_(*ym2)
                        if nm in md2["unit"]:
                            w, c, src = 1.0, md2["unit"][nm], ym2
                            break
                    if src:
                        break
                fb = fb or bool(src)
            if src:
                num += c * w
                den += w
                used.append("%04d-%02d" % src)
        if den:
            res[nm] = {"cost": num / den, "fallback": fb, "months": used}
    return res


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--month")
    ap.add_argument("--from", dest="df")
    ap.add_argument("--to", dest="dt")
    a = ap.parse_args()
    if a.month:
        y, m = map(int, a.month.split("-"))
        md = month_data(y, m)
        print("продуктов: %d | пул пусто-НГ: %s | база: %s | ставка: %s | списаний без марки: %d" % (
            len(md["unit"]), md["pool"], md["base"], md["rate"], len(md["unmatched"])))
        for nm in sorted(md["semi"]):
            print("  п/ф %-66s с/с %.4f" % (nm[:66], md["semi"][nm]))
        for nm in sorted(md["unit"]):
            print("%-70s выпуск %10.1f  с/с %.4f" % (nm[:70], md["qty"][nm], md["unit"][nm]))
    else:
        d1 = datetime.date.fromisoformat(a.df)
        d2 = datetime.date.fromisoformat(a.dt)
        for nm, v in unit_cost_for_period(d1, d2).items():
            print("%-70s %.4f %s %s" % (nm[:70], v["cost"], "FALLBACK" if v["fallback"] else "", ",".join(v["months"])))


if __name__ == "__main__":
    main()
