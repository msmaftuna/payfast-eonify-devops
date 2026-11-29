from __future__ import annotations

import os
from collections.abc import Callable, Iterator

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Base
from app.main import create_app

ADMIN_PASSWORD = "admin-test-password"
CASHIER_PASSWORD = "cashier-test-password"


@pytest.fixture
def settings(tmp_path) -> Settings:
    # CI runs the suite twice: on SQLite and on PostgreSQL (TEST_DATABASE_URL).
    url = os.getenv("TEST_DATABASE_URL") or f"sqlite:///{tmp_path / 'test.db'}"
    return Settings(
        database_url=url,
        secret_key="test-secret-key",
        seed_demo_data=False,
        admin_password=ADMIN_PASSWORD,
        cashier_password=CASHIER_PASSWORD,
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    app = create_app(settings)
    if not settings.database_url.startswith("sqlite"):
        Base.metadata.drop_all(app.state.engine)  # clean schema for every test
    with TestClient(app) as test_client:
        yield test_client


def _bearer(client: TestClient, username: str, password: str) -> dict[str, str]:
    response = client.post("/api/auth/token", data={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
def admin(client: TestClient) -> dict[str, str]:
    return _bearer(client, "admin", ADMIN_PASSWORD)


@pytest.fixture
def cashier(client: TestClient) -> dict[str, str]:
    return _bearer(client, "cashier", CASHIER_PASSWORD)


@pytest.fixture
def make_product(client: TestClient, admin: dict[str, str]) -> Callable[..., dict]:
    def make(sku="RICE-5", name="Basmati rice 5 kg", price=98_000, quantity=10, min_quantity=3):
        payload = {
            "sku": sku,
            "name": name,
            "price": price,
            "quantity": quantity,
            "min_quantity": min_quantity,
        }
        response = client.post("/api/products", json=payload, headers=admin)
        assert response.status_code == 201, response.text
        return response.json()

    return make


@pytest.fixture
def web_login(client: TestClient) -> Callable[..., object]:
    def login(username: str = "admin", password: str = ADMIN_PASSWORD):
        return client.post(
            "/login",
            data={"username": username, "password": password},
            follow_redirects=False,
        )

    return login
