# -*- coding: utf-8 -*-
"""Расчёт разделов дашборда из 1С и ручного хранилища."""
import calendar
import concurrent.futures
import datetime as dt
import traceback

import mnf_raw_cost
import onsale
import onec
import opt_tco
import storage
from onec import fnum, in_list, lit, qstr, txt, volume_liters, weight_kg

# ---------------------------------------------------------------------------
# Метаданные разделов (порядок в боковом меню)
# ---------------------------------------------------------------------------

SECTIONS_META = [
    ("overview", "Обзор компании", "Обзор", "grid"),
    ("retail", "Розничное направление", "Розница", "store"),
    ("opt", "Опт", "Опт", "truck"),
    ("meat", "Мясное производство", "Мясное произв.", "beef"),
    ("sotka", "Сотка", "Сотка", "shop"),
    ("direct", "Прямые продажи (Гарченко)", "Прямые продажи", "users"),
    ("suh", "Сухари", "Сухари", "box"),
    ("mnf", "Мануфактура", "Мануфактура", "factory"),
    ("co2", "Диоксид (углекислота)", "Диоксид", "co2"),
    ("comm_opt", "Коммерция ОПТ", "Коммерция ОПТ", "chart"),
    ("kabaki", "HoReCa", "HoReCa", "beer"),
    ("it", "ИТ — нарративный жанр", "ИТ (нарративный)", "cpu"),
    ("econ", "Экономисты", "Экономисты", "calc"),
    ("hr", "Персонал", "Персонал", "people"),
]

LOCAL_TZ = dt.timezone(dt.timedelta(hours=7), "Asia/Novosibirsk")


def today_local():
    return dt.datetime.now(LOCAL_TZ).date()


DEFAULT_HR_DIRECTIONS = [
    "Мануфактура", "Мясное производство", "Сухари", "Коммерция ОПТ",
    "Розница (СФМ)", "Сотка", "Прямые продажи", "Логистика", "HoReCa", "Администрация и ИТ",
]
DEFAULT_KABAKI = ["Точка 1", "Точка 2", "Точка 3"]

# ---------------------------------------------------------------------------
# Статические поля ручного ввода и планов по разделам
# ---------------------------------------------------------------------------

# key: (label, unit, format) — планы хранятся по месяцам (YYYY-MM)
PLAN_FIELDS = {
    "opt": [
        ("opt_rev", "План выручки ОПТ, ₽", "₽", "money"),
        ("opt_profit", "План прибыли (валового дохода) ОПТ, ₽", "₽", "money"),
    ],
    "meat": [
        ("meat_order_sum", "План заказов мясного направления, ₽", "₽", "money"),
        ("meat_ship_sum", "План отгрузки мясного направления, ₽", "₽", "money"),
    ],
    "sotka": [
        ("sotka_rev", "План выручки Сотки, ₽", "₽", "money"),
    ],
    "direct": [
        ("direct_rev", "План выручки прямых продаж, ₽", "₽", "money"),
        ("direct_weight", "План веса прямых продаж, кг", "кг", "kg"),
    ],
    "mnf": [
        ("mnf_liters", "План реализации Мануфактуры (объём), л", "л", "liters"),
        ("mnf_gross", "План валовой прибыли Мануфактуры, ₽", "₽", "money"),
        ("mnf_issue_liters", "Заявки на выпуск (заявленный объём), л", "л", "liters"),
    ],
    "co2": [
        ("co2_weight", "План Диоксида весом, кг", "кг", "kg"),
        ("co2_rev", "План Диоксида в деньгах (валом), ₽", "₽", "money"),
        ("co2_gross", "План валовой прибыли Диоксида (если отдельно), ₽", "₽", "money"),
    ],
    "comm_opt": [
        ("comm_gp_plan", "План валового дохода ОПТ (если отдельный от ОПТ), ₽", "₽", "money"),
        ("opt_tomsk_dal", "План Томского пива (разливного), дал", "дал", "num"),
        ("opt_keg_kg", "План по кеге весом (разливное пиво), л", "л", "liters"),
    ],
    "econ": [
        ("econ_gross_plan", "Валовая — план на месяц, ₽", "₽", "money"),
        ("econ_year_plan", "Годовой план валовой, ₽", "₽", "money"),
        ("econ_rent_plan", "Рентабельность — план, %", "%", "pct"),
    ],
}

# Ручные значения за период (по месяцу окончания периода)
PERIOD_MANUAL_FIELDS = {
    "opt": [
        ("onsale_orders", "OnSale: количество заказов, шт", "шт", "int"),
        ("onsale_sum", "OnSale: сумма заказов, ₽", "₽", "money"),
        ("onsale_paid", "OnSale: оплачено, ₽", "₽", "money"),
        ("onsale_debt", "OnSale: задолженность, ₽", "₽", "money"),
        ("warm_shelf_qty", "Тёплая полка: продажи штуками, шт", "шт", "int"),
    ],
    "econ": [
        ("econ_gross_fact", "Валовая — факт за период, ₽", "₽", "money"),
        ("econ_rent_fact", "Рентабельность — факт, %", "%", "pct"),
    ],
}

# Глобальные ручные значения (не зависят от выбранного месяца)
GLOBAL_MANUAL_FIELDS = {
    "retail": [
        ("cars_repair", "Машины в ремонте, ед.", "ед.", "int"),
        ("cars_online", "Машины на линии, ед.", "ед.", "int"),
    ],
}

# ---------------------------------------------------------------------------
# Контекст периода и вспомогательные функции
# ---------------------------------------------------------------------------


def make_ctx(d1, d2):
    prev_last_day = dt.date(d1.year, d1.month, 1) - dt.timedelta(days=1)
    p1 = dt.date(prev_last_day.year, prev_last_day.month, 1)
    span = (d2 - d1).days
    p2 = min(prev_last_day, p1 + dt.timedelta(days=span))
    month_str = d2.strftime("%Y-%m")
    dim = calendar.monthrange(d2.year, d2.month)[1]
    return {
        "d1": d1,
        "d2": d2,
        "p1": p1,
        "p2": p2,
        "days": (d2 - d1).days + 1,
        "month_days": dim,
        "month": month_str,
        "p_month": p1.strftime("%Y-%m"),
        "plan": lambda key: storage.get_plan(key, d1, d2),
        "manual": storage.get_period_manual(month_str),
        "gmanual": storage.get_json("manual:global", {}) or {},
        "shared": {},
    }


def rr(value, ctx):
    if value is None:
        return None
    return value / max(ctx["days"], 1) * ctx["month_days"]


def pct_change(cur, prev):
    if cur is None or prev is None or abs(prev) < 1e-9:
        return None
    return (cur - prev) / abs(prev) * 100.0


def ratio_pct(a, b):
    if a is None or b is None or abs(b) < 1e-9:
        return None
    return a / b * 100.0


def kpi(label, value, fmt="money", unit="", sub="", delta=None, delta_label="к прошлому месяцу",
        plan=None, plan_pct=None, hint="", section=None):
    return {
        "label": label, "value": value, "format": fmt, "unit": unit, "sub": sub,
        "delta": delta, "delta_label": delta_label, "plan": plan, "plan_pct": plan_pct,
        "hint": hint, "section": section,
    }


def table(title, columns, rows, bar_key=None, total=None, subtitle="", format="money"):
    return {
        "title": title, "subtitle": subtitle, "columns": columns, "rows": rows,
        "bar_key": bar_key, "total": total, "format": format,
    }


def col(key, label, kind="num", fmt="money"):
    return {"key": key, "label": label, "kind": kind, "format": fmt}


def section_base(sec_id, status="live", sources=None, notes=None):
    meta = next(m for m in SECTIONS_META if m[0] == sec_id)
    return {
        "id": sec_id, "title": meta[1], "short": meta[2], "icon": meta[3],
        "status": status, "sources": sources or [], "notes": notes or [],
        "kpis": [], "tables": [], "stubs": [], "extra_plan_fields": [], "extra_manual_fields": [],
    }


# --- Определение товарных категорий розницы Камина ---

def retail_category(g1, g2, g3):
    s = " | ".join(x for x in (g1, g2, g3) if x)
    sl = s.lower()
    if "щегловский пивовар" in sl or "щп" in sl or "щеглов" in sl:
        if "стекло" in sl:
            return "ЩП стекло"
        if "напитки" in sl and "розлив" not in sl:
            return "Напитки и соки"
        if "банка" in sl or "3л" in sl or "пиво тарное щп" in sl:
            return "ЩП прочее тарное"
        return "ЩП розлив"
    if "орех" in sl:
        return "Орехи"
    if "сухар" in sl or "гренк" in sl or "хрустящев" in sl or "сухари" in sl:
        return "Сухари и гренки"
    if "томское пиво" in sl and "розлив" in sl or "6.3 томское" in sl:
        return "Томское розлив"
    if "пиво тарное" in sl or "балтика" in sl or "сан инбев" in sl or "7 пиво тарное" in sl:
        return "Пиво тарное и банка"
    if "пиво розлив" in sl or "пивоварня" in sl or "сладовар" in sl or "розлив" in sl and "6." in sl:
        return "Пиво розлив (прочее)"
    if "мясн" in sl or "мясо весовое" in sl or "мясо штучное" in sl:
        return "Мясные закуски"
    if "рыба" in sl:
        return "Рыба"
    if "сыр" in sl and "сыръ" not in sl:
        return "Сыры"
    if any(k in sl for k in ("сигарет", "табак", "9.8.", "джи та ай", "джиТиАй".lower(), "филипп моррис", "империал тобакко")):
        return "Табак и сигареты"
    if "морожен" in sl or "мороженое" in sl or "замороз" in sl and "пицца" not in sl:
        if "морожен" in sl:
            return "Мороженое и заморозка"
    if "пицца" in sl or "кухня" in sl or "шаурма" in sl or "роллы" in sl or "сеты" in sl or "горячие закуски" in sl or "комбо" in sl or "кулинар" in sl:
        return "Кухня и кулинария"
    if "шоколад" in sl or "сладост" in sl or "жевательн" in sl or "кондитер" in sl:
        return "Сладости и шоколад"
    if "вода" in sl or "соки" in sl or "напитки б/а" in sl or "энергетик" in sl or "квас" in sl or "кофе" in sl or "чай" in sl:
        return "Вода, соки и напитки"
    if "снек" in sl or "чипсы" in sl or "семеч" in sl:
        return "Снеки и семечки"
    if "бутылки пэт" in sl or "пэт-тара" in sl or "бутылка пэт" in sl:
        return "ПЭТ-тара"
    return "Прочее"


# --- Справочники УТ с кэшем в памяти ---

_TTL_CACHE = {}


def cached_mem(key, ttl, fn):
    now = dt.datetime.now().timestamp()
    hit = _TTL_CACHE.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    val = fn()
    _TTL_CACHE[key] = (now, val)
    return val


def ut_subdivision_sets():
    def load():
        rows, _ = onec.query("UT", "ВЫБРАТЬ Т.Наименование КАК Н, Т.Родитель.Наименование КАК Р ИЗ Справочник.СтруктураПредприятия КАК Т")
        children = {}
        for r in rows:
            children.setdefault(txt(r["Р"]), []).append(txt(r["Н"]))

        def descendants(root):
            out = set()
            stack = [root]
            while stack:
                cur = stack.pop()
                for ch in children.get(cur, []):
                    if ch and ch not in out:
                        out.add(ch)
                        stack.append(ch)
            if root:
                out.add(root)
            return out

        direct = descendants("ПРЯМЫЕ ПРОДАЖИ")
        if len(direct) <= 1:
            direct |= {txt(r["Н"]) for r in rows if "прямы" in txt(r["Н"]).lower() and "продаж" in txt(r["Н"]).lower()}
        dist = descendants("Продажи Дистрибьютор") - direct
        opt = (dist | {"РЦ Снекдом"}) - direct
        return {"opt": opt, "direct": direct, "dist": dist}
    return cached_mem("ut_subs", 3600, load)


def ut_sales_cat_rows(d1, d2, units=None):
    where = f"Т.Период МЕЖДУ {lit(d1)} И {lit(d2, True)} И Т.Активность"
    if units is not None:
        where += f" И Т.Подразделение.Наименование В {in_list(units)}"
    sql = f"""
ВЫБРАТЬ Т.АналитикаУчетаНоменклатуры.Номенклатура.ТоварнаяКатегория.Наименование КАК Кат,
СУММА(Т.СуммаВыручкиБезНДС) КАК Выр, СУММА(Т.СтоимостьБезНДС) КАК Себ,
СУММА(Т.СуммаВыручки) КАК ВырНДС, СУММА(Т.Количество) КАК Кол
ИЗ РегистрНакопления.ВыручкаИСебестоимостьПродаж КАК Т
ГДЕ {where}
СГРУППИРОВАТЬ ПО Т.АналитикаУчетаНоменклатуры.Номенклатура.ТоварнаяКатегория.Наименование"""
    rows, _ = onec.query("UT", sql, timeout=150)
    out = {}
    for r in rows:
        cat = txt(r["Кат"]) or "Без категории"
        o = out.setdefault(cat, {"cat": cat, "rev": 0.0, "cost": 0.0, "rev_vat": 0.0, "qty": 0.0})
        o["rev"] += fnum(r["Выр"])
        o["cost"] += fnum(r["Себ"])
        o["rev_vat"] += fnum(r["ВырНДС"])
        o["qty"] += fnum(r["Кол"])
    return out


