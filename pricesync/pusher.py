"""Push approved rows to the website import endpoint (admin-inventory.php?ipc_import=1)."""
from __future__ import annotations

import requests

BATCH = 500  # each request makes the server save + sync once, so keep batches big


def build_payload(rows) -> list[dict]:
    return [
        {"model": r["model"], "category": r["category"] or "Uncategorized",
         "cost": round(float(r["cost"]), 2), "price": round(float(r["price"]), 2),
         "supplier_reference_price": r["srp"]}
        for r in rows
    ]


def push(rows, url: str, key: str, timeout: int = 60) -> dict:
    if not url.startswith("https://"):
        raise ValueError("Push URL must be https")
    if not key:
        raise ValueError("Import key is not set (Settings)")
    payload = build_payload(rows)
    total = {"inserted": 0, "updated": 0, "skipped": 0, "errors": []}
    for i in range(0, len(payload), BATCH):
        r = requests.post(url, json=payload[i:i + BATCH], headers={"X-Import-Key": key}, timeout=timeout)
        if r.status_code == 403:
            raise PermissionError("Website rejected the import key")
        r.raise_for_status()
        j = r.json()
        if not j.get("ok"):
            raise RuntimeError(j.get("error", "unknown server error"))
        for k in ("inserted", "updated", "skipped"):
            total[k] += int(j.get(k, 0))
        total["errors"] += j.get("errors", [])
    return total
