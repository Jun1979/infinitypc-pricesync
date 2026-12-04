"""Backup of PriceSync's own data to a folder (e.g. the Google Drive for desktop folder) and restore on another PC.

What is saved: pricesync.db (suppliers, mappings), settings.json (push URL + import key), the PriceFlow settings file.
Not saved: extracted pictures (re-created when a price file is read again).
Safety: a PC never overwrites a newer backup that came from ANOTHER PC by itself - restore it first or confirm.
"""
from __future__ import annotations

import io
import json
import os
import re
import socket
import sqlite3
import tempfile
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path

from . import priceflow, store

LATEST = "pricesync-latest.zip"
HISTORY = "history"
KEEP_HISTORY = 14
INTERVAL = 3600
_lock = threading.Lock()


def _local_file() -> Path:
    return store.DATA_DIR / "backup_local.json"


def load_local() -> dict:
    base = {"dir": "", "auto": False, "last_ok": "", "last_error": "", "last_stamp": ""}
    try:
        base.update(json.loads(_local_file().read_text("utf-8")))
    except (OSError, ValueError):
        pass
    return base


def save_local(d: dict) -> None:
    store.DATA_DIR.mkdir(parents=True, exist_ok=True)
    _local_file().write_text(json.dumps(d, indent=2), "utf-8")


def machine() -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "", socket.gethostname())[:30] or "PC"


def _read_meta(zpath: Path) -> dict | None:
    try:
        with zipfile.ZipFile(zpath) as z:
            return json.loads(z.read("meta.json").decode("utf-8"))
    except (OSError, ValueError, KeyError, zipfile.BadZipFile):
        return None