def ut_sales_items(where_extra, d1, d2, step_days=5):
    """Построчная выборка продаж УТ (агрегированная по товару/единице/категории) с отбором where_extra."""
    tpl = f"""
ВЫБРАТЬ Т.АналитикаУчетаНоменклатуры.Номенклатура.ТоварнаяКатегория.Наименование КАК Кат,
Т.АналитикаУчетаНоменклатуры.Номенклатура.Родитель.Наименование КАК Гр,
Т.АналитикаУчетаНоменклатуры.Номенклатура.Наименование КАК Нм,
Т.АналитикаУчетаНоменклатуры.Номенклатура.ЕдиницаИзмерения.Наименование КАК Ед,
Т.АналитикаУчетаНоменклатуры.Номенклатура.Марка.Наименование КАК Марка,
СУММА(Т.Количество) КАК Кол, СУММА(Т.СуммаВыручкиБезНДС) КАК Выр, СУММА(Т.СтоимостьБезНДС) КАК Себ
ИЗ РегистрНакопления.ВыручкаИСебестоимостьПродаж КАК Т
ГДЕ Т.Период МЕЖДУ {{D1}} И {{D2}} И Т.Активность AND_EXTRA
СГРУППИРОВАТЬ ПО
Т.АналитикаУчетаНоменклатуры.Номенклатура.ТоварнаяКатегория.Наименование,
Т.АналитикаУчетаНоменклатуры.Номенклатура.Родитель.Наименование,
Т.АналитикаУчетаНоменклатуры.Номенклатура.Наименование,
Т.АналитикаУчетаНоменклатуры.Номенклатура.ЕдиницаИзмерения.Наименование,
Т.АналитикаУчетаНоменклатуры.Номенклатура.Марка.Наименование""".replace("AND_EXTRA", where_extra or "")
    rows = onec.query_chunked("UT", tpl, d1, d2, step_days=step_days, max_workers=4)
    agg = {}
    for r in rows:
        key = (txt(r["Нм"]), txt(r["Ед"]), txt(r["Кат"]), txt(r["Гр"]), txt(r["Марка"]))
        o = agg.setdefault(key, {"name": key[0], "unit": key[1], "cat": key[2], "group": key[3], "brand": key[4], "qty": 0.0, "rev": 0.0, "cost": 0.0})
        o["qty"] += fnum(r["Кол"])
        o["rev"] += fnum(r["Выр"])
        o["cost"] += fnum(r["Себ"])
    return list(agg.values())


# ---------------------------------------------------------------------------
# 1. Розничное направление
# ---------------------------------------------------------------------------

def build_retail(ctx):
    sec = section_base("retail", "partial", ["Камин СФМ (15 розничных ИП, без ИП Ветровой)"], [
        "Розница — продажи всех розничных организаций Камина, кроме ИП Ветровой (Сотка считается отдельно). Выручка в Камине указана с НДС.",
        "Закуп — регистр «Закупки» Камина по тем же организациям и тем же категориям (сумма закупки с НДС).",
        "Машины и Логистика — данных в 1С нет: машины можно ввести вручную, логистика оставлена заглушкой.",
    ])
    d1s, d2s = lit(ctx["d1"]), lit(ctx["d2"], True)
    sales_sql = f"""
ВЫБРАТЬ Т.Номенклатура.Родитель.Наименование КАК Г1,
Т.Номенклатура.Родитель.Родитель.Наименование КАК Г2,
Т.Номенклатура.Родитель.Родитель.Родитель.Наименование КАК Г3,
СУММА(Т.ВыручкаОборот) КАК Выр, СУММА(Т.СебестоимостьОборот) КАК Себ, СУММА(Т.КоличествоОборот) КАК Кол
ИЗ РегистрНакопления.Продажи.Обороты({d1s},{d2s}) КАК Т
ГДЕ НЕ Т.Организация.Наименование ПОДОБНО "%Ветров%"
СГРУППИРОВАТЬ ПО Т.Номенклатура.Родитель.Наименование,
Т.Номенклатура.Родитель.Родитель.Наименование,
Т.Номенклатура.Родитель.Родитель.Родитель.Наименование"""
    purch_sql = f"""
ВЫБРАТЬ Т.Номенклатура.Родитель.Наименование КАК Г1,
Т.Номенклатура.Родитель.Родитель.Наименование КАК Г2,
Т.Номенклатура.Родитель.Родитель.Родитель.Наименование КАК Г3,
СУММА(Т.СтоимостьОборот) КАК Ст, СУММА(Т.КоличествоОборот) КАК Кол
ИЗ РегистрНакопления.Закупки.Обороты({d1s},{d2s}) КАК Т
ГДЕ НЕ Т.Организация.Наименование ПОДОБНО "%Ветров%"
СГРУППИРОВАТЬ ПО Т.Номенклатура.Родитель.Наименование,
Т.Номенклатура.Родитель.Родитель.Наименование,
Т.Номенклатура.Родитель.Родитель.Родитель.Наименование"""
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        f_sales = ex.submit(lambda: onec.query("KAMIN", sales_sql, timeout=150)[0])
        f_purch = ex.submit(lambda: onec.query("KAMIN", purch_sql, timeout=150)[0])
        sales_rows, purch_rows = f_sales.result(), f_purch.result()

    agg = {}
    for r in sales_rows:
        cat = retail_category(txt(r["Г1"]), txt(r["Г2"]), txt(r["Г3"]))
        o = agg.setdefault(cat, {"name": cat, "rev": 0.0, "cost": 0.0, "purch": 0.0})
        o["rev"] += fnum(r["Выр"])
        o["cost"] += fnum(r["Себ"])
    for r in purch_rows:
        cat = retail_category(txt(r["Г1"]), txt(r["Г2"]), txt(r["Г3"]))
        o = agg.setdefault(cat, {"name": cat, "rev": 0.0, "cost": 0.0, "purch": 0.0})
        o["purch"] += fnum(r["Ст"])

    rows = sorted(agg.values(), key=lambda x: -x["rev"])
    total_rev = sum(r["rev"] for r in rows)
    total_purch = sum(r["purch"] for r in rows)
    total_cost = sum(r["cost"] for r in rows)
    for r in rows:
        r["share"] = ratio_pct(r["rev"], total_rev)
        r["markup"] = ratio_pct(r["rev"] - r["cost"], r["cost"]) if r["cost"] > 0 else None

    gm = ctx["gmanual"]
    cars_rep = gm.get("cars_repair")
    cars_on = gm.get("cars_online")
    sec["kpis"] = [
        kpi("Выручка розницы (СФМ)", total_rev, "money", "₽", "с НДС, за вычетом возвратов", section="retail"),
        kpi("Закуп по тем же категориям", total_purch, "money", "₽", "с НДС, все поставщики Камина", section="retail"),
        kpi("Машины в ремонте", cars_rep, "int", "ед.", "вне 1С — ручной ввод", section="retail"),
        kpi("Машины на линии", cars_on, "int", "ед.", "вне 1С — ручной ввод", section="retail"),
    ]
    sec["tables"] = [
        table(
            "Выручка розницы и закуп по товарным категориям",
            [
                col("name", "Категория", "text"),
                col("rev", "Выручка, ₽", "bar", "money"),
                col("share", "Доля, %", "num", "pct"),
                col("purch", "Закуп, ₽", "num", "money"),
                col("markup", "Валовая маржа %", "num", "pct"),
            ],
            rows, bar_key="rev",
            total={"name": "Итого", "rev": total_rev, "share": 100.0, "purch": total_purch, "markup": ratio_pct(total_rev - total_cost, total_cost)},
        ),
    ]
    sec["stubs"] = [
        {
            "title": "Логистика",
            "badge": "Заглушка",
            "text": "Данных по логистике в 1С нет. Раздел зарезервирован: после выбора источника (учёт доставок, TMS или ручной журнал) сюда будут выводиться рейсы, стоимость доставки и загрузка транспорта.",
        }
    ]
    return sec


# ---------------------------------------------------------------------------
# 2. Опт
# ---------------------------------------------------------------------------

def _opt_tco_pair(ctx):
    """Канал «Продажи Дистрибьютор» из TCO за текущий и сравниваемый периоды."""
    cur = opt_tco.compute_channel(ctx["d1"], ctx["d2"])
    prev = opt_tco.compute_channel(ctx["p1"], ctx["p2"])
    return cur, prev


