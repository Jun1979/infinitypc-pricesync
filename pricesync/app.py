"""One local app: PriceFlow (quote, supplier check, build, products, margins, settings)
plus the supplier price-file importer. Binds to 127.0.0.1 only."""
from __future__ import annotations

import io
import json
import math
import os
import re
import tempfile
import uuid
from urllib.parse import urlparse

from flask import jsonify, request

from . import backup, enrich, parsers, priceflow, pricing, pusher, store
from .syncpage import SYNC_HTML, SYNC_JS

PORT = 5057
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
MAX_UPLOAD = 25 * 1024 * 1024
_registered = False


def compute_price(cost: float, mode: str, amount: float, step: int, cost_incl=None) -> float:
    """cost_incl: this supplier's own VAT flag (True/False); None = follow PriceFlow Settings."""
    if mode == "margin":
        cfg = priceflow.load_config()
        ci = bool(cfg["cost_inclusive"]) if cost_incl is None else bool(cost_incl)
        return pricing.apply_margin_vat(cost, amount, step, cfg["vat_rate"], ci, bool(cfg["price_inclusive"]))
    return pricing.apply_markup(cost, mode, amount, step)


def _valid_markup(j):
    mode, amount, step = j["mode"], float(j["amount"]), int(j.get("rounding", 0))
    if mode not in ("margin", "percent", "fixed") or step not in pricing.ROUNDINGS or amount < -100 or amount > 1e6:
        raise ValueError
    return mode, amount, step


