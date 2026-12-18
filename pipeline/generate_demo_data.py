"""Generate synthetic Indian retail data: 30 stores x 50 SKUs x 104 weeks.

Everything here is made up. Store names are neighbourhoods, products are
generic (no brands), and festival effects are my own rough guesses. The point
is to have a daily SKU x store panel with on-hand inventory, which public
Indian datasets do not give you.

How it works, briefly:
1. Each store x SKU pair gets a base daily demand, scaled by store size,
   city, weekday, season, month-start (salary) effect, promotions and
   festivals (national ones plus regional ones like Ganesh Chaturthi in
   Maharashtra, Pongal in Tamil Nadu, Durga Puja in West Bengal).
2. Demand is drawn as Poisson with gamma noise, so it is lumpy like real
   sales.
3. Inventory is simulated day by day. Each store reviews stock on fixed
   weekdays and orders up to a level based on its last 28 days of *sales*.
   It does not know about festivals, suppliers sometimes short-ship, and
   lead times wobble, so stockouts happen. Sales are capped by stock on hand,
   which means sales understate demand on stockout days, the same as in a
   real store.

Run: python pipeline/generate_demo_data.py
"""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
SEED = 42

START = date(2024, 12, 16)      # a Monday
AS_OF = date(2026, 12, 13)      # last day with sales (a Sunday)
CAL_END = date(2027, 1, 31)     # calendar and planned promos run past AS_OF

# store_id, name, city, state, census district (matches the CEDA geography master), format, size, growth/yr, safety days, review weekdays
STORES = [
    ("PUN01", "Pune Kothrud", "Pune", "Maharashtra", "Pune", "supermarket", 1.0, 0.06, 3, (0, 3)),
    ("PUN02", "Pune Baner", "Pune", "Maharashtra", "Pune", "hypermarket", 1.6, 0.10, 4, (0, 3)),
    ("PUN03", "Pune Hadapsar", "Pune", "Maharashtra", "Pune", "supermarket", 1.1, 0.18, 1, (0,)),
    ("PUN04", "Pune Viman Nagar", "Pune", "Maharashtra", "Pune", "express", 0.6, 0.08, 2, (1, 4)),
    ("PUN05", "Pune Aundh", "Pune", "Maharashtra", "Pune", "supermarket", 0.9, 0.04, 3, (0, 3)),
    ("PUN06", "Pune Wakad", "Pune", "Maharashtra", "Pune", "supermarket", 1.0, 0.25, 1, (2,)),
    ("MUM01", "Mumbai Andheri", "Mumbai", "Maharashtra", "Mumbai Suburban", "hypermarket", 1.8, 0.05, 4, (0, 2, 4)),
    ("MUM02", "Mumbai Powai", "Mumbai", "Maharashtra", "Mumbai Suburban", "supermarket", 1.2, 0.08, 3, (0, 3)),
    ("MUM03", "Mumbai Dadar", "Mumbai", "Maharashtra", "Mumbai", "express", 0.7, 0.03, 2, (1, 4)),
    ("MUM04", "Mumbai Borivali", "Mumbai", "Maharashtra", "Mumbai Suburban", "supermarket", 1.1, 0.06, 2, (0, 3)),
    ("MUM05", "Mumbai Chembur", "Mumbai", "Maharashtra", "Mumbai Suburban", "supermarket", 1.0, 0.07, 3, (1, 4)),
    ("BLR01", "Bengaluru Koramangala", "Bengaluru", "Karnataka", "Bangalore", "supermarket", 1.2, 0.09, 3, (0, 3)),
    ("BLR02", "Bengaluru Indiranagar", "Bengaluru", "Karnataka", "Bangalore", "express", 0.7, 0.05, 2, (1, 4)),
    ("BLR03", "Bengaluru Whitefield", "Bengaluru", "Karnataka", "Bangalore", "hypermarket", 1.5, 0.22, 2, (0, 3)),
    ("BLR04", "Bengaluru Jayanagar", "Bengaluru", "Karnataka", "Bangalore", "supermarket", 1.0, 0.03, 3, (2, 5)),
    ("BLR05", "Bengaluru HSR Layout", "Bengaluru", "Karnataka", "Bangalore", "supermarket", 0.9, 0.12, 2, (0, 3)),
    ("DEL01", "Delhi Saket", "Delhi", "NCT of Delhi", "New Delhi", "hypermarket", 1.7, 0.05, 4, (0, 2, 4)),
    ("DEL02", "Delhi Dwarka", "Delhi", "NCT of Delhi", "New Delhi", "supermarket", 1.1, 0.10, 2, (0, 3)),
    ("DEL03", "Delhi Rohini", "Delhi", "NCT of Delhi", "New Delhi", "supermarket", 1.0, 0.07, 3, (1, 4)),
    ("DEL04", "Delhi Lajpat Nagar", "Delhi", "NCT of Delhi", "New Delhi", "express", 0.6, 0.04, 2, (1, 4)),
    ("HYD01", "Hyderabad Gachibowli", "Hyderabad", "Telangana", "Hyderabad", "hypermarket", 1.4, 0.12, 3, (0, 3)),
    ("HYD02", "Hyderabad Kukatpally", "Hyderabad", "Telangana", "Hyderabad", "supermarket", 1.0, 0.08, 2, (1, 4)),
    ("HYD03", "Hyderabad Banjara Hills", "Hyderabad", "Telangana", "Hyderabad", "express", 0.6, 0.03, 3, (0, 3)),
    ("CHE01", "Chennai T Nagar", "Chennai", "Tamil Nadu", "Chennai", "hypermarket", 1.5, 0.05, 3, (0, 3)),
    ("CHE02", "Chennai Velachery", "Chennai", "Tamil Nadu", "Chennai", "supermarket", 1.0, 0.09, 2, (1, 4)),
    ("CHE03", "Chennai Anna Nagar", "Chennai", "Tamil Nadu", "Chennai", "supermarket", 0.9, 0.04, 3, (0, 3)),
    ("AMD01", "Ahmedabad Satellite", "Ahmedabad", "Gujarat", "Ahmedabad", "supermarket", 1.1, 0.07, 3, (0, 3)),
    ("AMD02", "Ahmedabad Navrangpura", "Ahmedabad", "Gujarat", "Ahmedabad", "express", 0.6, 0.05, 2, (1, 4)),
    ("KOL01", "Kolkata Salt Lake", "Kolkata", "West Bengal", "Kolkata", "supermarket", 1.1, 0.06, 3, (0, 3)),
    ("KOL02", "Kolkata Park Street", "Kolkata", "West Bengal", "Kolkata", "express", 0.6, 0.04, 2, (1, 4)),
]

