"""Push approved rows to the website import endpoint (admin-inventory.php?ipc_import=1)."""
from __future__ import annotations

import requests

BATCH = 500  # each request makes the server save + sync once, so keep batches big


def clean_description(text, limit: int = 300) -> str:
    """Single short line: line breaks become '; ', spaces collapsed, cut at the limit."""
    parts = [" ".join(p.split()) for p in str(text or "").replace("\r", "\n").split("\n")]
    s = "; ".join(p for p in parts if p)
    return s if len(s) <= limit else s[:limit - 1].rstrip() + "…"


def build_payload(rows) -> list[dict]:
    return [
        {"model": r["model"], "category": r["category"] or "Uncategorized",
         "description": clean_description(r.get("description")),
         "cost": round(float(r["cost"]), 2), "price": round(float(r["price"]), 2),
         "supplier_reference_price": r["srp"]}
        for r in rows
    ]


def _url(url: str, dry_run: bool) -> str:
    if not dry_run:
        return url
    return url + ("&" if "?" in url else "?") + "dry_run=1"


def push(rows, url: str, key: str, timeout: int = 60, dry_run: bool = False) -> dict:
    """dry_run=True asks the server to count what would change without saving anything."""
    if not url.startswith("https://"):
        raise ValueError("Push URL must be https")
    if not key:
        raise ValueError("Import key is not set (Website settings)")
    payload = build_payload(rows)
    total = {"inserted": 0, "updated": 0, "unchanged": 0, "skipped": 0, "errors": [],
             "new_models": [], "new_categories": [], "described": 0, "backups": [], "dry_run": dry_run}
    for i in range(0, len(payload), BATCH):
        r = requests.post(_url(url, dry_run), json=payload[i:i + BATCH],
                          headers={"X-Import-Key": key}, timeout=timeout)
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
        for k in ("inserted", "updated", "unchanged", "skipped", "described"):
            total[k] += int(j.get(k, 0))
        total["errors"] += j.get("errors", [])
        total["new_models"] += j.get("new_models", [])
        for c in j.get("new_categories", []):
            if c not in total["new_categories"]:
                total["new_categories"].append(c)
        if j.get("backup"):
            total["backups"].append(j["backup"])
    return total
