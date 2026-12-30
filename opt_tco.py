# -*- coding: utf-8 -*-
"""Канал «Продажи Дистрибьютора» по методике TCO (chain2_opt.py, канал «Продажи Дистрибьютор»).

Перенесено из TCO в автономный модуль дашборда (работает без установленного TCO на сервере):
- подразделения: «Продажи Дистрибьютор» и все его потомки в Справочник.СтруктураПредприятия
  (без «РЦ Снекдом» и без «ПРЯМЫЕ ПРОДАЖИ»);
- продажи: РегистрНакопления.ВыручкаИСебестоимостьПродаж, выручка без НДС (W), количество (T);
  как в TCO в расчёт строк берутся позиции с количеством продаж > 0;
- цена входа ОПТ M: средняя цена закупки из РегистрНакопления.Закупки (СтоимостьБезНДС / Количество),
  с фолбэком TCO: период -> до 3 предыдущих равных периодов -> ближайший месяц с оборотом (до 12 мес. назад);
- ВП ОПТ = (N - M) * T = W - M*T, наценка = ВП / (W - ВП), рентабельность = ВП / W.
"""
import datetime as dt
import threading
import time

import onec
from onec import fnum, in_list, lit, qstr, txt

FALLBACK_STEPS = 3
NEAREST_MONTHS = 12

_LOCK = threading.Lock()
_MEM_CACHE = {}


def _cached(key, ttl, fn):
    now = time.time()
    with _LOCK:
        hit = _MEM_CACHE.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _LOCK:
        _MEM_CACHE[key] = (now, val)
    return val


def sub_units(parent_name="Продажи Дистрибьютор"):
    """Родитель + все потомки (рекурсивно), как chain2_opt._sub_units."""
    def load():
        rows, _ = onec.query("UT", "ВЫБРАТЬ Т.Наименование КАК Нм, Т.Родитель.Наименование КАК Род ИЗ Справочник.СтруктураПредприятия КАК Т")
        ch = {}
        for r in rows:
            ch.setdefault(txt(r["Род"]), []).append(txt(r["Нм"]))
        out = [parent_name]
        stack = [parent_name]
        while stack:
            cur = stack.pop()
            for child in ch.get(cur, []):
                if child and child not in out:
                    out.append(child)
                    stack.append(child)
        return out
    return _cached(("subs", parent_name), 3600, load)


def ut_purchases(d1, d2, codes=None):
    """Цены входа ОПТ: закупки УТ без фильтра поставщика. {код: {qty, cost, cost_vat, name}}."""
    flt = ""
    if codes:
        codes_sorted = sorted(c for c in codes if c)
        if not codes_sorted:
            return {}
        flt = f" И Т.АналитикаУчетаНоменклатуры.Номенклатура.Код IN {in_list(codes_sorted)}"

    def run_sql(a, b):
        sql = f"""
ВЫБРАТЬ Т.АналитикаУчетаНоменклатуры.Номенклатура.Код КАК Код,
Т.АналитикаУчетаНоменклатуры.Номенклатура.Наименование КАК Нм,
СУММА(Т.Количество) КАК Кол, СУММА(Т.СтоимостьБезНДС) КАК Ст, СУММА(Т.Стоимость) КАК СтН
ИЗ РегистрНакопления.Закупки КАК Т
ГДЕ Т.Период МЕЖДУ {lit(a)} И {lit(b, True)}{flt}
СГРУППИРОВАТЬ ПО Т.АналитикаУчетаНоменклатуры.Номенклатура.Код, Т.АналитикаУчетаНоменклатуры.Номенклатура.Наименование"""
        return onec.query_chunked("UT", sql.replace(lit(a), "{D1}").replace(lit(b, True), "{D2}"), a, b, step_days=7, max_workers=4)

    if codes:
        # как в TCO whole=True: сначала одним запросом на весь период (список кодов ограничивает строки)
        sql_all = f"""
ВЫБРАТЬ Т.АналитикаУчетаНоменклатуры.Номенклатура.Код КАК Код,
Т.АналитикаУчетаНоменклатуры.Номенклатура.Наименование КАК Нм,
СУММА(Т.Количество) КАК Кол, СУММА(Т.СтоимостьБезНДС) КАК Ст, СУММА(Т.Стоимость) КАК СтН
ИЗ РегистрНакопления.Закупки КАК Т
ГДЕ Т.Период МЕЖДУ {lit(d1)} И {lit(d2, True)}{flt}
СГРУППИРОВАТЬ ПО Т.АналитикаУчетаНоменклатуры.Номенклатура.Код, Т.АналитикаУчетаНоменклатуры.Номенклатура.Наименование"""
        try:
            r0, tr = onec.query("UT", sql_all, timeout=150)
        except Exception:
            r0, tr = [], True
        rows = r0 if (not tr and len(r0) < 1000) else run_sql(d1, d2)
    else:
        rows = run_sql(d1, d2)

    out = {}
    for r in rows:
        c = txt(r["Код"])
        if not c:
            continue
        o = out.setdefault(c, {"name": txt(r["Нм"]), "qty": 0.0, "cost": 0.0, "cost_vat": 0.0})
        o["qty"] += fnum(r["Кол"])
        o["cost"] += fnum(r["Ст"])
        o["cost_vat"] += fnum(r["СтН"])
    return out