def build_opt(ctx):
    sec = section_base("opt", "partial", ["УТ Снекдом — канал «Продажи Дистрибьютор» (как в TCO)", "OnSale (внешний сервер)"], [
        "Раздел ОПТ считается аналогично каналу «Продажи дистрибьютора» из проекта TCO (отчёт «Сквозная с/с ОПТ»): подразделение «Продажи Дистрибьютор» и все его потомки (15 подразделений). «РЦ Снекдом» (продажи розничной сети ИП) и «ПРЯМЫЕ ПРОДАЖИ» в этот раздел не входят.",
        "Выручка W — без НДС по регистру продаж УТ (как в TCO, по позициям с количеством продаж > 0). Цена входа ОПТ M — средняя цена закупки без НДС из регистра «Закупки»: период → до 3 прошлых равных периодов → ближайший месяц до 12 мес. назад (слои с нулевой себестоимостью закупки пропускаются).",
        "Валовая прибыль/ВП ОПТ = Σ(N − M)·T — считается сразу по ценам закупок и не ждёт закрытия месяца. Наценка, % = ВП ÷ стоимость входа × 100 (п.28 AE в TCO), рентабельность = ВП ÷ выручка (п.29 AF).",
        "Ранрейт — прогноз на весь календарный месяц: факт за прошедшие дни ÷ количество дней × дни в месяце. Сравнение — с аналогичными днями прошлого месяца.",
    ])
    cur, prev = _opt_tco_pair(ctx)
    units = opt_tco.sub_units("Продажи Дистрибьютор")
    rev = cur["total_rev"]
    profit = cur["total_profit"]
    prev_rev = prev["total_rev"]
    prev_profit = prev["total_profit"]
    rev_plan = ctx["plan"]("opt_rev")
    profit_plan = ctx["plan"]("opt_profit")

    if cur["m_rev_share"] < 99.95:
        sec["notes"].append(f"На прямые закупочные цены входа приходится {cur['m_rev_share']:.1f}% выручки; остальные позиции (собственная сборка бутылок ПЭТ и товары вне закупок) оценены по учётной себестоимости продаж прошлого закрытого месяца.".replace(".", ","))

    ons, ons_err = onsale.fetch_live(ctx["d1"], ctx["d2"])
    m = ctx["manual"]
    ons_manual_used = ons is None
    ons_vals = ons or {
        "orders": m.get("onsale_orders"), "sum": m.get("onsale_sum"),
        "paid": m.get("onsale_paid"), "debt": m.get("onsale_debt"),
    }
    if ons_manual_used and ons_err:
        sec["notes"].append(ons_err + " Значения OnSale можно ввести вручную через кнопку «Планы и данные».")

    cats = []
    for c in sorted(cur["by_cat"].values(), key=lambda x: -x["rev"]):
        row = dict(c)
        row["share"] = ratio_pct(row["rev"], rev)
        cats.append(row)

    sec["kpis"] = [
        kpi("Ранрейт выручки ОПТ (прогноз мес.)", rr(rev, ctx), "money", "₽",
            f"факт за период: {rev:,.0f} ₽".replace(",", " "), pct_change(rev, prev_rev),
            plan=rev_plan, plan_pct=ratio_pct(rr(rev, ctx), rev_plan) if rev_plan else None, section="opt"),
        kpi("Ранрейт прибыли ОПТ (прогноз мес.)", rr(profit, ctx), "money", "₽",
            f"ВП ОПТ за период: {profit:,.0f} ₽".replace(",", " "),
            pct_change(profit, prev_profit), plan=profit_plan,
            plan_pct=ratio_pct(rr(profit, ctx), profit_plan) if profit_plan else None, section="opt"),
        kpi("Выручка ОПТ за период", rev, "money", "₽", "канал TCO «Продажи Дистрибьютор», без НДС", pct_change(rev, prev_rev), section="opt"),
        kpi("ВП ОПТ (валовая прибыль)", profit, "money", "₽",
            (f"наценка {cur['markup_pct']:.1f}% · рент-ть {cur['margin_pct']:.1f}%".replace(".", ",")) if cur["markup_pct"] is not None else "",
            pct_change(profit, prev_profit), section="opt"),
    ]

    sec["tables"] = [
        table(
            "Опт (дистрибьюторы) по категориям — в процентах и деньгах",
            [
                col("name", "Товарная категория", "text"),
                col("rev", "Выручка, ₽", "bar", "money"),
                col("share", "Доля, %", "num", "pct"),
                col("profit", "ВП ОПТ, ₽", "num", "money"),
                col("markup_pct", "Наценка, %", "num", "pct"),
            ],
            cats, bar_key="rev",
            total={"name": "Итого дистрибьюторы", "rev": rev, "share": 100.0 if rev else None, "profit": profit, "markup_pct": cur["markup_pct"]},
        )
    ]

    unit_filter = f" И Т.Подразделение.Наименование IN {in_list(units)}"
    meat_where = ' И Т.АналитикаУчетаНоменклатуры.Номенклатура.ТоварнаяКатегория.Наименование IN ("Мясные закуски", "Деликатес мясной")' + unit_filter
    syr_where = ' И Т.АналитикаУчетаНоменклатуры.Номенклатура.ТоварнаяКатегория.Наименование = "Сыры"' + unit_filter

    chains_sql_tpl = """
ВЫБРАТЬ Т.АналитикаУчетаПоПартнерам.Контрагент.Наименование КАК Контр,
СУММА(Т.СуммаВыручкиБезНДС) КАК Выр,
СУММА(ВЫБОР КОГДА Т.Подразделение.Наименование IN __DUNITS__ ТОГДА Т.СуммаВыручкиБезНДС ИНАЧЕ 0 КОНЕЦ) КАК ВырДист
ИЗ РегистрНакопления.ВыручкаИСебестоимостьПродаж КАК Т
ГДЕ Т.Период МЕЖДУ {D1} И {D2} И Т.Активность AND (
Т.АналитикаУчетаПоПартнерам.Контрагент.Наименование ПОДОБНО "%красритейл%" OR
Т.АналитикаУчетаПоПартнерам.Контрагент.Наименование ПОДОБНО "%торгсервис%" OR
Т.АналитикаУчетаПоПартнерам.Контрагент.Наименование ПОДОБНО "%бегемаг%")
СГРУППИРОВАТЬ ПО Т.АналитикаУчетаПоПартнерам.Контрагент.Наименование""".replace("__DUNITS__", in_list(units))

    def load_delic():
        items = ut_sales_items(meat_where, ctx["d1"], ctx["d2"])
        kg = sum(weight_kg(i["name"], i["unit"], i["qty"]) for i in items)
        rev_d = sum(i["rev"] for i in items)
        prev_kg = sum(weight_kg(i["name"], i["unit"], i["qty"]) for i in ut_sales_items(meat_where, ctx["p1"], ctx["p2"]))
        return kg, rev_d, prev_kg

    def load_syr():
        items = ut_sales_items(syr_where, ctx["d1"], ctx["d2"])
        s = sum(i["rev"] for i in items)
        kg = sum(weight_kg(i["name"], i["unit"], i["qty"]) for i in items)
        return s, kg

    def load_chains():
        rows = onec.query_chunked("UT", chains_sql_tpl, ctx["d1"], ctx["d2"], step_days=15, max_workers=3)
        groups = {k: [0.0, 0.0] for k in ("Красритейл", "Торгсервис", "Бегемаг")}
        for r in rows:
            nm = txt(r["Контр"]).lower()
            for key in groups:
                if key.lower() in nm:
                    groups[key][0] += fnum(r["Выр"])
                    groups[key][1] += fnum(r["ВырДист"])
                    break
        return groups

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        f1 = ex.submit(load_delic)
        f2 = ex.submit(load_syr)
        f3 = ex.submit(load_chains)
        delic_kg, delic_rev, delic_prev_kg = f1.result()
        syr_rev, syr_kg = f2.result()
        chains = f3.result()

    def fmt_m(v):
        return f"{v / 1e6:.2f} млн ₽".replace(".", ",")

    sec["tables"].append(
        table(
            "Деликатесы, сыры и продажи сетям",
            [col("name", "Показатель", "text"), col("v1", "Вес, кг", "num", "kg"),
             col("v2", "Выручка, ₽", "bar", "money"), col("extra", "Дополнительно", "text")],
            [
                {"name": "Деликатесы и мясные закуски — вес (канал)", "v1": delic_kg, "v2": delic_rev,
                 "extra": f"к прошлому периоду по весу: {pct_change(delic_kg, delic_prev_kg):.1f}%".replace(".", ",") if delic_prev_kg else "—"},
                {"name": "Сыры — в деньгах (канал)", "v1": syr_kg, "v2": syr_rev,
                 "extra": f"вес (в т.ч. пересчёт шт.): {syr_kg:,.0f} кг".replace(",", " ")},
                {"name": "Красритейл — вся УТ", "v1": None, "v2": chains["Красритейл"][0], "extra": f"из неё через Дистрибьютор: {fmt_m(chains['Красритейл'][1])}"},
                {"name": "Торгсервис — вся УТ", "v1": None, "v2": chains["Торгсервис"][0], "extra": f"из неё через Дистрибьютор: {fmt_m(chains['Торгсервис'][1])}"},
                {"name": "Бегемаг — вся УТ", "v1": None, "v2": chains["Бегемаг"][0], "extra": f"из неё через Дистрибьютор: {fmt_m(chains['Бегемаг'][1])}"},
            ], bar_key="v2",
            subtitle="Деликатесы и сыры — в канале «Продажи Дистрибьютор». Сети — по всем подразделениям УТ, справа доля канала.",
        )
    )
    ons_rows = [
        {"name": "Заказов (шт)", "val": ons_vals.get("orders"), "val_fmt": "int"},
        {"name": "Сумма заказов (₽)", "val": ons_vals.get("sum")},
        {"name": "Оплачено (₽)", "val": ons_vals.get("paid")},
        {"name": "Задолженность (₽)", "val": ons_vals.get("debt")},
    ]
    if ons and not ons_manual_used and ons.get("overdue"):
        ons_rows.append({"name": "в т.ч. просроченная задолженность (₽)", "val": ons.get("overdue")})
    sec["tables"].append(
        table(
            "Онсейл статистика" + (" (ручные данные)" if ons_manual_used else " (OnSale live)"),
            [col("name", "Показатель OnSale", "text"), col("val", "Значение", "num", "money")],
            ons_rows,
            subtitle=("Введите цифры кнопкой «Планы и данные» или укажите ONSALE_EMAIL / ONSALE_PASSWORD в .env (учётка с ролью Аналитик)" if ons_manual_used else ons.get("scope_note", "Данные подгружены с сайта OnSale автоматически")),
        )
    )
    # Формат смешанной таблицы: v1 бывает None — фронтенд покажет «—»
    sec["stubs"] = [
        {
            "title": "Тёплая полка (штуками)",
            "badge": "Уточняется ассортимент",
            "manual_value": m.get("warm_shelf_qty"),
            "manual_key": "warm_shelf_qty",
            "manual_format": "int",
            "manual_unit": "шт",
            "text": "Состав тёплой полки будет уточнён позже. Пока можно ввести количество вручную — оно сохранится за выбранный период.",
        }
    ]
    return sec


# ---------------------------------------------------------------------------
# Общая пагинация остатков по коду номенклатуры (защита от лимита 1000 строк)
# ---------------------------------------------------------------------------

def stock_rows(key, vt_from, dim_exprs, sum_exprs, where_sql, having_sql="", page_size=800):
    """dim_exprs: list[(expr, alias)], sum_exprs: list[(expr, alias)]."""
    all_rows = []
    last = None
    while True:
        sel = ", ".join([f"{e} КАК {a}" for e, a in dim_exprs] + [f"СУММА({e}) КАК {a}" for e, a in sum_exprs])
        sel = f"Т.Номенклатура.Код КАК Код, " + sel
        grp = ", ".join(["Т.Номенклатура.Код"] + [e for e, _ in dim_exprs])
        cond = where_sql + (f' И Т.Номенклатура.Код > {qstr(last)}' if last else "")
        hav = f" ИМЕЮЩИЕ {having_sql}" if having_sql else ""
        sql = (f"ВЫБРАТЬ ПЕРВЫЕ {page_size} {sel} ИЗ {vt_from} КАК Т ГДЕ {cond} "
               f"СГРУППИРОВАТЬ ПО {grp}{hav} УПОРЯДОЧИТЬ ПО Т.Номенклатура.Код")
        rows, _ = onec.query(key, sql, timeout=120)
        all_rows.extend(rows)
        if len(rows) < page_size or not rows:
            break
        new_last = txt(rows[-1]["Код"])
        if not new_last or new_last == last:
            break
        last = new_last
    return all_rows


# ---------------------------------------------------------------------------
# 3. Мясное производство
# ---------------------------------------------------------------------------

def build_meat(ctx):
    sec = section_base("meat", "live", ["УТ Снекдом (заказы, продажи, остатки)", "УНФ мясного цеха (продажи, остатки заморозки)"], [
        "Заказано — приход по регистру «Заказы клиентов» УТ по мясным товарным категориям (на сумму документов заказов).",
        "Отгружено по заказам — расход по регистру «Заказы клиентов» УТ (оформленные отгрузки). Также показан факт продаж мясных позиций по регистрам продаж УТ и УНФ.",
        "Процент «Отгружено от заказанного» = расход заказов / приход заказов × 100. Процент «Заказано к плану» считается от ручного плана заказов.",
        "Заморозка — остатки на конец периода на складах УТ и УНФ по замороженным группам/наименованиям/складам. Вес штучной фасовки пересчитан в кг из наименования.",
    ])
    d1s, d2s = lit(ctx["d1"]), lit(ctx["d2"], True)
    meat_cat_cond = 'Т.Номенклатура.ТоварнаяКатегория.Наименование В ("Мясные закуски","Деликатес мясной","Колбасные изделия")'

    ord_sql = f"""
ВЫБРАТЬ Т.ВидДвижения КАК Вид, СУММА(Т.Заказано) КАК Зак, СУММА(Т.Сумма) КАК Сум
ИЗ РегистрНакопления.ЗаказыКлиентов КАК Т
ГДЕ Т.Период МЕЖДУ {d1s} И {d2s} И {meat_cat_cond}
СГРУППИРОВАТЬ ПО Т.ВидДвижения"""
    unf_sales_sql = f"""
ВЫБРАТЬ СУММА(Т.СуммаОборот) КАК Выр, СУММА(Т.КоличествоОборот) КАК Кол
ИЗ РегистрНакопления.Продажи.Обороты({d1s},{d2s}) КАК Т"""

    freeze_ut_where = (
        '(Т.Номенклатура.Наименование ПОДОБНО "%заморож%" ИЛИ Т.Номенклатура.Наименование ПОДОБНО "%мороженн%" '
        'ИЛИ Т.Номенклатура.Родитель.Наименование ПОДОБНО "%замороз%" ИЛИ Т.Номенклатура.Родитель.Родитель.Наименование ПОДОБНО "%замороз%" '
        'ИЛИ Т.Склад.Наименование ПОДОБНО "%замороз%") И НЕ Т.Номенклатура.Родитель.Родитель.Наименование ПОДОБНО "%8.2%"'
    )
    freeze_unf_where = (
        '(Т.Номенклатура.Наименование ПОДОБНО "%заморож%" ИЛИ Т.Номенклатура.Наименование ПОДОБНО "%мороженн%" '
        'ИЛИ Т.Номенклатура.Родитель.Наименование ПОДОБНО "%замороз%" ИЛИ Т.Номенклатура.Родитель.Наименование ПОДОБНО "%заморож%" '
        'ИЛИ Т.СтруктурнаяЕдиница.Наименование ПОДОБНО "%замороз%") И Т.Номенклатура.ТипНоменклатуры <> ЗНАЧЕНИЕ(Перечисление.ТипыНоменклатуры.Услуга)'
    )

    def load_freeze():
        end_lit = lit(ctx["d2"], True)
        ut_rows = stock_rows(
            "UT", f"РегистрНакопления.ТоварыНаСкладах.Остатки({end_lit})",
            [("Т.Номенклатура.ТоварнаяКатегория.Наименование", "Кат"), ("Т.Номенклатура.Родитель.Наименование", "Гр"),
             ("Т.Номенклатура.Наименование", "Нм"), ("Т.Номенклатура.ЕдиницаИзмерения.Наименование", "Ед")],
            [("Т.ВНаличииОстаток", "Ост")], freeze_ut_where, "СУММА(Т.ВНаличииОстаток) > 0",
        )
        unf_rows = []
        try:
            unf_rows = stock_rows(
                "UNF", f"РегистрНакопления.ЗапасыНаСкладах.Остатки({end_lit})",
                [("Т.Номенклатура.Родитель.Наименование", "Гр"),
                 ("Т.Номенклатура.Наименование", "Нм"), ("Т.Номенклатура.ЕдиницаИзмерения.Наименование", "Ед")],
                [("Т.КоличествоОстаток", "Ост")], freeze_unf_where, "СУММА(Т.КоличествоОстаток) > 0",
            )
        except Exception as e:
            sec["notes"].append(f"Остатки УНФ не удалось получить: {str(e)[:100]}")
        cats = {}
        for r in ut_rows:
            label = txt(r["Кат"]) or txt(r["Гр"]) or "Прочее"
            o = cats.setdefault(("УТ", label), {"name": label, "src": "УТ", "kg": 0.0})
            o["kg"] += weight_kg(txt(r["Нм"]), txt(r["Ед"]), fnum(r["Ост"]))
        for r in unf_rows:
            label = txt(r["Гр"]) or "Прочее"
            o = cats.setdefault(("УНФ", label), {"name": label, "src": "УНФ", "kg": 0.0})
            o["kg"] += weight_kg(txt(r["Нм"]), txt(r["Ед"]), fnum(r["Ост"]))
        return list(cats.values())

    def load_suh_kg():
        items = ut_sales_items(' И Т.АналитикаУчетаНоменклатуры.Номенклатура.ТоварнаяКатегория.Наименование = "Сухари"', ctx["d1"], ctx["d2"])
        return sum(weight_kg(i["name"], i["unit"], i["qty"]) for i in items), sum(i["rev"] for i in items)

    def load_ut_meat_sales():
        items = ut_sales_items(
            ' И Т.АналитикаУчетаНоменклатуры.Номенклатура.ТоварнаяКатегория.Наименование В ("Мясные закуски", "Деликатес мясной")',
            ctx["d1"], ctx["d2"],
        )
        return sum(i["rev"] for i in items), sum(weight_kg(i["name"], i["unit"], i["qty"]) for i in items)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        f_ord = ex.submit(lambda: onec.query("UT", ord_sql, timeout=120)[0])
        f_unf = ex.submit(lambda: onec.query("UNF", unf_sales_sql, timeout=120)[0])
        f_frz = ex.submit(load_freeze)
        f_suh = ex.submit(load_suh_kg)
        f_uts = ex.submit(load_ut_meat_sales)
        ord_rows = f_ord.result()
        unf_s = (f_unf.result() or [{}])[0]
        frz_rows = f_frz.result()
        suh_kg, suh_rev = f_suh.result()
        ut_mrev, ut_mkg = f_uts.result()

    ord_sum = 0.0
    ship_sum = 0.0
    for r in ord_rows:
        if txt(r["Вид"]) == "Приход":
            ord_sum += fnum(r["Сум"])
        else:
            ship_sum += fnum(r["Сум"])
    unf_rev = fnum(unf_s.get("Выр"))

    ord_plan = ctx["plan"]("meat_order_sum")
    ship_plan = ctx["plan"]("meat_ship_sum")
    order_pct = ratio_pct(ord_sum, ord_plan)
    ship_pct = ratio_pct(ship_sum, ord_sum)
    frz_total_kg = sum(r["kg"] for r in frz_rows)
    for r in frz_rows:
        r["share"] = ratio_pct(r["kg"], frz_total_kg)
    frz_rows.sort(key=lambda x: -x["kg"])

    sec["kpis"] = [
        kpi("Заказано, % к плану", order_pct, "pct", "%",
            f"заказы УТ на {ord_sum:,.0f} ₽".replace(",", " "), None,
            plan=ord_plan, plan_pct=order_pct, section="meat"),
        kpi("Отгружено, % от заказанного", ship_pct, "pct", "%",
            f"отгрузки по заказам: {ship_sum:,.0f} ₽".replace(",", " "),
            pct_change(ship_sum, ord_sum), plan=ship_plan, plan_pct=ratio_pct(ship_sum, ship_plan) if ship_plan else None,
            hint="Расход заказов клиентов УТ делить на приход (заказано)", section="meat"),
        kpi("Продажи мясного в УТ (факт)", ut_mrev, "money", "₽", f"вес: {ut_mkg:,.0f} кг".replace(",", " "), section="meat"),
        kpi("Продажи цеха в УНФ", unf_rev, "money", "₽", "регистр продаж УНФ за период", section="meat"),
        kpi("Сухари весом (УТ)", suh_kg, "kg", "кг", f"выручка: {suh_rev:,.0f} ₽".replace(",", " "), section="meat"),
        kpi("Остаток заморозки (вес)", frz_total_kg, "kg", "кг", f"на {ctx['d2'].strftime('%d.%m.%Y')}, УТ + УНФ", section="meat"),
    ]

    sec["tables"] = [
        table(
            "Заморозка по категориям — вес (УТ и УНФ)",
            [
                col("src", "База", "text"),
                col("name", "Категория", "text"),
                col("kg", "Вес, кг", "bar", "kg"),
                col("share", "Доля, %", "num", "pct"),
            ],
            frz_rows, bar_key="kg", format="kg",
            total={"src": "", "name": "Итого заморозка", "kg": frz_total_kg, "share": 100.0 if frz_total_kg else None},
            subtitle=f"Остатки на {ctx['d2'].strftime('%d.%m.%Y')} по замороженным группам, складам и наименованиям",
        ),
        table(
            "Выполнение заказов и плана",
            [col("name", "Показатель", "text"), col("money", "Сумма, ₽", "num", "money"), col("plan", "План (ручной), ₽", "num", "money"), col("pct", "Процент", "num", "pct")],
            [
                {"name": "Заказано (приход заказов УТ)", "money": ord_sum, "plan": ord_plan, "pct": order_pct},
                {"name": "Отгружено (расход заказов УТ)", "money": ship_sum, "plan": ship_plan, "pct": ship_pct},
                {"name": "Продажи мясного в УТ (факт выручки без НДС)", "money": ut_mrev, "plan": None, "pct": None},
                {"name": "Продажи в УНФ (мясной цех)", "money": unf_rev, "plan": None, "pct": None},
                {"name": "Сухари весом (выручка УТ, вес в KPI выше)", "money": suh_rev, "plan": None, "pct": None},
            ],
            subtitle="Планы задаются вручную кнопкой «Планы и данные»",
        ),
    ]
    return sec


