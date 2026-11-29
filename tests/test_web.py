"""The server-rendered pages: sign-in, roles and the sale form."""

from datetime import UTC, datetime

from conftest import ADMIN_PASSWORD, CASHIER_PASSWORD
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.config import Settings
from app.db import Base, make_engine, make_session_factory
from app.main import create_app
from app.models import Product, StockMovement
from app.seed import seed_demo_data
from app.services import ensure_users


def test_pages_require_sign_in(client):
    response = client.get("/products", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login?next=/products"


def test_sign_in_and_see_the_dashboard(client, web_login):
    assert web_login().status_code == 303
    page = client.get("/")
    assert page.status_code == 200
    assert "No sales yet today." in page.text


def test_wrong_password_shows_an_error(web_login):
    response = web_login(password="wrong")
    assert response.status_code == 401
    assert "Wrong username or password." in response.text


def test_sign_in_never_redirects_off_site(client):
    data = {"username": "admin", "password": "admin-test-password", "next": "//evil.example"}
    response = client.post("/login", data=data, follow_redirects=False)
    assert response.headers["location"] == "/"


def test_sale_form_refuses_to_oversell(client, web_login, make_product):
    flour = make_product(sku="FLR-10", name="Wheat flour 10 kg", quantity=1)
    web_login("cashier", CASHIER_PASSWORD)
    response = client.post("/sales", data={"product_id": [str(flour["id"])], "quantity": ["3"]})
    assert response.status_code == 409
    assert "Only 1 left of Wheat flour 10 kg" in response.text


def test_sale_form_records_a_sale_and_shows_the_receipt(client, web_login, make_product):
    rice = make_product(quantity=5)
    web_login("cashier", CASHIER_PASSWORD)
    form = {"product_id": [str(rice["id"]), ""], "quantity": ["2", "1"]}  # 2nd line left empty
    response = client.post("/sales", data=form)
    assert response.status_code == 200
    assert str(response.url).endswith("?new=1")
    assert "recorded. Stock is updated." in response.text


def test_cashier_cannot_add_products(client, web_login):
    web_login("cashier", CASHIER_PASSWORD)
    response = client.post("/products", data={"sku": "X-1", "name": "Thing", "price": "100"})
    assert response.status_code == 403
    assert "Admins only" in response.text


def test_first_run_loads_demo_data_and_every_page_renders(tmp_path):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'demo.db'}",
        secret_key="test-secret-key",
        admin_password=ADMIN_PASSWORD,
        seed_demo_data=True,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        client.post("/login", data={"username": "admin", "password": ADMIN_PASSWORD})
        for path in ["/", "/products", "/sales", "/sales/1", "/suppliers", "/movements", "/docs"]:
            assert client.get(path).status_code == 200, path
        assert "Restock now" in client.get("/").text or "Stock levels" in client.get("/").text
        with app.state.session_factory() as db:
            assert not seed_demo_data(db, settings.tz)  # demo data is loaded once only


def test_demo_data_ledger_matches_stock(tmp_path):
    settings = Settings(database_url=f"sqlite:///{tmp_path / 'ledger.db'}", admin_password="x" * 12)
    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    with make_session_factory(engine)() as db:
        ensure_users(db, settings)
        assert seed_demo_data(db, settings.tz, now=datetime(2026, 11, 29, 12, tzinfo=UTC))
        totals = dict(
            db.execute(
                select(StockMovement.product_id, func.sum(StockMovement.quantity_change)).group_by(
                    StockMovement.product_id
                )
            ).all()
        )
        for product in db.scalars(select(Product)):
            assert totals[product.id] == product.quantity, product.sku