def _prior(fetch, d1, d2, steps=FALLBACK_STEPS):
    length = (d2 - d1).days + 1
    res = [(0, fetch(d1, d2))]
    a, b = d1, d2
    for s in range(1, steps + 1):
        a, b = a - dt.timedelta(days=length), b - dt.timedelta(days=length)
        res.append((s, fetch(a, b)))
    return res


def _first(layers, key, test):
    for step, d in layers:
        v = d.get(key)
        if v is not None and test(v):
            return v, step
    return None, None


_PURCH_TEST = lambda v: v["qty"] > 0 and v["cost"] > 0


def _add_nearest(layers, keys, fetch, d1, d2, months=NEAREST_MONTHS):
    left = {k for k in keys if k and _first(layers, k, _PURCH_TEST)[0] is None}
    found = {}
    b = d1 - dt.timedelta(days=((d2 - d1).days + 1) * FALLBACK_STEPS + 1)
    for _ in range(months):
        if not left:
            break
        a = b.replace(day=1)
        for k, v in fetch(a, b, codes=left).items():
            if k in left and v["qty"] > 0 and v["cost"] > 0:
                found[k] = dict(v, month="%04d-%02d" % (a.year, a.month))
                left.discard(k)
        b = a - dt.timedelta(days=1)
    layers.append(("near", found))
    return layers


def sales_by_code(d1, d2, units):
    """Продажи УТ по кодам номенклатуры за весь период с пагинацией по коду (без потерь и усечений)."""
    unit_list = in_list(units)
    all_rows = []
    last = None
    page_size = 850
    while True:
        after = f' И Т.АналитикаУчетаНоменклатуры.Номенклатура.Код > {qstr(last)}' if last else ""
        sql = f"""
ВЫБРАТЬ ПЕРВЫЕ {page_size}
Т.АналитикаУчетаНоменклатуры.Номенклатура.Код КАК Код,
Т.АналитикаУчетаНоменклатуры.Номенклатура.Наименование КАК Нм,
Т.АналитикаУчетаНоменклатуры.Номенклатура.Родитель.Наименование КАК Гр,
Т.АналитикаУчетаНоменклатуры.Номенклатура.ТоварнаяКатегория.Наименование КАК Кат,
Т.АналитикаУчетаНоменклатуры.Номенклатура.ЕдиницаИзмерения.Наименование КАК Ед,
СУММА(Т.Количество) КАК Кол, СУММА(Т.СуммаВыручкиБезНДС) КАК Выр, СУММА(Т.СтоимостьБезНДС) КАК СебУТ
ИЗ РегистрНакопления.ВыручкаИСебестоимостьПродаж КАК Т
ГДЕ Т.Период МЕЖДУ {lit(d1)} И {lit(d2, True)} И Т.Активность И Т.Подразделение.Наименование IN {unit_list}{after}
СГРУППИРОВАТЬ ПО Т.АналитикаУчетаНоменклатуры.Номенклатура.Код,
Т.АналитикаУчетаНоменклатуры.Номенклатура.Наименование,
Т.АналитикаУчетаНоменклатуры.Номенклатура.Родитель.Наименование,
Т.АналитикаУчетаНоменклатуры.Номенклатура.ТоварнаяКатегория.Наименование,
Т.АналитикаУчетаНоменклатуры.Номенклатура.ЕдиницаИзмерения.Наименование
УПОРЯДОЧИТЬ ПО Т.АналитикаУчетаНоменклатуры.Номенклатура.Код"""
        rows, _ = onec.query("UT", sql, timeout=180)
        all_rows.extend(rows)
        if len(rows) < page_size or not rows:
            break
        new_last = txt(rows[-1]["Код"])
        if not new_last or new_last == last:
            break
        last = new_last
    return all_rows


