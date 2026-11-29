"""Business rules. Routes stay thin: everything that touches stock or money goes through here."""

from __future__ import annotations

import csv
import io
import logging
import secrets
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.attributes import set_committed_value

from .config import Settings
from .models import (
    MovementKind,
    Product,
    Role,
    Sale,
    SaleItem,
    StockMovement,
    Supplier,
    User,
    utcnow,
)
from .security import DUMMY_HASH, hash_password, verify_password

log = logging.getLogger("eonify")


# ------------------------------------------------------------------ errors


class DomainError(Exception):
    """A request that breaks a business rule. Carries the HTTP status to answer with."""

    status_code = 400


class NotFoundError(DomainError):
    status_code = 404


class ConflictError(DomainError):
    status_code = 409


class InsufficientStockError(ConflictError):
    def __init__(self, product: Product, requested: int) -> None:
        if product.quantity == 0:
            message = f"{product.name} is out of stock. Restock it before selling."
        else:
            message = (
                f"Only {product.quantity} left of {product.name}, but {requested} were "
                "requested. Lower the quantity or restock first."
            )
        super().__init__(message)


def _commit_or_conflict(db: Session, message: str) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(message) from exc


# ------------------------------------------------------------------ users


def create_user(db: Session, username: str, password: str, role: Role) -> User:
    user = User(username=username, password_hash=hash_password(password), role=role.value)
    db.add(user)
    db.commit()
    return user


def authenticate(db: Session, username: str, password: str) -> User | None:
    user = db.scalar(select(User).where(User.username == username))
    if user is None:
        verify_password(password, DUMMY_HASH)  # same cost either way: no username probing
        return None
    if not user.is_active or not verify_password(password, user.password_hash):
        return None
    return user


def ensure_users(db: Session, settings: Settings) -> None:
    """Create the first accounts on an empty database. Passwords come from env vars."""
    if db.scalar(select(func.count(User.id))):
        return
    accounts = [(settings.admin_username, settings.admin_password, Role.ADMIN, "ADMIN_PASSWORD")]
    if settings.cashier_password or settings.seed_demo_data:
        accounts.append(("cashier", settings.cashier_password, Role.CASHIER, "CASHIER_PASSWORD"))
    for username, password, role, env_var in accounts:
        chosen = password or secrets.token_urlsafe(9)
        create_user(db, username, chosen, role)
        if password is None:
            log.warning(
                "Created %s account %r with generated password %s (set %s to choose it)",
                role.value,
                username,
                chosen,
                env_var,
            )


# ------------------------------------------------------------------ suppliers


def list_suppliers(db: Session) -> list[Supplier]:
    return list(db.scalars(select(Supplier).order_by(Supplier.name)))


def supplier_product_counts(db: Session) -> dict[int, int]:
    rows = db.execute(
        select(Product.supplier_id, func.count(Product.id))
        .where(Product.supplier_id.is_not(None))
        .group_by(Product.supplier_id)
    )
    return {supplier_id: count for supplier_id, count in rows}


def create_supplier(db: Session, name: str, phone: str | None = None) -> Supplier:
    name = name.strip()
    if len(name) < 2:
        raise DomainError("A supplier name needs at least 2 characters.")
    message = f"A supplier called {name} already exists."
    if db.scalar(select(Supplier.id).where(func.lower(Supplier.name) == name.lower())):
        raise ConflictError(message)
    supplier = Supplier(name=name, phone=(phone or "").strip() or None)
    db.add(supplier)
    _commit_or_conflict(db, message)
    return supplier


def _check_supplier(db: Session, supplier_id: int | None) -> None:
    if supplier_id is not None and db.get(Supplier, supplier_id) is None:
        raise NotFoundError(f"Supplier {supplier_id} does not exist.")


# ------------------------------------------------------------------ products and stock


def list_products(db: Session) -> list[Product]:
    stmt = select(Product).options(selectinload(Product.supplier)).order_by(Product.name)
    return list(db.scalars(stmt))


