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
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    from pricesync.app import create_app
    app = create_app(); app.testing = True
    c = app.test_client()
    html = c.get("/").get_data(as_text=True)
    tok = html.split('const TOKEN="')[1].split('"')[0]
    c.tok = {"X-Token": tok}
    return c


def test_post_without_token_rejected(client):
    assert client.post("/api/markup", json={}).status_code == 403


def test_full_flow_and_key_never_leaks(client, tmp_path, monkeypatch):
    p = _xlsx(tmp_path, ["Model", "Description", "Dealer Price", "SRP"], [["N301", "Router", "500", "700"]])
    r = client.post("/api/parse", headers=client.tok, data={"supplier": "Tenda", "file": (open(p, "rb"), "x.xlsx")})
    assert r.get_json()["count"] == 1
    client.post("/api/settings", headers=client.tok, json={"import_key": "SECRETKEY123"})
    st = client.get("/api/state").get_data(as_text=True)
    assert "SECRETKEY123" not in st
    sent = {}
    from pricesync import pusher
    class R:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return {"ok": True, "inserted": 0, "updated": 1, "skipped": 0, "errors": []}
    def fake_post(url, json=None, headers=None, timeout=0):
        sent.update(url=url, body=json, key=headers["X-Import-Key"]); return R()
    monkeypatch.setattr(pusher.requests, "post", fake_post)
    r = client.post("/api/push", headers=client.tok, json={})
    assert r.get_json()["updated"] == 1
    assert sent["key"] == "SECRETKEY123" and sent["body"][0]["model"] == "N301"
    assert sent["url"].startswith("https://")


def test_push_blocks_http_and_below_cost(client, tmp_path):
    p = _xlsx(tmp_path, ["Model", "Dealer Price"], [["A1", "500"]])
    client.post("/api/parse", headers=client.tok, data={"supplier": "Tenda", "file": (open(p, "rb"), "x.xlsx")})
    rows = client.get("/api/state").get_json()["rows"]
    client.post("/api/row", headers=client.tok, json={"id": rows[0]["id"], "price": 100})
    r = client.post("/api/push", headers=client.tok, json={})
    assert r.status_code == 409 and r.get_json()["needs_confirm"]
    assert client.post("/api/settings", headers=client.tok, json={"push_url": "http://x"}).status_code == 400
