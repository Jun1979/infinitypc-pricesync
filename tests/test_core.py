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
        text = "{}"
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


def _grid_pdf(tmp_path):
    reportlab = pytest.importorskip("reportlab")
    from reportlab.pdfgen import canvas
    p = str(tmp_path / "grid.pdf"); c = canvas.Canvas(p)
    c.drawString(40, 800, "MODEL"); c.drawString(140, 800, "Appearance")
    for x, t in [(250, "20 UNITS"), (320, "5 UNITS"), (390, "1 UNITS")]:
        c.drawString(x, 790, t)
    # row A: blank price (must be skipped, and its name must not leak into row B)
    for i, t in enumerate(["ACME", "RAM 8GB 2666", "BEAST"]): c.drawString(40, 740 - i * 10, t)
    # row B: three-line name centred on the price line
    for i, t in enumerate(["ACME", "RAM 16GB 3200", "BEAST"]): c.drawString(40, 690 - i * 10, t)
    for x, v in [(250, "P3,350.00"), (320, "P3,420.00"), (390, "P3,450.00")]: c.drawString(x, 680, v)
    # row C: one-line name
    c.drawString(40, 620, "SSD 256GB")
    for x, v in [(250, "P2,590.00"), (320, "P2,650.00"), (390, "P2,670.00")]: c.drawString(x, 620, v)
    c.save(); return p


def test_pdf_price_grid_tiers_and_wrapped_names(tmp_path):
    p = _grid_pdf(tmp_path)
    m = {"aliases": {"model": ["model"], "cost": ["1 units"]}, "default_category": "Components"}
    got = [(i["model"], i["cost"]) for i in parsers.parse_pdf(p, m)]
    assert got == [("ACME RAM 16GB 3200 BEAST", 3450.0), ("SSD 256GB", 2670.0)]
    m["aliases"]["cost"] = ["5 units"]   # choosing a quantity tier = editing the header alias
    assert [i["cost"] for i in parsers.parse_pdf(p, m)] == [3420.0, 2650.0]


