"""Push approved rows to the website import endpoint (admin-inventory.php?ipc_import=1)."""
from __future__ import annotations

import base64
import json
from pathlib import Path

import requests

from . import enrich

BATCH = 500         # each request makes the server save + sync once, so keep batches big
IMG_BATCH = 12      # pictures are sent in small requests (the server caps one request at ~3MB)


def clean_description(text, limit: int = 300) -> str:
    """Single short line: line breaks become '; ', spaces collapsed, cut at the limit."""
    parts = [" ".join(p.split()) for p in str(text or "").replace("\r", "\n").split("\n")]
    s = "; ".join(p for p in parts if p)
    return s if len(s) <= limit else s[:limit - 1].rstrip() + "…"


def _json(v, default):
    try:
        return json.loads(v) if isinstance(v, str) else (v or default)
    except ValueError:
        return default


def _specs_with_brand(r) -> dict:
    """Brand and Model first (future search/category filters), then the supplier's own spec columns."""
    out = {}
    brand = enrich.real_brand(r.get("brand"), r.get("supplier"))
    if brand:
        out["Brand"] = brand
    out["Model"] = r["model"]
    for k, v in _json(r.get("specs"), {}).items():
        if k.strip().lower() not in ("brand", "model"):
            out[k] = v
    return out


def _clean_tags(r) -> list:
    drop = {(r.get("brand") or "").strip().lower(), (r.get("category") or "").strip().lower(),
            (r.get("supplier") or "").strip().lower()} - {""}
    return [t for t in _json(r.get("tags"), []) if str(t).strip().lower() not in drop]


def _check_money(rows):
    """Refuse to send a NaN, infinite or negative cost/price: it would reach the shop as garbage (or break the whole batch)."""
    for r in rows:
        for k in ("cost", "price"):
            try:
                v = float(r[k])
            except (TypeError, ValueError, KeyError):
                raise ValueError(f"{r.get('model', '?')}: {k} is not a number")
            if v != v or v in (float("inf"), float("-inf")) or v < 0:
                raise ValueError(f"{r.get('model', '?')}: {k} must be a finite, non-negative number")


def build_payload(rows, availability: str = "") -> list[dict]:
    _check_money(rows)
    return [
        {"model": r["model"], "name": r.get("store_name") or "", "category": r["category"] or "Uncategorized",
         "brand": enrich.real_brand(r.get("brand"), r.get("supplier")),
         "supplier": (r.get("supplier") or "").strip(),  # only so the website can strip it from names/tags/specs
         "description": clean_description(r.get("description")),
         "specs": _specs_with_brand(r), "tags": _clean_tags(r),
         "availability": availability,
         "cost": round(float(r["cost"]), 2), "price": round(float(r["price"]), 2),
         "supplier_reference_price": r["srp"]}
        for r in rows
    ]


def _url(url: str, extra: str) -> str:
    return url + ("&" if "?" in url else "?") + extra if extra else url


def _post(url, body, key, timeout):
    r = requests.post(url, json=body, headers={"X-Import-Key": key}, timeout=timeout)
    try:
        j = r.json()
    except ValueError:
        raise RuntimeError(
            f"The website did not answer with JSON (HTTP {r.status_code}). It is probably showing the "
            "login page or a PHP error: make sure the updated admin-inventory.php is uploaded. "
            f"It starts with: {r.text[:80].strip()!r}")
    if r.status_code == 403:
        raise PermissionError("Website rejected the import key")
    if r.status_code >= 400 or not j.get("ok"):
        raise RuntimeError(j.get("error", f"server error (HTTP {r.status_code})"))
    return j


def push(rows, url: str, key: str, timeout: int = 60, dry_run: bool = False,
         availability: str = "", img_dir=None, on_batch=None) -> dict:
    """dry_run=True asks the server to count what would change without saving anything.
    availability: what NEW products get ('order_basis' shows them in the shop at 0 stock).
    img_dir: folder with the pictures; they are uploaded only for products that still have none.
    on_batch(rows): called after each batch the website ACCEPTED, so if a later batch fails the app
    still knows which prices are already live."""
    if not url.startswith("https://"):
        raise ValueError("Push URL must be https")
    if not key:
        raise ValueError("Import key is not set (Website settings)")
    payload = build_payload(rows, availability)
    total = {"inserted": 0, "updated": 0, "unchanged": 0, "skipped": 0, "errors": [], "described": 0,
             "new_models": [], "new_categories": [], "new_subcategories": [], "category_summary": {},
             "relocated": 0, "backups": [], "dry_run": dry_run,
             "images_saved": 0, "images_possible": 0}
    need: list[str] = []
    for i in range(0, len(payload), BATCH):
        j = _post(_url(url, "dry_run=1" if dry_run else ""), payload[i:i + BATCH], key, timeout)
        if on_batch and not dry_run:
            on_batch(rows[i:i + BATCH])
        for k in ("inserted", "updated", "unchanged", "skipped", "described"):
            total[k] += int(j.get(k, 0))
        total["errors"] += j.get("errors", [])
        total["new_models"] += j.get("new_models", [])
        for c in j.get("new_categories", []):
            if c not in total["new_categories"]:
                total["new_categories"].append(c)
        for c in j.get("new_subcategories", []):
            if c not in total["new_subcategories"]:
                total["new_subcategories"].append(c)
        for k, v in (j.get("category_summary") or {}).items():
            total["category_summary"][k] = total["category_summary"].get(k, 0) + int(v)
        total["relocated"] += int(j.get("relocated", 0))
        if j.get("backup"):
            total["backups"].append(j["backup"])
        need += j.get("need_image", [])
    by_model = {r["model"].lower(): r for r in rows}
    todo = [(m, Path(img_dir) / by_model[m.lower()]["image"]) for m in need
            if img_dir and m.lower() in by_model and by_model[m.lower()].get("image")
            and (Path(img_dir) / by_model[m.lower()]["image"]).is_file()]
    total["images_possible"] = len(todo)
    if dry_run or not todo:
        return total
    for i in range(0, len(todo), IMG_BATCH):
        chunk = [{"model": m, "image": "data:image/jpeg;base64," + base64.b64encode(p.read_bytes()).decode()}
                 for m, p in todo[i:i + IMG_BATCH]]
        try:
            j = _post(_url(url, "ipc_images=1"), chunk, key, 120)
        except Exception as e:  # prices are already saved; a picture problem must not hide that
            total["errors"].append(f"Pictures stopped: {e}")
            break
        total["images_saved"] += int(j.get("images_saved", 0))
    return total
