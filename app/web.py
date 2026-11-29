"""Server-rendered pages for the shop floor. Same services as the API; cookie sessions for auth."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from jinja2 import pass_context

from . import observability, services
from .api import csv_response
from .deps import DB, WebAdmin, WebUser

router = APIRouter(include_in_schema=False)
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

NOTICES = {
    "product": "Product added.",
    "restock": "Stock updated.",
    "supplier": "Supplier added.",
}
KIND_LABELS = {
    "opening": "Opening stock",
    "restock": "Restock",
    "sale": "Sale",
    "adjustment": "Adjustment",
}


def som(value: Any) -> str:
    return f"{int(value):,}".replace(",", " ") + " so‘m"


def compact_som(value: Any) -> str:
    amount = int(value)
    if amount >= 1_000_000:
        return f"{amount / 1_000_000:.1f}".rstrip("0").rstrip(".") + " mln"
    if amount >= 1_000:
        return f"{amount / 1_000:.0f}k"
    return str(amount)


@pass_context
def local_time(context: Any, moment: datetime, fmt: str = "%d %b, %H:%M") -> str:
    return services.to_local(moment, context["request"].app.state.settings.tz).strftime(fmt)


templates.env.filters.update(som=som, compact_som=compact_som, local=local_time)
templates.env.globals["kind_labels"] = KIND_LABELS


def render(
    request: Request, template: str, *, status_code: int = 200, **context: Any
) -> HTMLResponse:
    context.setdefault("user", None)
    return templates.TemplateResponse(request, template, context, status_code=status_code)


def _whole_number(raw: str, label: str, *, minimum: int = 0) -> int:
    try:
        value = int(raw.strip())
    except ValueError:
        raise services.DomainError(f"{label} must be a whole number.") from None
    if value < minimum:
        raise services.DomainError(f"{label} must be at least {minimum}.")
    return value


def _safe_next(target: str) -> str:
    """Only local paths, so the login form cannot bounce people to another site."""
    if target.startswith("/") and not target.startswith(("//", "/\\")):
        return target
    return "/"


# ------------------------------------------------------------------ sign in


@router.get("/login")
def login_page(request: Request, next: str = "/") -> Response:
    if request.session.get("uid"):
        return RedirectResponse(_safe_next(next), status_code=303)
    return render(request, "login.html", next=_safe_next(next))


@router.post("/login")
def login(
    request: Request,
    db: DB,
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
    next: Annotated[str, Form()] = "/",
) -> Response:
    user = services.authenticate(db, username.strip(), password)
    if user is None:
        return render(
            request,
            "login.html",
            status_code=401,
            error="Wrong username or password.",
            username=username,
            next=_safe_next(next),
        )
    request.session.clear()  # fresh session on sign-in
    request.session["uid"] = user.id
    return RedirectResponse(_safe_next(next), status_code=303)


@router.post("/logout")
def logout(request: Request) -> Response:
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


# ------------------------------------------------------------------ dashboard


@router.get("/")
def dashboard_page(request: Request, db: DB, user: WebUser) -> Response:
    data = services.dashboard(db, request.app.state.settings.tz)
    peak = max(day.revenue for day in data.days) or 1
    return render(request, "dashboard.html", user=user, nav="dashboard", data=data, peak=peak)


# ------------------------------------------------------------------ products


def _products_page(request: Request, db, user, *, status_code=200, **context) -> Response:
    context.setdefault("form", {})
    return render(
        request,
        "products.html",
        status_code=status_code,
        user=user,
        nav="products",
        products=services.list_products(db),
        suppliers=services.list_suppliers(db),
        **context,
    )


@router.get("/products")
def products_page(request: Request, db: DB, user: WebUser, done: str = "") -> Response:
    return _products_page(request, db, user, notice=NOTICES.get(done))


@router.post("/products")
def add_product(
    request: Request,
    db: DB,
    admin: WebAdmin,
    sku: Annotated[str, Form()],
    name: Annotated[str, Form()],
    price: Annotated[str, Form()],
    category: Annotated[str, Form()] = "General",
    quantity: Annotated[str, Form()] = "0",
    min_quantity: Annotated[str, Form()] = "5",
    supplier_id: Annotated[str, Form()] = "",
) -> Response:
    form = {
        "sku": sku,
        "name": name,
        "price": price,
        "category": category,
        "quantity": quantity,
        "min_quantity": min_quantity,
        "supplier_id": supplier_id,
    }
    try:
        services.create_product(
            db,
            sku=sku,
            name=name,
            category=category,
            price=_whole_number(price, "Price"),
            quantity=_whole_number(quantity or "0", "Opening stock"),
            min_quantity=_whole_number(min_quantity or "0", "Minimum stock"),
            supplier_id=int(supplier_id) if supplier_id.isdigit() else None,
            user=admin,
        )
    except services.DomainError as exc:
        return _products_page(
            request, db, admin, status_code=exc.status_code, error=str(exc), form=form
        )
    return RedirectResponse("/products?done=product", status_code=303)


@router.post("/products/{product_id}/restock")
def restock_product(
    request: Request,
    product_id: int,
    db: DB,
    admin: WebAdmin,
    quantity: Annotated[str, Form()],
    unit_cost: Annotated[str, Form()] = "",
) -> Response:
    try:
        services.restock(
            db,
            product_id,
            _whole_number(quantity, "Units to add", minimum=1),
            unit_cost=_whole_number(unit_cost, "Unit cost") if unit_cost.strip() else None,
            user=admin,
        )
    except services.DomainError as exc:
        return _products_page(request, db, admin, status_code=exc.status_code, error=str(exc))
    return RedirectResponse("/products?done=restock", status_code=303)


# ------------------------------------------------------------------ sales


def _sales_page(request: Request, db, user, *, status_code=200, **context) -> Response:
    return render(
        request,
        "sales.html",
        status_code=status_code,
        user=user,
        nav="sales",
        products=services.list_products(db),
        sales=services.list_sales(db, limit=30),
        **context,
    )


@router.get("/sales")
def sales_page(request: Request, db: DB, user: WebUser) -> Response:
    return _sales_page(request, db, user)


@router.post("/sales")
def record_sale(
    request: Request,
    db: DB,
    user: WebUser,
    product_id: Annotated[list[str], Form()],
    quantity: Annotated[list[str], Form()],
) -> Response:
    try:
        lines = []
        for raw_product, raw_quantity in zip(product_id, quantity, strict=False):
            if not raw_product.strip():
                if raw_quantity.strip() in ("", "1"):  # an untouched extra line
                    continue
                raise services.DomainError("Choose a product on every line, or remove the line.")
            lines.append(
                (
                    _whole_number(raw_product, "Product"),
                    _whole_number(raw_quantity, "Quantity", minimum=1),
                )
            )
        sale = services.create_sale(db, lines, cashier=user)
    except services.DomainError as exc:
        return _sales_page(request, db, user, status_code=exc.status_code, error=str(exc))
    observability.record_sale(sale)
    return RedirectResponse(f"/sales/{sale.id}?new=1", status_code=303)


@router.get("/sales/{sale_id}")
def sale_page(request: Request, sale_id: int, db: DB, user: WebUser, new: bool = False) -> Response:
    try:
        sale = services.get_sale(db, sale_id)
    except services.NotFoundError:
        return render(
            request,
            "error.html",
            status_code=404,
            user=user,
            title="Sale not found",
            message=f"There is no sale #{sale_id}. It may have been typed wrong.",
        )
    return render(request, "sale.html", user=user, nav="sales", sale=sale, new=new)


@router.get("/reports/sales.csv")
def export_sales(request: Request, db: DB, _: WebAdmin, days: int = 30) -> Response:
    days = min(max(days, 1), 366)
    return csv_response(services.sales_csv(db, request.app.state.settings.tz, days))


# ------------------------------------------------------------------ suppliers and history


def _suppliers_page(request: Request, db, user, *, status_code=200, **context) -> Response:
    context.setdefault("form", {})
    return render(
        request,
        "suppliers.html",
        status_code=status_code,
        user=user,
        nav="suppliers",
        suppliers=services.list_suppliers(db),
        counts=services.supplier_product_counts(db),
        **context,
    )


@router.get("/suppliers")
def suppliers_page(request: Request, db: DB, user: WebUser, done: str = "") -> Response:
    return _suppliers_page(request, db, user, notice=NOTICES.get(done))


@router.post("/suppliers")
def add_supplier(
    request: Request,
    db: DB,
    admin: WebAdmin,
    name: Annotated[str, Form()],
    phone: Annotated[str, Form()] = "",
) -> Response:
    try:
        services.create_supplier(db, name, phone)
    except services.DomainError as exc:
        return _suppliers_page(
            request,
            db,
            admin,
            status_code=exc.status_code,
            error=str(exc),
            form={"name": name, "phone": phone},
        )
    return RedirectResponse("/suppliers?done=supplier", status_code=303)


@router.get("/movements")
def movements_page(request: Request, db: DB, user: WebUser, product: str = "") -> Response:
    selected = int(product) if product.isdigit() else None
    return render(
        request,
        "movements.html",
        user=user,
        nav="movements",
        movements=services.list_movements(db, product_id=selected, limit=150),
        products=services.list_products(db),
        selected=selected,
    )
