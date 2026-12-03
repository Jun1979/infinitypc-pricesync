import io, os, sys, json
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest
from pricesync import parsers, pricing, store


def test_money():
    assert parsers.parse_money("₱1,234.50") == 1234.5
    assert parsers.parse_money("P 500") == 500.0
    assert parsers.parse_money("") is None
    assert parsers.parse_money("N/A") is None


def test_markup_and_rounding():
    assert pricing.apply_markup(1000, "percent", 15, 5) == 1150.0
    assert pricing.apply_markup(515, "percent", 30, 0) == 669.5
    assert pricing.apply_markup(100, "fixed", 50, 10) == 150.0
    assert pricing.apply_markup(101, "fixed", 0, 10) == 110.0  # always rounds up
    with pytest.raises(ValueError):
        pricing.apply_markup(-1, "percent", 10)


def test_flags():
    assert "above_srp" in pricing.flag_item(1400, 1000, 1300)
    assert "below_cost" in pricing.flag_item(900, 1000, None)


def _xlsx(tmp_path, header, rows):
    import openpyxl
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["Supplier Pricelist - Dec 2026"]); ws.append([])
    ws.append(header)
    for r in rows: ws.append(r)
    p = tmp_path / "t.xlsx"; wb.save(p); return str(p)


def test_excel_ignores_vizmin_and_junk_rows(tmp_path):
    p = _xlsx(tmp_path, ["Model", "Description", "Dealer Price", "Vizmin Price", "SRP"],
              [["N301", "Router", "515.00", "480", "695"], ["", "no model", 10, 1, 1],
               ["N302", "Free item", 0, 0, 0], ["N301", "dup", "600", 1, 1]])
    items = parsers.dedupe(parsers.parse_excel(p, store.SEED_MAPPINGS["Tenda"]))
    assert [(i["model"], i["cost"], i["srp"]) for i in items] == [("N301", 515.0, 695.0)]


def test_pdf_columnar_with_wrapped_description(tmp_path):
    reportlab = pytest.importorskip("reportlab")
    from reportlab.pdfgen import canvas
    p = str(tmp_path / "t.pdf"); c = canvas.Canvas(p)
    for x, t in [(40, "Model"), (120, "Description"), (380, "Dealer Price"), (470, "Vizmin Price"), (540, "SRP")]:
        c.drawString(x, 780, t)
    c.drawString(40, 760, "N301"); c.drawString(120, 760, "300Mbps Router"); c.drawString(380, 760, "515.00"); c.drawString(470, 760, "480.00"); c.drawString(540, 760, "695")
    c.drawString(120, 748, "with 2 antennas")  # wrapped line, no model/cost
    c.drawString(40, 730, "N302"); c.drawString(120, 730, "Switch 8p"); c.drawString(380, 730, "1,020.00"); c.drawString(470, 730, "990"); c.drawString(540, 730, "1,300")
    c.save()
    items = parsers.parse_pdf(p, store.SEED_MAPPINGS["Tenda"])
    assert [(i["model"], i["cost"]) for i in items] == [("N301", 515.0), ("N302", 1020.0)]
    assert "antennas" in items[0]["description"]


@pytest.fixture
def client(tmp_path, monkeypatch):
    from pricesync import app as appmod, priceflow
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    monkeypatch.setattr(priceflow, "CONFIG_FILE", str(tmp_path / "pf.json"))
    a = appmod.create_app(); a.testing = True
    return a.test_client()


def test_margin_vat_math():
    # cost 1,120 incl 12% VAT -> net 1,000; +25% -> 1,250 net; price incl VAT -> 1,400
    assert pricing.apply_margin_vat(1120, 25, 0, 12, True, True) == 1400.0
    # non-VAT supplier, VAT-exclusive prices: plain margin
    assert pricing.apply_margin_vat(1000, 25, 0, 12, False, False) == 1250.0
    assert pricing.apply_margin_vat(1000, 25, 10, 12, False, True) == 1400.0  # float noise must not push it to 1410


def test_merged_app_has_priceflow_and_sync_pages(client):
    assert client.get("/").status_code in (200, 302)          # PriceFlow quote / setup wizard
    client.post("/setup", data={"skip": "1"})                 # finish PriceFlow first-run
    r = client.get("/sync"); html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Import price file" in html and "Supplier check" in html


def test_cross_site_post_and_foreign_host_blocked(client):
    assert client.post("/api/sync/markup", json={}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/publish", json={}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/sync/markup", json={}, headers={"Origin": "null"}).status_code == 403
    assert client.get("/api/sync/state", headers={"Host": "evil.example"}).status_code == 403
    assert client.get("/sync").headers["Referrer-Policy"] == "same-origin"  # no-referrer would make browsers send Origin: null
    assert client.post("/api/sync/markup", json={}, headers={"Origin": "http://localhost"}).status_code == 400  # allowed, bad body


def test_full_flow_and_key_never_leaks(client, tmp_path, monkeypatch):
    p = _xlsx(tmp_path, ["Model", "Description", "Dealer Price", "SRP"], [["N301", "Router", "500", "700"]])
    r = client.post("/api/sync/parse", data={"supplier": "Tenda", "file": (open(p, "rb"), "x.xlsx")})
    assert r.get_json()["count"] == 1
    client.post("/api/sync/settings", json={"import_key": "SECRETKEY123"})
    assert "SECRETKEY123" not in client.get("/api/sync/state").get_data(as_text=True)
    sent = {}
    from pricesync import pusher
    class R:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return {"ok": True, "inserted": 0, "updated": 1, "skipped": 0, "errors": []}
    def fake_post(url, json=None, headers=None, timeout=0):
        sent.update(url=url, body=json, key=headers["X-Import-Key"]); return R()
    monkeypatch.setattr(pusher.requests, "post", fake_post)
    r = client.post("/api/sync/push", json={})
    assert r.get_json()["updated"] == 1
    assert sent["key"] == "SECRETKEY123" and sent["body"][0]["model"] == "N301"
    assert sent["url"].startswith("https://")


def test_margin_mode_uses_priceflow_vat_settings(client, tmp_path):
    p = _xlsx(tmp_path, ["Model", "Dealer Price"], [["A1", "1120"]])
    client.post("/api/sync/parse", data={"supplier": "Tenda", "file": (open(p, "rb"), "x.xlsx")})
    # default PriceFlow settings: cost and price both VAT-inclusive, VAT 12%
    client.post("/api/sync/markup", json={"mode": "margin", "amount": 25, "rounding": 0})
    assert client.get("/api/sync/state").get_json()["rows"][0]["price"] == 1400.0


def test_push_blocks_http_below_cost_and_include_toggle(client, tmp_path):
    p = _xlsx(tmp_path, ["Model", "Dealer Price"], [["A1", "500"], ["A2", "600"]])
    client.post("/api/sync/parse", data={"supplier": "Tenda", "file": (open(p, "rb"), "x.xlsx")})
    rows = client.get("/api/sync/state").get_json()["rows"]
    client.post("/api/sync/row", json={"id": rows[0]["id"], "price": 100})
    r = client.post("/api/sync/push", json={})
    assert r.status_code == 409 and r.get_json()["needs_confirm"]
    client.post("/api/sync/include", json={"all": False})
    assert client.post("/api/sync/push", json={}).status_code == 400  # nothing ticked
    assert client.post("/api/sync/settings", json={"push_url": "http://x"}).status_code == 400