def test_new_seed_added_to_existing_db_without_overwriting_edits(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    con = store.connect()
    con.execute("UPDATE mappings SET body=? WHERE name='Tenda'", (json.dumps({"aliases": {"model": ["x"], "cost": ["y"]}}),))
    con.execute("DELETE FROM mappings WHERE name LIKE 'Kingston%'"); con.commit(); con.close()
    con = store.connect()
    assert con.execute("SELECT COUNT(*) FROM mappings WHERE name LIKE 'Kingston%'").fetchone()[0] == 1
    assert json.loads(con.execute("SELECT body FROM mappings WHERE name='Tenda'").fetchone()[0])["aliases"]["model"] == ["x"]


def test_supplier_vat_flag_overrides_settings(client, tmp_path):
    # PriceFlow defaults: cost incl, price incl. Supplier marked non-VAT must NOT strip VAT from its cost.
    client.post("/api/sync/mapping", json={"name": "NonVat Co", "cost_includes_vat": "no",
                "aliases": {"model": "Model", "cost": "Dealer Price"}})
    client.post("/api/sync/mapping", json={"name": "Vat Co", "cost_includes_vat": "yes",
                "aliases": {"model": "Model", "cost": "Dealer Price"}})
    p = _xlsx(tmp_path, ["Model", "Dealer Price"], [["A1", "1120"]])
    for sup, want in (("NonVat Co", 1568.0), ("Vat Co", 1400.0), ("Tenda", 1400.0)):
        client.post("/api/sync/parse", data={"supplier": sup, "file": (open(p, "rb"), "x.xlsx")})
        client.post("/api/sync/markup", json={"mode": "margin", "amount": 25, "rounding": 0})
        assert client.get("/api/sync/state").get_json()["rows"][0]["price"] == want, sup


def _push_setup(client, tmp_path):
    p = _xlsx(tmp_path, ["Model", "Dealer Price"], [["A1", "500"]])
    client.post("/api/sync/parse", data={"supplier": "Tenda", "file": (open(p, "rb"), "x.xlsx")})
    client.post("/api/sync/settings", json={"import_key": "K"})


def test_check_is_a_dry_run_and_reports_new_models(client, tmp_path, monkeypatch):
    _push_setup(client, tmp_path)
    from pricesync import pusher
    seen = {}
    class R:
        status_code = 200; text = "{}"
        def json(self): return {"ok": True, "dry_run": True, "inserted": 1, "updated": 0, "unchanged": 0,
                                "skipped": 0, "new_models": ["A1"], "errors": []}
    def fake_post(url, json=None, headers=None, timeout=0):
        seen["url"] = url; return R()
    monkeypatch.setattr(pusher.requests, "post", fake_post)
    j = client.post("/api/sync/check", json={}).get_json()
    assert j["ok"] and j["new_models"] == ["A1"] and j["dry_run"] is True
    assert seen["url"].endswith("?ipc_import=1&dry_run=1")


def test_login_page_answer_gives_clear_message_not_json_error(client, tmp_path, monkeypatch):
    _push_setup(client, tmp_path)
    from pricesync import pusher
    class R:
        status_code = 200; text = "\n\n\n\n<!DOCTYPE html><title>Admin Login</title>"
        def json(self): raise ValueError("Expecting value: line 1 column 5 (char 4)")
    monkeypatch.setattr(pusher.requests, "post", lambda *a, **k: R())
    j = client.post("/api/sync/push", json={}).get_json()
    assert "did not answer with JSON" in j["error"] and "Expecting value" not in j["error"]


def test_new_supplier_can_be_added_and_page_has_button(client):
    client.post("/setup", data={"skip": "1"})
    assert b"+ Add new supplier" in client.get("/sync").data
    r = client.post("/api/sync/mapping", json={"name": "Hikvision", "default_category": "CCTV",
        "cost_includes_vat": "no", "aliases": {"model": "model", "cost": "dealer price", "description": "", "srp": "", "category": ""}})
    assert r.get_json()["ok"]
    st = client.get("/api/sync/state").get_json()
    assert st["mappings"]["Hikvision"]["cost_includes_vat"] is False


def test_excel_tab_names_become_categories(tmp_path):
    import openpyxl
    from pricesync import parsers, store
    wb = openpyxl.Workbook(); a = wb.active; a.title = "Update"; a.append(["notes only", "x"])
    for title, rows in (("IP Cam ", [["M1", 100]]), ("NVR", [["M2", 200]]), ("PAGING SYSTEM", [["M3", 300]])):
        ws = wb.create_sheet(title); ws.append([None, "Category", "Model Name", "DP"])
        for m, c in rows: ws.append([None, "ignored", m, c])
    p = tmp_path / "h.xlsx"; wb.save(p)
    m = store.SEED_MAPPINGS["Hikvision"]
    got = {i["model"]: i["category"] for i in parsers.parse_excel(str(p), m)}
    assert got == {"M1": "IP Cam", "M2": "NVR", "M3": "PAGING SYSTEM"}
    m2 = dict(m, category_from_sheet=False, default_category="CCTV")
    assert {i["category"] for i in parsers.parse_excel(str(p), m2)} == {"CCTV"}


def test_description_is_cleaned_and_sent():
    from pricesync import pusher
    d = pusher.clean_description("4ch AcuSense\n  4K   NVR\r\n\n1HDD")
    assert d == "4ch AcuSense; 4K NVR; 1HDD"
    assert len(pusher.clean_description("x" * 999)) == 300
    p = pusher.build_payload([{"model": "A", "category": "NVR", "cost": 1, "price": 2, "srp": None,
                               "description": "Hello\nworld"}])
    assert p[0]["description"] == "Hello; world"


def test_enrich_specs_and_tags():
    from pricesync import enrich
    assert enrich.make_spec("Lens (mm) ", 2.8) == ("Lens", "2.8 mm")
    assert enrich.make_spec("Pixels (MP)", 2.0) == ("Pixels", "2 MP")
    assert enrich.make_spec("Warranty", "-") is None
    assert not enrich.is_spec_header("Product Image") and not enrich.is_spec_header("DP")
    t = enrich.make_tags("DS-7604NXI-K1 (B)", "4ch AcuSense 4K NVR; PoE", "NVR", "Hikvision")
    assert t[0] == "DS-7604NXI-K1" and "Hikvision" not in t and "NVR" in t and "AcuSense" in t and "4K" in t and len(t) <= 10


def test_excel_specs_repeated_header_and_picture(tmp_path):
    import io, openpyxl
    from openpyxl.drawing.image import Image as XImg
    from PIL import Image
    from pricesync import parsers, store
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "IP Cam"
    ws.append([None, "No.", "Model Name", "Product Image", "Description", "Lens (mm)", "DP"])
    ws.append([None, 1, "DS-A1", None, "cam one", 2.8, 100])
    ws.append([None, 2, "DS-A1-W", None, "cam one wifi", 4, 120])
    ws.append([None, "No.", "Model Name", "Product Image", "Description", "Storage", "DP"])   # new section
    ws.append([None, 3, "DS-B1", None, "box", "1TB", 300])
    buf = io.BytesIO(); Image.new("RGB", (120, 90), "red").save(buf, "PNG"); buf.seek(0)
    im = XImg(buf); ws.add_image(im, "D2")
    p = tmp_path / "x.xlsx"; wb.save(p)
    items = {i["model"]: i for i in parsers.parse_excel(str(p), store.SEED_MAPPINGS["Hikvision"], tmp_path / "img")}
    assert items["DS-A1"]["specs"]["Lens"] == "2.8 mm" and items["DS-B1"]["specs"] == {"Storage": "1TB"}
    assert items["DS-A1"].get("image") and (tmp_path / "img" / items["DS-A1"]["image"]).is_file()
    assert items["DS-A1-W"].get("image") == items["DS-A1"]["image"]   # variant shares the picture
    assert not items["DS-B1"].get("image")


def test_push_payload_has_extras_and_uploads_pictures(tmp_path, monkeypatch):
    from pricesync import pusher
    (tmp_path / "a.jpg").write_bytes(b"\xff\xd8\xff fake")
    calls = []
    class R:
        status_code = 200; text = "{}"
        def __init__(s, j): s.j = j
        def json(s): return s.j
    def fake(url, json=None, headers=None, timeout=0):
        calls.append((url, json))
        if "ipc_images" in url:
            return R({"ok": True, "images_saved": len(json)})
        return R({"ok": True, "inserted": 1, "updated": 0, "unchanged": 0, "skipped": 0, "described": 1,
                  "new_models": ["A"], "need_image": ["A", "B"], "errors": []})
    monkeypatch.setattr(pusher.requests, "post", fake)
    rows = [{"model": "A", "category": "NVR", "cost": 1, "price": 2, "srp": None, "description": "d",
             "specs": '{"Lens": "2 mm"}', "tags": '["NVR"]', "image": "a.jpg"},
            {"model": "B", "category": "NVR", "cost": 1, "price": 2, "srp": None, "description": "",
             "specs": "{}", "tags": "[]", "image": ""}]
    res = pusher.push(rows, "https://x.test/a.php?ipc_import=1", "K", availability="order_basis", img_dir=tmp_path)
    first = calls[0][1][0]
    assert first["specs"] == {"Model": "A", "Lens": "2 mm"} and first["tags"] == [] and first["availability"] == "order_basis"
    assert res["images_saved"] == 1 and calls[1][0].endswith("ipc_images=1")   # only A has a picture
    calls.clear()
    res = pusher.push(rows, "https://x.test/a.php?ipc_import=1", "K", dry_run=True, img_dir=tmp_path)
    assert res["images_possible"] == 1 and len(calls) == 1                      # dry run uploads nothing


def test_auto_name():
    from pricesync import enrich
    assert enrich.make_name("DS-7604NXI-K1 (B)", "4ch AcuSense 4K NVR", "Hikvision") == \
        "Hikvision DS-7604NXI-K1 (B) - 4ch AcuSense 4K NVR"
    assert enrich.make_name("KVR16N11/8", "", "Kingston") == "Kingston KVR16N11/8"
    assert enrich.make_name("Hikvision HDD", "Hikvision HDD", "Hikvision") == "Hikvision HDD"
    assert len(enrich.make_name("M", "word " * 80, "B")) <= 120


def test_backup_to_folder_and_restore_on_another_pc(client, tmp_path, monkeypatch):
    from pricesync import backup, store as st
    drive = tmp_path / "drive"; drive.mkdir()
    # PC A: a supplier of mine + website key, then back up
    client.post("/api/sync/mapping", json={"name": "Sparklink", "aliases": {"model": "model", "cost": "dp"}})
    client.post("/api/sync/settings", json={"import_key": "KEY-A"})
    assert client.post("/api/sync/backup/config", json={"dir": str(drive), "auto": True}).get_json()["ok"]
    r = client.post("/api/sync/backup/now", json={})
    assert r.status_code == 200 and (drive / backup.LATEST).exists()
    assert list((drive / backup.HISTORY).glob("pricesync-*.zip"))
    # PC B: brand-new empty data folder, same Drive folder
    pcb = tmp_path / "pcb"; pcb.mkdir()
    monkeypatch.setattr(st, "DATA_DIR", pcb)
    monkeypatch.setattr(backup.priceflow, "CONFIG_FILE", str(pcb / "pf.json"))
    monkeypatch.setattr(backup, "machine", lambda: "PC-B")
    con = st.connect(); assert not con.execute("SELECT 1 FROM mappings WHERE name='Sparklink'").fetchone(); con.close()
    backup.save_local({"dir": str(drive), "auto": True, "last_ok": "", "last_error": "", "last_stamp": ""})
    # an empty PC must NOT overwrite the good backup on its own
    r = backup.backup_now(False)
    assert not r["ok"] and r["conflict"]
    # restore brings the supplier and the key back
    assert backup.restore("")["ok"]
    con = st.connect(); assert con.execute("SELECT 1 FROM mappings WHERE name='Sparklink'").fetchone(); con.close()
    assert st.load_settings()["import_key"] == "KEY-A"
    assert list(pcb.glob("before-restore-*.zip"))
    # now PC B owns the latest backup, so it may back up again without a prompt
    assert backup.backup_now(False)["ok"]
    # bad names are refused
    assert not backup.restore("../../x.zip")["ok"]
    assert not client.post("/api/sync/backup/config", json={"dir": str(tmp_path / "nope")}).get_json()["ok"]


def test_bad_numbers_never_become_prices():
    nan, inf = float("nan"), float("inf")
    assert parsers.parse_money(nan) is None and parsers.parse_money(inf) is None and parsers.parse_money(-inf) is None
    for bad in (nan, inf, -1):
        with pytest.raises(ValueError):
            pricing.apply_markup(bad, "percent", 10, 5)
        with pytest.raises(ValueError):
            pricing.apply_margin_vat(bad, 10, 5, 12, True, True)
    with pytest.raises(ValueError):
        pricing.apply_markup(100, "percent", -150)
    with pytest.raises(ValueError):
        pricing.apply_markup(100, "percent", nan)
    assert pricing.apply_markup(100, "percent", -100) == 0.0            # exactly -100% is allowed (and flagged as zero)
    assert "zero_price" in pricing.flag_item(nan, 100, None)
    assert pricing.flag_item(1150.0, 1000.0, 1200.0) == []              # normal rows are unchanged


def test_push_refuses_garbage_prices():
    from pricesync import pusher
    good = {"model": "A1", "category": "CPU", "cost": 1000.0, "price": 1150.0, "srp": None, "supplier": "S"}
    assert pusher.build_payload([good])[0]["price"] == 1150.0
    for k, v in (("price", float("nan")), ("cost", float("inf")), ("price", -5.0), ("cost", "abc")):
        with pytest.raises(ValueError):
            pusher.build_payload([dict(good, **{k: v})])


# ---- price-jump guard: a price that moved a lot since the last push needs a second look ----
def test_jump_math_and_flag():
    assert pricing.jump_percent(1300, 1000) == 30.0 and pricing.jump_percent(700, 1000) == -30.0
    assert pricing.jump_percent(1000, None) is None and pricing.jump_percent(1000, 0) is None
    assert pricing.jump_percent(float("nan"), 1000) is None and pricing.jump_percent(1000, float("inf")) is None
    assert "big_jump" in pricing.flag_item(1300, 900, None, 1000, 30)        # +30% = at the limit
    assert "big_jump" in pricing.flag_item(690, 500, None, 1000, 30)         # -31%
    assert "big_jump" not in pricing.flag_item(1290, 900, None, 1000, 30)    # +29%
    assert "big_jump" not in pricing.flag_item(12500, 900, None, None, 30)   # nothing to compare with
    assert "big_jump" not in pricing.flag_item(2000, 900, None, 1000, 0)     # 0 = guard switched off
    assert pricing.flag_item(1000, 500, 1200) == []                          # old 3-argument calls still work


def _fake_site(monkeypatch):
    from pricesync import pusher
    class R:
        status_code = 200; text = "{}"
        def json(self): return {"ok": True, "inserted": 0, "updated": 2, "unchanged": 0, "skipped": 0, "errors": []}
    monkeypatch.setattr(pusher.requests, "post", lambda *a, **k: R())


def _stage(client, tmp_path, a, b):
    p = _xlsx(tmp_path, ["Model", "Dealer Price"], [["A1", str(a)], ["A2", str(b)]])
    client.post("/api/sync/parse", data={"supplier": "Tenda", "file": (open(p, "rb"), "x.xlsx")})
    return client.get("/api/sync/state").get_json()["rows"]


def test_big_jump_needs_confirmation_and_is_remembered(client, tmp_path, monkeypatch):
    _push_setup(client, tmp_path); _fake_site(monkeypatch)
    rows = _stage(client, tmp_path, 500, 600)
    assert all(r["last_price"] is None and "big_jump" not in r["flags"] for r in rows)    # first push: nothing to compare
    r = client.post("/api/sync/push", json={})
    assert r.status_code == 200 and r.get_json()["ok"]
    price_a1 = {x["model"]: x["price"] for x in rows}["A1"]
    rows = _stage(client, tmp_path, 5000, 600)                                           # supplier typo: 500 -> 5,000
    by = {x["model"]: x for x in rows}
    assert by["A1"]["last_price"] == price_a1 and "big_jump" in by["A1"]["flags"] and by["A1"]["jump_pct"] > 500
    assert "big_jump" not in by["A2"]["flags"] and by["A2"]["jump_pct"] == 0
    r = client.post("/api/sync/push", json={})
    assert r.status_code == 409 and r.get_json()["needs_confirm"] and "A1" in r.get_json()["error"]
    assert store.last_prices(store.connect())["a1"] == price_a1                          # the refused push changed nothing
    r = client.post("/api/sync/push", json={"force": True})
    assert r.status_code == 200
    assert store.last_prices(store.connect())["a1"] == by["A1"]["price"]                  # forced push is remembered
    rows = _stage(client, tmp_path, 5000, 600)
    assert all("big_jump" not in x["flags"] for x in rows)                                # no longer a jump
    assert client.post("/api/sync/push", json={}).status_code == 200


def test_jump_guard_can_be_switched_off_and_failed_push_is_not_remembered(client, tmp_path, monkeypatch):
    _push_setup(client, tmp_path); _fake_site(monkeypatch)
    _stage(client, tmp_path, 500, 600); client.post("/api/sync/push", json={})
    s = store.load_settings(); s["price_jump_pct"] = 0; store.save_settings(s)
    _stage(client, tmp_path, 5000, 600)
    assert client.post("/api/sync/push", json={}).status_code == 200                      # guard off
    s["price_jump_pct"] = 30; store.save_settings(s)
    from pricesync import pusher
    before = dict(store.last_prices(store.connect()))
    monkeypatch.setattr(pusher.requests, "post", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("site down")))
    _stage(client, tmp_path, 50000, 600)
    r = client.post("/api/sync/push", json={"force": True})
    assert r.status_code == 502 and store.last_prices(store.connect()) == before          # failed push: nothing remembered


