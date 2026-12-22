"""Write synthetic retail CSV files. Same seed, same bytes. All people are invented."""
import csv
import random
from datetime import date, timedelta
from pathlib import Path

REGIONS = {"North": ["Aldport", "Brimwick"], "South": ["Calder Bay", "Dunmere"],
           "East": ["Eastholt", "Fenwick Vale"], "West": ["Garrow", "Hollin Cross"]}
CATEGORIES = {"Grocery": (2, 20), "Electronics": (40, 600), "Clothing": (15, 120),
              "Home": (10, 250), "Toys": (8, 70)}
FIRST = "Ada Ben Cleo Dev Esme Finn Gita Hugo Iris Jonas Kira Leo Mina Nils Orla Pavel Quinn Rosa Sami Tess".split()
LAST = "Ashdown Birch Corrin Dale Ellery Frost Garnet Hale Ives Jarrow Keld Lund Marsh North Orme Pike".split()
START, END = date(2025, 1, 1), date(2026, 11, 30)


def _write(path: Path, header, rows):
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def generate(out: Path, seed: int = 27, customers: int = 2000, products: int = 120, orders: int = 20000):
    rng = random.Random(seed)
    out.mkdir(parents=True, exist_ok=True)

    stores, sid = [], 1
    for region, cities in REGIONS.items():
        for city in cities:
            for kind in ("Mall", "High Street"):
                stores.append((sid, f"{city} {kind}", city, region))
                sid += 1
    _write(out / "stores.csv", ["store_id", "store_name", "city", "region"], stores)

    cust = []
    for i in range(1, customers + 1):
        f, l = rng.choice(FIRST), rng.choice(LAST)
        cust.append((i, f"{f} {l}", f"{f}.{l}.{i}@example.com".lower(),
                     rng.choices(["Consumer", "Business", "Member"], [6, 1, 3])[0],
                     rng.choice(list(REGIONS)),
                     START + timedelta(days=rng.randrange((END - START).days))))
    _write(out / "customers.csv",
           ["customer_id", "full_name", "email", "segment", "home_region", "signup_date"], cust)

    prods = []
    for i in range(1, products + 1):
        cat = rng.choice(list(CATEGORIES))
        price = round(rng.uniform(*CATEGORIES[cat]), 2)
        prods.append((i, f"{cat} item {i:03d}", cat, price, round(price * rng.uniform(0.45, 0.8), 2)))
    _write(out / "products.csv", ["product_id", "product_name", "category", "unit_price", "unit_cost"], prods)

    days = (END - START).days + 1
    o_rows, l_rows, lid = [], [], 1
    for oid in range(1, orders + 1):
        # Mild growth, plus a stronger November and December.
        while True:
            d = START + timedelta(days=rng.randrange(days))
            weight = (0.6 + 0.4 * (d - START).days / days) * (1.0 if d.month >= 11 else 0.7)
            if rng.random() < weight:
                break
        status = rng.choices(["completed", "returned", "cancelled"], [90, 6, 4])[0]
        o_rows.append((oid, rng.randint(1, customers), rng.randint(1, len(stores)), d, status,
                       rng.choices(["store", "online"], [6, 4])[0]))
        for _ in range(rng.choices([1, 2, 3, 4], [4, 3, 2, 1])[0]):
            p = prods[rng.randrange(products)]
            qty = rng.choices([1, 2, 3], [7, 2, 1])[0]
            disc = rng.choices([0, 0.1, 0.2], [8, 1, 1])[0]
            l_rows.append((lid, oid, p[0], qty, p[3], p[4], disc))
            lid += 1
    _write(out / "orders.csv", ["order_id", "customer_id", "store_id", "order_date", "status", "channel"], o_rows)
    _write(out / "order_lines.csv",
           ["order_line_id", "order_id", "product_id", "quantity", "unit_price", "unit_cost", "discount"], l_rows)