_CALC_LOCK = threading.Lock()


def _prev_closed_unit_cost(d1, codes):
    """Учётная с/с продаж УТ за предыдущий календарный месяц (уже закрытый) для заданных кодов."""
    if not codes:
        return {}
    prev_end = dt.date(d1.year, d1.month, 1) - dt.timedelta(days=1)
    pp1 = dt.date(prev_end.year, prev_end.month, 1)
    out = {}
    codes_list = sorted(c for c in codes if c)
    for i in range(0, len(codes_list), 300):
        chunk = codes_list[i:i + 300]
        sql = f"""
ВЫБРАТЬ Т.АналитикаУчетаНоменклатуры.Номенклатура.Код КАК Код,
СУММА(Т.Количество) КАК Кол, СУММА(Т.СтоимостьБезНДС) КАК Себ
ИЗ РегистрНакопления.ВыручкаИСебестоимостьПродаж КАК Т
ГДЕ Т.Период МЕЖДУ {lit(pp1)} И {lit(prev_end, True)} И Т.АналитикаУчетаНоменклатуры.Номенклатура.Код IN {in_list(chunk)}
СГРУППИРОВАТЬ ПО Т.АналитикаУчетаНоменклатуры.Номенклатура.Код"""
        rows, _ = onec.query("UT", sql, timeout=120)
        for r in rows:
            c = txt(r["Код"])
            q, cost = fnum(r["Кол"]), fnum(r["Себ"])
            if q > 0 and cost > 0:
                out[c] = cost / q
    return out


def compute_channel(d1, d2, units=None):
    """Расчёт канала «Продажи Дистрибьютора» (кэш 5 мин, один расчёт на период при параллельных вызовах)."""
    if units is None:
        units = sub_units("Продажи Дистрибьютор")
    ck = ("channel_full", d1.isoformat(), d2.isoformat(), tuple(units))
    now = time.time()
    with _LOCK:
        hit = _MEM_CACHE.get(ck)
        if hit and now - hit[0] < 300:
            return hit[1]
    with _CALC_LOCK:
        with _LOCK:
            hit = _MEM_CACHE.get(ck)
            if hit and time.time() - hit[0] < 300:
                return hit[1]
        res = _compute_channel_uncached(d1, d2, units)
        with _LOCK:
            _MEM_CACHE[ck] = (time.time(), res)
        return res


