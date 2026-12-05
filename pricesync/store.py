"""SQLite storage: supplier mappings + staging. Local file only."""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

DATA_DIR = Path(os.environ.get("PRICESYNC_DATA", Path(__file__).resolve().parent.parent / "data"))

SEED_MAPPINGS = {
    # Starting points; every one is editable in the app (Mappings screen).
    "Tenda": {"aliases": {"model": ["model", "item code", "part no"], "description": ["description", "product"],
              "cost": ["dealer price", "dealer", "dp"], "srp": ["srp", "retail"]}, "default_category": "Networking"},
    "Nvision / Inplay": {"aliases": {"model": ["model", "item code"], "description": ["description"],
              "cost": ["dealer price", "dealer", "dp"], "srp": ["srp"]}, "default_category": "Peripherals"},
    "Comfast": {"aliases": {"model": ["model"], "description": ["description"],
              "cost": ["dealer price", "dealer", "dp"], "srp": ["srp"]}, "default_category": "Networking"},
    "Kingston (price tiers)": {"aliases": {"model": ["model"], "description": [],
              "cost": ["1 units"], "srp": []}, "default_category": "Components"},
    "Hikvision": {"aliases": {"model": ["model name", "model", "product model"], "description": ["description"],
              "cost": ["dp", "dealer price", "dealer"], "srp": ["srp"]}, "default_category": "",
              "cost_includes_vat": False, "category_from_sheet": True, "brand": "Hikvision"},
    "Ramsta / HKC / Skihotar": {"aliases": {"model": ["model", "item code"], "description": ["description"],
              "cost": ["dealer price", "dealer", "dp"], "srp": ["srp"]}, "default_category": "Monitors"},
}


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DATA_DIR / "pricesync.db")
    con.row_factory = sqlite3.Row
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS mappings(name TEXT PRIMARY KEY, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS staging(
            id INTEGER PRIMARY KEY AUTOINCREMENT, batch TEXT, supplier TEXT,
            model TEXT, description TEXT, category TEXT, cost REAL, srp REAL,
            price REAL, include INTEGER DEFAULT 1, specs TEXT DEFAULT '{}', tags TEXT DEFAULT '[]', image TEXT DEFAULT '',
            brand TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS audit(
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT DEFAULT (datetime('now','localtime')),
            action TEXT, detail TEXT);
        CREATE TABLE IF NOT EXISTS last_pushed(
            model TEXT PRIMARY KEY, price REAL NOT NULL, ts TEXT DEFAULT (datetime('now','localtime')));
        """
    )
    cols = {r["name"] for r in con.execute("PRAGMA table_info(staging)")}   # upgrade older databases
    for c, d in (("specs", "'{}'"), ("tags", "'[]'"), ("image", "''"), ("brand", "''")):
        if c not in cols:
            con.execute(f"ALTER TABLE staging ADD COLUMN {c} TEXT DEFAULT {d}")
    for n, b in SEED_MAPPINGS.items():  # adds only names that do not exist yet; never overwrites edits
        con.execute("INSERT OR IGNORE INTO mappings VALUES(?,?)", (n, json.dumps(b)))
    con.commit()
    return con


def audit(con, action: str, detail: str = "") -> None:
    con.execute("INSERT INTO audit(action,detail) VALUES(?,?)", (action, detail[:500]))
    con.commit()


def last_prices(con) -> dict:
    """model (lower case) -> price at the last successful push."""
    return {r["model"]: r["price"] for r in con.execute("SELECT model, price FROM last_pushed")}


def remember_pushed(con, rows) -> None:
    for r in rows:
        con.execute("INSERT INTO last_pushed(model, price) VALUES(?,?) ON CONFLICT(model) DO UPDATE SET "
                    "price=excluded.price, ts=datetime('now','localtime')", (str(r["model"]).lower(), float(r["price"])))
    con.commit()


def load_settings() -> dict:
    f = DATA_DIR / "settings.json"
    base = {"push_url": "https://aeoph.com/fb/admin-inventory.php?ipc_import=1", "import_key": "",
            "markup_mode": "margin", "markup_amount": 25.0, "rounding": 5,
            "new_availability": "order_basis", "auto_name": True, "price_jump_pct": 30.0}
    if f.exists():
        base.update(json.loads(f.read_text("utf-8")))
    return base


def save_settings(s: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    f = DATA_DIR / "settings.json"
    f.write_text(json.dumps(s, indent=2), "utf-8")
    try:
        os.chmod(f, 0o600)
    except OSError:
        pass  # Windows: best effort