# ---------------------------------------------------------------------------
# 4. Сотка (Камин, ИП Ветрова, Тухачевского)
# ---------------------------------------------------------------------------

def build_sotka(ctx):
    sec = section_base("sotka", "live", ["Камин (ИП Ветрова Н.В., подразделение «Сотка»)"], [
        "Источник: Камин, организация ИП Ветрова Н.В. (с 01.07.2026) и связанные точки «Сотка». Все продажи точки в регистре «Продажи».",
        "Среднедневная продажа = выручка за период ÷ количество дней периода. Сравнение — с аналогичными днями предыдущего месяца (за то же число дней).",
        "Средний чек = выручка ÷ сумма реквизита «Количество чеков» проведённых документов реализации. Сами чеки в базе не хранятся — загружаются сменные итоги.",
    ])
    org_cond = '(Т.Организация.Наименование ПОДОБНО "%Ветров%" ИЛИ Т.Подразделение.Наименование ПОДОБНО "%Сотка%")'

    def period_data(a, b):
        d1s, d2s = lit(a), lit(b, True)
        q_sales = f"""
ВЫБРАТЬ СУММА(Т.ВыручкаОборот) КАК Выр, СУММА(Т.СебестоимостьОборот) КАК Себ, СУММА(Т.КоличествоОборот) КАК Кол
ИЗ РегистрНакопления.Продажи.Обороты({d1s},{d2s}) КАК Т ГДЕ {org_cond}"""
        q_checks = f"""
ВЫБРАТЬ СУММА(Т.КоличествоЧеков) КАК Чеки, КОЛИЧЕСТВО(*) КАК Док
ИЗ Документ.РеализацияТоваровУслуг КАК Т
ГДЕ Т.Дата МЕЖДУ {d1s} И {d2s} И Т.Проведен И Т.Организация.Наименование ПОДОБНО "%Ветров%" И (Т.Подразделение.Наименование ПОДОБНО "%Сотка%" ИЛИ Т.Подразделение.Наименование = "")"""
        # Проще и надёжнее: все проведённые реализации Ветровой за период
        q_checks = f"""
ВЫБРАТЬ СУММА(Т.КоличествоЧеков) КАК Чеки, КОЛИЧЕСТВО(*) КАК Док
ИЗ Документ.РеализацияТоваровУслуг КАК Т
ГДЕ Т.Дата МЕЖДУ {d1s} И {d2s} И Т.Проведен И Т.Организация.Наименование ПОДОБНО "%Ветров%" """
        r1 = onec.query("KAMIN", q_sales, timeout=90)[0]
        r2 = onec.query("KAMIN", q_checks, timeout=90)[0]
        rev = fnum(r1[0]["Выр"]) if r1 else 0.0
        cost = fnum(r1[0]["Себ"]) if r1 else 0.0
        checks = fnum(r2[0]["Чеки"]) if r2 else 0.0
        days = (b - a).days + 1
        return {
            "rev": rev, "cost": cost, "gp": rev - cost, "checks": checks, "docs": len(r2),
            "avg_day": rev / max(days, 1), "avg_check": rev / checks if checks > 0 else None,
        }

    cur, prev = period_data(ctx["d1"], ctx["d2"]), period_data(ctx["p1"], ctx["p2"])
    plan_rev = ctx["plan"]("sotka_rev")
    sec["kpis"] = [
        kpi("Выручка валом (Сотка)", cur["rev"], "money", "₽", "с НДС по регистру продаж Камина", pct_change(cur["rev"], prev["rev"]), plan=plan_rev, plan_pct=ratio_pct(cur["rev"], plan_rev) if plan_rev else None, section="sotka"),
        kpi("Среднедневная продажа", cur["avg_day"], "money", "₽/день",
            f"прошлый период: {prev['avg_day']:,.0f} ₽/день".replace(",", " "),
            pct_change(cur["avg_day"], prev["avg_day"]), section="sotka"),
        kpi("Средний чек", cur["avg_check"], "money", "₽",
            f"чеков за период: {cur['checks']:,.0f}".replace(",", " "),
            pct_change(cur["avg_check"], prev["avg_check"]), section="sotka"),
        kpi("Валовая прибыль Сотки (Камин)", cur["gp"], "money", "₽",
            f"число чеков: {cur['checks']:,.0f}".replace(",", " "), pct_change(cur["gp"], prev["gp"]), section="sotka"),
    ]
    sec["tables"] = [
        table(
            "Сотка: текущий период против предыдущего месяца",
            [
                col("name", "Показатель", "text"),
                col("cur", "Текущий период", "num"),
                col("prev", "Предыдущий месяц (те же дни)", "num"),
                col("delta", "Изменение, %", "num", "pct"),
            ],
            [
                {"name": "Выручка валом, ₽", "cur": cur["rev"], "prev": prev["rev"], "delta": pct_change(cur["rev"], prev["rev"]), "cur_fmt": "money", "prev_fmt": "money"},
                {"name": "Среднедневная продажа, ₽/день", "cur": cur["avg_day"], "prev": prev["avg_day"], "delta": pct_change(cur["avg_day"], prev["avg_day"]), "cur_fmt": "money", "prev_fmt": "money"},
                {"name": "Средний чек, ₽", "cur": cur["avg_check"], "prev": prev["avg_check"], "delta": pct_change(cur["avg_check"], prev["avg_check"]), "cur_fmt": "money", "prev_fmt": "money"},
                {"name": "Количество чеков, шт", "cur": cur["checks"], "prev": prev["checks"], "delta": pct_change(cur["checks"], prev["checks"]), "cur_fmt": "int", "prev_fmt": "int"},
            ],
        )
    ]
    return sec


# ---------------------------------------------------------------------------
# 5. Прямые продажи (Гарченко / Снекдом + втч Мануфактура)
# ---------------------------------------------------------------------------