# sku_id, name, category, base units/day in a size-1.0 store, price INR, season tag
PRODUCTS = [
    ("SKU001", "Wheat Atta 5kg", "Staples", 9, 265, None),
    ("SKU002", "Basmati Rice 1kg", "Staples", 7, 145, None),
    ("SKU003", "Sona Masoori Rice 5kg", "Staples", 5, 340, "south"),
    ("SKU004", "Toor Dal 1kg", "Staples", 8, 165, None),
    ("SKU005", "Sugar 1kg", "Staples", 10, 48, "sweet_base"),
    ("SKU006", "Sunflower Oil 1L", "Staples", 9, 150, "fry"),
    ("SKU007", "Groundnut Oil 1L", "Staples", 4, 210, "fry"),
    ("SKU008", "Besan 500g", "Staples", 5, 62, "fry"),
    ("SKU009", "Poha 500g", "Staples", 6, 45, "west"),
    ("SKU010", "Iodised Salt 1kg", "Staples", 7, 28, None),
    ("SKU011", "Toned Milk 500ml", "Dairy", 40, 28, None),
    ("SKU012", "Curd 400g", "Dairy", 14, 40, "summer_mild"),
    ("SKU013", "Paneer 200g", "Dairy", 8, 90, "sweet_base"),
    ("SKU014", "Cow Ghee 500ml", "Dairy", 4, 330, "sweet_base"),
    ("SKU015", "Butter 100g", "Dairy", 6, 58, None),
    ("SKU016", "Aloo Bhujia 400g", "Snacks", 7, 105, "snack"),
    ("SKU017", "Masala Chips 50g", "Snacks", 18, 20, "snack"),
    ("SKU018", "Glucose Biscuits 250g", "Snacks", 15, 30, None),
    ("SKU019", "Cream Biscuits 150g", "Snacks", 10, 35, "snack"),
    ("SKU020", "Instant Noodles 70g", "Snacks", 20, 14, "monsoon_snack"),
    ("SKU021", "Khakhra 200g", "Snacks", 3, 85, "west"),
    ("SKU022", "Tea Leaves 500g", "Beverages", 6, 270, "winter"),
    ("SKU023", "Instant Coffee 100g", "Beverages", 3, 320, "winter"),
    ("SKU024", "Cola 750ml", "Beverages", 12, 40, "summer"),
    ("SKU025", "Mango Drink 600ml", "Beverages", 10, 38, "summer"),
    ("SKU026", "Packaged Water 1L", "Beverages", 25, 20, "summer"),
    ("SKU027", "Lemon Soda 600ml", "Beverages", 7, 30, "summer"),
    ("SKU028", "Masala Buttermilk 200ml", "Beverages", 10, 15, "summer"),
    ("SKU029", "Kaju Katli 250g", "Festive", 1.5, 280, "festive_sweet"),
    ("SKU030", "Soan Papdi 500g", "Festive", 1.2, 140, "festive_sweet"),
    ("SKU031", "Dry Fruit Gift Box 500g", "Festive", 0.8, 650, "festive_gift"),
    ("SKU032", "Gulab Jamun Tin 1kg", "Festive", 1.5, 190, "festive_sweet"),
    ("SKU033", "Clay Diya Set 12pc", "Festive", 0.4, 120, "diya"),
    ("SKU034", "Modak Mix 200g", "Festive", 0.3, 95, "modak"),
    ("SKU035", "Bath Soap 4x100g", "Personal Care", 8, 160, None),
    ("SKU036", "Toothpaste 150g", "Personal Care", 9, 110, None),
    ("SKU037", "Shampoo 180ml", "Personal Care", 5, 190, None),
    ("SKU038", "Coconut Hair Oil 300ml", "Personal Care", 6, 135, "south"),
    ("SKU039", "Talcum Powder 100g", "Personal Care", 4, 95, "summer_mild"),
    ("SKU040", "Liquid Handwash 200ml", "Personal Care", 5, 99, None),
    ("SKU041", "Detergent Powder 1kg", "Home Care", 9, 120, None),
    ("SKU042", "Dishwash Bar 3pc", "Home Care", 10, 45, None),
    ("SKU043", "Floor Cleaner 1L", "Home Care", 4, 185, "diwali_clean"),
    ("SKU044", "Agarbatti 100 sticks", "Home Care", 5, 60, "pooja"),
    ("SKU045", "Mosquito Repellent Refill", "Home Care", 5, 80, "monsoon"),
    ("SKU046", "White Bread 400g", "Fresh", 22, 45, None),
    ("SKU047", "Eggs 6pc", "Fresh", 15, 48, "winter_mild"),
    ("SKU048", "Onion 1kg", "Fresh", 20, 40, None),
    ("SKU049", "Potato 1kg", "Fresh", 18, 32, None),
    ("SKU050", "Tomato 1kg", "Fresh", 16, 38, None),
]

