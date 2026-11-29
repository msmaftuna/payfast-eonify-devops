"""Business rules, checked through the public API."""


def sell(client, headers, *lines):
    items = [{"product_id": product_id, "quantity": quantity} for product_id, quantity in lines]
    return client.post("/api/sales", json={"items": items}, headers=headers)


def stock(client, headers, product_id):
    return client.get(f"/api/products/{product_id}", headers=headers).json()["quantity"]


def test_health_and_readiness(client):
    assert client.get("/health").json()["status"] == "ok"
    ready = client.get("/ready")
    assert ready.status_code == 200
    assert ready.json() == {"status": "ok", "database": "up"}


def test_api_requires_a_token(client):
    assert client.get("/api/products").status_code == 401


def test_wrong_password_is_rejected(client):
    response = client.post("/api/auth/token", data={"username": "admin", "password": "nope"})
    assert response.status_code == 401


def test_tampered_token_is_rejected(client, admin):
    forged = {"Authorization": admin["Authorization"] + "x"}
    assert client.get("/api/auth/me", headers=forged).status_code == 401


def test_cashier_cannot_change_the_catalogue(client, cashier):
    payload = {"sku": "X-1", "name": "Thing", "price": 1000}
    assert client.post("/api/products", json=payload, headers=cashier).status_code == 403


def test_duplicate_sku_is_a_conflict(client, admin, make_product):
    make_product(sku="SUG-1", name="Sugar 1 kg")
    payload = {"sku": "sug-1", "name": "Other sugar", "price": 1}  # SKUs are case-insensitive
    assert client.post("/api/products", json=payload, headers=admin).status_code == 409


def test_sale_reduces_stock_and_keeps_the_price(client, cashier, make_product):
    rice = make_product(quantity=10, price=98_000)
    response = sell(client, cashier, (rice["id"], 3))
    assert response.status_code == 201, response.text
    sale = response.json()
    assert sale["total"] == 294_000
    assert sale["items"][0]["unit_price"] == 98_000
    assert stock(client, cashier, rice["id"]) == 7


def test_sale_is_all_or_nothing(client, cashier, make_product):
    rice = make_product(sku="RICE-5", quantity=10)
    flour = make_product(sku="FLR-10", name="Wheat flour 10 kg", price=72_000, quantity=2)
    response = sell(client, cashier, (rice["id"], 4), (flour["id"], 5))
    assert response.status_code == 409
    assert "Only 2 left of Wheat flour 10 kg" in response.json()["detail"]
    # Nothing happened: rice keeps its stock and no sale was stored.
    assert stock(client, cashier, rice["id"]) == 10
    assert client.get("/api/sales", headers=cashier).json() == []


def test_repeated_lines_are_merged(client, cashier, make_product):
    rice = make_product(quantity=10)
    response = sell(client, cashier, (rice["id"], 2), (rice["id"], 3))
    assert response.status_code == 201
    assert [item["quantity"] for item in response.json()["items"]] == [5]


def test_unknown_product_cannot_be_sold(client, cashier):
    assert sell(client, cashier, (999, 1)).status_code == 404


def test_quantity_must_be_positive(client, cashier, make_product):
    rice = make_product()
    assert sell(client, cashier, (rice["id"], 0)).status_code == 422


def test_restock_from_a_supplier(client, admin, make_product):
    supplier = client.post("/api/suppliers", json={"name": "Silk Road Foods"}, headers=admin).json()
    rice = make_product(quantity=1)
    payload = {"quantity": 20, "unit_cost": 85_000, "supplier_id": supplier["id"]}
    response = client.post(f"/api/products/{rice['id']}/restock", json=payload, headers=admin)
    assert response.status_code == 201
    assert response.json()["balance_after"] == 21
    assert response.json()["supplier_id"] == supplier["id"]


def test_write_off_cannot_make_stock_negative(client, admin, make_product):
    rice = make_product(quantity=2)
    payload = {"change": -3, "note": "Damaged packaging"}
    response = client.post(f"/api/products/{rice['id']}/adjust", json=payload, headers=admin)
    assert response.status_code == 409
    assert stock(client, admin, rice["id"]) == 2


def test_ledger_always_adds_up_to_stock(client, admin, cashier, make_product):
    rice = make_product(quantity=10)
    client.post(f"/api/products/{rice['id']}/restock", json={"quantity": 5}, headers=admin)
    sell(client, cashier, (rice["id"], 4))
    adjust = {"change": -1, "note": "Torn bag"}
    client.post(f"/api/products/{rice['id']}/adjust", json=adjust, headers=admin)

    movements = client.get(f"/api/products/{rice['id']}/movements", headers=admin).json()
    assert [m["kind"] for m in movements] == ["adjustment", "sale", "restock", "opening"]
    assert sum(m["quantity_change"] for m in movements) == stock(client, admin, rice["id"]) == 10


def test_dashboard_report(client, cashier, make_product):
    rice = make_product(quantity=4, min_quantity=3, price=98_000)
    sell(client, cashier, (rice["id"], 2))
    report = client.get("/api/reports/dashboard", headers=cashier).json()
    assert report["today_revenue"] == 196_000
    assert report["today_sales"] == 1
    assert [p["sku"] for p in report["low_stock"]] == ["RICE-5"]
    assert report["top_products"][0]["units"] == 2
    assert len(report["days"]) == 7


def test_csv_export_is_admin_only_and_safe(client, admin, cashier, make_product):
    evil = make_product(sku="EVIL-1", name="=HYPERLINK(evil)")  # spreadsheet formula injection
    sell(client, cashier, (evil["id"], 1))
    assert client.get("/api/reports/sales.csv", headers=cashier).status_code == 403
    response = client.get("/api/reports/sales.csv", headers=admin)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    header, row = response.text.strip().splitlines()
    assert header.startswith("sale_id,sold_at,cashier")
    assert "'=HYPERLINK(evil)" in row


def test_metrics_label_routes_not_raw_paths(client, admin, make_product):
    rice = make_product()
    client.get(f"/api/products/{rice['id']}", headers=admin)
    body = client.get("/metrics").text
    assert 'route="/api/products/{product_id}"' in body
    assert "x-request-id" in client.get("/health").headers
