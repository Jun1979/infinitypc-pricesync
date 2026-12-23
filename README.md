# infinitypc-pricesync

One local app for the Infinity PC pricing desk (PriceFlow) plus the supplier
price-file importer (PriceSync). Runs on your PC only, at http://127.0.0.1:5057.

Start it: double-click **start.bat** (first run builds a private `.venv`, installs
packages, opens the browser).

## Pages (sidebar)
Quote, Supplier check, Build a set, **Import price file**, Products, Margins &
services, Settings. The first time, PriceFlow shows its VAT setup wizard.

## Procedure: supplier price file to website
1. **Settings** (PriceFlow): confirm VAT rate and whether your costs and selling prices include VAT. The margin math follows this.
2. **Import price file > Website settings**: paste the import key once, press Save (the push URL is already filled in).
3. Choose the **Supplier**, choose the price file (PDF or Excel), press **Read file**.
   Wrong or empty result? Press **Edit supplier mapping** and fix the header names.
4. Set the margin: pick a category rate or type your own, choose rounding, **Apply to all rows**.
5. Review. Untick rows you do not want, edit any price by hand. Flags show above-SRP and below-cost rows.
6. **First time with a new supplier:** press **Untick all**, tick one or two rows, push, and check them in the admin page. Then push the rest.
7. **Push to website.** Matching products (SKU, then name) get new price and cost only; unknown models are added with stock 0. aeoph.com/infinitypc/ shows them after the normal sync.

## PDF layouts
1. Ordinary pricelist (header words on one line: Model, Dealer Price): columns by position.
2. Price grid (quantity tiers like 20/15/10/5/1 UNITS, pictures, wrapped names): the price line anchors each row.
   Pick the tier by editing the supplier's price header in **Edit supplier mapping** (e.g. `1 units` or `5 units`).
Rows with a blank price are skipped. Scanned image PDFs are not readable.

## VAT on margins
Each supplier can be marked VAT-registered or non-VAT in its mapping (default: follow Settings).

## Rules built in
- Vizmin columns are never read. Cost = Dealer Price.
- Rows without a model or with cost <= 0 are dropped; duplicate models keep the first.
- Push asks for confirmation if any price is zero or below cost. "Below cost" counts VAT: a Dealer Price without VAT
  sold at a VAT-inclusive price must reach cost + VAT. The review table shows the break-even price.
- All warnings are shown in one question, so "Push anyway" never hides a second problem.
- The import key lives in `data/settings.json` (git-ignored), is never sent back to the browser, and push URL must be https.
- Whole app: only answers to 127.0.0.1/localhost, and refuses cross-site POSTs (protects Publish and Settings too).
- Hidden super-admin on the Import page: **Ctrl+Shift+Alt+S** (self-test, audit log).

## Files
- `pricesync/priceflow.py` your PriceFlow v1.0 (settings in `~/.bynai_priceflow.json`), unchanged except the sidebar link and the removed standalone launcher
- `pricesync/app.py`, `parsers.py`, `pricing.py`, `pusher.py`, `store.py`, `syncpage.py` the importer
- `data/` local SQLite (suppliers, staging, audit log), git-ignored

## Not supported yet
Grid/matrix pricelists (e.g. IIDC CPU+Motherboard bundles) and scanned image PDFs.

Developers: `pip install -r requirements-dev.txt` then `python -m pytest`.

## Auto-fill of new products
For Excel files the app also reads the extra columns as **specs** (e.g. `Lens (mm)` + `2.8` -> `Lens: 2.8 mm`), builds
**tags** (brand, category, model family, keywords like AcuSense/PoE/4K), extracts the **pictures** embedded in the sheet
(matched to the item row by position) and sends the short **description**. New products get the availability chosen in
Website settings (default *Order Basis*, so they show in the shop at 0 stock). Existing products are never overwritten:
description, tags and spec lines are only filled where empty, and a picture is only added when there is none.
Pictures are uploaded in small batches after the prices are saved. Needs the updated `admin-inventory.php` on the server.


## Backup to Google Drive / moving to another PC
PriceSync keeps its data (suppliers, mappings, website settings incl. the import key) in the local `data` folder.
Install Google Drive for desktop (Mirror files), open **Import price file > Backup / Restore**, press **Browse** and pick a folder
inside Google Drive. The app copies your data there every hour (`pricesync-latest.zip` + one daily copy in `history`, last 14 kept).
On another PC choose the same folder and press **Restore**. A PC never overwrites a newer backup made by another PC on its own.
Use one PC at a time and do not share that folder (it holds the import key).

## Money safety
Prices and markups that are NaN, Infinity or below -100% are refused or flagged (never uploaded), and the upload payload is re-checked before it is sent. Tests: `tests/test_core.py`.

## Price-jump guard
After each successful push the app remembers the price it sent for every model. On the next import, any price that
moved by 30% or more (up or down) from that remembered price is flagged "changed +X% (was Y)" in the review table, and
**Push to website** asks for a second confirmation listing those models. This catches a supplier typo (500 read as 5,000)
or a wrong margin before it goes live. Change the limit in the hidden super-admin (**Ctrl+Shift+Alt+S**, 0 switches the guard off).
Items never pushed before are not compared.

## Past pushes / Undo
Every accepted push is saved on this PC (last 30: model, cost, price). **Past pushes / Undo > Load old prices** puts the
prices from before that push back in the review table; the website changes only when you press **Push to website**.
Only items pushed at least twice since this version can be undone, and new products added by a push are not removed.
If a large push stops part way, the app says how many items are already live and remembers only those.