CITY_FACTOR = {"Pune": 1.0, "Mumbai": 1.15, "Bengaluru": 1.05, "Delhi": 1.1, "Hyderabad": 0.95,
               "Chennai": 0.95, "Ahmedabad": 0.9, "Kolkata": 0.9}
REGION = {"south": {"Karnataka", "Tamil Nadu", "Telangana"}, "west": {"Maharashtra", "Gujarat"}}

# Festival dates (approximate main day). National ones apply everywhere.
NATIONAL = {
    "Diwali": [date(2025, 10, 20), date(2026, 11, 8)],
    "Holi": [date(2025, 3, 14), date(2026, 3, 4)],
    "Eid al-Fitr": [date(2025, 3, 31), date(2026, 3, 20)],
    "Christmas": [date(2024, 12, 25), date(2025, 12, 25), date(2026, 12, 25)],
}
REGIONAL = [  # (festival, state, main day, days before, days after)
    *[("Ganesh Chaturthi", "Maharashtra", d, 2, 9) for d in (date(2025, 8, 27), date(2026, 9, 14))],
    *[("Pongal", "Tamil Nadu", d, 1, 2) for d in (date(2025, 1, 14), date(2026, 1, 14), date(2027, 1, 14))],
    *[("Durga Puja", "West Bengal", d, 5, 0) for d in (date(2025, 10, 2), date(2026, 10, 20))],
    *[("Ugadi", s, d, 1, 0) for s in ("Karnataka", "Telangana") for d in (date(2025, 3, 30), date(2026, 3, 19))],
    *[("Navratri", "Gujarat", d, 0, 8) for d in (date(2025, 9, 22), date(2026, 10, 11))],
]


