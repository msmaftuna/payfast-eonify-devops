"""API request and response models (validated by Pydantic, documented in /docs)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


UtcDatetime = Annotated[datetime, AfterValidator(_as_utc)]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserOut(ORM):
    id: int
    username: str
    role: str


class SupplierIn(BaseModel):
    name: str = Field(min_length=2, max_length=120, examples=["Silk Road Foods"])
    phone: str | None = Field(default=None, max_length=40)


class SupplierOut(ORM):
    id: int
    name: str
    phone: str | None


class ProductIn(BaseModel):
    sku: str = Field(min_length=2, max_length=32, pattern=r"^[A-Za-z0-9-]+$", examples=["RICE-5"])
    name: str = Field(min_length=2, max_length=120, examples=["Basmati rice 5 kg"])
    category: str = Field(default="General", max_length=60)
    price: int = Field(ge=0, le=1_000_000_000, description="Selling price in so'm")
    quantity: int = Field(default=0, ge=0, le=1_000_000, description="Opening stock")
    min_quantity: int = Field(default=5, ge=0, le=1_000_000, description="Reorder level")
    supplier_id: int | None = None


class ProductOut(ORM):
    id: int
    sku: str
    name: str
    category: str
    price: int
    quantity: int
    min_quantity: int
    supplier_id: int | None
    stock_status: str = Field(description="ok, low (at or below minimum) or out")


class RestockIn(BaseModel):
    quantity: int = Field(ge=1, le=1_000_000)
    unit_cost: int | None = Field(default=None, ge=0, le=1_000_000_000, description="so'm per unit")
    supplier_id: int | None = None
    note: str | None = Field(default=None, max_length=200)


class AdjustIn(BaseModel):
    change: int = Field(ge=-1_000_000, le=1_000_000, description="Negative writes stock off")
    note: str = Field(min_length=3, max_length=200, examples=["Damaged packaging"])


class MovementOut(ORM):
    id: int
    product_id: int
    kind: str
    quantity_change: int
    balance_after: int
    unit_cost: int | None
    supplier_id: int | None
    sale_id: int | None
    note: str | None
    created_at: UtcDatetime


class SaleLineIn(BaseModel):
    product_id: int
    quantity: int = Field(ge=1, le=10_000)


class SaleIn(BaseModel):
    items: list[SaleLineIn] = Field(min_length=1, max_length=50)


class SaleItemOut(ORM):
    product_id: int
    quantity: int
    unit_price: int
    line_total: int


class SaleOut(ORM):
    id: int
    total: int
    cashier_id: int | None
    created_at: UtcDatetime
    items: list[SaleItemOut]


class DayRevenueOut(ORM):
    day: date
    revenue: int
    sales: int


class TopProductOut(ORM):
    product_id: int
    name: str
    units: int
    revenue: int


class DashboardOut(ORM):
    today_revenue: int
    today_sales: int
    week_revenue: int
    total_revenue: int
    total_sales: int
    stock_value: int
    product_count: int
    days: list[DayRevenueOut]
    low_stock: list[ProductOut]
    top_products: list[TopProductOut]