def build_direct(ctx):
    sec = section_base("direct", "live", ["УТ Снекдом (канал «ПРЯМЫЕ ПРОДАЖИ»)", "БП Мануфактура (прямые продажи завода сторонним клиентам)"], [
        "Канал «ПРЯМЫЕ ПРОДАЖИ» УТ — как в проекте TCO: подразделение «ПРЯМЫЕ ПРОДАЖИ» и все его дочерние подразделения («Сети (прямые продажи)», «Опт (прямые продажи)»).",
        "Продукция Мануфактуры внутри прямых продаж выделена по марке «Щегловский пивовар».",
        "Отдельно показаны прямые продажи самого завода МНФ сторонним клиентам (все контрагенты, кроме «СНЕКДОМ ООО»), по методике TCO.",
    ])
    direct_subs = ut_subdivision_sets()["direct"]
    where_direct = f' И Т.Подразделение.Наименование В {in_list(direct_subs)}'

    def direct_items(a, b):
        return ut_sales_items(where_direct, a, b)

    items = direct_items(ctx["d1"], ctx["d2"])
    prev_items = direct_items(ctx["p1"], ctx["p2"])

    rev = sum(i["rev"] for i in items)
    kg = sum(weight_kg(i["name"], i["unit"], i["qty"]) for i in items)
    prev_rev = sum(i["rev"] for i in prev_items)
    prev_kg = sum(weight_kg(i["name"], i["unit"], i["qty"]) for i in prev_items)

    mnf_items = [i for i in items if "щегловский" in i["brand"].lower()]
    mnf_rev = sum(i["rev"] for i in mnf_items)
    mnf_kg = sum(weight_kg(i["name"], i["unit"], i["qty"]) for i in mnf_items)
    mnf_l = sum(volume_liters(i["name"], i["unit"], i["qty"], 1.0, i["group"]) for i in mnf_items)

    rev_plan = ctx["plan"]("direct_rev")
    kg_plan = ctx["plan"]("direct_weight")

    cats = {}
    for i in items:
        c = i["cat"] or i["group"] or "Прочее"
        o = cats.setdefault(c, {"name": c, "rev": 0.0, "kg": 0.0, "mnf_rev": 0.0})
        o["rev"] += i["rev"]
        o["kg"] += weight_kg(i["name"], i["unit"], i["qty"])
        if "щегловский" in i["brand"].lower():
            o["mnf_rev"] += i["rev"]
    cat_rows = sorted(cats.values(), key=lambda x: -x["rev"])
    for r in cat_rows:
        r["share"] = ratio_pct(r["rev"], rev)
        r["mnf_share"] = ratio_pct(r["mnf_rev"], mnf_rev) if mnf_rev else None

    # Прямые продажи МНФ из БП (сторонним клиентам) — точный литраж по наименованиям
    def load_mnf_direct():
        out = []
        d1s2, d2s2 = "{D1}", "{D2}"
        tpl = """
ВЫБРАТЬ Т.Номенклатура.Родитель.Наименование КАК Гр, Т.Номенклатура.Наименование КАК Нм,
Т.Номенклатура.ЕдиницаИзмерения.Наименование КАК Ед,
СУММА(Т.Количество*Т.Коэффициент) КАК КолБаз, СУММА(Т.Сумма) КАК Сум, СУММА(Т.СуммаАкциза) КАК Акц, СУММА(Т.СуммаНДС) КАК НДС
ИЗ Документ.РеализацияТоваровУслуг.Товары КАК Т
ГДЕ Т.Ссылка.Дата МЕЖДУ {D1} И {D2} И Т.Ссылка.Проведен И Т.Ссылка.Контрагент.Наименование <> "СНЕКДОМ ООО"
СГРУППИРОВАТЬ ПО Т.Номенклатура.Родитель.Наименование, Т.Номенклатура.Наименование, Т.Номенклатура.ЕдиницаИзмерения.Наименование"""
        rows = onec.query_chunked("MNF", tpl, ctx["d1"], ctx["d2"], step_days=10, max_workers=3)
        mnf_dir_cats = {}
        for r in rows:
            g = txt(r["Гр"]) or "Прочее"
            lv = volume_liters(txt(r["Нм"]), txt(r["Ед"]), fnum(r["КолБаз"]), 1.0, g)
            o = mnf_dir_cats.setdefault(g, {"name": g, "rev": 0.0, "l": 0.0})
            o["rev"] += fnum(r["Сум"]) - fnum(r["НДС"])
            o["l"] += lv
        return mnf_dir_cats
    mnf_dir_cats = load_mnf_direct()
    mnf_dir_total_rev = sum(r["rev"] for r in mnf_dir_cats.values())
    mnf_dir_total_l = sum(r["l"] for r in mnf_dir_cats.values())
    combined_direct_rev = rev + mnf_dir_total_rev

    sec["notes"].append("В подразделениях УТ «ПРЯМЫЕ ПРОДАЖИ» продаётся мясная линейка (марка в УТ пустая). Прямые продажи продукции Мануфактуры идут напрямую из БП МНФ сторонним клиентам — показаны в блоке МНФ и в сводной доле.")

    sec["kpis"] = [
        kpi("Прямые продажи СнекДома — выручка (УТ)", rev, "money", "₽", "без НДС, канал «ПРЯМЫЕ ПРОДАЖИ»", pct_change(rev, prev_rev), plan=rev_plan, plan_pct=ratio_pct(rev, rev_plan) if rev_plan else None, section="direct"),
        kpi("Прямые продажи СнекДома — вес (УТ)", kg, "kg", "кг", "пересчёт фасовки шт. в кг/л", pct_change(kg, prev_kg), plan=kg_plan, plan_pct=ratio_pct(kg, kg_plan) if kg_plan else None, section="direct"),
        kpi("В т.ч. Мануфактура — прямые продажи (БП)", mnf_dir_total_rev, "money", "₽",
            f"{mnf_dir_total_l:,.0f} л · доля в прямых продажах ГК: {(ratio_pct(mnf_dir_total_rev, combined_direct_rev) or 0):.1f}%".replace(".", ",").replace(",", " ", 1),
            section="direct"),
        kpi("Суммарно прямые продажи ГК (УТ + МНФ)", combined_direct_rev, "money", "₽", "прямые УТ + внешние прямые МНФ", section="direct"),
    ]

    sec["tables"] = [
        table(
            "Прямые продажи по категориям (вес, деньги, проценты)",
            [
                col("name", "Категория", "text"),
                col("rev", "Выручка, ₽", "bar", "money"),
                col("share", "Доля, %", "num", "pct"),
                col("kg", "Вес, кг", "num", "kg"),
                col("mnf_rev", "В т.ч. МНФ, ₽", "num", "money"),
            ],
            cat_rows, bar_key="rev",
            total={"name": "Итого прямые продажи", "rev": rev, "share": 100.0 if rev else None, "kg": kg, "mnf_rev": mnf_rev},
        ),
        table(
            "Прямые продажи завода Мануфактура внешним клиентам (БП МНФ)",
            [col("name", "Категория МНФ", "text"), col("rev", "Выручка без НДС, ₽", "bar", "money"), col("l", "Объём (базовые литры), л", "num", "liters")],
            sorted(mnf_dir_cats.values(), key=lambda x: -x["rev"]),
            bar_key="rev",
            total={"name": "Итого МНФ", "rev": mnf_dir_total_rev, "l": mnf_dir_total_l},
        ),
    ]
    return sec


# ---------------------------------------------------------------------------
# 6. Сухари — валовая в процентах
# ---------------------------------------------------------------------------

def build_suh(ctx):
    sec = section_base("suh", "live", ["Камин Сухари (KaminCrackers_Boy)"], [
        "Источник: база «Сухари» (цех снеков, KaminCrackers_Boy), регистр накопления «Продажи».",
        "Валовая = выручка − себестоимость (по данным регистра продаж Камина). «Доля в валовой, %» — вклад категории в общую валовую прибыль; «Маржа, %» — валовая в % к выручке категории.",
    ])
    d1s, d2s = lit(ctx["d1"]), lit(ctx["d2"], True)
    sql = f"""
ВЫБРАТЬ Т.Номенклатура.Родитель.Наименование КАК Г1, Т.Номенклатура.Родитель.Родитель.Наименование КАК Г2,
СУММА(Т.ВыручкаОборот) КАК Выр, СУММА(Т.СебестоимостьОборот) КАК Себ, СУММА(Т.КоличествоОборот) КАК Кол
ИЗ РегистрНакопления.Продажи.Обороты({d1s},{d2s}) КАК Т
СГРУППИРОВАТЬ ПО Т.Номенклатура.Родитель.Наименование, Т.Номенклатура.Родитель.Родитель.Наименование"""
    raw, _ = onec.query("SUH", sql, timeout=120)
    cats = {}
    for r in raw:
        s = (txt(r["Г1"]) + " " + txt(r["Г2"])).lower()
        if "гриссини" in s:
            c = "Гриссини"
        elif "арахис" in s or "орех" in s:
            c = "Орехи и арахис"
        elif "соус" in s:
            c = "Соусы"
        elif "лаваш" in s:
            c = "Лавашики"
        elif "гренк" in s:
            c = "Гренки"
        elif "сухар" in s or "сухари" in s:
            c = "Сухарики"
        else:
            c = txt(r["Г2"]) or txt(r["Г1"]) or "Прочее"
        o = cats.setdefault(c, {"name": c, "rev": 0.0, "cost": 0.0})
        o["rev"] += fnum(r["Выр"])
        o["cost"] += fnum(r["Себ"])
    rows = list(cats.values())
    for r in rows:
        r["gp"] = r["rev"] - r["cost"]
    rows.sort(key=lambda x: -x["gp"])
    total_rev = sum(r["rev"] for r in rows)
    total_gp = sum(r["gp"] for r in rows)
    for r in rows:
        r["share_gp"] = ratio_pct(r["gp"], total_gp)
        r["margin"] = ratio_pct(r["gp"], r["rev"])

    sec["kpis"] = [
        kpi("Валовая прибыль (Сухари)", total_gp, "money", "₽", "выручка минус себестоимость", section="suh"),
        kpi("Маржинальность по валовой", ratio_pct(total_gp, total_rev), "pct", "%", "валовая / выручка × 100", section="suh"),
        kpi("Выручка (Сухари)", total_rev, "money", "₽", "оборот продаж за период", section="suh"),
    ]
    sec["tables"] = [
        table(
            "Сухари — валовая по категориям в процентах",
            [
                col("name", "Категория", "text"),
                col("share_gp", "Доля в валовой, %", "bar", "pct"),
                col("gp", "Валовая, ₽", "num", "money"),
                col("margin", "Маржа к выручке, %", "num", "pct"),
                col("rev", "Выручка, ₽", "num", "money"),
            ],
            rows, bar_key="share_gp", format="money",
            total={"name": "Итого", "share_gp": 100.0 if rows else None, "gp": total_gp, "margin": ratio_pct(total_gp, total_rev), "rev": total_rev},
        )
    ]
    return sec


# ---------------------------------------------------------------------------
# 7. Мануфактура
# ---------------------------------------------------------------------------

def _mnf_acc_group(name, grp):
    s = (name + " " + grp).lower()
    if "услуг" in s:
        return "Услуги"
    if any(w in s for w in ("безалкогольн", "сахаросодержащ", "напиток б/а", "квас", "напитки б/а")):
        return "Производство Б/А напитков"
    return "Производство пива"


def _mnf_sales_rows(a, b):
    out = []
    for doc, sign in (("РеализацияТоваровУслуг", 1.0), ("ВозвратТоваровОтПокупателя", -1.0)):
        qty_expr = "Т.Количество*Т.Коэффициент" if doc == "РеализацияТоваровУслуг" else "Т.Количество"
        kan_expr = 'ВЫБОР КОГДА Т.Ссылка.Контрагент.Наименование = "СНЕКДОМ ООО" ТОГДА "Через СНЕКДОМ (в опт)" ИНАЧЕ "Прямые клиенты МНФ" КОНЕЦ'
        tpl = f"""
ВЫБРАТЬ {kan_expr} КАК Кан, Т.Номенклатура.Родитель.Наименование КАК Гр,
Т.Номенклатура.Наименование КАК Нм,
Т.Номенклатура.ЕдиницаИзмерения.Наименование КАК Ед,
СУММА({qty_expr}) КАК КолБаз,
СУММА(Т.Сумма) КАК Сум, СУММА(Т.СуммаАкциза) КАК Акц, СУММА(Т.СуммаНДС) КАК НДС
ИЗ Документ.{doc}.Товары КАК Т
ГДЕ Т.Ссылка.Дата МЕЖДУ {{D1}} И {{D2}} И Т.Ссылка.Проведен
СГРУППИРОВАТЬ ПО {kan_expr}, Т.Номенклатура.Родитель.Наименование, Т.Номенклатура.Наименование, Т.Номенклатура.ЕдиницаИзмерения.Наименование"""
        rows = onec.query_chunked("MNF", tpl, a, b, step_days=10, max_workers=3)
        for r in rows:
            g, n, u = txt(r["Гр"]), txt(r["Нм"]), txt(r["Ед"])
            base_q = fnum(r["КолБаз"]) * sign
            kan = txt(r.get("Кан")) or "Сторонние"
            out.append({
                "group": g, "name": n, "unit": u, "channel": kan,
                "qty_base": base_q,
                "liters": volume_liters(n, u, base_q, 1.0, g),
                "rev": (fnum(r["Сум"]) - fnum(r["НДС"])) * sign,           # без НДС, с акцизом
                "excise": fnum(r["Акц"]) * sign,
                "rev_net": (fnum(r["Сум"]) - fnum(r["НДС"]) - fnum(r["Акц"])) * sign,  # без НДС и акциза
            })
    return out


def _mnf_cost_90(a, b):
    sql = f"""
ВЫБРАТЬ Т.Субконто1.Наименование КАК Суб, СУММА(Т.СуммаОборотДт) КАК Дт
ИЗ РегистрБухгалтерии.Хозрасчетный.Обороты({lit(a)},{lit(b, True)}) КАК Т
ГДЕ Т.Счет.Код В ("90.02.1","90.02.2")
СГРУППИРОВАТЬ ПО Т.Субконто1.Наименование"""
    rows, _ = onec.query("MNF", sql, timeout=90)
    out = {}
    for r in rows:
        out[txt(r["Суб"])] = out.get(txt(r["Суб"]), 0.0) + fnum(r["Дт"])
    return out