def get_product(db: Session, product_id: int) -> Product:
    product = db.get(Product, product_id)
    if product is None:
        raise NotFoundError(f"Product {product_id} does not exist.")
    return product


def create_product(
    db: Session,
    *,
    sku: str,
    name: str,
    price: int,
    quantity: int = 0,
    min_quantity: int = 5,
    category: str = "General",
    supplier_id: int | None = None,
    user: User | None = None,
    at: datetime | None = None,
) -> Product:
    sku, name = sku.strip().upper(), name.strip()
    if not sku or not name:
        raise DomainError("SKU and name are required.")
    if price < 0 or quantity < 0 or min_quantity < 0:
        raise DomainError("Price and quantities cannot be negative.")
    message = f"SKU {sku} is already used by another product."
    if db.scalar(select(Product.id).where(Product.sku == sku)):
        raise ConflictError(message)
    _check_supplier(db, supplier_id)

    created = at or utcnow()
    product = Product(
        sku=sku,
        name=name,
        category=(category or "").strip() or "General",
        price=price,
        quantity=quantity,
        min_quantity=min_quantity,
        supplier_id=supplier_id,
        created_at=created,
    )
    try:
        db.add(product)
        db.flush()
        if quantity:  # opening stock goes into the ledger too, so the ledger always adds up
            db.add(
                StockMovement(
                    product_id=product.id,
                    kind=MovementKind.OPENING.value,
                    quantity_change=quantity,
                    balance_after=quantity,
                    supplier_id=supplier_id,
                    user_id=user.id if user else None,
                    note="Opening stock",
                    created_at=created,
                )
            )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(message) from exc
    return product


def _change_stock(db: Session, product: Product, change: int) -> int | None:
    """Add `change` (negative removes) in one atomic UPDATE; None if stock would drop below 0.

    The check runs inside the database (WHERE quantity + change >= 0), so two cashiers
    selling the last unit at the same moment cannot both succeed.
    """
    new_balance = db.execute(
        update(Product)
        # Good: the stock check runs inside the UPDATE, so two cashiers can't sell the last item twice.
        .where(Product.id == product.id, Product.quantity + change >= 0) 
        .values(quantity=Product.quantity + change)
        .returning(Product.quantity)
        .execution_options(synchronize_session=False)
    ).scalar_one_or_none()
    if new_balance is not None:
        set_committed_value(product, "quantity", new_balance)
    return new_balance


def restock(
    db: Session,
    product_id: int,
    quantity: int,
    *,
    unit_cost: int | None = None,
    supplier_id: int | None = None,
    note: str | None = None,
    user: User | None = None,
    at: datetime | None = None,
) -> StockMovement:
    if quantity < 1:
        raise DomainError("Restock at least 1 unit.")
    if unit_cost is not None and unit_cost < 0:
        raise DomainError("Unit cost cannot be negative.")
    product = get_product(db, product_id)
    _check_supplier(db, supplier_id)
    new_balance = _change_stock(db, product, quantity)
    if new_balance is None:  # cannot happen when adding, kept for safety
        db.rollback()
        raise ConflictError(f"Could not restock {product.name}.")
    movement = StockMovement(
        product_id=product.id,
        kind=MovementKind.RESTOCK.value,
        quantity_change=quantity,
        balance_after=new_balance,
        unit_cost=unit_cost,
        supplier_id=supplier_id or product.supplier_id,
        user_id=user.id if user else None,
        note=(note or "").strip() or None,
        created_at=at or utcnow(),
    )
    db.add(movement)
    db.commit()
    return movement


