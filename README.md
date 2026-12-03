# infinitypc-pricesync

Drop a supplier price file (PDF or Excel), review the markup, push to the
Infinity PC store (aeoph.com/infinitypc). Runs on your PC only (127.0.0.1:5057).

## Flow
1. Pick the supplier, choose the file (native file picker), **Read file**.
2. Set markup (% on cost or fixed peso, round up to 1/5/10), **Apply to all rows**.
3. Review and edit prices / untick rows, **Push to website**.

The push calls the existing `?ipc_import=1` endpoint of `admin-inventory.php`
(repo `aeoph-fb`) with the `X-Import-Key` header. Existing products (matched by
SKU, then name) get new price and cost only; unknown models are added with stock 0.

## Rules built in
- Vizmin columns are never read.
- Cost = Dealer Price. Rows without a model or with cost <= 0 are dropped; duplicate models keep the first.
- Push is blocked (with a confirm) for zero price or price below cost; flags show above-SRP rows.
- Import key lives in `data/settings.json` (git-ignored, never sent back to the browser); push URL must be https.
- Hidden super-admin panel: **Ctrl+Shift+Alt+S** (self-test, audit log).

## Not supported yet
Grid/matrix pricelists (e.g. IIDC CPU+Motherboard bundles) and scanned image PDFs.

## Run (Windows)
Double-click **start.bat**. First run creates a private `.venv`, installs the
packages, and opens the app; later runs start immediately. Packages are only
reinstalled when `requirements.txt` changes. Other Python apps are never touched.

Developers: `pip install -r requirements-dev.txt` then `python -m pytest`.
