"""Local Flask UI. Binds to 127.0.0.1 only; every POST needs the per-run token."""
from __future__ import annotations

import io
import json
import os
import secrets
import tempfile
import uuid

from flask import Flask, jsonify, render_template, request

from . import parsers, pricing, pusher, store

MAX_UPLOAD = 25 * 1024 * 1024


def create_app() -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD
    token = secrets.token_urlsafe(24)

    @app.before_request
    def _guard():
        if request.method == "POST" and request.headers.get("X-Token") != token:
            return jsonify(ok=False, error="Bad or missing token. Reload the page."), 403

    @app.after_request
    def _headers(r):
        r.headers["X-Frame-Options"] = "DENY"
        r.headers["Cache-Control"] = "no-store"
        r.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'"
        return r

    @app.get("/")
    def index():
        return render_template("index.html", token=token)

    def rows(con, only_included=False):
        q = "SELECT * FROM staging" + (" WHERE include=1" if only_included else "") + " ORDER BY id"
        return [dict(r) for r in con.execute(q)]

    @app.get("/api/state")
    def state():
        con = store.connect()
        s = store.load_settings()
        s["import_key_set"] = bool(s.pop("import_key", ""))
        out = []
        for r in rows(con):
            r["flags"] = pricing.flag_item(r["price"], r["cost"], r["srp"])
            out.append(r)
        maps = {r["name"]: json.loads(r["body"]) for r in con.execute("SELECT * FROM mappings ORDER BY name")}
        return jsonify(settings=s, mappings=maps, rows=out)

    @app.post("/api/parse")
    def parse():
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
            try:
                items = parsers.dedupe(parsers.parse_file(path, mapping))
            except Exception as e:  # corrupt/unsupported file: report, don't crash
                return jsonify(ok=False, error=f"Could not read file: {e}"), 400
        if not items:
            return jsonify(ok=False, error="No items found. Check the supplier mapping (header names)."), 400
        batch = uuid.uuid4().hex[:8]
        con.execute("DELETE FROM staging")
        for it in items:
            price = pricing.apply_markup(it["cost"], s["markup_mode"], s["markup_amount"], s["rounding"])
            con.execute(
                "INSERT INTO staging(batch,supplier,model,description,category,cost,srp,price) VALUES(?,?,?,?,?,?,?,?)",
                (batch, supplier, it["model"], it["description"], it["category"], it["cost"], it["srp"], price))
        con.commit()
        store.audit(con, "parse", f"{supplier}: {len(items)} items from {os.path.basename(f.filename)}")
        return jsonify(ok=True, count=len(items))

    @app.post("/api/markup")
    def markup():
        j = request.get_json(force=True)
        try:
            mode, amount, step = j["mode"], float(j["amount"]), int(j.get("rounding", 0))
            if mode not in ("percent", "fixed") or step not in pricing.ROUNDINGS or amount < -100 or amount > 1e6:
                raise ValueError
        except (KeyError, ValueError, TypeError):
            return jsonify(ok=False, error="Invalid markup values"), 400
        con = store.connect()
        ids = j.get("ids")
        for r in rows(con):
            if ids is None or r["id"] in ids:
                con.execute("UPDATE staging SET price=? WHERE id=?",
                            (pricing.apply_markup(r["cost"], mode, amount, step), r["id"]))
        con.commit()
        s = store.load_settings()
        s.update(markup_mode=mode, markup_amount=amount, rounding=step)
        store.save_settings(s)
        store.audit(con, "markup", f"{mode} {amount} step {step} on {'all' if ids is None else len(ids)} rows")
        return jsonify(ok=True)

    @app.post("/api/row")
    def row():
        j = request.get_json(force=True)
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

    @app.post("/api/push")
    def push():
        con = store.connect()
        s = store.load_settings()
        todo = rows(con, only_included=True)
        bad = [r["model"] for r in todo if r["price"] <= 0 or r["price"] < r["cost"]]
        if bad and not (request.get_json(silent=True) or {}).get("force"):
            return jsonify(ok=False, needs_confirm=True,
                           error=f"{len(bad)} item(s) are zero or below cost: {', '.join(bad[:5])}"), 409
        if not todo:
            return jsonify(ok=False, error="Nothing to push"), 400
        try:
            res = pusher.push(todo, s["push_url"], s["import_key"])
        except Exception as e:
            store.audit(con, "push_failed", str(e))
            return jsonify(ok=False, error=str(e)), 502
        store.audit(con, "push", f"{len(todo)} rows -> ins {res['inserted']} upd {res['updated']} skip {res['skipped']}")
        return jsonify(ok=True, **res)

    @app.post("/api/settings")
    def settings():
        j = request.get_json(force=True)
        s = store.load_settings()
        if j.get("push_url"):
            if not j["push_url"].startswith("https://"):
                return jsonify(ok=False, error="Push URL must start with https://"), 400
            s["push_url"] = j["push_url"].strip()
        if j.get("import_key"):  # blank = keep the existing key
            s["import_key"] = j["import_key"].strip()
        store.save_settings(s)
        return jsonify(ok=True)

    @app.post("/api/mapping")
    def mapping():
        j = request.get_json(force=True)
        name = (j.get("name") or "").strip()[:60]
        if not name:
            return jsonify(ok=False, error="Supplier name required"), 400
        al = {k: [x.strip() for x in (j.get("aliases", {}).get(k, "")).split(",") if x.strip()]
              for k in parsers.FIELDS}
        if not al["model"] or not al["cost"]:
            return jsonify(ok=False, error="Model and Dealer-price header names are required"), 400
        body = {"aliases": al, "default_category": (j.get("default_category") or "").strip()}
        con = store.connect()
        con.execute("INSERT OR REPLACE INTO mappings VALUES(?,?)", (name, json.dumps(body)))
        con.commit()
        store.audit(con, "mapping", name)
        return jsonify(ok=True)

    # ---- hidden super-admin (Ctrl+Shift+Alt+S in the page) ----
    @app.get("/api/admin/audit")
    def admin_audit():
        con = store.connect()
        return jsonify(rows=[dict(r) for r in con.execute("SELECT * FROM audit ORDER BY id DESC LIMIT 200")])

    @app.post("/api/admin/selftest")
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
            open(p, "wb").write(buf.getvalue())
            items = parsers.parse_excel(p, store.SEED_MAPPINGS["Tenda"])
        checks = {
            "parsed 2 items": len(items) == 2,
            "vizmin ignored (cost is dealer)": items and items[0]["cost"] == 1000.0,
            "money 'P 500'": len(items) == 2 and items[1]["cost"] == 500.0,
            "markup 15% round-5": pricing.apply_markup(1000, "percent", 15, 5) == 1150.0,
            "flag above SRP": "above_srp" in pricing.flag_item(1400, 1000, 1300),
        }
        return jsonify(ok=all(checks.values()), checks=checks)

    return app


def main():
    import webbrowser
    app = create_app()
    webbrowser.open("http://127.0.0.1:5057/")
    app.run(host="127.0.0.1", port=5057, debug=False)


if __name__ == "__main__":
    main()