def adjust_stock(
    db: Session,
    product_id: int,
    change: int,
    note: str,
    *,
    user: User | None = None,
    at: datetime | None = None,
) -> StockMovement:
    """Stock count corrections and write-offs (damaged, expired). A reason is mandatory."""
    note = (note or "").strip()
    if change == 0:
        raise DomainError("An adjustment must add or remove at least 1 unit.")
    if len(note) < 3:
        raise DomainError("Give a short reason, for example: Damaged packaging.")
    product = get_product(db, product_id)
    new_balance = _change_stock(db, product, change)
    if new_balance is None:
        error = ConflictError(
            f"Cannot remove {-change} of {product.name}: only {product.quantity} in stock."
        )
        db.rollback()
        raise error
    movement = StockMovement(
        product_id=product.id,
        kind=MovementKind.ADJUSTMENT.value,
        quantity_change=change,
        balance_after=new_balance,
        user_id=user.id if user else None,
        note=note,
        created_at=at or utcnow(),
    )
    db.add(movement)
    db.commit()
    return movement


def list_movements(
    db: Session, product_id: int | None = None, limit: int = 100
) -> list[StockMovement]:
    stmt = (
        select(StockMovement)
        .options(
            selectinload(StockMovement.product),
            selectinload(StockMovement.supplier),
            selectinload(StockMovement.user),
        )
        .order_by(StockMovement.created_at.desc(), StockMovement.id.desc())
        .limit(limit)
    )
    if product_id is not None:
        stmt = stmt.where(StockMovement.product_id == product_id)
    return list(db.scalars(stmt))


# ------------------------------------------------------------------ sales


def create_sale(
    db: Session,
    lines: Iterable[tuple[int, int]],
    *,
    cashier: User | None = None,
    at: datetime | None = None,
) -> Sale:
    """Record a sale of several products. All-or-nothing: one short line cancels the sale."""
    wanted: dict[int, int] = {}
    for product_id, quantity in lines:
        if quantity < 1:
            raise DomainError("Every line needs a quantity of at least 1.")
        wanted[product_id] = wanted.get(product_id, 0) + quantity  # merge repeated products
    if not wanted:
        raise DomainError("Add at least one product to the sale.")

    stmt = select(Product).where(Product.id.in_(list(wanted)))
    products = {product.id: product for product in db.scalars(stmt)}
    for product_id in wanted:
        if product_id not in products:
            raise NotFoundError(f"Product {product_id} does not exist.")

    created = at or utcnow()
    sale = Sale(total=0, cashier_id=cashier.id if cashier else None, created_at=created)
    db.add(sale)
    db.flush()
    total = 0
    # Same order every time, so concurrent sales lock rows in the same order (no deadlocks).
    for product_id in sorted(wanted):
        product, quantity = products[product_id], wanted[product_id]
        new_balance = _change_stock(db, product, -quantity)
        if new_balance is None:
            error = InsufficientStockError(product, quantity)
            db.rollback()  # undo the earlier lines of this sale as well
            raise error
        line_total = product.price * quantity
        total += line_total
        db.add(
            SaleItem(
                sale_id=sale.id,
                product_id=product_id,
                quantity=quantity,
                unit_price=product.price,
                line_total=line_total,
            )
        )
        db.add(
            StockMovement(
                product_id=product_id,
                kind=MovementKind.SALE.value,
                quantity_change=-quantity,
                balance_after=new_balance,
                sale_id=sale.id,
                user_id=sale.cashier_id,
                created_at=created,
            )
        )
    sale.total = total
    db.commit()
    return get_sale(db, sale.id)


def _sale_query():
    return select(Sale).options(
        selectinload(Sale.items).selectinload(SaleItem.product),
        selectinload(Sale.cashier),
    )


def get_sale(db: Session, sale_id: int) -> Sale:
    stmt = _sale_query().where(Sale.id == sale_id).execution_options(populate_existing=True)
    sale = db.scalar(stmt)
    if sale is None:
        raise NotFoundError(f"Sale {sale_id} does not exist.")
    return sale


def list_sales(db: Session, limit: int = 50) -> list[Sale]:
    stmt = _sale_query().order_by(Sale.created_at.desc(), Sale.id.desc()).limit(limit)
    return list(db.scalars(stmt))


# ------------------------------------------------------------------ reports


def to_local(moment: datetime, tz: timezone) -> datetime:
    return moment.replace(tzinfo=UTC).astimezone(tz)


@dataclass
class DayRevenue:
    day: date
    revenue: int = 0
    sales: int = 0