# ---- VAT-aware below-cost check, one combined warning, price history / undo ----
def test_break_even_counts_vat():
    assert pricing.break_even(1000, 12, False, True) == 1120.0     # VAT added at invoice, shop price includes VAT
    assert pricing.break_even(1120, 12, True, True) == 1120.0      # same basis: plain cost
    assert pricing.break_even(1120, 12, True, False) == 1000.0     # cost includes VAT, shop price does not
    assert pricing.break_even(1000, 0, False, True) == 1000.0
    assert "below_cost" in pricing.flag_item(1119.99, 1000, None, floor=1120.0)
    assert "below_cost" not in pricing.flag_item(1120, 1000, None, floor=1120.0)


def test_vat_exclusive_supplier_selling_at_a_loss_is_caught(client, tmp_path, monkeypatch):
    _fake_site(monkeypatch)
    client.post("/api/sync/settings", json={"import_key": "K"})
    client.post("/api/sync/mapping", json={"name": "NoVat", "cost_includes_vat": "no",
                "aliases": {"model": "Model", "cost": "Dealer Price"}})
    p = _xlsx(tmp_path, ["Model", "Dealer Price"], [["A1", "1000"]])
    client.post("/api/sync/parse", data={"supplier": "NoVat", "file": (open(p, "rb"), "x.xlsx")})
    client.post("/api/sync/markup", json={"mode": "percent", "amount": 10, "rounding": 0})
    row = client.get("/api/sync/state").get_json()["rows"][0]
    assert row["price"] == 1100.0 and row["break_even"] == 1120.0 and "below_cost" in row["flags"]
    assert client.post("/api/sync/push", json={}).status_code == 409
    client.post("/api/sync/markup", json={"mode": "margin", "amount": 0, "rounding": 0})   # zero margin = exactly break-even
    assert client.get("/api/sync/state").get_json()["rows"][0]["flags"] == []