def daterange(a: date, b: date) -> list[date]:
    return [a + timedelta(days=i) for i in range((b - a).days + 1)]


def window(days, center: date, before: int, after: int) -> np.ndarray:
    d = np.array([(x - center).days for x in days])
    return (d >= -before) & (d <= after)


def build_calendar(days: list[date]) -> pd.DataFrame:
    cal = pd.DataFrame({"date": days})
    dts = pd.to_datetime(cal["date"])
    cal["weekday"] = dts.dt.day_of_week         # 0 = Monday
    cal["is_weekend"] = cal["weekday"] >= 5
    cal["month"] = dts.dt.month
    cal["is_month_start"] = dts.dt.day <= 5
    cal["is_diwali_window"] = np.zeros(len(days), bool)
    cal["is_holi_window"] = np.zeros(len(days), bool)
    cal["is_eid_window"] = np.zeros(len(days), bool)
    cal["is_christmas_window"] = np.zeros(len(days), bool)
    for d in NATIONAL["Diwali"]:
        cal["is_diwali_window"] |= window(days, d, 10, 1)
    for d in NATIONAL["Holi"]:
        cal["is_holi_window"] |= window(days, d, 3, 0)
    for d in NATIONAL["Eid al-Fitr"]:
        cal["is_eid_window"] |= window(days, d, 3, 0)
    for d in NATIONAL["Christmas"]:
        cal["is_christmas_window"] |= window(days, d, 4, 1)
    # days until the next Diwali, capped; known in advance so it is a fair feature
    nxt = []
    for x in days:
        ahead = [(d - x).days for d in NATIONAL["Diwali"] + [date(2027, 10, 29)] if (d - x).days >= -1]
        nxt.append(min(min(ahead), 60))
    cal["days_to_diwali"] = nxt
    fest = []
    for x in days:
        names = [n for n, ds in NATIONAL.items() for d in ds if x == d]
        fest.append(names[0] if names else None)
    cal["festival_name"] = fest
    return cal


def build_regional(days: list[date]) -> pd.DataFrame:
    rows = []
    for name, state, d, before, after in REGIONAL:
        for x in days:
            if -before <= (x - d).days <= after:
                rows.append((x, state, name))
    return pd.DataFrame(rows, columns=["date", "state", "festival_name"])


def seasonal_multiplier(tag, months, states_of_series, fest):
    """Return a (days x series) multiplier for one product's season tag."""
    m = months[:, None]
    ones = np.ones((len(months), len(states_of_series)))
    if tag == "summer":
        return ones * np.select([np.isin(m, [4, 5, 6]), np.isin(m, [3, 7]), np.isin(m, [12, 1])], [1.6, 1.2, 0.75], 1.0)
    if tag == "summer_mild":
        return ones * np.where(np.isin(m, [4, 5, 6]), 1.25, 1.0)
    if tag == "winter":
        return ones * np.select([np.isin(m, [12, 1]), np.isin(m, [11, 2])], [1.3, 1.15], 1.0)
    if tag == "winter_mild":
        return ones * np.where(np.isin(m, [12, 1]), 1.15, 1.0)
    if tag in ("monsoon", "monsoon_snack"):
        lift = 1.9 if tag == "monsoon" else 1.2
        return ones * np.select([np.isin(m, [7, 8]), np.isin(m, [6, 9])], [lift, 1 + (lift - 1) * 0.6], 1.0)
    if tag in ("south", "west"):
        return ones * np.array([1.8 if s in REGION[tag] else 0.5 for s in states_of_series])[None, :]
    return ones


