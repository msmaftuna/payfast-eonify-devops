"""Demo data: a week of trading so the dashboard has something to show on first run.

Runs only on an empty database. Every number goes through the real services, so the
stock ledger, balances and reports are consistent, exactly as if people had used the app.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime, time, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import services
from .models import Product, Supplier, User

SUPPLIERS = [
    ("Silk Road Foods", "+998 71 000-00-01"),
    ("Golden Valley Agro", "+998 71 000-00-02"),
    ("Fresh Spring Beverages", "+998 71 000-00-03"),
]

# sku, name, category, price in so'm, opening stock, minimum, supplier, popularity
PRODUCTS = [
    ("RICE-5", "Basmati rice 5 kg", "Grocery", 98_000, 45, 10, 0, 3),
    ("OIL-1", "Sunflower oil 1 L", "Grocery", 21_500, 34, 12, 1, 5),
    ("SUG-1", "Sugar 1 kg", "Grocery", 13_000, 80, 20, 0, 4),
    ("FLR-10", "Wheat flour 10 kg", "Grocery", 72_000, 18, 8, 1, 3),
    ("TEA-G", "Green tea 100 g", "Tea", 15_000, 40, 10, 0, 2),
    ("TEA-B", "Black tea 250 g", "Tea", 27_000, 12, 6, 0, 3),
    ("PST-4", "Pasta 400 g", "Grocery", 9_500, 90, 25, 1, 4),
    ("WTR-15", "Mineral water 1.5 L", "Drinks", 4_500, 120, 40, 2, 6),
    ("JCE-1", "Apple juice 1 L", "Drinks", 16_000, 30, 10, 2, 2),
    ("HNY-5", "Mountain honey 500 g", "Grocery", 65_000, 12, 5, 1, 1),
]


def seed_demo_data(db: Session, tz: timezone, now: datetime | None = None) -> bool:
    if db.scalar(select(func.count(Product.id))):
        return False

    rng = random.Random(2026)
    now_utc = now or datetime.now(UTC)
    now_naive = now_utc.astimezone(UTC).replace(tzinfo=None)
    today = now_utc.astimezone(tz).date()
    users = list(db.scalars(select(User).order_by(User.id)))
    admin = users[0] if users else None

    def at(days_ago: int, hour: int, minute: int = 0) -> datetime:
        local = datetime.combine(today - timedelta(days=days_ago), time(hour, minute), tzinfo=tz)
        return local.astimezone(UTC).replace(tzinfo=None)

    suppliers = [Supplier(name=name, phone=phone, created_at=at(8, 9)) for name, phone in SUPPLIERS]
    db.add_all(suppliers)
    db.commit()

    products = [
        services.create_product(
            db,
            sku=sku,
            name=name,
            category=category,
            price=price,
            quantity=opening,
            min_quantity=minimum,
            supplier_id=suppliers[supplier].id,
            user=admin,
            at=at(7, 8, 30),
        )
        for sku, name, category, price, opening, minimum, supplier, _ in PRODUCTS
    ]
    by_sku = {product.sku: product for product in products}
    weights = [row[-1] for row in PRODUCTS]

    events: list[tuple[datetime, str, tuple]] = []
    for days_ago in range(6, -1, -1):
        start, end = at(days_ago, 9), at(days_ago, 20)
        if days_ago == 0:
            end = min(end, now_naive - timedelta(minutes=1))
            if end <= start:
                start = at(0, 0)
        if end <= start:
            continue
        for _ in range(rng.randint(6, 10)):
            events.append((start + (end - start) * rng.random(), "sale", ()))
    events += [
        (at(4, 18), "adjust", ("JCE-1", -2, "Damaged packaging")),
        (at(3, 10), "restock", ("RICE-5", 20, 85_000)),
        (at(2, 11), "restock", ("WTR-15", 60, 3_200)),
    ]
    events.sort(key=lambda event: event[0])

    for moment, kind, payload in events:
        if kind == "restock":
            sku, quantity, cost = payload
            services.restock(
                db, by_sku[sku].id, quantity, unit_cost=cost, note="Weekly delivery",
                user=admin, at=moment,
            )
        elif kind == "adjust":
            sku, change, note = payload
            services.adjust_stock(db, by_sku[sku].id, change, note, user=admin, at=moment)
        else:
            picks = rng.choices(products, weights=weights, k=rng.randint(1, 3))
            lines = [(p.id, rng.randint(1, 6 if p.sku == "WTR-15" else 3)) for p in picks]
            try:
                services.create_sale(db, lines, cashier=rng.choice(users or [None]), at=moment)
            except services.DomainError:
                continue  # sold out that day: the customer leaves, like in real life
    return True