def test_all_warnings_are_in_one_question(client, tmp_path, monkeypatch):
    _push_setup(client, tmp_path); _fake_site(monkeypatch)
    _stage(client, tmp_path, 500, 600); client.post("/api/sync/push", json={})
    rows = _stage(client, tmp_path, 5000, 600)                                   # A1 jumps
    a2 = [r for r in rows if r["model"] == "A2"][0]
    client.post("/api/sync/row", json={"id": a2["id"], "price": 590})            # A2 below cost
    r = client.post("/api/sync/push", json={})
    msg = r.get_json()["error"]
    assert r.status_code == 409 and "below cost" in msg and "A2" in msg and "changed by 30%" in msg and "A1" in msg


def _prices(client):
    return {r["model"]: (r["cost"], r["price"]) for r in client.get("/api/sync/state").get_json()["rows"]}


def test_history_and_undo_goes_through_review(client, tmp_path, monkeypatch):
    _push_setup(client, tmp_path); _fake_site(monkeypatch)
    _stage(client, tmp_path, 500, 600); good = _prices(client)
    client.post("/api/sync/push", json={})
    first = client.get("/api/sync/history").get_json()["pushes"]
    assert len(first) == 1 and first[0]["items"] == 2 and first[0]["can_undo"] == 0
    assert client.post("/api/sync/history/load", json={"id": first[0]["id"]}).status_code == 400
    _stage(client, tmp_path, 5000, 600); client.post("/api/sync/push", json={"force": True})
    top = client.get("/api/sync/history").get_json()["pushes"][0]
    assert top["can_undo"] == 1 and top["supplier"] == "Tenda"                   # only A1 changed
    from pricesync import pusher
    calls = []
    real = pusher.requests.post
    monkeypatch.setattr(pusher.requests, "post", lambda *a, **k: (calls.append(k["json"]), real(*a, **k))[1])
    assert client.post("/api/sync/history/load", json={"id": top["id"]}).get_json()["count"] == 1
    assert calls == [] and _prices(client) == {"A1": good["A1"]}                 # loaded for review, nothing sent
    assert client.post("/api/sync/push", json={}).status_code == 409             # jump guard still protects the undo
    assert client.post("/api/sync/push", json={"force": True}).get_json()["ok"]
    assert calls[0][0]["price"] == good["A1"][1] and calls[0][0]["cost"] == good["A1"][0]
    assert store.last_prices(store.connect())["a1"] == good["A1"][1]
    for bad in ({}, {"id": "x"}, {"id": 999}):
        assert client.post("/api/sync/history/load", json=bad).status_code == 400
    assert _prices(client) == {"A1": good["A1"]}                                 # a refused load never wipes the table