def build_mnf(ctx):
    sec = section_base("mnf", "live", ["БП Мануфактура — реализация, выпуск за смену", "Сырьевая с/с по методике TCO (mnf_raw_cost)"], [
        "Валовая считается как в проекте TCO (модель ГК, ВП завода F = E − C): цена завода E — выручка без НДС и акциза, из которой вычитается сырьевая себестоимость C.",
        "Сырьевая с/с — учётная схема 1С из TCO (модуль mnf_raw_cost): статья затрат 2.1.1 по регистру Хозрасчётный, общий пул подразделения и закрытие 25 по ст. 2.1.1 распределяются по выпуску, учитывается каскад полуфабрикатов счёта 21 (сусло, купаж, сироп). Без накладных расходов и НДС.",
        "Себестоимость периода — помесячно, взвешенная по выпуску месяца. Если у товара нет выпуска в текущем месяце, как и в TCO, берётся с/с ближайшего месяца выпуска (поиск до 6 месяцев назад/вперёд, далее — оценка по средней доле сырьевой с/с).",
        "Сумма строки реализации в БП указана с НДС (22%) и с акцизом: выручка нетто E = Сумма − СуммаНДС − СуммаАкциза. Себестоимость выведена отдельной колонкой и вычтена из валовой.",
        "Объём штучной тары пересчитан в литры по литражу из наименования/группы (1 л ≈ 1 кг веса).",
    ])
    pp1 = dt.date(ctx["p1"].year, ctx["p1"].month, 1)
    pp2 = dt.date(ctx["p1"].year, ctx["p1"].month, calendar.monthrange(ctx["p1"].year, ctx["p1"].month)[1])
    d1s, d2s = lit(ctx["d1"]), lit(ctx["d2"], True)
    rel_sql = f"""
ВЫБРАТЬ Т.Номенклатура.Родитель.Наименование КАК Гр, Т.Номенклатура.Наименование КАК Нм,
Т.Номенклатура.ЕдиницаИзмерения.Наименование КАК Ед, СУММА(Т.Количество*Т.Коэффициент) КАК КолБаз
ИЗ Документ.ОтчетПроизводстваЗаСмену.Продукция КАК Т
ГДЕ Т.Ссылка.Дата МЕЖДУ {d1s} И {d2s} И Т.Ссылка.Проведен
И Т.Номенклатура.Родитель.Наименование НЕ В ("Полуфабрикаты","Бутылка ПЭТ сч23,21")
СГРУППИРОВАТЬ ПО Т.Номенклатура.Родитель.Наименование, Т.Номенклатура.Наименование, Т.Номенклатура.ЕдиницаИзмерения.Наименование"""

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        f_cur = ex.submit(_mnf_sales_rows, ctx["d1"], ctx["d2"])
        f_issue = ex.submit(lambda: onec.query_chunked("MNF", rel_sql, ctx["d1"], ctx["d2"], step_days=15, max_workers=2))
        cur_rows = f_cur.result()
        names_sales = {r["name"] for r in cur_rows if r["qty_base"] > 0}
        raw_res = mnf_raw_cost.unit_cost_for_period(ctx["d1"], ctx["d2"], names=names_sales, max_shift=6)
        rel_raw = f_issue.result()

    raw_map = {txt(k): v for k, v in raw_res.items()}

    # Агрегируем текущие продажи по товару (для точного умножения базового количества на с/с единицы)
    pos = {}
    for r in cur_rows:
        key = (r["name"], r["unit"])
        p = pos.setdefault(key, {"name": r["name"], "unit": r["unit"], "group": r["group"] or "Прочее",
                                 "acc": _mnf_acc_group(r["name"], r["group"]),
                                 "qty_base": 0.0, "liters": 0.0, "rev": 0.0, "rev_net": 0.0, "cost": 0.0})
        p["qty_base"] += r["qty_base"]
        p["liters"] += r["liters"]
        p["rev"] += r["rev"]
        p["rev_net"] += r["rev_net"]

    pos_list = list(pos.values())
    missing = []
    fb_count = 0
    for p in pos_list:
        rc = raw_map.get(p["name"])
        if rc is not None and p["acc"] != "Услуги":
            p["cost"] = p["qty_base"] * rc["cost"]
            if rc.get("fallback"):
                fb_count += 1
        elif p["acc"] == "Услуги":
            p["cost"] = 0.0
        else:
            missing.append(p["name"])

    # Для позиций без с/с в TCO (редкий случай) — средняя доля сырьевой с/с в нетто-выручке найденных позиций
    found_cost = sum(p["cost"] for p in pos_list if p["name"] in raw_map)
    found_rev = sum(p["rev_net"] for p in pos_list if p["name"] in raw_map)
    ratio_fb = found_cost / found_rev if found_rev > 0 else 0.0
    for p in pos_list:
        if p["name"] in missing:
            p["cost"] = p["rev_net"] * ratio_fb

    if fb_count:
        sec["notes"].append(f"Для {fb_count} позиций (строк) сырьевая с/с взята из ближайшего месяца выпуска (штатный механизм fallback TCO).")
    if missing:
        sec["notes"].append("По части позиций с/с TCO не найдена (" + ", ".join(missing[:3]) + ") — оценены по средней доле сырьевой с/с.")

    cats = {}
    for p in pos_list:
        g = p["group"]
        o = cats.setdefault(g, {"name": g, "liters": 0.0, "rev": 0.0, "rev_net": 0.0, "cost": 0.0})
        o["liters"] += p["liters"]
        o["rev"] += p["rev"]
        o["rev_net"] += p["rev_net"]
        o["cost"] += p["cost"]

    cat_rows = list(cats.values())
    for o in cat_rows:
        o["gp"] = o["rev_net"] - o["cost"]
        o["plan_l"] = storage.get_plan(f"mnf_cat_l|{o['name']}", ctx["d1"], ctx["d2"])
        o["plan_gp"] = storage.get_plan(f"mnf_cat_gp|{o['name']}", ctx["d1"], ctx["d2"])
        o["plan_l_pct"] = ratio_pct(o["liters"], o["plan_l"]) if o["plan_l"] else None
        o["plan_gp_pct"] = ratio_pct(o["gp"], o["plan_gp"]) if o["plan_gp"] else None
    cat_rows.sort(key=lambda x: -x["liters"])

    total_l = sum(o["liters"] for o in cat_rows)
    total_rev = sum(o["rev"] for o in cat_rows)
    total_rev_net = sum(o["rev_net"] for o in cat_rows)
    total_cost = sum(o["cost"] for o in cat_rows)
    total_gp = sum(o["gp"] for o in cat_rows)
    plan_l = ctx["plan"]("mnf_liters")
    plan_gp = ctx["plan"]("mnf_gross")
    issue_plan_l = ctx["plan"]("mnf_issue_liters")

    issue_cats = {}
    for r in rel_raw:
        g, n, u = txt(r["Гр"]), txt(r["Нм"]), txt(r["Ед"])
        q = fnum(r["КолБаз"])
        lv = volume_liters(n, u, q, 1.0, g)
        o = issue_cats.setdefault(g, {"name": g, "liters": 0.0})
        o["liters"] += lv
    issue_cat_rows = sorted(issue_cats.values(), key=lambda x: -x["liters"])
    issue_fact_l = sum(o["liters"] for o in issue_cat_rows)
    for o in issue_cat_rows:
        o["share"] = ratio_pct(o["liters"], issue_fact_l)

    ch_map = {}
    for r in cur_rows:
        c = r.get("channel") or "Прямые клиенты МНФ"
        o = ch_map.setdefault(c, {"name": c, "liters": 0.0, "rev": 0.0})
        o["liters"] += r["liters"]
        o["rev"] += r["rev"]
    channel_rows = sorted(ch_map.values(), key=lambda x: -x["liters"])
    for o in channel_rows:
        o["share"] = ratio_pct(o["liters"], total_l)

    sec["extra_plan_fields"] = []
    for o in cat_rows:
        sec["extra_plan_fields"].append({"key": f"mnf_cat_l|{o['name']}", "label": "План объёма, л", "unit": "л", "format": "liters", "group": "МНФ категория: " + o["name"]})
        sec["extra_plan_fields"].append({"key": f"mnf_cat_gp|{o['name']}", "label": "План валовой, ₽", "unit": "₽", "format": "money", "group": "МНФ категория: " + o["name"]})

    sec["kpis"] = [
        kpi("Объём / вес реализации МНФ", total_l, "liters", "л", f"≈ {total_l/1000:,.1f} тонны условного веса".replace(",", " "), None, plan=plan_l, plan_pct=ratio_pct(total_l, plan_l) if plan_l else None, section="mnf"),
        kpi("Валовая прибыль МНФ", total_gp, "money", "₽", f"нетто {total_rev_net/1e6:.2f} млн − сырьевая с/с {total_cost/1e6:.2f} млн ₽ (как в TCO)", None, plan=plan_gp, plan_pct=ratio_pct(total_gp, plan_gp) if plan_gp else None, section="mnf"),
        kpi("Факт выпуска в литрах", issue_fact_l, "liters", "л", "готовая продукция (без сусла и ПЭТ-тары)", None, plan=issue_plan_l, plan_pct=ratio_pct(issue_fact_l, issue_plan_l) if issue_plan_l else None, hint="План в этой карточке = заявки на выпуск (л)", section="mnf"),
        kpi("Заявки на выпуск (план), л", issue_plan_l, "liters", "л", f"выполнение заявок: {(ratio_pct(issue_fact_l, issue_plan_l) or 0):.1f}%".replace(".", ",") if issue_plan_l else "задаётся вручную — кнопка «Планы и данные»", section="mnf"),
    ]
    sec["tables"] = [
        table(
            "Мануфактура: объём, себестоимость, валовая и % к плану",
            [
                col("name", "Категория", "text"),
                col("liters", "Объём, л", "bar", "liters"),
                col("rev_net", "Выручка без НДС и акциза, ₽", "num", "money"),
                col("cost", "Себестоимость, ₽", "num", "money"),
                col("plan_l", "План, л", "num", "liters"),
                col("plan_l_pct", "% к плану", "num", "pct"),
                col("gp", "Валовая, ₽", "num", "money"),
                col("plan_gp", "План валовой, ₽", "num", "money"),
                col("plan_gp_pct", "% к плану ВП", "num", "pct"),
            ],
            cat_rows, bar_key="liters", format="liters",
            total={"name": "Итого", "liters": total_l, "rev_net": total_rev_net, "cost": total_cost, "plan_l": plan_l, "plan_l_pct": ratio_pct(total_l, plan_l) if plan_l else None,
                   "gp": total_gp, "plan_gp": plan_gp, "plan_gp_pct": ratio_pct(total_gp, plan_gp) if plan_gp else None},
            subtitle="Выручка без НДС (с акцизом): %.0f ₽; нетто-выручка без НДС и акциза: %.0f ₽" % (total_rev, total_rev_net),
        ),
        table(
            "Каналы реализации Мануфактуры",
            [col("name", "Канал", "text"), col("liters", "Объём, л", "num", "liters"), col("rev", "Выручка без НДС, ₽", "num", "money"), col("share", "Доля объёма, %", "num", "pct")],
            channel_rows, bar_key="liters",
            total={"name": "Итого реализация МНФ", "liters": total_l, "rev": total_rev, "share": 100.0 if total_l else None},
            subtitle="Продажи через СНЕКДОМ учитываются в оптовых разделах; в прямые продажи идут только прямые клиенты МНФ",
        ),
        table(
            "Заявки на выпуск и факт в литрах",
            [col("name", "Категория выпуска", "text"), col("liters", "Факт выпуска, л", "bar", "liters"), col("share", "Доля, %", "num", "pct")],
            issue_cat_rows, bar_key="liters", format="liters",
            total={"name": "Итого факт выпуска", "liters": issue_fact_l, "share": 100.0 if issue_fact_l else None},
            subtitle=f"Заявки на выпуск (вручную): {('%.0f л' % issue_plan_l) if issue_plan_l is not None else 'не заданы'}; выполнение: {('%.1f%%' % ratio_pct(issue_fact_l, issue_plan_l)).replace('.', ',') if issue_plan_l else '—'}",
        ),
    ]
    return sec


# ---------------------------------------------------------------------------
# 8. Диоксид (углекислота)
# ---------------------------------------------------------------------------

def build_co2(ctx):
    sec = section_base("co2", "live", ["УТ Снекдом (товарная категория «Углекислота»)"], [
        "Диоксид — продажи продукции с товарной категорией «Углекислота» (группа «1. РОЗЛИВ / 4. Углекислота») в УТ Снекдом. Учёт в кг.",
        "«В деньгах валом» — выручка от продаж за период (без НДС). Дополнительно показана валовая прибыль (выручка минус себестоимость; для незакрытого месяца с/с оценена по доле с/с прошлого месяца).",
        "Плановые значения вводятся вручную кнопкой «Планы и данные».",
    ])
    where = ' И Т.АналитикаУчетаНоменклатуры.Номенклатура.ТоварнаяКатегория.Наименование = "Углекислота"'
    items = ut_sales_items(where, ctx["d1"], ctx["d2"])
    prev_items = ut_sales_items(where, ctx["p1"], ctx["p2"])
    kg = sum(weight_kg(i["name"], i["unit"], i["qty"]) for i in items)
    rev = sum(i["rev"] for i in items)
    cost = sum(i["cost"] for i in items)
    prev_kg = sum(weight_kg(i["name"], i["unit"], i["qty"]) for i in prev_items)
    prev_rev = sum(i["rev"] for i in prev_items)
    prev_cost = sum(i["cost"] for i in prev_items)
    est = False
    if cost <= 0 and rev > 0:
        ratio = prev_cost / prev_rev if prev_rev > 0 else 0.75
        cost = rev * ratio
        est = True
    gp = rev - cost

    plan_kg = ctx["plan"]("co2_weight")
    plan_rev = ctx["plan"]("co2_rev")
    plan_gp = ctx["plan"]("co2_gross")

    sec["kpis"] = [
        kpi("Диоксид — факт весом", kg, "kg", "кг", f"{kg/1000:.2f} тонны".replace(".", ","), pct_change(kg, prev_kg), plan=plan_kg, plan_pct=ratio_pct(kg, plan_kg) if plan_kg else None, section="co2"),
        kpi("Диоксид — в деньгах валом (факт)", rev, "money", "₽", "выручка без НДС за период", pct_change(rev, prev_rev), plan=plan_rev, plan_pct=ratio_pct(rev, plan_rev) if plan_rev else None, section="co2"),
        kpi("Валовая прибыль Диоксида", gp, "money", "₽", "оценка с/с прошлого месяца" if est else "по с/с УТ", pct_change(gp, prev_rev - prev_cost), plan=plan_gp, plan_pct=ratio_pct(gp, plan_gp) if plan_gp else None, section="co2"),
        kpi("План весом (Диоксид)", plan_kg, "kg", "кг", f"выполнение веса: {(ratio_pct(kg, plan_kg) or 0):.1f}%".replace(".", ",") if plan_kg else "введите план весом", section="co2"),
    ]
    sec["tables"] = [
        table(
            "Диоксид: план и факт",
            [col("name", "Показатель", "text"), col("fact", "Факт", "num"), col("plan", "План", "num"), col("pct", "% к плану", "num", "pct")],
            [
                {"name": "Вес, кг", "fact": kg, "plan": plan_kg, "pct": ratio_pct(kg, plan_kg) if plan_kg else None, "fact_fmt": "kg", "plan_fmt": "kg"},
                {"name": "Выручка валом, ₽", "fact": rev, "plan": plan_rev, "pct": ratio_pct(rev, plan_rev) if plan_rev else None, "fact_fmt": "money", "plan_fmt": "money"},
                {"name": "Валовая прибыль, ₽" + (" (оценка)" if est else ""), "fact": gp, "plan": plan_gp, "pct": ratio_pct(gp, plan_gp) if plan_gp else None, "fact_fmt": "money", "plan_fmt": "money"},
            ],
        )
    ]
    return sec


