#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
═══════════════════════════════════════════════════════════════════════════
 BynAI PRICEFLOW  v1.0
 Pricing desk for Infinity PC — quoting, supplier checks and live price
 updates in one place.

 Replaces:  Automatic_Pricing_Calculator.xlsx  +  price_manager.py (Tkinter)

 REQUIREMENTS
   pip install flask
   (nothing else — the rest is Python standard library)

 RUN
   This module is now part of PriceSync. Start everything with start.bat
   (python run.py) and open http://127.0.0.1:5057

 WHAT IT DOES
   Quote      — cost in, private + government price out, net profit matched
   Supplier   — VAT vs non-VAT true-cost comparison with break-even
   Products   — pulls live products from price-api.php, edit, bulk, push
   Catalog    — category margins and service rates you can edit
   Settings   — API connection, VAT treatment, tax rate
═══════════════════════════════════════════════════════════════════════════
"""

import json
import os
import urllib.request
import urllib.error
from datetime import datetime

from flask import Flask, request, jsonify, render_template_string, redirect, url_for

APP_NAME = "PriceFlow"
APP_BRAND = "BynAI"
APP_VER = "1.0"
CONFIG_FILE = os.path.join(os.path.expanduser("~"), ".bynai_priceflow.json")

# ═══════════════════════════════════════════════════════════════════════════
#  DEFAULTS
# ═══════════════════════════════════════════════════════════════════════════
DEFAULT_CATEGORIES = [
    # name, min, suggested, max, note
    ["USED - PC Set (buo)", 0.25, 0.30, 0.35, "Refurb full-set; assembly labour included"],
    ["USED - Monitor", 0.20, 0.25, 0.30, "Standard used-electronics resale"],
    ["USED - Laptop", 0.20, 0.25, 0.30, "Buyers check battery and screen health"],
    ["USED - PC Parts", 0.30, 0.37, 0.45, "Individual components carry a higher rate"],
    ["NEW - System Unit (built)", 0.15, 0.18, 0.20, "Assembly labour on top of parts"],
    ["NEW - Laptop (branded)", 0.08, 0.11, 0.15, "High unit cost, easy for buyers to price-check"],
    ["NEW - PC Parts (branded)", 0.08, 0.11, 0.15, "Same pressure as branded laptops"],
    ["NEW - Accessories", 0.25, 0.32, 0.40, "Low unit cost allows a wider spread"],
    ["NEW - Peripherals", 0.15, 0.20, 0.25, "Printers, scanners, webcams"],
    ["NEW - Mobile Accessories", 0.25, 0.30, 0.35, "Low unit cost, high tolerance"],
    ["NEW - Fire Alarm", 0.20, 0.25, 0.30, "Specialised, less price-shopped"],
    ["NEW - CCTV Camera", 0.15, 0.20, 0.25, "Competitive category"],
    ["NEW - CCTV DVR/NVR", 0.12, 0.16, 0.20, "High unit cost, keep it tight"],
    ["NEW - CCTV Cables/Connectors", 0.30, 0.40, 0.50, "Low unit cost, wide spread"],
    ["NEW - CCTV Power/POE", 0.20, 0.25, 0.30, "Mid unit cost"],
]

DEFAULT_SERVICES = [
    ["CCTV installation (per camera)", 500, 900, "Add more for conduit, high walls, long runs"],
    ["Desktop or laptop setup (per unit)", 300, 600, "OS, drivers, basic configuration"],
    ["Cleaning (per unit)", 400, 600, "Dust removal and thermal paste"],
    ["Maintenance and reformat (per unit)", 500, 1000, "Diagnostic, reformat, driver reinstall"],
]

DEFAULTS = {
    "api_url": "https://aeoph.com/fb/price-api.php",
    "api_key": "",
    "vat_rate": 12.0,
    "price_inclusive": True,
    "cost_inclusive": True,
    "income_tax_rate": 25.0,
    "bonus_pct": 10.0,
    "doc_pct": 3.0,
    "warranty_pct": 2.0,
    "ewt_goods": 1.0,
    "ewt_services": 2.0,
    "vat_withholding": 5.0,
    "categories": DEFAULT_CATEGORIES,
    "services": DEFAULT_SERVICES,
    "setup_done": False,
    "show_government": True,
    "builds": [],
}


def load_config():
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except Exception:
        pass
    # Repair missing or emptied lists so the UI never renders blank
    if not cfg.get("categories"):
        cfg["categories"] = DEFAULT_CATEGORIES
    if not cfg.get("services"):
        cfg["services"] = DEFAULT_SERVICES
    if not isinstance(cfg.get("builds"), list):
        cfg["builds"] = []
    return cfg


def save_config(cfg):
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
        return True
    except Exception:
        return False


# ═══════════════════════════════════════════════════════════════════════════
#  PRICING ENGINE  (ports the spreadsheet logic exactly)
# ═══════════════════════════════════════════════════════════════════════════
class Pricing:
    def __init__(self, cfg):
        self.vat = cfg["vat_rate"] / 100.0
        self.price_incl = bool(cfg["price_inclusive"])
        self.cost_incl = bool(cfg["cost_inclusive"])
        self.tax = cfg["income_tax_rate"] / 100.0
        self.bonus = cfg["bonus_pct"] / 100.0
        self.doc = cfg["doc_pct"] / 100.0
        self.warranty = cfg["warranty_pct"] / 100.0
        self.ewt_goods = cfg["ewt_goods"] / 100.0
        self.ewt_services = cfg["ewt_services"] / 100.0
        self.vat_wh = cfg["vat_withholding"] / 100.0

    @property
    def f(self):
        return 1.0 + self.vat

    # ── VAT helpers ───────────────────────────────────────────────────────
    def net_cost(self, cost):
        return cost / self.f if self.cost_incl else cost

    def net_price(self, price):
        return price / self.f if self.price_incl else price

    def gross_price(self, net):
        return net * self.f if self.price_incl else net

    def margin(self, cost, price):
        nc = self.net_cost(cost)
        return None if nc <= 0 else (self.net_price(price) - nc) / nc

    def profit(self, cost, price):
        return self.net_price(price) - self.net_cost(cost)

    # ── Quote builder ─────────────────────────────────────────────────────
    def quote(self, cost, margin, item_type="goods", cost_is_net=False):
        """
        Private:  net = cost x (1 + margin);  net profit = net - cost
        Government: solved backwards so net profit matches the private lane
                    after the bonus, documentation and warranty loadings.

        cost_is_net skips the VAT strip. The Build page already returns a true,
        VAT-exclusive cost; stripping VAT off it again would double-count.
        """
        nc = cost if cost_is_net else self.net_cost(cost)

        priv_net = nc * (1 + margin)
        priv_vat = priv_net * self.vat
        priv_total = priv_net + priv_vat
        target_profit = priv_net - nc

        embedded = self.bonus + self.doc + self.warranty
        gov_net = (nc + target_profit) / (1 - embedded) if embedded < 1 else 0.0
        gov_vat = gov_net * self.vat
        gov_total = gov_net + gov_vat

        bonus_amt = gov_net * self.bonus
        doc_amt = gov_net * self.doc
        warr_amt = gov_net * self.warranty

        ewt_rate = self.ewt_services if item_type == "services" else self.ewt_goods
        ewt_amt = gov_net * ewt_rate
        vatwh_amt = gov_vat * self.vat_wh
        gov_cash = gov_total - ewt_amt - vatwh_amt

        gov_profit = (gov_cash
                      - (gov_vat - vatwh_amt)      # VAT still owed to BIR
                      - nc
                      - (bonus_amt + doc_amt + warr_amt)
                      + ewt_amt)                   # EWT recovered via ITR

        return {
            "net_cost": nc,
            "margin": margin,
            "private": {
                "net": priv_net, "vat": priv_vat, "total": priv_total,
                "profit": target_profit, "cash": priv_total,
            },
            "government": {
                "net": gov_net, "vat": gov_vat, "total": gov_total,
                "bonus": bonus_amt, "doc": doc_amt, "warranty": warr_amt,
                "ewt_rate": ewt_rate, "ewt": ewt_amt, "vat_wh": vatwh_amt,
                "cash": gov_cash, "profit": gov_profit,
            },
            "uplift": (gov_total - priv_total) / priv_total if priv_total else 0.0,
        }

    # ── Supplier comparison ───────────────────────────────────────────────
    def supplier(self, price, vat_inclusive, has_receipt):
        credit = (price - price / self.f) if (vat_inclusive and has_receipt) else 0.0
        net = price - credit
        extra_tax = 0.0 if has_receipt else net * self.tax
        return {
            "price": price, "vat_credit": credit, "net": net,
            "extra_tax": extra_tax, "true_cost": net + extra_tax,
        }


# ═══════════════════════════════════════════════════════════════════════════
#  PRICE API CLIENT
# ═══════════════════════════════════════════════════════════════════════════
def api_call(cfg, action, payload=None, timeout=60):
    url = cfg["api_url"].rstrip("/") + f"?action={action}"
    headers = {"X-API-Key": cfg["api_key"], "User-Agent": f"{APP_NAME}/{APP_VER}"}
    data = None
    if payload is not None:
        payload = dict(payload)
        payload.setdefault("action", action)
        payload.setdefault("api_key", cfg["api_key"])
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            return json.loads(body)
        except json.JSONDecodeError:
            raise RuntimeError(f"Server returned HTTP {e.code}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"Cannot reach the server: {e.reason}")
    except json.JSONDecodeError:
        raise RuntimeError("The server did not return JSON. Check the API URL.")


# ═══════════════════════════════════════════════════════════════════════════
#  APP
# ═══════════════════════════════════════════════════════════════════════════
app = Flask(__name__)

BASE_CSS = """
:root{
  --ink:#12252B; --ink-2:#3D555E; --ink-3:#6B848D;
  --teal:#0F6E6B; --teal-dk:#0A4F4D; --teal-lt:#E3F0EF;
  --indigo:#3730A3; --indigo-lt:#E8E7F7;
  --pos:#15803D; --neg:#B91C1C; --warn:#9A5B0B;
  --panel:#EEF3F4; --line:#D3DEE1; --paper:#fff;
  --sans:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;font-family:var(--sans);color:var(--ink);background:var(--panel);
     font-size:15px;line-height:1.55}