def festival_multiplier(tag, category, fest_national, fest_regional_by_series):
    """fest_national: dict name -> bool array (days); fest_regional_by_series: dict name -> (days x series) bool."""
    n_days, n_series = next(iter(fest_regional_by_series.values())).shape
    mult = np.ones((n_days, n_series))
    diwali = fest_national["diwali"][:, None]
    holi = fest_national["holi"][:, None]
    eid = fest_national["eid"][:, None]
    xmas = fest_national["christmas"][:, None]
    ganesh = fest_regional_by_series["Ganesh Chaturthi"]
    durga = fest_regional_by_series["Durga Puja"]
    pongal = fest_regional_by_series["Pongal"]
    navratri = fest_regional_by_series["Navratri"]
    ugadi = fest_regional_by_series["Ugadi"]
    big = {"festive_sweet": 4.0, "festive_gift": 6.0, "diya": 12.0, "diwali_clean": 2.2,
           "pooja": 2.0, "sweet_base": 1.7, "fry": 1.6}
    if tag in big:
        mult = np.where(diwali, big[tag], mult)
    if tag in ("festive_sweet", "sweet_base"):
        mult = np.where(holi | eid, np.maximum(mult, 1.8), mult)
        mult = np.where(durga | navratri, np.maximum(mult, 2.0), mult)
        mult = np.where(ganesh, np.maximum(mult, 2.2), mult)
    if tag == "modak":
        mult = np.where(ganesh, 15.0, mult)
    if tag == "pooja":
        mult = np.where(ganesh | navratri | durga, np.maximum(mult, 1.8), mult)
    if tag == "festive_gift":
        mult = np.where(eid, np.maximum(mult, 2.0), mult)
    if category in ("Snacks", "Beverages"):
        mult = np.where(holi | durga | xmas, np.maximum(mult, 1.3), mult)
    if tag == "south" or category == "Staples":
        mult = np.where(pongal | ugadi, np.maximum(mult, 1.4), mult)
    if category == "Fresh":
        mult = np.where(diwali, 1.15, mult)
    return mult