# ---------------------------------------------------------------------------
# 9. Коммерция ОПТ
# ---------------------------------------------------------------------------

def _ut_stock_cost_by_cat(dt_date, org_name="СНЕКДОМ ООО"):
    sql = f"""
ВЫБРАТЬ Т.АналитикаУчетаНоменклатуры.Номенклатура.ТоварнаяКатегория.Наименование КАК Кат,
СУММА(Т.СтоимостьБезНДСОстаток) КАК СебОст
ИЗ РегистрНакопления.СебестоимостьТоваров.Остатки({lit(dt_date, True)}) КАК Т
ГДЕ Т.Организация.Наименование = {qstr(org_name)}
СГРУППИРОВАТЬ ПО Т.АналитикаУчетаНоменклатуры.Номенклатура.ТоварнаяКатегория.Наименование"""
    rows, _ = onec.query("UT", sql, timeout=120)
    return {txt(r["Кат"]) or "Без категории": fnum(r["СебОст"]) for r in rows}


def _ut_simple_sum(where_extra, d1, d2):
    sql = f"""
ВЫБРАТЬ СУММА(Т.СуммаВыручкиБезНДС) КАК Выр, СУММА(Т.Количество) КАК Кол
ИЗ РегистрНакопления.ВыручкаИСебестоимостьПродаж КАК Т
ГДЕ Т.Период МЕЖДУ {lit(d1)} И {lit(d2, True)} И Т.Активность {where_extra}"""
    r = onec.query("UT", sql, timeout=120)[0]
    return (fnum(r[0]["Выр"]), fnum(r[0]["Кол"])) if r else (0.0, 0.0)


def build_comm_opt(ctx):
    sec = section_base("comm_opt", "live", ["УТ Снекдом (опт + себестоимость и остатки товаров)"], [
        "Валовый доход и наценка — по каналу «Продажи Дистрибьютор» (как в TCO, см. раздел «Опт»). Наценка = валовый доход ÷ цена входа закупок × 100%.",
        "Оборачиваемость по категориям: средний остаток в себестоимости (без НДС, организация СНЕКДОМ ООО, среднее между началом и концом периода) ÷ себестоимость продаж опта за период × число дней периода — это «дни оборота».",
        "Доля продаж Мануфактуры — доля выручки товаров с маркой «Щегловский пивовар» в выручке опта.",
        "Томское пиво в далах — разливное Томское пиво (марка «Томское пиво», базовая ед. л) в литрах ÷ 10. «По кеге вес» — продажи товарной категории «Алкоголь (разливной)» в литрах (≈ кг).",
    ])
    cur, _prev_tco = _opt_tco_pair(ctx)
    rev = cur["total_rev"]
    cost = sum(o["cost"] for o in cur["by_cat"].values())
    gp = cur["total_profit"]
    gp_plan = ctx["plan"]("comm_gp_plan") or ctx["plan"]("opt_profit")

    units = opt_tco.sub_units("Продажи Дистрибьютор")
    opt_units_cond = f" И Т.Подразделение.Наименование В {in_list(units)}"

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
        f_st1 = ex.submit(_ut_stock_cost_by_cat, ctx["d1"] - dt.timedelta(seconds=1))
        f_st2 = ex.submit(_ut_stock_cost_by_cat, ctx["d2"])
        f_mnf = ex.submit(_ut_simple_sum, f' И Т.АналитикаУчетаНоменклатуры.Номенклатура.Марка.Наименование ПОДОБНО "%Щегловский пивовар%"' + opt_units_cond, ctx["d1"], ctx["d2"])
        f_tom = ex.submit(_ut_simple_sum, ' И Т.АналитикаУчетаНоменклатуры.Номенклатура.Марка.Наименование ПОДОБНО "%Томское пиво%" И Т.АналитикаУчетаНоменклатуры.Номенклатура.ЕдиницаИзмерения.Наименование = "л"' + opt_units_cond, ctx["d1"], ctx["d2"])
        f_keg = ex.submit(_ut_simple_sum, ' И Т.АналитикаУчетаНоменклатуры.Номенклатура.ТоварнаяКатегория.Наименование = "Алкоголь (разливной)"' + opt_units_cond, ctx["d1"], ctx["d2"])
        st1, st2, mnf_s, tom_s, keg_s = f_st1.result(), f_st2.result(), f_mnf.result(), f_tom.result(), f_keg.result()

    mnf_rev_opt = mnf_s[0]
    tomskol_l = tom_s[1]
    tomskol_dal = tomskol_l / 10.0
    keg_l = keg_s[1]
    plan_tom = ctx["plan"]("opt_tomsk_dal")
    plan_keg = ctx["plan"]("opt_keg_kg")

    # Оборачиваемость по категориям
    cats_t = []
    for cat, o in cur["by_cat"].items():
        stock_avg = (st1.get(cat, 0.0) + st2.get(cat, 0.0)) / 2.0
        c_cost = o["cost"]
        days_turn = (stock_avg / c_cost * ctx["days"]) if c_cost > 0 and stock_avg > 0 else None
        turn_ratio = (c_cost / stock_avg) if stock_avg > 0 and c_cost > 0 else None
        cats_t.append({"name": cat, "cost": c_cost, "stock": stock_avg, "days_turn": days_turn, "turn_ratio": turn_ratio})
    cats_t = [r for r in cats_t if r["stock"] > 0 or r["cost"] > 0]
    cats_t.sort(key=lambda x: -(x["days_turn"] or 0))

    sec["kpis"] = [
        kpi("Валовый доход ОПТ — факт", gp, "money", "₽", "по ценам входа закупок (как в TCO)", None, plan=gp_plan, plan_pct=ratio_pct(gp, gp_plan) if gp_plan else None, section="comm_opt"),
        kpi("Наценка ОПТ", ratio_pct(gp, cost), "pct", "%", f"рентабельность по выручке: {(ratio_pct(gp, rev) or 0):.1f}%".replace(".", ","), section="comm_opt"),
        kpi("Доля продаж Мануфактуры в ОПТ", ratio_pct(mnf_rev_opt, rev), "pct", "%", f"продукция МНФ: {mnf_rev_opt:,.0f} ₽".replace(",", " "), section="comm_opt"),
        kpi("Томское пиво — факт (дал)", tomskol_dal, "num", "дал", f"{tomskol_l:,.0f} л разливного".replace(",", " "), None, plan=plan_tom, plan_pct=ratio_pct(tomskol_dal, plan_tom) if plan_tom else None, section="comm_opt"),
        kpi("По кеге вес — факт (л/кг)", keg_l, "liters", "л", "разливное пиво категории «Алкоголь (разливной)»", None, plan=plan_keg, plan_pct=ratio_pct(keg_l, plan_keg) if plan_keg else None, section="comm_opt"),
    ]
    sec["tables"] = [
        table(
            "План и факт Коммерции ОПТ",
            [col("name", "Показатель", "text"), col("fact", "Факт", "num"), col("plan", "План (ручной)", "num"), col("pct", "% к плану", "num", "pct")],
            [
                {"name": "Валовый доход, ₽", "fact": gp, "plan": gp_plan, "pct": ratio_pct(gp, gp_plan) if gp_plan else None, "fact_fmt": "money", "plan_fmt": "money"},
                {"name": "Томское пиво разливное, дал", "fact": tomskol_dal, "plan": plan_tom, "pct": ratio_pct(tomskol_dal, plan_tom) if plan_tom else None, "fact_fmt": "num", "plan_fmt": "num"},
                {"name": "Кеговое (разливное) пиво, л (≈ кг)", "fact": keg_l, "plan": plan_keg, "pct": ratio_pct(keg_l, plan_keg) if plan_keg else None, "fact_fmt": "liters", "plan_fmt": "liters"},
            ],
        ),
        table(
            "Оборачиваемость по категориям",
            [
                col("name", "Категория", "text"),
                col("days_turn", "Дни оборота", "num", "num"),
                col("turn_ratio", "Коэфф. оборота", "num", "num2"),
                col("cost", "С/с продаж опта, ₽", "bar", "money"),
                col("stock", "Средний остаток с/с, ₽", "num", "money"),
            ],
            cats_t, bar_key="cost",
            subtitle="Дни оборота = средний остаток в себестоимости ÷ себестоимость продаж опта × дни периода",
        ),
    ]
    return sec


# ---------------------------------------------------------------------------
# 10–13. Разделы-заглушки с сохранением ручных данных
# ---------------------------------------------------------------------------

def build_kabaki(ctx):
    sec = section_base("kabaki", "manual", ["Ручной ввод (источник данных будет уточнён)"], [
        "Раздел временно работает в режиме заглушки с ручным вводом. Введённые цифры сохраняются в базе дашборда по месяцам и не теряются.",
        "Ранрейт = факт ÷ прошедшие дни периода × дни в календарном месяце. Средний чек = выручка ÷ трафик гостей. Ранрейт среднего чека = прогноз выручки ÷ прогноз трафика.",
    ])
    kabaki = ctx["gmanual"].get("kabaki_list") or DEFAULT_KABAKI
    m = ctx["manual"]
    rows_money, rows_guests = [], []
    sum_rev_p = sum_rev_f = sum_g_p = sum_g_f = 0.0
    has_rev = has_g = False
    for k in kabaki:
        rp = m.get(f"kab_rev_plan|{k}")
        rf = m.get(f"kab_rev_fact|{k}")
        gp = m.get(f"kab_guests_plan|{k}")
        gf = m.get(f"kab_guests_fact|{k}")
        if rf is not None or rp is not None:
            has_rev = True
            sum_rev_p += rp or 0.0
            sum_rev_f += rf or 0.0
        if gf is not None or gp is not None:
            has_g = True
            sum_g_p += gp or 0.0
            sum_g_f += gf or 0.0
        rows_money.append({
            "name": k, "plan": rp, "fact": rf, "pct": ratio_pct(rf, rp) if rp else None, "rr": rr(rf, ctx),
        })
        rows_guests.append({
            "name": k, "plan": gp, "fact": gf, "pct": ratio_pct(gf, gp) if gp else None, "rr": rr(gf, ctx),
            "chk_p": (rp / gp) if (rp and gp) else None,
            "chk_f": (rf / gf) if (rf and gf) else None,
        })
    for r in rows_money:
        r["name"] = r["name"]
    sec["extra_manual_fields"] = []
    for k in kabaki:
        grp = f"Точка HoReCa: {k}"
        for key, lbl, unit, fmt in [
            (f"kab_rev_plan|{k}", "Выручка — план, ₽", "₽", "money"),
            (f"kab_rev_fact|{k}", "Выручка — факт, ₽", "₽", "money"),
            (f"kab_guests_plan|{k}", "Трафик гостей — план, чел.", "чел.", "int"),
            (f"kab_guests_fact|{k}", "Трафик гостей — факт, чел.", "чел.", "int"),
        ]:
            sec["extra_manual_fields"].append({"key": key, "label": lbl, "unit": unit, "format": fmt, "group": grp})

    rev_f = sum_rev_f if has_rev else None
    rev_p = sum_rev_p if has_rev else None
    g_f = sum_g_f if has_g else None
    g_p = sum_g_p if has_g else None

    sec["kpis"] = [
        kpi("Выручка HoReCa — факт", rev_f, "money", "₽", "ручной ввод по месяцам", None, plan=rev_p, plan_pct=ratio_pct(rev_f, rev_p) if rev_p else None, section="kabaki"),
        kpi("Выручка — ранрейт (прогноз мес.)", rr(rev_f, ctx), "money", "₽", "темп текущего месяца", None, plan=rev_p, plan_pct=ratio_pct(rr(rev_f, ctx), rev_p) if (rev_p and has_rev) else None, section="kabaki"),
        kpi("Трафик гостей — факт", g_f, "int", "чел.", f"план гостей: {g_p:,.0f}".replace(",", " ") if g_p is not None else "план не задан", None, plan=g_p, plan_pct=ratio_pct(g_f, g_p) if g_p else None, section="kabaki"),
        kpi("Средний чек — факт", (rev_f / g_f) if (rev_f is not None and g_f) else None, "money", "₽",
            f"план чека: {rev_p/g_p:,.0f} ₽".replace(",", " ") if (rev_p and g_p) else "считается из выручки и трафика", section="kabaki"),
    ]
    sec["tables"] = [
        table(
            "План, факт и ранрейт в деньгах — по точкам HoReCa",
            [
                col("name", "Точка HoReCa", "text"), col("plan", "План, ₽", "num", "money"), col("fact", "Факт, ₽", "num", "money"),
                col("pct", "% к плану", "num", "pct"), col("rr", "Ранрейт, ₽", "num", "money"),
            ],
            rows_money, bar_key=None,
            total={"name": "Итого", "plan": rev_p, "fact": rev_f, "pct": ratio_pct(rev_f, rev_p) if rev_p else None, "rr": rr(rev_f, ctx)},
        ),
        table(
            "Трафик гостей и средний чек (план / факт / ранрейт)",
            [
                col("name", "Точка HoReCa", "text"), col("plan", "Гости — план", "num", "int"), col("fact", "Гости — факт", "num", "int"),
                col("rr", "Гости — ранрейт", "num", "int"), col("chk_p", "Чек — план, ₽", "num", "money"), col("chk_f", "Чек — факт, ₽", "num", "money"),
            ],
            rows_guests, bar_key=None,
        ),
    ]
    sec["stubs"] = [
        {"title": "Источник данных для HoReCa", "badge": "Заглушка — ручной ввод", "text": "Когда вы расскажете, откуда брать данные по точкам HoReCa, блоки плана/факта/ранрейта, трафика и среднего чека будут переключены на автоматический сбор."}
    ]
    return sec