@dataclass
class TopProduct:
    product_id: int
    name: str
    units: int
    revenue: int


@dataclass
class Dashboard:
    now_local: datetime
    today_revenue: int
    today_sales: int
    week_revenue: int
    total_revenue: int
    total_sales: int
    stock_value: int
    product_count: int
    days: list[DayRevenue]
    low_stock: list[Product]
    top_products: list[TopProduct]
    recent_sales: list[Sale]


def dashboard(db: Session, tz: timezone, now: datetime | None = None) -> Dashboard:
    now_local = (now or datetime.now(UTC)).astimezone(tz)
    today = now_local.date()
    first_day = today - timedelta(days=6)
    since = datetime.combine(first_day, time.min, tzinfo=tz).astimezone(UTC).replace(tzinfo=None)

    # Group by the local calendar day in Python: correct for any timezone and any database.
    week = [first_day + timedelta(days=i) for i in range(7)]
    days = {day: DayRevenue(day) for day in week}
    for created_at, total in db.execute(
        select(Sale.created_at, Sale.total).where(Sale.created_at >= since)
    ):
        bucket = days.get(to_local(created_at, tz).date())
        if bucket is not None:
            bucket.revenue += int(total)
            bucket.sales += 1

    total_revenue, total_sales = db.execute(
        select(func.coalesce(func.sum(Sale.total), 0), func.count(Sale.id))
    ).one()
    stock_value, product_count = db.execute(
        select(func.coalesce(func.sum(Product.price * Product.quantity), 0), func.count(Product.id))
    ).one()
    low_stock = list(
        db.scalars(
            select(Product)
            .where(Product.quantity <= Product.min_quantity)
            .order_by(Product.quantity, Product.name)
        )
    )
    revenue = func.sum(SaleItem.line_total)
    top = db.execute(
        select(Product.id, Product.name, func.sum(SaleItem.quantity), revenue)
        .join(SaleItem, SaleItem.product_id == Product.id)
        .group_by(Product.id, Product.name)
        .order_by(revenue.desc())
        .limit(5)
    ).all()

    return Dashboard(
        now_local=now_local,
        today_revenue=days[today].revenue,
        today_sales=days[today].sales,
        week_revenue=sum(day.revenue for day in days.values()),
        total_revenue=int(total_revenue),
        total_sales=int(total_sales),
        stock_value=int(stock_value),
        product_count=int(product_count),
        days=list(days.values()),
        low_stock=low_stock,
        top_products=[TopProduct(pid, name, int(units), int(rev)) for pid, name, units, rev in top],
        recent_sales=list_sales(db, limit=6),
    )


_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _safe_cell(value: str) -> str:
    """Stop spreadsheet formula injection: text starting with = + - @ is kept as plain text."""
    return "'" + value if value.startswith(_FORMULA_START) else value


def sales_csv(db: Session, tz: timezone, days: int = 30) -> str:
    since = utcnow() - timedelta(days=days)
    rows = db.execute(
        select(
            Sale.id,
            Sale.created_at,
            User.username,
            Product.sku,
            Product.name,
            SaleItem.quantity,
            SaleItem.unit_price,
            SaleItem.line_total,
        )
        .join(SaleItem, SaleItem.sale_id == Sale.id)
        .join(Product, Product.id == SaleItem.product_id)
        .outerjoin(User, User.id == Sale.cashier_id)
        .where(Sale.created_at >= since)
        .order_by(Sale.created_at, Sale.id, SaleItem.id)
    )
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["sale_id", "sold_at", "cashier", "sku", "product", "quantity", "unit_price_som",
         "line_total_som"]
    )
    for sale_id, created_at, username, sku, name, quantity, unit_price, line_total in rows:
        writer.writerow(
            [
                sale_id,
                to_local(created_at, tz).strftime("%Y-%m-%d %H:%M"),
                _safe_cell(username or ""),
                _safe_cell(sku),
                _safe_cell(name),
                quantity,
                unit_price,
                line_total,
            ]
        )
    return buffer.getvalue()
