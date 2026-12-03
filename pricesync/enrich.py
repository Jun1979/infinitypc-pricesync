"""Auto-fill helpers for new store products: spec lines and search tags."""
from __future__ import annotations

import re

_SKIP_WORDS = ("image", "photo", "model", "categor", "descr", "price", "cost", "vizmin", "srp", "sdp",
               "dealer", "remark")
_SKIP_EXACT = {"no", "no.", "#", "dp", "item", "sku"}
_EMPTY = {"", "-", "--", "n/a", "na", "none", "null"}

# words worth turning into tags when they appear in the model/description
_KEYWORDS = ["AcuSense", "ColorVu", "DarkFighter", "ColorVu", "PoE", "Wi-Fi", "WiFi", "4G", "Solar", "PTZ",
             "Dome", "Bullet", "Turret", "Cube", "Fisheye", "Panoramic", "Thermal", "Indoor", "Outdoor",
             "Audio", "Two-way", "IP66", "IP67", "H.265", "H.265+", "HDD", "SSD", "Router", "Switch",
             "Access Control", "Fingerprint", "Face", "Keypad", "Doorbell", "Intercom", "Alarm", "Monitor",
             "Kit", "NVR", "DVR", "CVR", "UPS", "Camera", "Cable", "Adapter", "Speaker", "Dashcam", "Webcam"]


def _fmt_value(v) -> str:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return " ".join(str(v).split())


def split_header(header: str) -> tuple[str, str]:
    """'Lens (mm)' -> ('Lens', 'mm'); 'IR Distance (m) ' -> ('IR Distance', 'm')."""
    h = " ".join(str(header or "").split())
    m = re.match(r"^(.*?)\s*\(([^()]{1,12})\)\s*$", h)
    if m and m.group(1):
        return m.group(1).strip(), m.group(2).strip()
    return h, ""


def is_spec_header(header: str) -> bool:
    h = " ".join(str(header or "").split()).lower()
    if not h or len(h) > 40 or h in _SKIP_EXACT:
        return False
    return not any(w in h for w in _SKIP_WORDS)


def make_spec(header: str, value) -> tuple[str, str] | None:
    """One spreadsheet cell -> ('Lens', '2.8 mm'), or None when empty / not useful."""
    if value is None:
        return None
    v = _fmt_value(value)
    if v.lower() in _EMPTY:
        return None
    label, unit = split_header(header)
    if not label:
        return None
    if unit and re.fullmatch(r"[\d.,]+", v):
        v = f"{v} {unit}"
    return label[:40], v[:160]


def make_tags(model: str, description: str, category: str, brand: str = "", limit: int = 10) -> list[str]:
    out: list[str] = []

    def add(t: str):
        t = " ".join(str(t or "").split()).strip(" ,;")
        if t and 1 < len(t) <= 30 and t.lower() not in {x.lower() for x in out}:
            out.append(t)

    # supplier/brand name and the sheet name are deliberately NOT tags (brand lives in the Brand spec)
    base = re.split(r"[ (]", model.strip(), maxsplit=1)[0]
    add(base)
    text = f"{model} {description}"
    for kw in _KEYWORDS:
        if re.search(r"(?<![A-Za-z0-9])" + re.escape(kw) + r"(?![A-Za-z0-9])", text, re.I):
            add(kw)
    for m in re.finditer(r"(?<![A-Za-z0-9])(\d{1,2}\s?(?:MP|K|ch|CH|Ch|TB|GB|W|V))(?![A-Za-z0-9])", text):
        add(m.group(1).replace(" ", ""))
    return out[:limit]


def make_name(model: str, description: str, brand: str = "", max_desc: int = 60, limit: int = 120) -> str:
    """Store display name: '<Brand> <Model> - <short description>'. The model stays the SKU, so later
    price updates still match the product even though its name is friendlier than the supplier model."""
    model = " ".join(str(model or "").split())
    first = re.split(r"[;,\n]", str(description or "").strip(), maxsplit=1)[0]
    desc = " ".join(first.split())
    if len(desc) > max_desc:
        desc = desc[:max_desc].rsplit(" ", 1)[0].rstrip(" -,;/")
    if desc.lower() in model.lower():
        desc = ""
    head = model if (not brand or brand.lower() in model.lower()) else f"{brand} {model}"
    name = f"{head} - {desc}" if desc else head
    return name[:limit].rstrip()


def real_brand(brand: str, supplier: str) -> str:
    """A brand that is only the supplier's name (older staged rows) is not a product brand: drop it."""
    b = (brand or "").strip()
    sup = (supplier or "").strip().lower()
    if not b or not sup:
        return b
    first = re.split(r"[\s/(]+", sup)[0]
    return "" if b.lower() in (sup, first) else b