def create_app():
    global _registered
    app = priceflow.app
    if _registered:
        return app
    _registered = True
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD

    # ---- hardening for the whole app (PriceFlow's publish/settings POSTs included) ----
    @app.before_request
    def _guard():
        host = request.host.rsplit(":", 1)[0].lower() if not request.host.startswith("[") else "[::1]"
        if host not in LOCAL_HOSTS:  # DNS-rebinding defence
            return jsonify(ok=False, error="Local access only"), 403
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("Origin")
            if origin and urlparse(origin).netloc != request.host:  # cross-site form/fetch
                return jsonify(ok=False, error="Cross-site request blocked"), 403
            if request.headers.get("Sec-Fetch-Site") == "cross-site":
                return jsonify(ok=False, error="Cross-site request blocked"), 403

    @app.after_request
    def _headers(r):
        r.headers["X-Frame-Options"] = "DENY"
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["Referrer-Policy"] = "same-origin"
        r.headers["Cache-Control"] = "no-store"
        return r

    def rows(con, only_included=False):
        q = "SELECT * FROM staging" + (" WHERE include=1" if only_included else "") + " ORDER BY id"
        out = [dict(r) for r in con.execute(q)]
        auto = store.load_settings().get("auto_name", True)
        for r in out:   # friendly store name for NEW products; the model stays the SKU used for matching
            r["store_name"] = enrich.make_name(r["model"], r["description"], enrich.real_brand(r.get("brand"), r.get("supplier"))) if auto else ""
        return out

    def floors(con):
        """row -> break-even price, using that supplier's own VAT flag (or PriceFlow Settings)."""
        cfg = priceflow.load_config()
        vat = {m["name"]: json.loads(m["body"]).get("cost_includes_vat")
               for m in con.execute("SELECT name, body FROM mappings")}

        def floor(r):
            ci = vat.get(r["supplier"])
            return pricing.break_even(r["cost"], cfg["vat_rate"], bool(cfg["cost_inclusive"]) if ci is None else bool(ci),
                                      bool(cfg["price_inclusive"]))
        return floor

    @app.get("/sync")
    def sync_page():
        cfg = priceflow.load_config()
        if not cfg.get("setup_done"):
            from flask import redirect, url_for
            return redirect(url_for("setup_page"))
        return priceflow.page("Import price file", "sync", SYNC_HTML, SYNC_JS)

    @app.get("/api/sync/state")
    def sync_state():
        con = store.connect()
        s = store.load_settings()
        s["import_key_set"] = bool(s.pop("import_key", ""))
        out = []
        last = store.last_prices(con)
        jump = float(s.get("price_jump_pct") or 0)
        floor = floors(con)
        for r in rows(con):
            r["break_even"] = floor(r)
            r["last_price"] = last.get(str(r["model"]).lower())
            r["jump_pct"] = pricing.jump_percent(r["price"], r["last_price"])
            r["flags"] = pricing.flag_item(r["price"], r["cost"], r["srp"], r["last_price"], jump, r["break_even"])
            r["spec_count"] = len(json.loads(r.pop("specs") or "{}"))
            r["tag_list"] = json.loads(r.pop("tags") or "[]")
            out.append(r)
        maps = {r["name"]: json.loads(r["body"]) for r in con.execute("SELECT * FROM mappings ORDER BY name")}
        presets = [[c[0], round(c[2] * 100, 1)] for c in priceflow.load_config()["categories"]]
        return jsonify(settings=s, mappings=maps, rows=out, presets=presets)

    @app.post("/api/sync/parse")
    def sync_parse():
        f = request.files.get("file")
        supplier = request.form.get("supplier", "")
        if not f or not f.filename:
            return jsonify(ok=False, error="No file chosen"), 400
        con = store.connect()
        m = con.execute("SELECT body FROM mappings WHERE name=?", (supplier,)).fetchone()
        if not m:
            return jsonify(ok=False, error="Unknown supplier mapping"), 400
        mapping = json.loads(m["body"])
        ext = os.path.splitext(f.filename)[1].lower()
        if ext not in (".pdf", ".xlsx", ".xlsm"):
            return jsonify(ok=False, error="Only .pdf or .xlsx files"), 400
        s = store.load_settings()
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "upload" + ext)  # never trust the client filename
            f.save(path)
            img_dir = store.DATA_DIR / "images"
            if img_dir.exists():
                for old in img_dir.glob("*.jpg"):
                    old.unlink(missing_ok=True)
            try:
                items = parsers.dedupe(parsers.parse_file(path, mapping, img_dir))
            except Exception as e:  # corrupt/unsupported file: report, don't crash
                return jsonify(ok=False, error=f"Could not read file: {e}"), 400
        if not items:
            return jsonify(ok=False, error="No items found. Check the supplier mapping (header names)."), 400
        batch = uuid.uuid4().hex[:8]
        brand = (mapping.get("brand") or "").strip()  # never the supplier name: only a real product brand (set in the mapping)
        con.execute("DELETE FROM staging")
        for it in items:
            price = compute_price(it["cost"], s["markup_mode"], s["markup_amount"], s["rounding"],
                                  mapping.get("cost_includes_vat"))
            tags = enrich.make_tags(it["model"], it["description"], it["category"], brand)
            con.execute(
                "INSERT INTO staging(batch,supplier,model,description,category,cost,srp,price,specs,tags,image,brand)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (batch, supplier, it["model"], it["description"], it["category"], it["cost"], it["srp"], price,
                 json.dumps(it.get("specs") or {}, ensure_ascii=False), json.dumps(tags, ensure_ascii=False),
                 it.get("image", ""), brand))
        con.commit()
        store.audit(con, "parse", f"{supplier}: {len(items)} items from {os.path.basename(f.filename)}")
        return jsonify(ok=True, count=len(items))

    @app.post("/api/sync/markup")
    def sync_markup():
        j = request.get_json(force=True, silent=True) or {}
        try:
            mode, amount, step = _valid_markup(j)
        except (KeyError, ValueError, TypeError):
            return jsonify(ok=False, error="Invalid margin values"), 400
        con = store.connect()
        vat = {m["name"]: json.loads(m["body"]).get("cost_includes_vat")
               for m in con.execute("SELECT name, body FROM mappings")}
        for r in rows(con):
            con.execute("UPDATE staging SET price=? WHERE id=?",
                        (compute_price(r["cost"], mode, amount, step, vat.get(r["supplier"])), r["id"]))
        con.commit()
        s = store.load_settings()
        s.update(markup_mode=mode, markup_amount=amount, rounding=step)
        store.save_settings(s)
        store.audit(con, "markup", f"{mode} {amount} step {step}")
        return jsonify(ok=True)

    @app.post("/api/sync/row")
    def sync_row():
        j = request.get_json(force=True, silent=True) or {}
        con = store.connect()
        try:
            rid = int(j["id"])
            if "price" in j:
                p = float(j["price"])
                if p < 0 or p > 1e8:
                    raise ValueError
                con.execute("UPDATE staging SET price=? WHERE id=?", (round(p, 2), rid))
            if "include" in j:
                con.execute("UPDATE staging SET include=? WHERE id=?", (1 if j["include"] else 0, rid))
        except (KeyError, ValueError, TypeError):
            return jsonify(ok=False, error="Invalid row values"), 400
        con.commit()
        return jsonify(ok=True)

    @app.post("/api/sync/include")
    def sync_include():
        j = request.get_json(force=True, silent=True) or {}
        con = store.connect()
        con.execute("UPDATE staging SET include=?", (1 if j.get("all") else 0,))
        con.commit()
        return jsonify(ok=True)

    @app.post("/api/sync/check")
    def sync_check():
        """Dry run: the website counts what a push would change and saves nothing."""
        con = store.connect()
        s = store.load_settings()
        todo = rows(con, only_included=True)
        if not todo:
            return jsonify(ok=False, error="Nothing ticked to check"), 400
        try:
            res = pusher.push(todo, s["push_url"], s["import_key"], dry_run=True,
                              availability=s.get("new_availability", "order_basis"),
                              img_dir=store.DATA_DIR / "images")
        except Exception as e:
            store.audit(con, "check_failed", str(e))
            return jsonify(ok=False, error=str(e)), 502
        store.audit(con, "check", f"{len(todo)} rows -> would update {res['updated']} new {res['inserted']}")
        return jsonify(ok=True, **res)

    @app.post("/api/sync/push")
    def sync_push():
        con = store.connect()
        s = store.load_settings()
        todo = rows(con, only_included=True)
        if not todo:
            return jsonify(ok=False, error="Nothing to push"), 400
        last, jump, floor = store.last_prices(con), float(s.get("price_jump_pct") or 0), floors(con)
        flags = {r["id"]: pricing.flag_item(r["price"], r["cost"], r["srp"], last.get(str(r["model"]).lower()), jump, floor(r))
                 for r in todo}
        bad = [r["model"] for r in todo if {"zero_price", "below_cost"} & set(flags[r["id"]])]
        jumps = [r["model"] for r in todo if "big_jump" in flags[r["id"]]]
        # every warning goes into ONE question: "Push anyway" must never hide a second problem
        warn = []
        if bad:
            warn.append(f"{len(bad)} item(s) are zero or below cost (VAT counted): {', '.join(bad[:5])}")
        if jumps:
            warn.append(f"{len(jumps)} price(s) changed by {jump:g}% or more since the last push: {', '.join(jumps[:5])}")
        if warn and not (request.get_json(silent=True) or {}).get("force"):
            return jsonify(ok=False, needs_confirm=True, error="\n".join(warn)), 409
        sent = {"id": None, "n": 0}

        def on_batch(done):
            sent["id"] = store.record_push(con, done, sent["id"])
            sent["n"] += len(done)
        try:
            res = pusher.push(todo, s["push_url"], s["import_key"],
                              availability=s.get("new_availability", "order_basis"),
                              img_dir=store.DATA_DIR / "images", on_batch=on_batch)
        except Exception as e:
            msg = str(e)
            if sent["n"]:
                msg = f"Stopped part way: {sent['n']} of {len(todo)} item(s) are ALREADY on the website, the rest are not. {msg}"
            store.audit(con, "push_failed", msg)
            return jsonify(ok=False, error=msg), 502
        store.audit(con, "push", f"{len(todo)} rows -> ins {res['inserted']} upd {res['updated']} "
                                 f"same {res['unchanged']} skip {res['skipped']}")
        return jsonify(ok=True, **res)

    # ---- price history: what was pushed, and going back to the prices before a push ----
    @app.get("/api/sync/history")
    def sync_history():
        return jsonify(ok=True, pushes=store.list_pushes(store.connect()))

    @app.post("/api/sync/history/load")
    def sync_history_load():
        """Put the prices from BEFORE a push into the review table. Nothing reaches the website until Push."""
        j = request.get_json(force=True, silent=True) or {}
        try:
            pid = int(j["id"])
        except (KeyError, ValueError, TypeError):
            return jsonify(ok=False, error="Choose a push first"), 400
        con = store.connect()
        old = store.prices_before(con, pid)
        if not old:
            return jsonify(ok=False, error="No earlier prices are saved for that push, or nothing changed"), 400
        batch = uuid.uuid4().hex[:8]
        con.execute("DELETE FROM staging")
        con.executemany(
            "INSERT INTO staging(batch,supplier,model,description,category,cost,srp,price,brand) VALUES(?,?,?,?,?,?,?,?,?)",
            [(batch, r["supplier"], r["model"], r["description"], r["category"], r["cost"], r["srp"], r["price"],
              r["brand"] or "") for r in old])
        con.commit()
        store.audit(con, "undo_load", f"push #{pid}: {len(old)} old prices loaded for review")
        return jsonify(ok=True, count=len(old))

    @app.post("/api/sync/settings")
    def sync_settings():
        j = request.get_json(force=True, silent=True) or {}
        s = store.load_settings()
        if "price_jump_pct" in j:
            try:
                pct = float(j["price_jump_pct"])
            except (ValueError, TypeError):
                pct = math.nan
            if not math.isfinite(pct) or not 0 <= pct <= 1000:
                return jsonify(ok=False, error="Price-jump limit must be 0 (off) to 1000 percent"), 400
            s["price_jump_pct"] = pct
        if j.get("push_url"):
            if not j["push_url"].startswith("https://"):
                return jsonify(ok=False, error="Push URL must start with https://"), 400
            s["push_url"] = j["push_url"].strip()
        if j.get("import_key"):  # blank = keep the existing key
            s["import_key"] = j["import_key"].strip()
        if "auto_name" in j:
            s["auto_name"] = bool(j["auto_name"] in (True, "yes", "1", 1))
        if j.get("new_availability") in ("order_basis", "in_stock", ""):
            s["new_availability"] = j["new_availability"]
        store.save_settings(s)
        return jsonify(ok=True)

    # ---- backup to a folder (Google Drive for desktop) / restore on another PC ----
    @app.get("/api/sync/backup/state")
    def backup_state():
        return jsonify(ok=True, **backup.state())

    @app.post("/api/sync/backup/browse")
    def backup_browse():
        return jsonify(ok=True, dir=backup.pick_folder())

    @app.post("/api/sync/backup/config")
    def backup_config():
        j = request.get_json(force=True, silent=True) or {}
        loc = backup.load_local()
        if "dir" in j:
            try:
                loc["dir"] = str(backup.check_dir(str(j["dir"]))) if str(j["dir"]).strip() else ""
            except ValueError as e:
                return jsonify(ok=False, error=str(e)), 400
        if "auto" in j:
            loc["auto"] = bool(j["auto"]) and bool(loc["dir"])
        backup.save_local(loc)
        return jsonify(ok=True)

    @app.post("/api/sync/backup/now")
    def backup_now():
        j = request.get_json(force=True, silent=True) or {}
        r = backup.backup_now(bool(j.get("force")))
        return jsonify(r), (200 if r["ok"] else (409 if r.get("conflict") else 400))

    @app.post("/api/sync/backup/restore")
    def backup_restore():
        j = request.get_json(force=True, silent=True) or {}
        r = backup.restore(str(j.get("file") or ""))
        if r["ok"]:
            con = store.connect(); store.audit(con, "restore", f"from {r['from']} {r['time']}"); con.close()
        return jsonify(r), (200 if r["ok"] else 400)

    @app.get("/api/sync/img/<name>")
    def sync_img(name):
        from flask import send_from_directory, abort
        if not re.fullmatch(r"[0-9a-f]{16}\.jpg", name):
            abort(404)
        return send_from_directory(store.DATA_DIR / "images", name, mimetype="image/jpeg", max_age=0)

    @app.post("/api/sync/mapping")
    def sync_mapping():
        j = request.get_json(force=True, silent=True) or {}
        name = (j.get("name") or "").strip()[:60]
        if not name:
            return jsonify(ok=False, error="Supplier name required"), 400
        al = {k: [x.strip() for x in (j.get("aliases", {}).get(k, "")).split(",") if x.strip()]
              for k in parsers.FIELDS}
        if not al["model"] or not al["cost"]:
            return jsonify(ok=False, error="Model and Dealer-price header names are required"), 400
        body = {"aliases": al, "default_category": (j.get("default_category") or "").strip()}
        if j.get("cost_includes_vat") in ("yes", "no"):  # anything else = follow Settings
            body["cost_includes_vat"] = j["cost_includes_vat"] == "yes"
        body["category_from_sheet"] = bool(j.get("category_from_sheet") in (True, "yes"))
        con = store.connect()
        con.execute("INSERT OR REPLACE INTO mappings VALUES(?,?)", (name, json.dumps(body)))
        con.commit()
        store.audit(con, "mapping", name)
        return jsonify(ok=True)

    # ---- hidden super-admin (Ctrl+Shift+Alt+S on the Import page) ----
    @app.get("/api/sync/admin/audit")
    def admin_audit():
        con = store.connect()
        return jsonify(rows=[dict(r) for r in con.execute("SELECT * FROM audit ORDER BY id DESC LIMIT 200")])

    @app.post("/api/sync/admin/selftest")
    def selftest():
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["Model", "Description", "Dealer Price", "Vizmin Price", "SRP"])
        ws.append(["T-100", "Test router", "1,000.00", "900", "1,300"])
        ws.append(["T-200", "Test switch", "P 500", "450", "600"])
        buf = io.BytesIO()
        wb.save(buf)
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "t.xlsx")
            with open(p, "wb") as fh:
                fh.write(buf.getvalue())
            items = parsers.parse_excel(p, store.SEED_MAPPINGS["Tenda"])
        checks = {
            "parsed 2 items": len(items) == 2,
            "vizmin ignored (cost is dealer)": bool(items) and items[0]["cost"] == 1000.0,
            "money 'P 500'": len(items) == 2 and items[1]["cost"] == 500.0,
            "markup 15% round-5": pricing.apply_markup(1000, "percent", 15, 5) == 1150.0,
            "VAT-aware margin": pricing.apply_margin_vat(1120, 25, 0, 12, True, True) == 1400.0,
            "flag above SRP": "above_srp" in pricing.flag_item(1400, 1000, 1300),
            "below cost counts VAT": "below_cost" in pricing.flag_item(
                1100, 1000, None, floor=pricing.break_even(1000, 12, False, True)),
        }
        return jsonify(ok=all(checks.values()), checks=checks)

    backup.start_scheduler()
    return app


def main():
    import webbrowser
    app = create_app()
    print(f"\n  PriceFlow + PriceSync  ->  http://127.0.0.1:{PORT}   (close this window to stop)")
    print(f"  Pricing settings file: {priceflow.CONFIG_FILE}\n")
    webbrowser.open(f"http://127.0.0.1:{PORT}/")
    app.run(host="127.0.0.1", port=PORT, debug=False)


if __name__ == "__main__":
    main()