def test_push_that_stops_part_way_remembers_only_what_is_live(client, tmp_path, monkeypatch):
    from pricesync import pusher
    _push_setup(client, tmp_path); monkeypatch.setattr(pusher, "BATCH", 1)
    _stage(client, tmp_path, 500, 600)
    n = []
    class R:
        status_code = 200; text = "{}"
        def json(self): return {"ok": True, "inserted": 1, "errors": []}
    def fake(*a, **k):
        n.append(1)
        if len(n) == 2: raise RuntimeError("site down")
        return R()
    monkeypatch.setattr(pusher.requests, "post", fake)
    r = client.post("/api/sync/push", json={})
    assert r.status_code == 502 and "1 of 2 item(s) are ALREADY on the website" in r.get_json()["error"]
    assert set(store.last_prices(store.connect())) == {"a1"}
    h = client.get("/api/sync/history").get_json()["pushes"]
    assert len(h) == 1 and h[0]["items"] == 1


def test_batches_of_one_push_are_one_history_entry_and_history_is_capped(client, tmp_path, monkeypatch):
    from pricesync import pusher
    _push_setup(client, tmp_path); _fake_site(monkeypatch); monkeypatch.setattr(pusher, "BATCH", 1)
    monkeypatch.setattr(store, "KEEP_PUSHES", 3)
    for i in range(5):
        _stage(client, tmp_path, 500 + i, 600); assert client.post("/api/sync/push", json={}).status_code == 200
    h = client.get("/api/sync/history").get_json()["pushes"]
    assert [p["items"] for p in h] == [2, 2, 2]
    con = store.connect()
    assert con.execute("SELECT COUNT(*) FROM push_items").fetchone()[0] == 6


def test_dry_run_is_not_recorded(client, tmp_path, monkeypatch):
    _push_setup(client, tmp_path); _fake_site(monkeypatch)
    client.post("/api/sync/check", json={})
    assert client.get("/api/sync/history").get_json()["pushes"] == [] and store.last_prices(store.connect()) == {}


def test_jump_limit_is_editable_and_validated(client):
    for bad in ("", "abc", "nan", "inf", -1, 1001, None):
        assert client.post("/api/sync/settings", json={"price_jump_pct": bad}).status_code == 400, bad
    assert client.post("/api/sync/settings", json={"price_jump_pct": "45"}).status_code == 200
    assert store.load_settings()["price_jump_pct"] == 45.0
    client.post("/api/sync/settings", json={"new_availability": "in_stock"})
    assert store.load_settings()["price_jump_pct"] == 45.0                       # other saves leave it alone