def _build_zip(stamp: str) -> bytes:
    """Consistent copy of the live database (SQLite online backup) + settings, as zip bytes."""
    buf = io.BytesIO()
    with tempfile.TemporaryDirectory() as td:
        snap = Path(td) / "pricesync.db"
        src = store.connect()
        try:
            dst = sqlite3.connect(snap)
            with dst:
                src.backup(dst)
            dst.close()
            n_map = src.execute("SELECT COUNT(*) FROM mappings").fetchone()[0]
        finally:
            src.close()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(snap, "pricesync.db")
            sf = store.DATA_DIR / "settings.json"
            if sf.exists():
                z.write(sf, "settings.json")
            pf = Path(priceflow.CONFIG_FILE)
            if pf.exists():
                z.write(pf, "priceflow.json")
            z.writestr("meta.json", json.dumps({"stamp": stamp, "machine": machine(),
                       "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "suppliers": n_map}))
    return buf.getvalue()


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def check_dir(d: str) -> Path:
    p = Path(d).expanduser()
    if not d.strip() or not p.is_dir():
        raise ValueError("That folder does not exist.")
    probe = p / ".pricesync-write-test"
    try:
        probe.write_text("x")
        probe.unlink()
    except OSError:
        raise ValueError("Cannot write into that folder.")
    return p


def state() -> dict:
    loc = load_local()
    out = {"dir": loc["dir"], "auto": bool(loc["auto"]), "last_ok": loc["last_ok"], "last_error": loc["last_error"],
           "machine": machine(), "latest": None, "history": [], "conflict": False}
    d = Path(loc["dir"]) if loc["dir"] else None
    if d and d.is_dir():
        m = _read_meta(d / LATEST) if (d / LATEST).exists() else None
        if m:
            out["latest"] = m
            out["conflict"] = m.get("stamp") != loc["last_stamp"]
        h = d / HISTORY
        if h.is_dir():
            for f in sorted(h.glob("pricesync-*.zip"), reverse=True):
                hm = _read_meta(f)
                if hm:
                    out["history"].append({"file": f.name, "time": hm.get("time"), "machine": hm.get("machine")})
    return out


def backup_now(force: bool = False) -> dict:
    with _lock:
        loc = load_local()
        try:
            d = check_dir(loc["dir"])
            latest = d / LATEST
            if latest.exists() and not force:
                m = _read_meta(latest)
                if m and m.get("stamp") != loc["last_stamp"]:
                    raise PermissionError(
                        f"The backup folder holds a newer backup from {m.get('machine')} ({m.get('time')}). "
                        "Restore it first, or confirm to overwrite it.")
            stamp = datetime.now().strftime("%Y%m%d%H%M%S%f")
            data = _build_zip(stamp)
            _atomic_write(latest, data)
            hdir = d / HISTORY
            hdir.mkdir(exist_ok=True)
            today = datetime.now().strftime("%Y%m%d")
            if not any(hdir.glob(f"pricesync-{today}-*.zip")):   # one history copy per day
                _atomic_write(hdir / f"pricesync-{today}-{datetime.now():%H%M}-{machine()}.zip", data)
                for old in sorted(hdir.glob("pricesync-*.zip"))[:-KEEP_HISTORY]:
                    old.unlink(missing_ok=True)
            loc.update(last_ok=datetime.now().strftime("%Y-%m-%d %H:%M"), last_error="", last_stamp=stamp)
            save_local(loc)
            return {"ok": True, "time": loc["last_ok"]}
        except Exception as e:
            loc["last_error"] = str(e)
            save_local(loc)
            return {"ok": False, "error": str(e), "conflict": isinstance(e, PermissionError)}


def restore(name: str = "") -> dict:
    """name: '' = latest, otherwise a file name inside the history folder."""
    with _lock:
        loc = load_local()
        try:
            d = check_dir(loc["dir"])
            if name:
                if name != os.path.basename(name) or not re.fullmatch(r"pricesync-[\w\-]+\.zip", name):
                    raise ValueError("Bad backup name.")
                zp = d / HISTORY / name
            else:
                zp = d / LATEST
            if not zp.is_file():
                raise ValueError("No backup found in that folder yet.")
            meta = _read_meta(zp)
            if not meta:
                raise ValueError("That backup file is damaged.")
            with zipfile.ZipFile(zp) as z:
                if z.testzip() is not None or "pricesync.db" not in z.namelist():
                    raise ValueError("That backup file is damaged.")
                # keep what this PC has now, in case the restore was a mistake
                store.DATA_DIR.mkdir(parents=True, exist_ok=True)
                keep = store.DATA_DIR / f"before-restore-{datetime.now():%Y%m%d-%H%M%S}.zip"
                _atomic_write(keep, _build_zip("before-restore"))
                olds = sorted(store.DATA_DIR.glob("before-restore-*.zip"))
                for o in olds[:-5]:
                    o.unlink(missing_ok=True)
                _atomic_write(store.DATA_DIR / "pricesync.db", z.read("pricesync.db"))
                if "settings.json" in z.namelist():
                    store.save_settings(json.loads(z.read("settings.json").decode("utf-8")))
                if "priceflow.json" in z.namelist():
                    _atomic_write(Path(priceflow.CONFIG_FILE), z.read("priceflow.json"))
            store.connect().close()   # upgrade an older database file
            loc.update(last_stamp=meta.get("stamp", ""), last_error="")
            save_local(loc)
            return {"ok": True, "from": meta.get("machine"), "time": meta.get("time")}
        except Exception as e:
            return {"ok": False, "error": str(e)}


def pick_folder() -> str:
    """Native folder picker (the app runs on the user's own PC). Returns '' if cancelled or unavailable."""
    import subprocess
    import sys
    code = ("import tkinter as t\nfrom tkinter import filedialog as f\nr=t.Tk();r.withdraw();r.attributes('-topmost',True)\n"
            "print(f.askdirectory(title='Choose the backup folder (e.g. inside Google Drive)') or '')")
    try:
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=300)
        return out.stdout.strip().splitlines()[-1].strip() if out.stdout.strip() else ""
    except Exception:
        return ""


_started = False


def start_scheduler() -> None:
    global _started
    if _started:
        return
    _started = True

    def loop():
        while True:
            time.sleep(60)
            try:
                loc = load_local()
                if loc["auto"] and loc["dir"]:
                    last = loc["last_ok"]
                    due = True
                    if last:
                        due = (datetime.now() - datetime.strptime(last, "%Y-%m-%d %H:%M")).total_seconds() >= INTERVAL
                    if due:
                        backup_now(False)
            except Exception:
                pass

    threading.Thread(target=loop, daemon=True, name="pricesync-backup").start()