def main(raw_dir: Path = RAW, store_ids=None, sku_ids=None):
    """store_ids / sku_ids pick a subset (the tests use 2 stores x 4 SKUs)."""
    rng = np.random.default_rng(SEED)
    raw_dir = Path(raw_dir)
    raw_dir.mkdir(parents=True, exist_ok=True)

    days = daterange(START, AS_OF)
    cal_days = daterange(START, CAL_END)
    n_days = len(days)
    cal = build_calendar(cal_days)
    regional = build_regional(cal_days)

    store_rows = [r for r in STORES if store_ids is None or r[0] in store_ids]
    product_rows = [r for r in PRODUCTS if sku_ids is None or r[0] in sku_ids]
    stores = pd.DataFrame(store_rows, columns=["store_id", "store_name", "city", "state", "census_district",
                                           "store_format", "size_factor", "growth_rate", "safety_days",
                                           "review_days"])
    stores["review_days"] = stores["review_days"].map(lambda t: ",".join(str(x) for x in t))
    stores["opened_on"] = "2019-04-01"
    products = pd.DataFrame(product_rows, columns=["sku_id", "product_name", "category", "base_units",
                                               "base_price_inr", "season_tag"])

    # series = every store x SKU pair, store-major order
    S, P = len(stores), len(products)
    st_idx = np.repeat(np.arange(S), P)
    sk_idx = np.tile(np.arange(P), S)
    n = S * P
    series_state = stores["state"].to_numpy()[st_idx]

    cal_hist = cal.iloc[:n_days]
    months = cal_hist["month"].to_numpy()
    weekday = cal_hist["weekday"].to_numpy()
    month_start = cal_hist["is_month_start"].to_numpy()
    fest_nat = {"diwali": cal_hist["is_diwali_window"].to_numpy(), "holi": cal_hist["is_holi_window"].to_numpy(),
                "eid": cal_hist["is_eid_window"].to_numpy(), "christmas": cal_hist["is_christmas_window"].to_numpy()}
    fest_reg = {}
    for name in sorted({r[0] for r in REGIONAL}):
        sub = regional[regional["festival_name"] == name]
        on = np.zeros((n_days, n), bool)
        day_pos = {d: i for i, d in enumerate(days)}
        for d, state in zip(sub["date"], sub["state"]):
            if d in day_pos:
                on[day_pos[d]] |= series_state == state
        fest_reg[name] = on

    # ---- base demand rate per series ----
    size = stores["size_factor"].to_numpy()[st_idx]
    city = np.array([CITY_FACTOR[c] for c in stores["city"].to_numpy()[st_idx]])
    base = products["base_units"].to_numpy()[sk_idx] * size * city
    base *= rng.lognormal(0, 0.25, n)                      # pair-level taste differences
    growth = stores["growth_rate"].to_numpy()[st_idx]
    t_years = np.arange(n_days) / 365.0
    rate = base[None, :] * (1 + growth[None, :]) ** t_years[:, None]

    # weekday effect, stronger for snacks/beverages, weaker for express stores on weekends
    cat = products["category"].to_numpy()[sk_idx]
    fmt = stores["store_format"].to_numpy()[st_idx]
    wk_amp = np.where(np.isin(cat, ["Snacks", "Beverages", "Festive"]), 0.28, 0.12)
    wk_amp = np.where(fmt == "express", -0.08, wk_amp)
    weekend = (weekday >= 5)[:, None]
    rate *= np.where(weekend, 1 + wk_amp[None, :], 1.0)
    rate *= np.where((weekday == 4)[:, None], 1.05, 1.0)   # Friday evening shop
    rate *= np.where(month_start[:, None] & (cat == "Staples")[None, :], 1.18, 1.0)

    for j, row in products.iterrows():
        cols = sk_idx == j
        rate[:, cols] *= seasonal_multiplier(row.season_tag, months, series_state[cols], None)
        sub_reg = {k: v[:, cols] for k, v in fest_reg.items()}
        rate[:, cols] *= festival_multiplier(row.season_tag, row.category, fest_nat, sub_reg)

    # ---- promotions: chain-wide per city, planned ahead, 4-7 days ----
    promo_rows = []
    cities = stores["city"].unique()
    for c in cities:
        for _ in range(140):  # roughly 140 promo runs per city over the whole calendar
            sku = rng.integers(P)
            start = rng.integers(0, len(cal_days) - 7)
            length = int(rng.integers(4, 8))
            disc = float(rng.choice([0.10, 0.15, 0.20]))
            promo_rows.append((f"PR{len(promo_rows) + 1:05d}", c, products.sku_id[sku],
                               cal_days[start], cal_days[start + length - 1], disc))
    promos = pd.DataFrame(promo_rows, columns=["promo_id", "city", "sku_id", "start_date", "end_date", "discount_pct"])
    on_promo = np.zeros((n_days, n), bool)
    disc_arr = np.zeros((n_days, n))
    store_city = stores["city"].to_numpy()[st_idx]
    sku_ids = products["sku_id"].to_numpy()[sk_idx]
    day_pos = {d: i for i, d in enumerate(days)}
    for p in promos.itertuples():
        cols = (store_city == p.city) & (sku_ids == p.sku_id)
        for i in range((p.end_date - p.start_date).days + 1):
            d = p.start_date + timedelta(days=i)
            if d in day_pos:
                on_promo[day_pos[d], cols] = True
                disc_arr[day_pos[d], cols] = p.discount_pct
    rate *= np.where(on_promo, 1 + disc_arr * 4.0, 1.0)     # 10% off -> +40%, 20% off -> +80%

    # ---- demand draws ----
    noise = rng.gamma(8.0, 1 / 8.0, size=rate.shape)
    demand = rng.poisson(rate * noise)

    # ---- inventory simulation ----
    review = [set(int(x) for x in s.split(",")) for s in stores["review_days"]]
    safety = stores["safety_days"].to_numpy()[st_idx].astype(float)
    review_gap = np.array([7 / len(r) for r in review])[st_idx]
    max_lead = 8
    pipeline = np.zeros((n_days + max_lead + 1, n))
    on_hand = np.ceil(rate[0] * 10).astype(float)
    sales = np.zeros((n_days, n), dtype=np.int32)
    opening = np.zeros((n_days, n), dtype=np.int32)
    received = np.zeros((n_days, n), dtype=np.int32)
    closing = np.zeros((n_days, n), dtype=np.int32)
    on_order = np.zeros(n)
    orders = []
    # a supply crunch: onions short-shipped for six weeks in autumn 2025, tomatoes in summer 2026
    crunch = {("SKU048", date(2025, 10, 1)): 42, ("SKU050", date(2026, 6, 10)): 35}

    for t, d in enumerate(days):
        arriving = pipeline[t]
        on_hand += arriving
        on_order -= arriving
        opening[t] = on_hand - arriving
        received[t] = arriving
        sold = np.minimum(demand[t], on_hand)
        on_hand -= sold
        sales[t] = sold
        closing[t] = on_hand

        reviewing = np.array([d.weekday() in r for r in review])[st_idx]
        if reviewing.any():
            lo = max(0, t - 27)
            avg = sales[lo:t + 1].mean(axis=0)          # store only sees sales, not demand
            lead = rng.integers(2, 5, n)
            lead = np.where(rng.random(n) < 0.05, lead + rng.integers(1, 4, n), lead)  # late trucks
            target = avg * (review_gap + lead + safety)
            qty = np.ceil(np.maximum(0, target - on_hand - on_order))
            qty = np.where(reviewing & (qty > 0), np.maximum(qty, 2), 0)
            fill = np.where(rng.random(n) < 0.08, rng.uniform(0.4, 0.9, n), 1.0)
            for (sku, start), length in crunch.items():
                if start <= d < start + timedelta(days=length):
                    fill = np.where(sku_ids == sku, np.minimum(fill, 0.55), fill)
            got = np.floor(qty * fill)
            for k in np.nonzero(qty)[0]:
                arr = t + int(lead[k])
                pipeline[arr, k] += got[k]
                orders.append((k, d, d + timedelta(days=int(lead[k])), int(qty[k]), int(got[k])))
            on_order += got

    # ---- write CSVs ----
    date_col = np.repeat(np.array(days, dtype="datetime64[D]"), n)
    price = products["base_price_inr"].to_numpy()[sk_idx][None, :] * (1 + 0.05 * t_years[:, None])
    price = np.round(price * (1 - disc_arr), 2)
    s_id = stores["store_id"].to_numpy()[st_idx]
    sales_df = pd.DataFrame({
        "date": date_col,
        "store_id": np.tile(s_id, n_days),
        "city": np.tile(store_city, n_days),
        "state": np.tile(series_state, n_days),
        "sku_id": np.tile(sku_ids, n_days),
        "product_name": np.tile(products["product_name"].to_numpy()[sk_idx], n_days),
        "category": np.tile(cat, n_days),
        "units_sold": sales.ravel(),
        "unit_price_inr": price.ravel(),
        "on_promo": on_promo.ravel(),
    })
    inv_df = pd.DataFrame({
        "date": date_col,
        "store_id": np.tile(s_id, n_days),
        "sku_id": np.tile(sku_ids, n_days),
        "opening_units": opening.ravel(),
        "received_units": received.ravel(),
        "units_sold": sales.ravel(),
        "on_hand_units": closing.ravel(),
    })
    rep = pd.DataFrame(orders, columns=["k", "order_date", "expected_arrival_date", "ordered_units", "received_units"])
    rep.insert(0, "order_id", [f"PO{i + 1:07d}" for i in range(len(rep))])
    rep.insert(1, "store_id", s_id[rep["k"]])
    rep.insert(2, "sku_id", sku_ids[rep["k"]])
    rep = rep.drop(columns="k")
    # orders still on the truck at AS_OF have not been received yet
    rep.loc[rep["expected_arrival_date"] > AS_OF, "received_units"] = None
    rep["status"] = np.where(rep["received_units"].isna(), "in_transit", "received")

    sales_df.to_csv(raw_dir / "sales_daily.csv", index=False)
    inv_df.to_csv(raw_dir / "inventory_daily.csv", index=False)
    rep.to_csv(raw_dir / "replenishment.csv", index=False)
    cal.to_csv(raw_dir / "calendar.csv", index=False)
    regional.to_csv(raw_dir / "regional_festivals.csv", index=False)
    stores.to_csv(raw_dir / "stores.csv", index=False)
    products.drop(columns="base_units").to_csv(raw_dir / "products.csv", index=False)
    promos.to_csv(raw_dir / "promotions.csv", index=False)

    stockout_rate = (closing == 0).mean()
    lost = (demand - sales).sum() / demand.sum()
    print(f"days {n_days}, stores {S}, skus {P}, rows {len(sales_df):,}")
    print(f"proxy stockout rate (end-of-day on hand = 0): {stockout_rate:.2%}")
    print(f"share of demand lost to stockouts: {lost:.2%}")
    print(f"replenishment orders: {len(rep):,}, promos: {len(promos):,}")
    return {"stockout_rate": float(stockout_rate), "lost_demand_share": float(lost)}


if __name__ == "__main__":
    main()
