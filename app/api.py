"""REST API under /api. Bearer-token auth; interactive docs at /docs."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response
from fastapi.security import OAuth2PasswordRequestForm

from . import observability, schemas, services
from .deps import DB, ApiAdmin, ApiUser

router = APIRouter(prefix="/api")


def csv_response(content: str, filename: str = "sales.csv") -> Response:
    return Response(
        content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ------------------------------------------------------------------ auth


@router.post("/auth/token", response_model=schemas.Token, tags=["auth"])
def issue_token(
    request: Request, db: DB, form: Annotated[OAuth2PasswordRequestForm, Depends()]
) -> schemas.Token:
    user = services.authenticate(db, form.username, form.password)
    if user is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Wrong username or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return schemas.Token(access_token=request.app.state.tokens.issue(user.id))


@router.get("/auth/me", response_model=schemas.UserOut, tags=["auth"])
def who_am_i(user: ApiUser):
    return user


# ------------------------------------------------------------------ products and stock


@router.get("/products", response_model=list[schemas.ProductOut], tags=["products"])
def list_products(db: DB, _: ApiUser):
    return services.list_products(db)


@router.post("/products", response_model=schemas.ProductOut, status_code=201, tags=["products"])
def create_product(payload: schemas.ProductIn, db: DB, admin: ApiAdmin):
    return services.create_product(db, **payload.model_dump(), user=admin)


@router.get("/products/{product_id}", response_model=schemas.ProductOut, tags=["products"])
def get_product(product_id: int, db: DB, _: ApiUser):
    return services.get_product(db, product_id)


@router.post(
    "/products/{product_id}/restock",
    response_model=schemas.MovementOut,
    status_code=201,
    tags=["stock"],
)
def restock(product_id: int, payload: schemas.RestockIn, db: DB, admin: ApiAdmin):
    return services.restock(
        db,
        product_id,
        payload.quantity,
        unit_cost=payload.unit_cost,
        supplier_id=payload.supplier_id,
        note=payload.note,
        user=admin,
    )


@router.post(
    "/products/{product_id}/adjust",
    response_model=schemas.MovementOut,
    status_code=201,
    tags=["stock"],
)
def adjust(product_id: int, payload: schemas.AdjustIn, db: DB, admin: ApiAdmin):
    return services.adjust_stock(db, product_id, payload.change, payload.note, user=admin)


@router.get(
    "/products/{product_id}/movements",
    response_model=list[schemas.MovementOut],
    tags=["stock"],
)
def product_movements(
    product_id: int, db: DB, _: ApiUser, limit: Annotated[int, Query(ge=1, le=500)] = 100
):
    services.get_product(db, product_id)  # 404 for unknown products
    return services.list_movements(db, product_id=product_id, limit=limit)


# ------------------------------------------------------------------ suppliers


@router.get("/suppliers", response_model=list[schemas.SupplierOut], tags=["suppliers"])
def list_suppliers(db: DB, _: ApiUser):
    return services.list_suppliers(db)


@router.post("/suppliers", response_model=schemas.SupplierOut, status_code=201, tags=["suppliers"])
def create_supplier(payload: schemas.SupplierIn, db: DB, _: ApiAdmin):
    return services.create_supplier(db, payload.name, payload.phone)


# ------------------------------------------------------------------ sales


@router.get("/sales", response_model=list[schemas.SaleOut], tags=["sales"])
def list_sales(db: DB, _: ApiUser, limit: Annotated[int, Query(ge=1, le=500)] = 50):
    return services.list_sales(db, limit=limit)


@router.post("/sales", response_model=schemas.SaleOut, status_code=201, tags=["sales"])
def create_sale(payload: schemas.SaleIn, db: DB, user: ApiUser):
    sale = services.create_sale(
        db, [(line.product_id, line.quantity) for line in payload.items], cashier=user
    )
    observability.record_sale(sale)
    return sale


@router.get("/sales/{sale_id}", response_model=schemas.SaleOut, tags=["sales"])
def get_sale(sale_id: int, db: DB, _: ApiUser):
    return services.get_sale(db, sale_id)


# ------------------------------------------------------------------ reports


@router.get("/reports/dashboard", response_model=schemas.DashboardOut, tags=["reports"])
def dashboard(request: Request, db: DB, _: ApiUser):
    return services.dashboard(db, request.app.state.settings.tz)


@router.get("/reports/sales.csv", tags=["reports"], response_class=Response)
def export_sales(
    request: Request, db: DB, _: ApiAdmin, days: Annotated[int, Query(ge=1, le=366)] = 30
) -> Response:
    return csv_response(services.sales_csv(db, request.app.state.settings.tz, days))