def build_it(ctx):
    sec = section_base("it", "stub", ["Заглушка"], [
        "«ИТ — нарративный жанр»: источник данных и состав показателей будут определены отдельно.",
    ])
    note = ctx["manual"].get("it_note") or ""
    sec["kpis"] = []
    sec["stubs"] = [
        {"title": "ИТ — нарративный жанр", "badge": "Заглушка", "text": "Пока здесь пустой шаблон раздела. Можно оставить текстовую заметку/тезисы ниже — они сохранятся за выбранный месяц.", "note_key": "it_note", "note_value": note}
    ]
    sec["extra_manual_fields"] = [
        {"key": "it_note", "label": "Текстовая заметка (тезисы, задачи, комментарии)", "unit": "", "format": "text", "group": "Заметки", "textarea": True}
    ]
    return sec


def build_econ(ctx):
    sec = section_base("econ", "manual", ["Ручной ввод (источник данных пока не выбран)"], [
        "Блок «Экономисты» работает как заглушка с ручным вводом до подключения источника.",
        "Валовая за год накапливается из введённых помесячных значений «Валовая — факт» всех месяцев выбранного года (хранятся вместе с данными месяца периода).",
        "Годовой план вводится отдельно и не привязан к конкретному месяцу.",
    ])
    m = ctx["manual"]
    gp_f = m.get("econ_gross_fact")
    gp_p = ctx["plan"]("econ_gross_plan")
    year_plan = storage.get_plans_map("year").get("econ_year_plan")
    year_fact = 0.0
    year_has = False
    for month_num in range(1, 13):
        md = storage.get_period_manual(f"{ctx['d2'].year}-{month_num:02d}")
        v = md.get("econ_gross_fact")
        if v is not None:
            year_has = True
            year_fact += float(v)
    year_fact = year_fact if year_has else None
    rent_f = m.get("econ_rent_fact")
    rent_p = ctx["plan"]("econ_rent_plan")

    sec["kpis"] = [
        kpi("Валовая — факт месяца/периода", gp_f, "money", "₽", "ручной ввод", None, plan=gp_p, plan_pct=ratio_pct(gp_f, gp_p) if gp_p else None, section="econ"),
        kpi("Валовая — план периода", gp_p, "money", "₽", "из редактора планов", None, section="econ"),
        kpi("Валовая накопленно за год", year_fact, "money", "₽", f"годовой план: {year_plan:,.0f} ₽".replace(",", " ") if year_plan else "годовой план не задан", None, plan=year_plan, plan_pct=ratio_pct(year_fact, year_plan) if (year_plan and year_fact is not None) else None, section="econ"),
        kpi("Рентабельность — факт", rent_f, "pct", "%", f"план: {rent_p:.1f}%".replace(".", ",") if rent_p is not None else "план рентабельности не задан", None, section="econ"),
    ]
    sec["tables"] = [
        table(
            "Экономисты: план, факт, годовой план",
            [col("name", "Показатель", "text"), col("fact", "Факт", "num"), col("plan", "План", "num"), col("pct", "% к плану", "num", "pct")],
            [
                {"name": "Валовая за период, ₽", "fact": gp_f, "plan": gp_p, "pct": ratio_pct(gp_f, gp_p) if gp_p else None, "fact_fmt": "money", "plan_fmt": "money"},
                {"name": f"Валовая годовая ({ctx['d2'].year}), ₽", "fact": year_fact, "plan": year_plan, "pct": ratio_pct(year_fact, year_plan) if (year_plan and year_fact is not None) else None, "fact_fmt": "money", "plan_fmt": "money"},
                {"name": "Рентабельность, %", "fact": rent_f, "plan": rent_p, "pct": ratio_pct(rent_f, rent_p) if rent_p else None, "fact_fmt": "pct", "plan_fmt": "pct"},
            ],
        )
    ]
    sec["stubs"] = [
        {"title": "Источник данных для экономистов", "badge": "Заглушка", "text": "Источник пока не определён. Для просмотра динамики используйте ручной ввод выше — все введённые месячные валовые автоматически суммируются в накопленный итог года."}
    ]
    return sec


def build_hr(ctx):
    sec = section_base("hr", "manual", ["Ручной ввод по направлениям (в 1С кадровый учёт не ведётся)"], [
        "В обеих доступных УНФ (UNF_RC_Work и UNFPZavod) штатное расписание пустое, проведённых приёмов и увольнений за период нет — поэтому кадровые метрики берутся из ручного ввода.",
        "Для каждого направления задаются вакансии (чел.), стажёры (чел.) и текучка за период (%). Списку направлений можно менять состав кнопкой «Планы и данные».",
    ])
    dirs = ctx["gmanual"].get("hr_directions") or DEFAULT_HR_DIRECTIONS
    m = ctx["manual"]
    rows = []
    tot_v = tot_i = 0
    has_v = has_i = False
    turns = []
    sec["extra_manual_fields"] = []
    for d in dirs:
        v = m.get(f"hr_vac|{d}")
        i = m.get(f"hr_int|{d}")
        t = m.get(f"hr_turn|{d}")
        if v is not None:
            has_v = True
            tot_v += int(v)
        if i is not None:
            has_i = True
            tot_i += int(i)
        if t is not None:
            turns.append(float(t))
        rows.append({"name": d, "vac": v, "intern": i, "turn": t})
        grp = f"Направление: {d}"
        sec["extra_manual_fields"] += [
            {"key": f"hr_vac|{d}", "label": "Вакансии, чел.", "unit": "чел.", "format": "int", "group": grp},
            {"key": f"hr_int|{d}", "label": "Стажёры, чел.", "unit": "чел.", "format": "int", "group": grp},
            {"key": f"hr_turn|{d}", "label": "Текучка за период, %", "unit": "%", "format": "pct", "group": grp},
        ]
    avg_turn = (sum(turns) / len(turns)) if turns else None
    sec["kpis"] = [
        kpi("Всего вакансий", tot_v if has_v else None, "int", "чел.", "по всем направлениям", section="hr"),
        kpi("Всего стажёров", tot_i if has_i else None, "int", "чел.", "по всем направлениям", section="hr"),
        kpi("Средняя текучка по направлениям", avg_turn, "pct", "%", "среднее из заполненных направлений", section="hr"),
        kpi("Направлений в справочнике", len(dirs), "int", "шт", "список редактируется", section="hr"),
    ]
    sec["tables"] = [
        table(
            "Персонал по направлениям",
            [col("name", "Направление", "text"), col("vac", "Вакансии", "num", "int"), col("intern", "Стажёры", "num", "int"), col("turn", "Текучка, %", "bar", "pct")],
            rows, bar_key="turn", format="pct",
            total={"name": "Итого / среднее", "vac": tot_v if has_v else None, "intern": tot_i if has_i else None, "turn": avg_turn},
        )
    ]
    return sec


# ---------------------------------------------------------------------------
# Редактор планов/ручных полей для фронтенда
# ---------------------------------------------------------------------------

def section_allowed_edit_keys(sec_id):
    """Допустимые ключи ручного ввода и планов для конкретного раздела (проверка на сервере)."""
    plan = {k for k, _, _, _ in PLAN_FIELDS.get(sec_id, []) if k != "econ_year_plan"}
    year_plan = {"econ_year_plan"} if sec_id == "econ" else set()
    period = {k for k, _, _, _ in PERIOD_MANUAL_FIELDS.get(sec_id, [])}
    gman = {k for k, _, _, _ in GLOBAL_MANUAL_FIELDS.get(sec_id, [])}
    lists = set()
    if sec_id == "it":
        period.add("it_note")
    g = storage.get_json("manual:global", {}) or {}
    if sec_id == "kabaki":
        for k in (g.get("kabaki_list") or DEFAULT_KABAKI):
            for p in ("kab_rev_plan|", "kab_rev_fact|", "kab_guests_plan|", "kab_guests_fact|"):
                period.add(p + k)
        lists.add("kabaki_list")
    if sec_id == "hr":
        for d in (g.get("hr_directions") or DEFAULT_HR_DIRECTIONS):
            for p in ("hr_vac|", "hr_int|", "hr_turn|"):
                period.add(p + d)
        lists.add("hr_directions")
    return {"plan": plan, "year_plan": year_plan, "period": period, "global": gman, "lists": lists,
            "mnf_prefix": sec_id == "mnf"}


def edit_key_allowed(kind, key, allowed):
    if key in allowed.get(kind, ()):
        return True
    if kind == "plan" and allowed.get("mnf_prefix"):
        if isinstance(key, str) and (key.startswith("mnf_cat_l|") or key.startswith("mnf_cat_gp|")) and 8 < len(key) <= 180:
            return True
    return False


def build_edit_spec(sec):
    sid = sec["id"]
    fields_plan = [
        {"key": k, "label": lbl, "unit": u, "format": fmt, "group": sec["short"]}
        for k, lbl, u, fmt in PLAN_FIELDS.get(sid, []) if k != "econ_year_plan"
    ]
    fields_plan += sec.get("extra_plan_fields", [])
    fields_period = [
        {"key": k, "label": lbl, "unit": u, "format": fmt, "group": sec["short"]}
        for k, lbl, u, fmt in PERIOD_MANUAL_FIELDS.get(sid, [])
    ] + sec.get("extra_manual_fields", [])
    fields_global = [
        {"key": k, "label": lbl, "unit": u, "format": fmt, "group": sec["short"]}
        for k, lbl, u, fmt in GLOBAL_MANUAL_FIELDS.get(sid, [])
    ]
    year_plans = []
    if sid == "econ":
        year_plans = [{"key": "econ_year_plan", "label": "Годовой план валовой, ₽", "unit": "₽", "format": "money", "group": "Годовой план"}]
    lists = []
    if sid == "kabaki":
        lists = [{"key": "kabaki_list", "label": "Список точек HoReCa (названия, без символа «|»)"}]
    if sid == "hr":
        lists = [{"key": "hr_directions", "label": "Направления для персонала (без символа «|»)"}]
    return {
        "plans": fields_plan, "period_manual": fields_period, "global_manual": fields_global,
        "year_plans": year_plans, "lists": lists,
    }


SECTION_BUILDERS = {
    "retail": build_retail,
    "opt": build_opt,
    "meat": build_meat,
    "sotka": build_sotka,
    "direct": build_direct,
    "suh": build_suh,
    "mnf": build_mnf,
    "co2": build_co2,
    "comm_opt": build_comm_opt,
    "kabaki": build_kabaki,
    "it": build_it,
    "econ": build_econ,
    "hr": build_hr,
}


def build_all_sections(d1, d2):
    ctx = make_ctx(d1, d2)
    out = {}
    # Независимые контексты на каждый поток, чтобы избежать гонок по словарям
    def run_one(sid):
        sctx = dict(ctx)
        sctx["shared"] = {}
        try:
            sec = SECTION_BUILDERS[sid](sctx)
        except Exception as e:
            traceback.print_exc()
            meta = next(m for m in SECTIONS_META if m[0] == sid)
            sec = section_base(sid, "error", [], [f"Ошибка получения данных: {str(e)[:300]}"])
            sec["title"] = meta[1]
            sec["short"] = meta[2]
            sec["icon"] = meta[3]
        sec["edit_spec"] = build_edit_spec(sec)
        return sid, sec

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        futs = [ex.submit(run_one, sid) for sid in SECTION_BUILDERS]
        for f in concurrent.futures.as_completed(futs):
            sid, sec = f.result()
            out[sid] = sec
    return out