.num{font-variant-numeric:tabular-nums;font-feature-settings:"tnum" 1}
a{color:var(--teal);text-decoration:none}
a:hover{text-decoration:underline}

/* layout */
.shell{display:flex;min-height:100vh}
.side{width:212px;flex:0 0 212px;background:var(--ink);color:#C6D6DA;
      display:flex;flex-direction:column;position:sticky;top:0;height:100vh}
.brand{padding:20px 18px 16px;border-bottom:1px solid rgba(255,255,255,.09)}
.brand b{display:block;color:#fff;font-size:19px;letter-spacing:-.015em;font-weight:650}
.brand span{font-size:11.5px;color:#7E9AA2;letter-spacing:.04em}
.nav{padding:10px 0;flex:1}
.nav a{display:block;padding:9px 18px;color:#C6D6DA;font-size:14.5px;border-left:3px solid transparent}
.nav a:hover{background:rgba(255,255,255,.05);color:#fff;text-decoration:none}
.nav a.on{background:rgba(15,110,107,.24);border-left-color:var(--teal);color:#fff;font-weight:600}
.sidefoot{padding:14px 18px;font-size:11.5px;color:#6E8991;border-top:1px solid rgba(255,255,255,.09)}
.main{flex:1;min-width:0;padding:26px 30px 60px}
.head{margin-bottom:20px}
.head h1{margin:0 0 3px;font-size:25px;letter-spacing:-.02em;font-weight:650}
.head p{margin:0;color:var(--ink-2);font-size:14.5px;max-width:66ch}

/* panels */
.panel{background:var(--paper);border:1px solid var(--line);border-radius:7px;
       padding:20px 22px;margin-bottom:18px}
.panel h2{margin:0 0 14px;font-size:16px;font-weight:640;letter-spacing:-.01em}
.panel h2 small{font-weight:400;color:var(--ink-3);font-size:13px;margin-left:7px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:18px;align-items:stretch}
@media(max-width:900px){.grid2{grid-template-columns:1fr}
  .shell{flex-direction:column}.side{width:100%;height:auto;position:static;flex:none}
  .nav{display:flex;flex-wrap:wrap;padding:4px}
  .nav a{border-left:none;border-bottom:3px solid transparent;padding:9px 13px}
  .nav a.on{border-left:none;border-bottom-color:var(--teal)}
  .main{padding:18px 16px 50px}}

/* forms */
label{display:block;font-size:13px;color:var(--ink-2);margin-bottom:4px}
input[type=text],input[type=number],input[type=password],select{
  width:100%;padding:8px 10px;border:1px solid var(--line);border-radius:5px;
  font:inherit;color:var(--ink);background:#fff}
input:focus,select:focus{outline:2px solid var(--teal);outline-offset:-1px;border-color:var(--teal)}
.field{margin-bottom:13px}
.row{display:flex;gap:12px;flex-wrap:wrap}
.row>.field{flex:1;min-width:130px}
.check{display:flex;align-items:center;gap:8px;font-size:14px;margin-bottom:9px;color:var(--ink)}
.check input{width:16px;height:16px;margin:0;accent-color:var(--teal)}
.btn{display:inline-block;padding:9px 16px;border-radius:5px;border:1px solid var(--teal);
     background:var(--teal);color:#fff;font:inherit;font-weight:560;cursor:pointer}
.btn:hover{background:var(--teal-dk);border-color:var(--teal-dk)}
.btn.ghost{background:#fff;color:var(--teal)}
.btn.ghost:hover{background:var(--teal-lt)}
.btn.plain{background:#fff;color:var(--ink-2);border-color:var(--line)}
.btn.plain:hover{background:var(--panel)}
.btn:disabled{opacity:.45;cursor:not-allowed}
.btn:focus-visible,a:focus-visible,input:focus-visible{outline:2px solid var(--indigo);outline-offset:2px}

/* tables */
table{width:100%;border-collapse:collapse;font-size:14px}
th{text-align:left;font-weight:620;color:var(--ink-2);font-size:12.5px;
   padding:7px 9px;border-bottom:1.5px solid var(--line);white-space:nowrap}
td{padding:7px 9px;border-bottom:1px solid #EAF0F1;vertical-align:middle}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
tbody tr:hover{background:#F7FAFA}
.scroll{overflow-x:auto;-webkit-overflow-scrolling:touch}

/* result readouts */
.lane{border:1px solid var(--line);border-radius:7px;overflow:hidden;background:var(--paper);
      display:flex;flex-direction:column}
.lane-h{padding:11px 16px;font-weight:640;font-size:14.5px;color:#fff}
.lane-h.priv{background:var(--teal)}
.lane-h.gov{background:var(--indigo)}
.lane-b{padding:14px 16px;flex:1;display:flex;flex-direction:column}
.lane-b .kv.tot{margin-top:auto}
.big{font-size:29px;font-weight:660;letter-spacing:-.025em;
     font-variant-numeric:tabular-nums;line-height:1.15}
.big-l{font-size:12.5px;color:var(--ink-3);margin-bottom:1px}
.kv{display:flex;justify-content:space-between;gap:14px;padding:4px 0;font-size:13.5px}
.kv span:last-child{font-variant-numeric:tabular-nums;font-weight:560}
.kv.tot{border-top:1px solid var(--line);margin-top:7px;padding-top:8px;font-weight:640}
.pos{color:var(--pos)}.neg{color:var(--neg)}
.note{font-size:12.5px;color:var(--ink-3);margin-top:9px}
.pill{display:inline-block;padding:2px 8px;border-radius:11px;font-size:11.5px;
      background:var(--teal-lt);color:var(--teal-dk);font-weight:600}
.pill.i{background:var(--indigo-lt);color:var(--indigo)}
.pill.w{background:#FBF0DC;color:var(--warn)}
.msg{padding:11px 14px;border-radius:6px;margin-bottom:15px;font-size:14px}
.msg.ok{background:#E6F4EA;color:#14532D;border:1px solid #A8D8B9}
.msg.err{background:#FDECEC;color:#7F1D1D;border:1px solid #F0B4B4}
.msg.info{background:var(--teal-lt);color:var(--teal-dk);border:1px solid #B6D8D6}
.empty{padding:36px 20px;text-align:center;color:var(--ink-3)}
.empty p{margin:0 0 14px}
.win{background:#E6F4EA !important}
.toolbar{display:flex;gap:10px;flex-wrap:wrap;align-items:flex-end;margin-bottom:14px}
.toolbar .btn{white-space:nowrap}
.toolbar .field{margin-bottom:0}
.edited td{background:#FFF7EC}
.tiny{font-size:12.5px;color:var(--ink-3)}

/* help bubbles */
.help{display:inline-flex;align-items:center;justify-content:center;width:16px;height:16px;
  border-radius:50%;background:var(--panel);color:var(--ink-2);font-size:11px;font-weight:700;
  cursor:help;border:1px solid var(--line);margin-left:5px;vertical-align:middle}
.help:hover{background:var(--teal-lt);color:var(--teal-dk);border-color:var(--teal)}

/* modal */
.veil{position:fixed;inset:0;background:rgba(18,37,43,.55);display:flex;align-items:center;
  justify-content:center;padding:20px;z-index:50}
.modal{background:#fff;border-radius:9px;max-width:640px;width:100%;max-height:86vh;
  display:flex;flex-direction:column;box-shadow:0 18px 44px rgba(18,37,43,.3)}
.modal-h{padding:17px 22px 13px;border-bottom:1px solid var(--line)}
.modal-h h3{margin:0;font-size:17px;font-weight:640}
.modal-h p{margin:5px 0 0;color:var(--ink-2);font-size:13.5px}
.modal-b{padding:14px 22px;overflow:auto;flex:1}
.modal-f{padding:14px 22px;border-top:1px solid var(--line);display:flex;gap:10px;
  justify-content:flex-end;flex-wrap:wrap}

/* setup wizard */
.wrap-narrow{max-width:660px;margin:0 auto}
.step{display:flex;gap:14px;padding:15px 0;border-bottom:1px solid var(--line)}
.step:last-child{border-bottom:none}
.step-n{flex:0 0 26px;height:26px;border-radius:50%;background:var(--teal);color:#fff;
  display:flex;align-items:center;justify-content:center;font-size:13px;font-weight:700}
.step-c{flex:1;min-width:0}
.step-c h3{margin:0 0 3px;font-size:15.5px;font-weight:620}
.step-c p{margin:0 0 10px;color:var(--ink-2);font-size:13.5px}
.choice{border:1.5px solid var(--line);border-radius:7px;padding:12px 14px;margin-bottom:9px;
  cursor:pointer;display:block;background:#fff}
.choice:hover{border-color:var(--teal);background:var(--teal-lt)}
.choice input{margin-right:9px;accent-color:var(--teal)}
.choice b{font-weight:600}
.choice span{display:block;color:var(--ink-3);font-size:12.5px;margin:3px 0 0 25px}
.eg{background:var(--panel);border-radius:6px;padding:11px 13px;margin-top:9px;font-size:13px}
.eg table{font-size:13px}
.eg td{border:none;padding:2px 0}
.ok-tick{color:var(--pos);font-weight:700}
.no-tick{color:var(--ink-3)}
"""

LAYOUT = """
<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{{title}} · {{brand}} {{app_name}}</title>
<style>{{css|safe}}</style></head><body>
<div class="shell">
<aside class="side">
  <div class="brand"><b>{{app_name}}</b><span>{{brand}} pricing desk</span></div>
  <nav class="nav">
    <a href="{{url_for('quote_page')}}"    class="{{'on' if nav=='quote' else ''}}">Quote</a>
    <a href="{{url_for('supplier_page')}}" class="{{'on' if nav=='supplier' else ''}}">Supplier check</a>
    <a href="{{url_for('build_page')}}"    class="{{'on' if nav=='build' else ''}}">Build a set</a>
    <a href="{{url_for('sync_page')}}"     class="{{'on' if nav=='sync' else ''}}">Import price file</a>
    <a href="{{url_for('products_page')}}" class="{{'on' if nav=='products' else ''}}">Products</a>
    <a href="{{url_for('catalog_page')}}"  class="{{'on' if nav=='catalog' else ''}}">Margins &amp; services</a>
    <a href="{{url_for('settings_page')}}" class="{{'on' if nav=='settings' else ''}}">Settings</a>
  </nav>
  <div class="sidefoot">VAT {{cfg.vat_rate}}%<br>
    price {{'incl.' if cfg.price_inclusive else 'excl.'}} ·
    cost {{'incl.' if cfg.cost_inclusive else 'excl.'}}</div>
</aside>
<main class="main">{{content|safe}}</main>
</div>
<script>
/* Every nav link is a real page load, so anything typed or loaded would
   otherwise be thrown away when you switch tabs. PF keeps that work in
   sessionStorage — it survives moving between tabs and is cleared when the
   browser tab is closed. */
window.PF={
  save:function(k,v){try{sessionStorage.setItem('pf_'+k,JSON.stringify(v));}catch(e){}},
  load:function(k,d){try{const r=sessionStorage.getItem('pf_'+k);
    return r?JSON.parse(r):d;}catch(e){return d;}},
  drop:function(k){try{sessionStorage.removeItem('pf_'+k);}catch(e){}},
  ago:function(ts){const s=Math.round((Date.now()-ts)/1000);
    if(s<60)return 'just now';
    const m=Math.round(s/60); if(m<60)return m+' minute'+(m===1?'':'s')+' ago';
    const h=Math.round(m/60); return h+' hour'+(h===1?'':'s')+' ago';}
};
/* Remember plain form fields on a page and put them back on return. */
window.PFform=function(key,ids){
  const restore=PF.load(key,null);
  ids.forEach(id=>{const el=document.getElementById(id)||document.getElementsByName(id)[0];
    if(!el)return;
    if(restore&&id in restore){
      if(el.type==='checkbox')el.checked=!!restore[id]; else el.value=restore[id];
    }
    const ev=(el.tagName==='SELECT'||el.type==='checkbox')?'change':'input';
    el.addEventListener(ev,()=>{
      const cur=PF.load(key,{})||{};
      cur[id]=el.type==='checkbox'?el.checked:el.value;
      PF.save(key,cur);
    });
  });
  return restore;
};
</script>
{{script|safe}}</body></html>
"""


def page(title, nav, content, script=""):
    cfg = load_config()
    return render_template_string(
        LAYOUT, title=title, nav=nav, content=content, script=script,
        css=BASE_CSS, cfg=cfg, app_name=APP_NAME, brand=APP_BRAND)


def peso(v):
    return f"₱{v:,.2f}"



# ═══════════════════════════════════════════════════════════════════════════
#  FIRST-RUN SETUP
# ═══════════════════════════════════════════════════════════════════════════
SETUP_HTML = """
<div class="wrap-narrow">
<div class="head">
  <h1>Set up {{app_name}}</h1>
  <p>Two questions about VAT. They decide whether every profit figure in this app is
     real or overstated, so it is worth getting right.</p>
</div>

{% if err %}<div class="msg err">{{err}}</div>{% endif %}

<form method="post">
<div class="panel">

  <div class="step">
    <div class="step-n">1</div>
    <div class="step-c">
      <h3>Do your selling prices already include VAT?</h3>
      <p>Look at a price tag in your shop. If a customer pays exactly that amount and
         you do not add anything on top, VAT is already inside it.</p>
      <label class="choice"><input type="radio" name="price_inclusive" value="1" checked>
        <b>Yes, the tag price is the final price</b>
        <span>Most Philippine retail shops work this way</span></label>
      <label class="choice"><input type="radio" name="price_inclusive" value="0">
        <b>No, I add 12% when I invoice</b>
        <span>Common when you mostly issue sales invoices to companies</span></label>
    </div>
  </div>

  <div class="step">
    <div class="step-n">2</div>
    <div class="step-c">
      <h3>Do your suppliers charge you VAT?</h3>
      <p>If your supplier is VAT-registered and gives you a VAT invoice, you can claim
         that VAT back. If not, the whole amount is a real cost to you.</p>
      <label class="choice"><input type="radio" name="cost_inclusive" value="1" checked>
        <b>Yes, I buy from VAT-registered suppliers</b>
        <span>You reclaim the 12% as input VAT on your quarterly return</span></label>
      <label class="choice"><input type="radio" name="cost_inclusive" value="0">
        <b>No, my suppliers are not VAT-registered</b>
        <span>Nothing to reclaim, so your real margin is lower than it looks</span></label>
    </div>
  </div>

  <div class="step">
    <div class="step-n">3</div>
    <div class="step-c">
      <h3>Do you sell to government agencies?</h3>
      <p>Agencies withhold tax at source and expect extra paperwork. If you only sell
         retail, this app can hide that whole section.</p>
      <label class="choice"><input type="radio" name="show_government" value="1" checked>
        <b>Yes, show me government pricing</b>
        <span>Adds a second quote lane with withholding worked out</span></label>
      <label class="choice"><input type="radio" name="show_government" value="0">
        <b>No, retail and private customers only</b>
        <span>Keeps the screen to one price</span></label>
    </div>
  </div>

  <div class="step">
    <div class="step-n">4</div>
    <div class="step-c">
      <h3>Connect to your store <span class="tiny">— optional, you can do this later</span></h3>
      <p>Needed only for the Products page, where you edit live prices. The Quote and
         Supplier pages work without it.</p>
      <div class="field"><label for="api_url">Address of price-api.php</label>
        <input type="text" id="api_url" name="api_url" value="{{cfg.api_url}}"></div>
      <div class="field"><label for="api_key">API key</label>
        <input type="password" id="api_key" name="api_key" value="{{cfg.api_key}}"
               placeholder="The key you set inside price-api.php"></div>
    </div>
  </div>

</div>

<p style="margin:0 0 40px">
  <button class="btn" type="submit" name="go" value="1">Save and start</button>
  <button class="btn plain" type="submit" name="skip" value="1">Skip, use the defaults</button>
</p>
</form>
</div>
"""


@app.route("/setup", methods=["GET", "POST"])
def setup_page():
    cfg = load_config()
    err = None
    if request.method == "POST":
        if request.form.get("skip"):
            cfg["setup_done"] = True
            save_config(cfg)
            return redirect(url_for("quote_page"))
        cfg["price_inclusive"] = request.form.get("price_inclusive") == "1"
        cfg["cost_inclusive"] = request.form.get("cost_inclusive") == "1"
        cfg["show_government"] = request.form.get("show_government") == "1"
        cfg["api_url"] = (request.form.get("api_url") or "").strip()
        cfg["api_key"] = (request.form.get("api_key") or "").strip()
        cfg["setup_done"] = True
        if not save_config(cfg):
            err = "Could not write the settings file. Check folder permissions and try again."
        else:
            return redirect(url_for("quote_page"))
    body = render_template_string(SETUP_HTML, cfg=cfg, app_name=APP_NAME, err=err)
    return page("Setup", "setup", body)


# ═══════════════════════════════════════════════════════════════════════════
#  QUOTE
# ═══════════════════════════════════════════════════════════════════════════
QUOTE_HTML = """
<div class="head">
  <h1>Quote</h1>
  <p>Enter what the item cost you. The government price is solved backwards so the
     money you keep is the same in both lanes.</p>
</div>

<div class="panel">
  <div class="row">
    <div class="field" style="flex:2;min-width:220px">
      <label for="cat">Category</label>
      <select id="cat">
        {% for c in cfg.categories %}
        <option value="{{c[2]}}">{{c[0]}} — {{'%.0f'|format(c[2]*100)}}%</option>
        {% endfor %}
        <option value="custom">Custom margin</option>
      </select>
    </div>
    <div class="field"><label for="cost">Item cost</label>
      <input type="number" id="cost" value="{{prefill_cost}}" step="0.01" min="0" inputmode="decimal"></div>
    <div class="field"><label for="margin">Margin %</label>
      <input type="number" id="margin" value="30" step="0.1" min="0" inputmode="decimal"></div>
    <div class="field"><label for="itype">Type</label>
      <select id="itype"><option value="goods">Goods</option>
        <option value="services">Service</option></select></div>
  </div>
  <label class="check" style="margin:2px 0 8px"><input type="checkbox" id="costnet"
    {{'checked' if prefill_net else ''}}> This cost already excludes VAT</label>
  <div class="tiny" id="basis"></div>
</div>

<div id="out"></div>

{% if cfg.show_government %}
<p class="tiny" style="margin:-6px 0 20px">
  Selling retail only? <a href="{{url_for('settings_page')}}">Turn off the government
  lane</a> to keep this screen to one price.</p>
{% endif %}
"""

QUOTE_JS = """
<script>
const $=id=>document.getElementById(id);
const P=v=>'₱'+v.toLocaleString('en-PH',{minimumFractionDigits:2,maximumFractionDigits:2});
let busy=false;

const SHOW_GOV = {{ 'true' if cfg.show_government else 'false' }};

/* A cost handed over from the Build page wins; otherwise put back whatever
   was last typed on this tab. */
const FROM_BUILD = {{ 'true' if from_build else 'false' }};
if(!FROM_BUILD) PFform('quote',['cat','cost','margin','itype','costnet']);
else PF.save('quote',{cat:$('cat').value,cost:$('cost').value,
                      margin:$('margin').value,itype:$('itype').value,
                      costnet:$('costnet').checked});

$('cat').addEventListener('change',e=>{
  if(e.target.value!=='custom'){ $('margin').value=(parseFloat(e.target.value)*100).toFixed(1); }
  calc();
});
// Typing your own margin should not leave a category name showing a different rate.
$('margin').addEventListener('input',()=>{
  const typed=parseFloat($('margin').value);
  const sel=parseFloat($('cat').value);
  if(isNaN(typed)) return;
  if(isNaN(sel) || Math.abs(sel*100-typed)>0.05){ $('cat').value='custom'; }
});
['cost','margin','itype'].forEach(id=>$(id).addEventListener('input',calc));
$('itype').addEventListener('change',calc);
$('costnet').addEventListener('change',calc);
$('cat').addEventListener('change',calc);

function calc(){
  if(busy) return; busy=true;
  fetch('/api/quote',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({cost:parseFloat($('cost').value)||0,
                         margin:(parseFloat($('margin').value)||0)/100,
                         item_type:$('itype').value,
                         cost_is_net:$('costnet').checked})})
  .then(r=>r.json()).then(render).catch(e=>{
    $('out').innerHTML='<div class="msg err">Could not calculate: '+e+'</div>';
  }).finally(()=>{busy=false});
}

const H=(t)=>`<span class="help" title="${t}">?</span>`;

function render(d){
  const p=d.private,g=d.government;
  const cls=v=>v<0?'neg':'pos';
  $('basis').textContent=d.basis;

  const privLane=`
    <div class="lane">
      <div class="lane-h priv">Private customer</div>
      <div class="lane-b">
        <div class="big-l">Charge the customer</div>
        <div class="big">${P(p.total)}</div>
        <div class="kv"><span>Price before VAT
          ${H('The part of the price that is actually yours. The rest is VAT you collect for the BIR.')}</span>
          <span>${P(p.net)}</span></div>
        <div class="kv"><span>VAT you collect and remit</span><span>${P(p.vat)}</span></div>
        <div class="kv"><span>What the item cost you</span><span>${P(d.net_cost)}</span></div>
        <div class="kv tot"><span>You keep</span>
          <span class="${cls(p.profit)}">${P(p.profit)}</span></div>
      </div>
    </div>`;

  const govLane=`
    <div class="lane">
      <div class="lane-h gov">Government agency</div>
      <div class="lane-b">
        <div class="big-l">Bill the agency</div>
        <div class="big">${P(g.total)}</div>
        <div class="kv"><span>Price before VAT</span><span>${P(g.net)}</span></div>
        <div class="kv"><span>VAT you collect and remit</span><span>${P(g.vat)}</span></div>
        <div class="kv"><span>Staff bonus
          ${H('Performance bonus for your team, paid through payroll with a proper record.')}</span>
          <span>${P(g.bonus)}</span></div>
        <div class="kv"><span>Bidding papers</span><span>${P(g.doc)}</span></div>
        <div class="kv"><span>Warranty set-aside
          ${H('Money held back for repairs. If no claim comes in, it stays with you.')}</span>
          <span>${P(g.warranty)}</span></div>
        <div class="kv tot"><span>You keep</span>
          <span class="${cls(g.profit)}">${P(g.profit)}</span></div>
      </div>
    </div>`;

  if(!SHOW_GOV){
    $('out').innerHTML=`<div style="max-width:430px">${privLane}</div>`;
    return;
  }

  $('out').innerHTML=`
  <div class="grid2">${privLane}${govLane}</div>

  <div class="panel">
    <h2>What the agency actually pays you<small>tax is held back at source</small></h2>
    <div class="scroll"><table>
      <tr><td>Invoice total</td><td class="n">${P(g.total)}</td>
          <td class="tiny">What you bill</td></tr>
      <tr><td>Less income tax held back (${(g.ewt_rate*100).toFixed(1)}%)</td>
          <td class="n">−${P(g.ewt)}</td>
          <td class="tiny">You get this back on your annual return. Ask for Form 2307.</td></tr>
      <tr><td>Less VAT held back (${d.vat_wh_rate.toFixed(1)}%)</td>
          <td class="n">−${P(g.vat_wh)}</td>
          <td class="tiny">Reduces your quarterly VAT bill. Ask for Form 2306.</td></tr>
      <tr><td><b>Cash you receive</b></td><td class="n"><b>${P(g.cash)}</b></td>
          <td class="tiny">Both deductions come back to you</td></tr>
    </table></div>
    <p class="note">Government quote sits ${(d.uplift*100).toFixed(1)}% above the private
      quote. That gap covers the extra costs, not extra profit — the money you keep is
      ${P(p.profit)} either way.</p>
  </div>`;
}
calc();
</script>
"""


@app.route("/")
def quote_page():
    cfg = load_config()
    if not cfg.get("setup_done"):
        return redirect(url_for("setup_page"))
    try:
        prefill_cost = float(request.args.get("cost", 1200))
    except (TypeError, ValueError):
        prefill_cost = 1200
    # A cost handed over from the Build page is already VAT-exclusive.
    prefill_net = request.args.get("net") == "1" or not cfg["cost_inclusive"]
    from_build = request.args.get("net") == "1" and "cost" in request.args
    body = render_template_string(QUOTE_HTML, cfg=cfg,
                                  prefill_cost=round(prefill_cost, 2),
                                  prefill_net=prefill_net)
    script = render_template_string(QUOTE_JS, cfg=cfg, from_build=from_build)
    return page("Quote", "quote", body, script)


@app.post("/api/quote")
def api_quote():
    cfg = load_config()
    d = request.get_json(force=True, silent=True) or {}
    try:
        cost = float(d.get("cost") or 0)
        margin = float(d.get("margin") or 0)
    except (TypeError, ValueError):
        return jsonify({"error": "Cost and margin must be numbers."}), 400

    pr = Pricing(cfg)
    cost_is_net = bool(d.get("cost_is_net"))
    out = pr.quote(cost, margin, d.get("item_type", "goods"), cost_is_net)
    out["vat_wh_rate"] = cfg["vat_withholding"]
    basis_cost = ("already VAT-exclusive" if cost_is_net
                  else ("VAT-inclusive" if cfg["cost_inclusive"] else "VAT-exclusive"))
    out["basis"] = (f"VAT {cfg['vat_rate']:g}% · cost treated as {basis_cost} · "
                    f"loadings {cfg['bonus_pct']:g}% bonus, {cfg['doc_pct']:g}% papers, "
                    f"{cfg['warranty_pct']:g}% warranty")
    return jsonify(out)


# ═══════════════════════════════════════════════════════════════════════════
#  SUPPLIER CHECK
# ═══════════════════════════════════════════════════════════════════════════
SUPPLIER_HTML = """
<div class="head">
  <h1>Supplier check</h1>
  <p>The cheapest sticker price is often not the cheapest supplier. Reclaimable VAT and
     a missing receipt both change what the item really costs you.</p>
</div>

<form method="post" class="panel">
  <h2>Quotes you are comparing</h2>
  <div class="scroll"><table>
    <tr><th>Supplier</th><th class="n">Price quoted</th><th>VAT included</th><th>Official receipt</th></tr>
    {% for i in range(3) %}
    <tr>
      <td><input type="text" name="name{{i}}" value="{{ s[i].name }}"></td>
      <td><input type="number" name="price{{i}}" value="{{ s[i].price }}" step="0.01" min="0" inputmode="decimal"></td>
      <td><select name="vat{{i}}">
            <option value="1" {{'selected' if s[i].vat else ''}}>Yes</option>
            <option value="0" {{'' if s[i].vat else 'selected'}}>No</option></select></td>
      <td><select name="rcpt{{i}}">
            <option value="1" {{'selected' if s[i].rcpt else ''}}>Yes</option>
            <option value="0" {{'' if s[i].rcpt else 'selected'}}>No</option></select></td>
    </tr>
    {% endfor %}
  </table></div>
  <p style="margin:15px 0 0"><button class="btn" type="submit">Compare suppliers</button></p>
</form>

{% if res %}
<div class="panel">
  <h2>True cost<small>what each one actually costs you</small></h2>
  <div class="scroll"><table>
    <tr><th>Supplier</th><th class="n">Quoted</th><th class="n">VAT you reclaim</th>
        <th class="n">Net cost</th><th class="n">Extra income tax</th><th class="n">True cost</th></tr>
    {% for r in res %}
    <tr class="{{'win' if loop.index0 == best else ''}}">
      <td>{{r.name}}{% if loop.index0 == best %} <span class="pill">cheapest</span>{% endif %}</td>
      <td class="n">{{r.price_f}}</td><td class="n">{{r.credit_f}}</td>
      <td class="n">{{r.net_f}}</td>
      <td class="n {{'neg' if r.extra_tax > 0 else ''}}">{{r.tax_f}}</td>
      <td class="n"><b>{{r.true_f}}</b></td>
    </tr>
    {% endfor %}
  </table></div>
  <p class="note">A purchase without an official receipt cannot be deducted as an expense,
     so income tax at {{cfg.income_tax_rate}}% is added back to show the real damage.</p>
</div>

<div class="grid2">
  <div class="panel">
    <h2>Verdict</h2>
    <p style="margin:0 0 5px" class="tiny">Cheapest supplier</p>
    <div class="big">{{res[best].name}}</div>
    <div class="kv tot"><span>True cost</span><span>{{res[best].true_f}}</span></div>
    <div class="kv"><span>Saves you</span><span class="pos">{{saving_f}}</span></div>
    <p class="note">Carry {{res[best].true_f}} into the Quote page as your item cost —
       not the price on the invoice.</p>
  </div>
  <div class="panel">
    <h2>Break-even</h2>
    <p style="margin:0 0 5px" class="tiny">A VAT-registered supplier can charge up to</p>
    <div class="big">{{breakeven_f}}</div>
    <p class="note">Measured against {{base_f}} from a non-VAT supplier. Below that
       number the VAT supplier wins, because you reclaim the {{cfg.vat_rate}}% as input
       VAT. Above it, you are paying a real premium.</p>
  </div>
</div>
{% endif %}
"""


SUPPLIER_JS = """
<script>
/* Keep whatever was typed here when you wander off to another tab. */
const ids=[];
for(let i=0;i<3;i++) ids.push('name'+i,'price'+i,'vat'+i,'rcpt'+i);
PFform('supplier', ids);
</script>
"""


@app.route("/supplier", methods=["GET", "POST"])
def supplier_page():
    cfg = load_config()
    pr = Pricing(cfg)

    defaults = [
        {"name": "VAT-registered supplier", "price": 7655.20, "vat": True, "rcpt": True},
        {"name": "Non-VAT, with receipt", "price": 6835.00, "vat": False, "rcpt": True},
        {"name": "Non-VAT, no receipt", "price": 6835.00, "vat": False, "rcpt": False},
    ]
    res = best = saving_f = breakeven_f = base_f = None

    if request.method == "POST":
        rows = []
        for i in range(3):
            try:
                price = float(request.form.get(f"price{i}") or 0)
            except ValueError:
                price = 0.0
            rows.append({
                "name": (request.form.get(f"name{i}") or f"Supplier {i+1}").strip(),
                "price": price,
                "vat": request.form.get(f"vat{i}") == "1",
                "rcpt": request.form.get(f"rcpt{i}") == "1",
            })
        defaults = rows

        res = []
        for r in rows:
            c = pr.supplier(r["price"], r["vat"], r["rcpt"])
            res.append({
                "name": r["name"], "price_f": peso(c["price"]),
                "credit_f": peso(c["vat_credit"]), "net_f": peso(c["net"]),
                "extra_tax": c["extra_tax"], "tax_f": peso(c["extra_tax"]),
                "true_cost": c["true_cost"], "true_f": peso(c["true_cost"]),
            })
        costs = [r["true_cost"] for r in res]
        best = costs.index(min(costs))
        saving_f = peso(max(costs) - min(costs))

        # Break-even measured against the cheapest non-VAT quote
        nonvat = [r["price"] for r in rows if not r["vat"] and r["price"] > 0]
        base = min(nonvat) if nonvat else (rows[1]["price"] or 0)
        base_f = peso(base)
        breakeven_f = peso(base * pr.f)

    body = render_template_string(SUPPLIER_HTML, s=defaults, res=res, best=best,
                                  saving_f=saving_f, breakeven_f=breakeven_f,
                                  base_f=base_f, cfg=cfg)
    return page("Supplier check", "supplier", body, SUPPLIER_JS)



# ═══════════════════════════════════════════════════════════════════════════
#  BUILD — assemble one set from parts bought at different suppliers
# ═══════════════════════════════════════════════════════════════════════════
BUILD_HTML = """
<div class="head">
  <h1>Build a set</h1>
  <p>Assembling from parts bought at different suppliers? Enter each part exactly as it
     was invoiced. Every one is converted to its true cost before they are added up.</p>
</div>

<div class="panel">
  <div class="row" style="align-items:flex-end">
    <div class="field" style="flex:2;min-width:220px"><label for="bname">Name this build</label>
      <input type="text" id="bname" placeholder="e.g. Office Set i5"></div>
    <div class="field" style="min-width:150px"><label for="blabour">Assembly labour</label>
      <input type="number" id="blabour" value="500" step="0.01" min="0" inputmode="decimal"></div>
  </div>
  <div class="scroll"><table id="parts"></table></div>
  <p style="margin:14px 0 0"><button class="btn ghost" id="addpart">Add a part</button></p>
</div>

<div class="grid2">
  <div class="panel">
    <h2>True cost of this set</h2>
    <div id="btotal"></div>
    <p style="margin:15px 0 0">
      <button class="btn" id="btoquote">Use in Quote</button>
      <button class="btn plain" id="bsave">Save build</button></p>
    <div id="bmsg"></div>
  </div>
  <div class="panel" id="savedwrap" style="display:none">
    <h2>Saved builds</h2>
    <div class="scroll"><table id="savedlist"></table></div>
  </div>
</div>
"""

BUILD_JS = """
<script>
const $=i=>document.getElementById(i);
const P=v=>'₱'+(v||0).toLocaleString('en-PH',{minimumFractionDigits:2,maximumFractionDigits:2});
const esc=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

const VATR={{ cfg.vat_rate }}/100, TAXR={{ cfg.income_tax_rate }}/100;
let PARTS={{ parts|safe }};
let SAVED={{ builds|safe }};

/* Switching tabs is a real page load, so hold the working build in the
   session until it is saved or cleared. */
const DRAFT=PF.load('build',null);
if(DRAFT&&Array.isArray(DRAFT.parts)) PARTS=DRAFT.parts;
function stashBuild(){
  PF.save('build',{parts:PARTS,name:$('bname').value,labour:$('blabour').value});
}

function partTrue(pt){
  const price=+pt.p||0;
  const credit=(pt.v&&pt.r)?price-price/(1+VATR):0;
  const net=price-credit;
  const extra=pt.r?0:net*TAXR;
  return {price,credit,net,extra,total:net+extra};
}
function totals(){
  let paid=0,sum=0,credit=0,extra=0;
  PARTS.forEach(pt=>{const c=partTrue(pt);paid+=c.price;sum+=c.total;credit+=c.credit;extra+=c.extra;});
  const lab=parseFloat($('blabour').value)||0;
  return {paid:paid+lab,sum:sum+lab,credit,extra,labour:lab};
}

function draw(){
  let h='<tr><th>Part</th><th class="n">Price</th><th>VAT included</th>'+
        '<th>Official receipt</th><th class="n">True cost</th><th></th></tr>';
  if(!PARTS.length){
    h+='<tr><td colspan="6" class="tiny" style="padding:18px 8px">No parts yet. '+
       'Add the first one below.</td></tr>';
  }
  PARTS.forEach((pt,i)=>{
    const c=partTrue(pt);
    const flag=!pt.r?'<span class="pill w">no receipt</span>'
             :(pt.v?'<span class="pill">VAT back</span>':'');
    h+=`<tr>
      <td><input type="text" style="min-width:170px" value="${esc(pt.n)}" data-i="${i}" data-f="n"></td>
      <td class="n"><input type="number" step="0.01" min="0" style="width:104px;text-align:right"
          value="${pt.p}" data-i="${i}" data-f="p"></td>
      <td><select data-i="${i}" data-f="v"><option value="1"${pt.v?' selected':''}>Yes</option>
          <option value="0"${!pt.v?' selected':''}>No</option></select></td>
      <td><select data-i="${i}" data-f="r"><option value="1"${pt.r?' selected':''}>Yes</option>
          <option value="0"${!pt.r?' selected':''}>No</option></select></td>
      <td class="n"><b>${P(c.total)}</b><br>${flag}</td>
      <td><a href="#" data-del="${i}" class="tiny">Remove</a></td></tr>`;
  });
  $('parts').innerHTML=h;

  $('parts').querySelectorAll('[data-i]').forEach(el=>el.onchange=e=>{
    const i=+e.target.dataset.i,f=e.target.dataset.f;
    if(f==='n')PARTS[i].n=e.target.value;
    else if(f==='p'){const v=parseFloat(e.target.value);PARTS[i].p=(isNaN(v)||v<0)?0:v;}
    else PARTS[i][f]=e.target.value==='1';
    // Redraw after the browser has finished the blur. Replacing the table while
    // the field still holds focus throws in Chromium.
    setTimeout(draw,0);
  });
  $('parts').querySelectorAll('[data-del]').forEach(a=>a.onclick=e=>{
    e.preventDefault();PARTS.splice(+a.dataset.del,1);draw();});

  stashBuild();
  const t=totals(), gap=t.paid-t.sum;
  $('btotal').innerHTML=
    `<div class="kv"><span>Parts and labour, as invoiced</span><span>${P(t.paid)}</span></div>`+
    (t.credit>0?`<div class="kv"><span>Less VAT you reclaim</span>
       <span class="pos">−${P(t.credit)}</span></div>`:'')+
    (t.extra>0?`<div class="kv"><span>Plus tax on parts with no receipt</span>
       <span class="neg">+${P(t.extra)}</span></div>`:'')+
    `<div class="kv tot"><span>True cost</span><span>${P(t.sum)}</span></div>`+
    (Math.abs(gap)>0.005?`<p class="note">Adding up the invoices alone would put this at
      ${P(t.paid)} — ${gap>0?'overstating':'understating'} your cost by ${P(Math.abs(gap))}.</p>`:'');

  drawSaved();
}

function drawSaved(){
  if(!SAVED.length){$('savedwrap').style.display='none';return;}
  $('savedwrap').style.display='';
  let h='<tr><th>Build</th><th class="n">Parts</th><th class="n">True cost</th><th></th></tr>';
  SAVED.forEach((b,i)=>{
    let tot=b.labour||0;
    b.parts.forEach(pt=>{const price=+pt.p||0;
      const credit=(pt.v&&pt.r)?price-price/(1+VATR):0;
      const net=price-credit; tot+=net+(pt.r?0:net*TAXR);});
    h+=`<tr><td>${esc(b.name)}</td><td class="n">${b.parts.length}</td>
      <td class="n"><b>${P(tot)}</b></td>
      <td><a href="#" data-open="${i}" class="tiny">Open</a> ·
          <a href="#" data-rm="${i}" class="tiny">Delete</a></td></tr>`;
  });
  $('savedlist').innerHTML=h;
  $('savedlist').querySelectorAll('[data-open]').forEach(a=>a.onclick=e=>{
    e.preventDefault();const b=SAVED[+a.dataset.open];
    PARTS=b.parts.map(pt=>({n:pt.n,p:pt.p,v:pt.v,r:pt.r}));
    $('bname').value=b.name;$('blabour').value=b.labour||0;draw();window.scrollTo(0,0);});
  $('savedlist').querySelectorAll('[data-rm]').forEach(a=>a.onclick=e=>{
    e.preventDefault();const b=SAVED[+a.dataset.rm];
    if(!confirm(`Delete the saved build “${b.name}”?`))return;
    persist(SAVED.filter((_,j)=>j!==+a.dataset.rm),'Deleted.');});
}

function bmsg(t,k){$('bmsg').innerHTML=t?`<div class="msg ${k}" style="margin:13px 0 0">${t}</div>`:'';
  if(t)setTimeout(()=>{const m=$('bmsg');if(m)m.innerHTML='';},3000);}

function persist(list,okMsg){
  fetch('/api/builds',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({builds:list})}).then(r=>r.json()).then(d=>{
      if(!d.ok){bmsg(d.error||'Could not save.','err');return;}
      SAVED=list;bmsg(okMsg,'ok');draw();
    }).catch(()=>bmsg('Could not save the build.','err'));
}

$('addpart').onclick=()=>{PARTS.push({n:'',p:0,v:true,r:true});draw();};
$('blabour').addEventListener('input',draw);
$('bname').addEventListener('input',stashBuild);
if(DRAFT){ if(DRAFT.name) $('bname').value=DRAFT.name;
           if(DRAFT.labour!==undefined&&DRAFT.labour!=='') $('blabour').value=DRAFT.labour; }

$('bsave').onclick=()=>{
  const name=$('bname').value.trim();
  if(!name){bmsg('Give the build a name first.','err');return;}
  if(!PARTS.length){bmsg('Add at least one part before saving.','err');return;}
  const rec={name,labour:parseFloat($('blabour').value)||0,
             parts:PARTS.map(pt=>({n:pt.n,p:+pt.p||0,v:!!pt.v,r:!!pt.r}))};
  const list=SAVED.slice();
  const i=list.findIndex(b=>b.name.toLowerCase()===name.toLowerCase());
  if(i>=0)list[i]=rec;else list.push(rec);
  persist(list,`Saved “${esc(name)}”.`);
};

$('btoquote').onclick=()=>{
  if(!PARTS.length){bmsg('Add at least one part first.','err');return;}
  const t=totals();
  if(t.sum<=0){bmsg('Give at least one part a price first.','err');return;}
  // The build total is already a true, VAT-exclusive cost, so tell the Quote
  // page not to strip VAT off it a second time.
  window.location='/?cost='+t.sum.toFixed(2)+'&net=1';
};

draw();
</script>
"""


@app.route("/build")
def build_page():
    cfg = load_config()
    if not cfg.get("setup_done"):
        return redirect(url_for("setup_page"))
    starter = [
        {"n": "CPU + Motherboard", "p": 12320, "v": True, "r": True},
        {"n": "RAM 16GB", "p": 2400, "v": False, "r": True},
        {"n": "SSD 1TB", "p": 1800, "v": False, "r": False},
    ]
    body = render_template_string(BUILD_HTML, cfg=cfg)
    script = render_template_string(
        BUILD_JS, cfg=cfg,
        parts=json.dumps(starter),
        builds=json.dumps(cfg.get("builds", [])))
    return page("Build a set", "build", body, script)


@app.post("/api/builds")
def api_builds():
    cfg = load_config()
    d = request.get_json(force=True, silent=True) or {}
    incoming = d.get("builds")
    if not isinstance(incoming, list):
        return jsonify({"ok": False, "error": "Nothing to save."})
    if len(incoming) > 100:
        return jsonify({"ok": False, "error": "That is too many saved builds (max 100)."})

    clean = []
    for b in incoming:
        if not isinstance(b, dict):
            continue
        name = str(b.get("name") or "").strip()[:80]
        if not name:
            continue
        parts = []
        for pt in (b.get("parts") or [])[:60]:
            if not isinstance(pt, dict):
                continue
            try:
                price = max(0.0, float(pt.get("p") or 0))
            except (TypeError, ValueError):
                price = 0.0
            parts.append({"n": str(pt.get("n") or "")[:80], "p": round(price, 2),
                          "v": bool(pt.get("v")), "r": bool(pt.get("r"))})
        if not parts:
            continue
        try:
            labour = max(0.0, float(b.get("labour") or 0))
        except (TypeError, ValueError):
            labour = 0.0
        clean.append({"name": name, "labour": round(labour, 2), "parts": parts})

    cfg["builds"] = clean
    if not save_config(cfg):
        return jsonify({"ok": False, "error": "Could not write the settings file."})
    return jsonify({"ok": True, "count": len(clean)})


# ═══════════════════════════════════════════════════════════════════════════
#  PRODUCTS
# ═══════════════════════════════════════════════════════════════════════════
PRODUCTS_HTML = """
<div class="head">
  <h1>Products</h1>
  <p>Live prices from your store. Edit here, review what changed, then publish.
     Nothing reaches the website until you press Publish.</p>
</div>

{% if not cfg.api_key %}
<div class="panel">
  <div class="empty">
    <p>This page needs a connection to your store before it can show anything.</p>
    <a class="btn" href="{{url_for('settings_page')}}">Connect your store</a>
    <p class="tiny" style="margin-top:14px">You need price-api.php uploaded to your
       server, and the key you set inside it.</p>
  </div>
</div>
{% else %}
<div class="panel">
  <div class="toolbar">
    <button class="btn" id="load">Load from store</button>
    <div class="field" style="flex:1;min-width:170px">
      <label for="q">Search</label>
      <input type="text" id="q" placeholder="Name or SKU" disabled></div>
    <div class="field" style="min-width:180px">
      <label for="fcat">Category</label>
      <select id="fcat" disabled><option>All</option></select></div>
    <div class="field" style="min-width:135px">
      <label for="bulkcat">Set margin</label>
      <select id="bulkcat" disabled><option value="">Choose a rate…</option>
        {% for c in cfg.categories %}<option value="{{c[2]}}">{{c[0]}} — {{'%.0f'|format(c[2]*100)}}%</option>{% endfor %}
      </select></div>
    <button class="btn ghost" id="applybulk" disabled>Preview new prices</button>
  </div>
  <div id="msg"></div>
  <div id="tablewrap"><div class="empty">
    <p>Nothing loaded yet. Pull your current prices to get started.</p></div></div>
</div>
{% endif %}

<div class="panel" id="pending" style="display:none">
  <h2>Pending changes<small id="pcount"></small></h2>
  <div class="scroll"><table id="ptable"></table></div>
  <p style="margin:15px 0 0">
    <button class="btn" id="publish">Publish to website</button>
    <button class="btn plain" id="discard">Discard changes</button></p>
</div>
"""

PRODUCTS_JS = """
<script>
const $=i=>document.getElementById(i);
const P=v=>'₱'+v.toLocaleString('en-PH',{minimumFractionDigits:2,maximumFractionDigits:2});
let ORIG={}, EDITS={}, ORDER=[], VAT={};
const HAS_TOOLBAR = !!document.getElementById('load');

/* Moving between tabs is a real page load, so hold the loaded catalogue and
   any unpublished edits in the session until they are published or discarded. */
function stash(){
  if(!ORDER.length) return;
  PF.save('products',{orig:ORIG,edits:EDITS,order:ORDER,vat:VAT,ts:Date.now()});
}

function enableControls(){
  ['q','fcat','bulkcat','applybulk'].forEach(i=>{if($(i))$(i).disabled=false;});
}

function fillCategoryFilter(){
  const cats=[...new Set(ORDER.map(p=>ORIG[p].category||'Uncategorised'))].sort();
  $('fcat').innerHTML='<option>All</option>'+cats.map(c=>`<option>${c}</option>`).join('');
}

function restoreProducts(){
  const st=PF.load('products',null);
  if(!st||!st.order||!st.order.length) return false;
  ORIG=st.orig; EDITS=st.edits||{}; ORDER=st.order; VAT=st.vat;
  fillCategoryFilter(); enableControls();
  const drafts=Object.keys(EDITS).length;
  msg(`${ORDER.length} products from earlier, loaded ${PF.ago(st.ts)}.`+
      (drafts?` ${drafts} unpublished change${drafts===1?'':'s'} still waiting.`:'')+
      ` Reload from the store for the latest prices.`,'info');
  draw();
  return true;
}

function msg(t,k){$('msg').innerHTML=t?`<div class="msg ${k}">${t}</div>`:'';}
function netCost(c){return VAT.cost_incl? c/VAT.f : c;}
function netPrice(p){return VAT.price_incl? p/VAT.f : p;}
function grossPrice(n){return VAT.price_incl? n*VAT.f : n;}
function cur(pid,f){return (EDITS[pid]&&f in EDITS[pid])?EDITS[pid][f]:ORIG[pid][f];}
function edited(pid){return !!EDITS[pid];}

function setEdit(pid,f,v){
  if(Math.abs(v-ORIG[pid][f])<0.005){ if(EDITS[pid]){delete EDITS[pid][f];
      if(!Object.keys(EDITS[pid]).length) delete EDITS[pid];} }
  else { EDITS[pid]=EDITS[pid]||{}; EDITS[pid][f]=v; }
}

function load(){
  msg('Loading products…','info');
  fetch('/api/products').then(r=>r.json()).then(d=>{
    if(!d.ok){ msg(d.error||'Could not load products.','err'); return; }
    ORIG={}; EDITS={}; ORDER=[]; VAT=d.vat;
    d.products.forEach(p=>{ORIG[p.pid]={price:p.price,cost:p.cost,stock:p.stock,
      name:p.name,category:p.category,sku:p.sku}; ORDER.push(p.pid);});
    fillCategoryFilter(); enableControls(); stash();
    msg(`Loaded ${ORDER.length} products. Edit any cost, price or stock below.`,'ok');
    draw();
  }).catch(e=>msg('Could not reach the store: '+e,'err'));
}

function shown(){
  const q=$('q').value.trim().toLowerCase(), c=$('fcat').value;
  return ORDER.filter(pid=>{const p=ORIG[pid];
    if(c!=='All'&&(p.category||'Uncategorised')!==c) return false;
    if(q&&!(p.name||'').toLowerCase().includes(q)&&!(p.sku||'').toLowerCase().includes(q)) return false;
    return true;});
}

function draw(){
  if(!ORDER.length){drawPending();return;}
  const list=shown();
  let h=`<div class="scroll"><table><tr><th>Product</th><th>Category</th>
    <th class="n">Cost</th><th class="n">Price</th><th class="n">Net price</th>
    <th class="n">Profit</th><th class="n">Margin</th><th class="n">Stock</th></tr>`;
  list.forEach(pid=>{
    const p=ORIG[pid], c=cur(pid,'cost'), pr=cur(pid,'price'), st=cur(pid,'stock');
    const nc=netCost(c), np=netPrice(pr), prof=np-nc;
    const m=nc>0?((np-nc)/nc*100).toFixed(1)+'%':'—';
    h+=`<tr class="${edited(pid)?'edited':''}">
      <td>${p.name}</td><td class="tiny">${p.category||''}</td>
      <td class="n"><input type="number" step="0.01" min="0" style="width:96px" value="${c}"
          data-pid="${pid}" data-f="cost"></td>
      <td class="n"><input type="number" step="0.01" min="0" style="width:96px" value="${pr}"
          data-pid="${pid}" data-f="price"></td>
      <td class="n">${P(np)}</td>
      <td class="n ${prof<0?'neg':'pos'}">${P(prof)}</td>
      <td class="n">${m}</td>
      <td class="n"><input type="number" step="1" style="width:64px" value="${st}"
          data-pid="${pid}" data-f="stock"></td></tr>`;
  });
  h+=`</table></div><p class="tiny" style="margin-top:10px">Showing ${list.length}
      of ${ORDER.length} products.</p>`;
  $('tablewrap').innerHTML=h;
  $('tablewrap').querySelectorAll('input').forEach(el=>{
    el.addEventListener('change',e=>{
      const v=parseFloat(e.target.value); if(isNaN(v)||v<0){e.target.value=cur(e.target.dataset.pid,e.target.dataset.f);return;}
      setEdit(e.target.dataset.pid,e.target.dataset.f,e.target.dataset.f==='stock'?Math.round(v):v);
      stash(); setTimeout(()=>{draw();drawPending();},0);});
  });
  drawPending();
}

function drawPending(){
  const pids=Object.keys(EDITS);
  if(!pids.length){$('pending').style.display='none';return;}
  $('pending').style.display='';
  $('pcount').textContent=`${pids.length} product${pids.length>1?'s':''}`;
  let h=`<tr><th>Product</th><th>Field</th><th class="n">Was</th><th class="n">Now</th>
         <th class="n">New margin</th></tr>`;
  pids.forEach(pid=>{Object.keys(EDITS[pid]).forEach(f=>{
    const o=ORIG[pid][f], n=EDITS[pid][f];
    const nc=netCost(cur(pid,'cost')), np=netPrice(cur(pid,'price'));
    const m=nc>0?((np-nc)/nc*100).toFixed(1)+'%':'—';
    h+=`<tr><td>${ORIG[pid].name}</td><td>${f}</td>
        <td class="n">${f==='stock'?o:P(o)}</td>
        <td class="n">${f==='stock'?n:P(n)}</td>
        <td class="n">${f==='price'?m:''}</td></tr>`;});});
  $('ptable').innerHTML=h;
}

// Bulk pricing always previews first. Changing hundreds of prices on one
// click, with no chance to look, is not something this app should allow.
function planBulk(v){
  const plan=[]; let skipped=0;
  shown().forEach(pid=>{
    const c=cur(pid,'cost'); if(c<=0){skipped++;return;}
    const np=Math.round(grossPrice(netCost(c)*(1+v)));
    const old=cur(pid,'price');
    if(Math.abs(np-old)>=0.005) plan.push({pid,old,now:np});
  });
  return {plan,skipped};
}

function closeModal(){const m=$('veil'); if(m) m.remove();}

if($('applybulk')) $('applybulk').onclick=()=>{
  const v=parseFloat($('bulkcat').value);
  if(isNaN(v)){msg('Pick a margin rate first, then preview.','err');return;}
  const {plan,skipped}=planBulk(v);
  const scope=$('fcat').value==='All'&&!$('q').value.trim()
      ? 'every product in your store' : 'the products you have filtered to';

  if(!plan.length){
    msg(`Nothing to change — ${scope} already sits at a ${(v*100).toFixed(1)}% margin.`+
        (skipped?` ${skipped} skipped, no cost recorded.`:''),'info');
    return;
  }

  let rows='';
  plan.slice(0,10).forEach(r=>{
    rows+=`<tr><td>${ORIG[r.pid].name}</td><td class="n">${P(r.old)}</td>
           <td class="n"><b>${P(r.now)}</b></td>
           <td class="n ${r.now>=r.old?'pos':'neg'}">${r.now>=r.old?'+':''}${P(r.now-r.old)}</td></tr>`;
  });
  const more=plan.length>10?`<p class="tiny" style="margin:10px 0 0">…and ${plan.length-10}
      more not shown here.</p>`:'';
  const warn=($('fcat').value==='All'&&!$('q').value.trim()&&plan.length>50)
    ? `<div class="msg err" style="margin:0 0 12px">This covers ${scope}. Filter by
       category first if you only meant to reprice part of it.</div>` : '';

  document.body.insertAdjacentHTML('beforeend',`
  <div class="veil" id="veil">
    <div class="modal" role="dialog" aria-modal="true" aria-labelledby="bulkh">
      <div class="modal-h">
        <h3 id="bulkh">Change ${plan.length} price${plan.length===1?'':'s'}?</h3>
        <p>Setting a ${(v*100).toFixed(1)}% margin across ${scope}.
           ${skipped?`${skipped} skipped because no cost is recorded.`:''}</p>
      </div>
      <div class="modal-b">
        ${warn}
        <table><tr><th>Product</th><th class="n">Now</th><th class="n">Becomes</th>
        <th class="n">Change</th></tr>${rows}</table>${more}
      </div>
      <div class="modal-f">
        <button class="btn plain" id="bcancel">Cancel</button>
        <button class="btn" id="bok">Apply ${plan.length} change${plan.length===1?'':'s'}</button>
      </div>
    </div></div>`);

  $('bcancel').onclick=closeModal;
  $('veil').onclick=e=>{if(e.target.id==='veil')closeModal();};
  document.addEventListener('keydown',function esc(e){
    if(e.key==='Escape'){closeModal();document.removeEventListener('keydown',esc);}});
  $('bok').onclick=()=>{
    plan.forEach(r=>setEdit(r.pid,'price',r.now));
    stash(); closeModal();
    msg(`Changed ${plan.length} price${plan.length===1?'':'s'}. Review them below,
         then publish when you are happy.`,'ok');
    draw();
  };
  $('bok').focus();
};

$('publish').onclick=()=>{
  const ups=Object.keys(EDITS).map(pid=>{
    const o={pid}; Object.keys(EDITS[pid]).forEach(f=>o[f]=EDITS[pid][f]); return o;});
  if(!ups.length) return;
  if(!confirm(`Publish ${ups.length} product change(s) to the live website?`)) return;
  $('publish').disabled=true; msg('Publishing…','info');
  fetch('/api/publish',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({updates:ups})}).then(r=>r.json()).then(d=>{
    $('publish').disabled=false;
    if(!d.ok){msg(d.error||'Publish failed. Your changes are still here.','err');return;}
    Object.keys(EDITS).forEach(pid=>Object.keys(EDITS[pid]).forEach(
      f=>ORIG[pid][f]=EDITS[pid][f]));
    EDITS={}; stash();
    let m=`Published ${d.applied} change${d.applied===1?'':'s'}.`;
    if(d.backup) m+=` Backup saved as ${d.backup}.`;
    if(d.not_found&&d.not_found.length) m+=` ${d.not_found.length} product(s) not found on the server.`;
    msg(m,'ok'); draw();
  }).catch(e=>{$('publish').disabled=false;msg('Publish failed: '+e,'err');});
};

$('discard').onclick=()=>{
  const n=Object.keys(EDITS).length;
  if(confirm(`Throw away ${n} unpublished change${n===1?'':'s'}? Your live prices are not affected.`)){
    EDITS={};stash();draw();}
};
if(HAS_TOOLBAR){
  $('load').onclick=load;
  $('q').addEventListener('input',draw);
  $('fcat').addEventListener('change',draw);
  restoreProducts();
}
</script>
"""


@app.route("/products")
def products_page():
    cfg = load_config()
    body = render_template_string(PRODUCTS_HTML, cfg=cfg)
    return page("Products", "products", body, PRODUCTS_JS)


@app.get("/api/products")
def api_products():
    cfg = load_config()
    if not cfg.get("api_url") or not cfg.get("api_key"):
        return jsonify({"ok": False,
                        "error": "Add your API URL and key in Settings first."})
    try:
        r = api_call(cfg, "fetch")
    except RuntimeError as e:
        return jsonify({"ok": False, "error": str(e)})
    if not r.get("ok"):
        return jsonify({"ok": False, "error": r.get("error", "The store refused the request.")})

    pr = Pricing(cfg)
    return jsonify({
        "ok": True,
        "products": r.get("products", []),
        "vat": {"f": pr.f, "cost_incl": pr.cost_incl, "price_incl": pr.price_incl},
    })


@app.post("/api/publish")
def api_publish():
    cfg = load_config()
    d = request.get_json(force=True, silent=True) or {}
    updates = d.get("updates") or []
    if not updates:
        return jsonify({"ok": False, "error": "There is nothing to publish."})
    try:
        r = api_call(cfg, "update", {"updates": updates}, timeout=90)
    except RuntimeError as e:
        return jsonify({"ok": False, "error": str(e)})
    return jsonify(r)


# ═══════════════════════════════════════════════════════════════════════════
#  CATALOG
# ═══════════════════════════════════════════════════════════════════════════
CATALOG_HTML = """
<div class="head">
  <h1>Margins &amp; services</h1>
  <p>The rates behind every quote. Change them here and the Quote and Products pages
     follow.</p>
</div>

{% if saved %}<div class="msg ok">Rates saved.</div>{% endif %}

<form method="post">
<div class="panel">
  <h2>Category margins<small>applied on a VAT-exclusive basis</small></h2>
  <div class="scroll"><table>
    <tr><th>Category</th><th class="n">Low</th><th class="n">Use this</th>
        <th class="n">High</th><th>Why</th></tr>
    {% for c in cfg.categories %}
    <tr>
      <td>{{c[0]}}</td>
      <td class="n tiny">{{'%.0f'|format(c[1]*100)}}%</td>
      <td class="n"><input type="number" name="m{{loop.index0}}" step="0.1" min="0"
          style="width:80px" value="{{'%.1f'|format(c[2]*100)}}"></td>
      <td class="n tiny">{{'%.0f'|format(c[3]*100)}}%</td>
      <td class="tiny">{{c[4]}}</td>
    </tr>
    {% endfor %}
  </table></div>
</div>

<div class="panel">
  <h2>Service rates<small>charged as a flat fee, not cost plus margin</small></h2>
  <div class="scroll"><table>
    <tr><th>Service</th><th class="n">From</th><th class="n">To</th><th>Notes</th></tr>
    {% for s in cfg.services %}
    <tr>
      <td>{{s[0]}}</td>
      <td class="n"><input type="number" name="slo{{loop.index0}}" step="1" min="0"
          style="width:88px" value="{{s[1]}}"></td>
      <td class="n"><input type="number" name="shi{{loop.index0}}" step="1" min="0"
          style="width:88px" value="{{s[2]}}"></td>
      <td class="tiny">{{s[3]}}</td>
    </tr>
    {% endfor %}
  </table></div>
  <p style="margin:15px 0 0"><button class="btn" type="submit">Save rates</button></p>
</div>
</form>
"""


@app.route("/catalog", methods=["GET", "POST"])
def catalog_page():
    cfg = load_config()
    saved = False
    if request.method == "POST":
        for i, c in enumerate(cfg["categories"]):
            try:
                c[2] = max(0.0, float(request.form.get(f"m{i}", c[2] * 100)) / 100.0)
            except ValueError:
                pass
        for i, s in enumerate(cfg["services"]):
            try:
                s[1] = max(0.0, float(request.form.get(f"slo{i}", s[1])))
                s[2] = max(0.0, float(request.form.get(f"shi{i}", s[2])))
            except ValueError:
                pass
        save_config(cfg)
        saved = True
    body = render_template_string(CATALOG_HTML, cfg=cfg, saved=saved)
    return page("Margins & services", "catalog", body)


# ═══════════════════════════════════════════════════════════════════════════
#  SETTINGS
# ═══════════════════════════════════════════════════════════════════════════
SETTINGS_HTML = """
<div class="head">
  <h1>Settings</h1>
  <p>How this connects to your store, and how VAT is treated in every calculation.</p>
</div>

{% if saved %}<div class="msg ok">Settings saved.</div>{% endif %}
{% if test %}<div class="msg {{'ok' if test_ok else 'err'}}">{{test}}</div>{% endif %}

<div class="panel">
  <h2>Where you stand</h2>
  <table>
    <tr><td style="width:26px">{% if cfg.api_key %}<span class="ok-tick">✓</span>{% else %}<span class="no-tick">○</span>{% endif %}</td>
        <td>Store connected</td>
        <td class="tiny">{% if cfg.api_key %}Products page is ready to use{% else %}Add your address and key below{% endif %}</td></tr>
    <tr><td>{% if cfg.setup_done %}<span class="ok-tick">✓</span>{% else %}<span class="no-tick">○</span>{% endif %}</td>
        <td>VAT treatment set</td>
        <td class="tiny">Prices {{'include' if cfg.price_inclusive else 'exclude'}} VAT ·
            costs {{'include' if cfg.cost_inclusive else 'exclude'}} VAT</td></tr>
    <tr><td>{% if cfg.show_government %}<span class="ok-tick">✓</span>{% else %}<span class="no-tick">○</span>{% endif %}</td>
        <td>Government pricing</td>
        <td class="tiny">{{'Shown on the Quote page' if cfg.show_government else 'Hidden — retail only'}}</td></tr>
  </table>
  <p style="margin:14px 0 0"><a class="btn plain" href="{{url_for('setup_page')}}">Run setup again</a></p>
</div>

<form method="post">
<div class="panel">
  <h2>Store connection</h2>
  <div class="field"><label for="api_url">API address</label>
    <input type="text" id="api_url" name="api_url" value="{{cfg.api_url}}"></div>
  <div class="field"><label for="api_key">API key</label>
    <input type="password" id="api_key" name="api_key" value="{{cfg.api_key}}"
           placeholder="The key you set in price-api.php"></div>
  <button class="btn ghost" type="submit" name="test" value="1">Test connection</button>
</div>

<div class="panel">
  <h2>VAT treatment<small>this decides whether your profit figures are real</small></h2>
  <div class="row">
    <div class="field" style="max-width:150px"><label for="vat_rate">VAT rate %</label>
      <input type="number" id="vat_rate" name="vat_rate" step="0.1" min="0" max="100"
             value="{{cfg.vat_rate}}"></div>
    <div class="field" style="max-width:190px"><label for="income_tax_rate">Income tax rate %</label>
      <input type="number" id="income_tax_rate" name="income_tax_rate" step="0.1" min="0" max="100"
             value="{{cfg.income_tax_rate}}"></div>
  </div>
  <label class="check"><input type="checkbox" name="price_inclusive"
    {{'checked' if cfg.price_inclusive else ''}}> My selling prices already include VAT</label>
  <label class="check"><input type="checkbox" name="cost_inclusive"
    {{'checked' if cfg.cost_inclusive else ''}}> My suppliers charge me VAT</label>
  <label class="check"><input type="checkbox" name="show_government"
    {{'checked' if cfg.show_government else ''}}> Show government pricing on the Quote page</label>
  <p class="note">Untick the supplier box if you buy from sellers who are not
     VAT-registered. You cannot reclaim input VAT on those purchases, so your real margin
     is lower than the numbers suggest — on a ₱8,990 sale against a ₱6,835 cost, the
     difference is a 31.5% margin versus 17.4%.</p>
</div>

<div class="panel">
  <h2>Government loadings<small>extra costs built into an agency quote</small></h2>
  <div class="row">
    <div class="field"><label for="bonus_pct">Staff bonus %</label>
      <input type="number" id="bonus_pct" name="bonus_pct" step="0.1" min="0" value="{{cfg.bonus_pct}}"></div>
    <div class="field"><label for="doc_pct">Bidding papers %</label>
      <input type="number" id="doc_pct" name="doc_pct" step="0.1" min="0" value="{{cfg.doc_pct}}"></div>
    <div class="field"><label for="warranty_pct">Warranty set-aside %</label>
      <input type="number" id="warranty_pct" name="warranty_pct" step="0.1" min="0" value="{{cfg.warranty_pct}}"></div>
  </div>
  <div class="row">
    <div class="field"><label for="ewt_goods">Withholding on goods %</label>
      <input type="number" id="ewt_goods" name="ewt_goods" step="0.1" min="0" value="{{cfg.ewt_goods}}"></div>
    <div class="field"><label for="ewt_services">Withholding on services %</label>
      <input type="number" id="ewt_services" name="ewt_services" step="0.1" min="0" value="{{cfg.ewt_services}}"></div>
    <div class="field"><label for="vat_withholding">VAT withheld by agency %</label>
      <input type="number" id="vat_withholding" name="vat_withholding" step="0.1" min="0" value="{{cfg.vat_withholding}}"></div>
  </div>
  <p style="margin:15px 0 0"><button class="btn" type="submit">Save settings</button></p>
  <p class="note">Both withholdings come back to you: the expanded withholding tax as a
     credit on your annual return, the VAT withheld against your quarterly VAT return.
     This is a planning tool, not tax advice — confirm the treatment for your own
     transactions with your accountant.</p>
</div>
</form>
"""

NUM_FIELDS = ["vat_rate", "income_tax_rate", "bonus_pct", "doc_pct", "warranty_pct",
              "ewt_goods", "ewt_services", "vat_withholding"]


@app.route("/settings", methods=["GET", "POST"])
def settings_page():
    cfg = load_config()
    saved = False
    test = None
    test_ok = False

    if request.method == "POST":
        cfg["api_url"] = (request.form.get("api_url") or "").strip()
        cfg["api_key"] = (request.form.get("api_key") or "").strip()
        for f in NUM_FIELDS:
            try:
                cfg[f] = float(request.form.get(f, cfg[f]))
            except (TypeError, ValueError):
                pass
        cfg["price_inclusive"] = request.form.get("price_inclusive") == "on"
        cfg["cost_inclusive"] = request.form.get("cost_inclusive") == "on"
        cfg["show_government"] = request.form.get("show_government") == "on"
        save_config(cfg)
        saved = True

        if request.form.get("test"):
            saved = False
            if not cfg["api_url"] or not cfg["api_key"]:
                test = "Enter both the API address and the key, then test again."
            else:
                try:
                    r = api_call(cfg, "ping", timeout=15)
                    if r.get("ok"):
                        test_ok = True
                        state = ("writable" if r.get("writable")
                                 else "NOT writable — fix the file permissions")
                        test = ("Connected. products.json is "
                                + str(r.get("products_file")) + " and " + state + ".")
                    else:
                        test = r.get("error", "The store refused the connection.")
                except RuntimeError as e:
                    test = str(e)

    body = render_template_string(SETTINGS_HTML, cfg=cfg, saved=saved,
                                  test=test, test_ok=test_ok)
    return page("Settings", "settings", body)


# ═══════════════════════════════════════════════════════════════════════════
