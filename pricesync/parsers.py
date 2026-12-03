"""Supplier price file parsers (PDF columnar via word coordinates, and Excel).

A *mapping* tells the parser which header texts mean which field. Columns whose
header contains an excluded word (default: 'vizmin') are never read.
"""
from __future__ import annotations

import re
from collections import defaultdict

FIELDS = ("model", "description", "cost", "srp", "category")
DEFAULT_EXCLUDE = ("vizmin",)

_money_re = re.compile(r"[-+]?\d[\d,]*\.?\d*")


def parse_money(text) -> float | None:
    """'₱1,234.50' / 'P 1234' / 1234 -> 1234.5; blank or non-numeric -> None."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    s = str(text).replace("₱", "").replace("PHP", "").strip()
    if s.upper().startswith("P") and len(s) > 1 and s[1] in " 0123456789":
        s = s[1:]
    m = _money_re.search(s)
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def _norm(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def _match_field(header_text: str, aliases: dict, exclude) -> str | None:
    h = _norm(header_text)
    if not h or any(x in h for x in exclude):
        return None
    for field in FIELDS:
        for a in aliases.get(field, []):
            a = _norm(a)
            if not a:
                continue
            # exact header, or header that is the alias plus a short suffix (e.g. "Dealer Price (PHP)")
            if h == a or (a in h and len(h) <= len(a) + 8):
                return field
    return None


def _make_item(row: dict, default_category: str, source: str) -> dict | None:
    model = str(row.get("model") or "").strip()
    cost = parse_money(row.get("cost"))
    if not model or cost is None or cost <= 0:
        return None
    return {
        "model": model,
        "description": str(row.get("description") or "").strip(),
        "category": str(row.get("category") or default_category or "").strip(),
        "cost": cost,
        "srp": parse_money(row.get("srp")),
        "source": source,
    }


# --------------------------------------------------------------------------- Excel
def preview_excel(path: str, max_rows: int = 15) -> list[list]:
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb.worksheets[0]
    out = []
    for i, row in enumerate(ws.iter_rows(values_only=True)):
        if i >= max_rows:
            break
        out.append(list(row))
    wb.close()
    return out


def parse_excel(path: str, mapping: dict) -> list[dict]:
    import openpyxl
    aliases = mapping["aliases"]
    exclude = tuple(x.lower() for x in mapping.get("exclude", DEFAULT_EXCLUDE))
    items: list[dict] = []
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    for ws in wb.worksheets:
        cols: dict[int, str] = {}
        for row in ws.iter_rows(values_only=True):
            if not cols:  # still looking for the header row
                found = {i: _match_field(c, aliases, exclude) for i, c in enumerate(row)}
                found = {i: f for i, f in found.items() if f}
                if "model" in found.values() and "cost" in found.values():
                    cols = found
                continue
            data: dict = {}
            for i, f in cols.items():
                if i < len(row) and f not in data:
                    data[f] = row[i]
            if mapping.get("category_from_sheet"):  # the Excel tab name IS the category
                data["category"] = " ".join(str(ws.title).split())
            it = _make_item(data, mapping.get("default_category", ""), ws.title)
            if it:
                items.append(it)
    wb.close()
    return items


# --------------------------------------------------------------------------- PDF
def _group_lines(words, y_tol: float = 3.0):
    lines: list[list[dict]] = []
    for w in sorted(words, key=lambda w: (round(w["top"]), w["x0"])):
        if lines and abs(lines[-1][0]["top"] - w["top"]) <= y_tol:
            lines[-1].append(w)
        else:
            lines.append([w])
    for ln in lines:
        ln.sort(key=lambda w: w["x0"])
    return lines


def parse_pdf_columns(path: str, mapping: dict) -> list[dict]:
    """Coordinate based. Header words give column start x; words below are
    assigned to the nearest column to their left. Lines with no cost are treated
    as wrapped description text of the previous item."""
    import pdfplumber
    aliases = mapping["aliases"]
    exclude = tuple(x.lower() for x in mapping.get("exclude", DEFAULT_EXCLUDE))
    items: list[dict] = []
    with pdfplumber.open(path) as pdf:
        columns: list[tuple[float, str]] = []  # (x0, field) sorted by x0
        for pno, page in enumerate(pdf.pages, 1):
            words = page.extract_words(keep_blank_chars=False, use_text_flow=False)
            for ln in _group_lines(words):
                # try to read this line as a header (also re-detected on every page)
                hdr = []
                for w in ln:
                    f = _match_field(w["text"], aliases, exclude)
                    if f:
                        hdr.append((w["x0"], f))
                    elif any(x in _norm(w["text"]) for x in exclude):
                        hdr.append((w["x0"], "_skip"))
                if {"model", "cost"} <= {f for _, f in hdr}:  # a real header line
                    columns = sorted(hdr)
                    continue
                if not columns:
                    continue
                cells: dict[str, list[str]] = defaultdict(list)
                for w in ln:
                    owner = None
                    for x0, f in columns:
                        if w["x0"] >= x0 - 6:
                            owner = f
                    if owner and owner != "_skip":
                        cells[owner].append(w["text"])
                row = {f: " ".join(t) for f, t in cells.items()}
                cost = parse_money(row.get("cost"))
                if cost is not None and row.get("model"):
                    it = _make_item(row, mapping.get("default_category", ""), f"p{pno}")
                    if it:
                        items.append(it)
                elif items and row.get("description") and not row.get("model"):
                    items[-1]["description"] = (items[-1]["description"] + " " + row["description"]).strip()
    return items


_price_word = re.compile(r"^[\u20b1P]?\d[\d,]*\.\d{2}$")


def _phrases(line, gap: float = 9.0):
    """Merge neighbouring words on one line into phrases ('1' 'UNITS' -> '1 UNITS')."""
    out, cur = [], None
    for w in line:
        if cur and w["x0"] - cur["x1"] <= gap:
            cur["text"] += " " + w["text"]
            cur["x1"] = w["x1"]
        else:
            if cur:
                out.append(cur)
            cur = {"text": w["text"], "x0": w["x0"], "x1": w["x1"]}
    if cur:
        out.append(cur)
    return out


def parse_pdf_grid(path: str, mapping: dict) -> list[dict]:
    """Price-grid PDFs (quantity tiers, pictures, names wrapped over several lines).

    The price line is the anchor of a row: the product name is the text to the left
    of the price columns, centred on that line. The price column is whichever header
    phrase matches the mapping's cost aliases (e.g. '1 UNITS' or '5 UNITS'), so
    choosing a quantity tier means editing that alias. Rows with a blank price
    (and their names) are skipped. Uses text positions only, never ruling lines."""
    import pdfplumber
    aliases = mapping["aliases"]
    exclude = tuple(x.lower() for x in mapping.get("exclude", DEFAULT_EXCLUDE))
    items: list[dict] = []
    cost_cx = None
    with pdfplumber.open(path) as pdf:
        for pno, page in enumerate(pdf.pages, 1):
            lines = _group_lines(page.extract_words(keep_blank_chars=False, use_text_flow=False))
            # header: model phrase and the cost phrase, anywhere in the first lines
            head_bottom, have_model = None, False
            for ln in lines[:12]:
                for ph in _phrases(ln):
                    f = _match_field(ph["text"], aliases, exclude)
                    if f == "model":
                        have_model = True
                        head_bottom = max(head_bottom or 0, max(w["bottom"] for w in ln))
                    elif f == "cost":
                        cost_cx = (ph["x0"] + ph["x1"]) / 2
                        head_bottom = max(head_bottom or 0, max(w["bottom"] for w in ln))
            if cost_cx is None or (head_bottom is None and not items):
                continue
            top = head_bottom or 0
            # anchors: the price on each data line, taken from the tier column
            anchors, price_x0 = [], []
            for ln in lines:
                if ln[0]["top"] <= top:
                    continue
                money = [w for w in ln if _price_word.match(w["text"])]
                if not money:
                    continue
                price_x0.append(min(w["x0"] for w in money))
                best = min(money, key=lambda w: abs((w["x0"] + w["x1"]) / 2 - cost_cx))
                if abs((best["x0"] + best["x1"]) / 2 - cost_cx) <= 45:
                    anchors.append({"y": (best["top"] + best["bottom"]) / 2, "cost": parse_money(best["text"])})
            if not anchors:
                continue
            name_x_max = min(price_x0) - 3
            names = [w for ln in lines for w in ln
                     if w["top"] > top and w["x1"] <= name_x_max and not _price_word.match(w["text"])]
            ys = sorted(a["y"] for a in anchors)
            for a in anchors:
                gaps = [abs(a["y"] - y) for y in ys if y != a["y"]]
                reach = 0.5 * min(gaps) if gaps else 30.0
                mine = [w for w in names
                        if min(anchors, key=lambda x: abs(x["y"] - (w["top"] + w["bottom"]) / 2)) is a
                        and abs((w["top"] + w["bottom"]) / 2 - a["y"]) <= reach]
                mine.sort(key=lambda w: (round(w["top"] / 3), w["x0"]))
                model = re.sub(r"\s+", " ", " ".join(w["text"] for w in mine)).strip()
                it = _make_item({"model": model, "cost": a["cost"]}, mapping.get("default_category", ""), f"p{pno}")
                if it:
                    items.append(it)
    return items


def parse_pdf(path: str, mapping: dict) -> list[dict]:
    """Strategy 1: header words on one line give the columns (ordinary pricelists).
    Strategy 2: price-grid layout (tiers, pictures, wrapped names)."""
    items = parse_pdf_columns(path, mapping)
    return items or parse_pdf_grid(path, mapping)


def parse_file(path: str, mapping: dict) -> list[dict]:
    p = path.lower()
    if p.endswith((".xlsx", ".xlsm")):
        return parse_excel(path, mapping)
    if p.endswith(".pdf"):
        return parse_pdf(path, mapping)
    raise ValueError("Unsupported file type. Use .pdf or .xlsx")


def dedupe(items: list[dict]) -> list[dict]:
    """Same model twice in one file: keep the first, the duplicate is dropped."""
    seen, out = set(), []
    for it in items:
        k = it["model"].lower()
        if k not in seen:
            seen.add(k)
            out.append(it)
    return out