def _compute_channel_uncached(d1, d2, units):
    raw_sales = sales_by_code(d1, d2, units)
    items = [r for r in raw_sales if fnum(r["Кол"]) > 0]
    codes = {txt(r["Код"]) for r in items if txt(r["Код"])}

    base_layers = _cached(("layers_data", d1.isoformat(), d2.isoformat()), 600, lambda: _prior(ut_purchases, d1, d2))
    layers = list(base_layers)
    need = [c for c in codes if _first(layers, c, _PURCH_TEST)[0] is None]
    if need:
        near_found = _cached(("near_found", d1.isoformat(), d2.isoformat()), 600, lambda: _add_nearest(list(layers), set(need), ut_purchases, d1, d2)[-1][1])
        layers = layers + [("near", {k: v for k, v in near_found.items() if k in need})]

    out_items = []
    for r in items:
        code = txt(r["Код"])
        T = fnum(r["Кол"])
        W = fnum(r["Выр"])
        N = W / T if T else 0.0
        up, ustep = _first(layers, code, _PURCH_TEST)
        M = None
        cost_basis = ""
        if up:
            M = up["cost"] / up["qty"]
            if ustep == "near":
                cost_basis = "закупки ближ. мес. (" + str(up.get("month", "")) + ")"
            elif ustep and ustep > 0:
                cost_basis = f"закупки (−{ustep} пер.)"
            else:
                cost_basis = "закупки периода"

        out_items.append({
            "code": code, "name": txt(r["Нм"]), "group": txt(r["Гр"]) or "—",
            "cat": txt(r["Кат"]) or "Без категории", "unit": txt(r["Ед"]),
            "qty": T, "rev": W, "N": N, "M": M, "cost_basis": cost_basis, "has_m": M is not None,
            "_cost_ut": fnum(r["СебУТ"]),
        })

    # Fallback для товаров вне закупок (собственная сборка ПЭТ, мелкие позиции): с/с УТ закрытого периода / прошлого месяца
    no_m = [r for r in out_items if not r["has_m"]]
    prev_uc = _prev_closed_unit_cost(d1, {r["code"] for r in no_m}) if no_m else {}
    for r in out_items:
        if r["has_m"]:
            r["profit"] = (r["N"] - r["M"]) * r["qty"]
            r["cost_m"] = r["rev"] - r["profit"]
        else:
            uc = prev_uc.get(r["code"])
            if uc is not None:
                r["cost_m"] = uc * r["qty"]
                r["profit"] = r["rev"] - r["cost_m"]
                r["cost_basis"] = "с/с УТ прошлого закрытого мес. (вне закупок)"
            elif r["_cost_ut"] > 0:
                r["cost_m"] = r["_cost_ut"]
                r["profit"] = r["rev"] - r["cost_m"]
                r["cost_basis"] = "с/с УТ периода (вне закупок)"
            else:
                r["cost_m"] = None
                r["profit"] = None
                r["cost_basis"] = "нет цены входа"

    valid = [r for r in out_items if r["profit"] is not None]
    total_rev = sum(r["rev"] for r in out_items)
    total_profit = sum(r["profit"] for r in valid)
    valid_rev = sum(r["rev"] for r in valid)
    profit_for_rate = sum(r["profit"] for r in valid)
    cost_for_rate = sum(r["cost_m"] for r in valid)
    markup_pct = (profit_for_rate / cost_for_rate * 100.0) if cost_for_rate > 0 else None
    margin_pct = (total_profit / total_rev * 100.0) if total_rev else None
    m_rev_share = (sum(r["rev"] for r in out_items if r["has_m"]) / total_rev * 100.0) if total_rev else 0.0

    by_group, by_cat = {}, {}
    for r in out_items:
        for store, key in ((by_group, r["group"]), (by_cat, r["cat"])):
            o = store.setdefault(key, {"name": key, "rev": 0.0, "profit": 0.0, "cost": 0.0, "qty": 0.0, "n": 0})
            o["rev"] += r["rev"]
            o["profit"] += r["profit"] or 0.0
            o["cost"] += (r["cost_m"] or 0.0)
            o["qty"] += r["qty"]
            o["n"] += 1
    for store in (by_group, by_cat):
        for o in store.values():
            o["markup_pct"] = (o["profit"] / o["cost"] * 100.0) if o["cost"] > 0 else None

    return {
        "items": out_items,
        "total_rev": total_rev,
        "total_profit": total_profit,
        "total_cost": cost_for_rate,
        "markup_pct": markup_pct,
        "margin_pct": margin_pct,
        "m_rev_share": m_rev_share,
        "by_group": by_group,
        "by_cat": by_cat,
    }
