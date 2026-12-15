"""Clipstar launcher: runs the newest clipstar.py (a downloaded update, or the copy built into this exe).
If an update fails to start, it goes back to the previous version by itself."""
import os, sys, re, json, time, shutil, runpy, traceback
from pathlib import Path

LAUNCHER_API = 1
BASE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
UPD = Path(os.environ.get("CLIPSTAR_UPD_DIR") or (Path(os.environ.get("APPDATA", str(Path.home()))) / "Clipstar" / "app"))
BUNDLED, CUSTOM, PREV, PENDING = BASE / "clipstar.py", UPD / "clipstar.py", UPD / "clipstar.prev.py", UPD / "pending.json"
MAX_BOOTS = 3

def _deps():          # never called - it just makes PyInstaller bundle everything clipstar.py imports
    import clipstar   # noqa: F401

def log(msg):
    try:
        UPD.mkdir(parents=True, exist_ok=True)
        with open(UPD.parent / "launcher.log", "a", encoding="utf-8") as f: f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError: pass

def version_of(path):
    try:
        m = re.search(r'^APP_VERSION = "([\d.]+)"', Path(path).read_text(encoding="utf-8"), re.M)
        return tuple(int(x) for x in m.group(1).split(".")) if m else None
    except OSError: return None

def roll_back(reason):
    """Drop the update that won't start; use the previous copy if it's still good, else the built-in one."""
    bad = version_of(CUSTOM); log(f"rolling back {bad}: {reason}")
    try:
        if PREV.exists() and version_of(PREV): shutil.copyfile(PREV, CUSTOM)
        else: CUSTOM.unlink()
    except OSError: pass
    try: PENDING.unlink()
    except OSError: pass
    try: (UPD / "rollback.txt").write_text(f"The last update didn't start properly, so Clipstar went back to the previous version.", encoding="utf-8")
    except OSError: pass

def choose():
    """Path of the file to run: the downloaded update if it's newer than the built-in one and hasn't been failing."""
    if CUSTOM.exists():
        if PENDING.exists():                                  # an update that hasn't proven itself yet
            try: boots = int(json.loads(PENDING.read_text()).get("boots", 0)) + 1
            except (OSError, ValueError): boots = MAX_BOOTS
            if boots >= MAX_BOOTS: roll_back("it never stayed running"); 
            else: PENDING.write_text(json.dumps({"boots": boots}))
        cv, bv = version_of(CUSTOM), version_of(BUNDLED)
        if CUSTOM.exists() and cv and (not bv or cv > bv): return CUSTOM
    return BUNDLED

def run(path):
    os.environ["CLIPSTAR_LAUNCHER"] = str(LAUNCHER_API)
    runpy.run_path(str(path), run_name="__main__")

def main():
    path, t0 = choose(), time.time()
    try: run(path)
    except SystemExit: raise
    except Exception:
        log("crash while starting " + str(path) + "\n" + traceback.format_exc())
        if path == CUSTOM and time.time() - t0 < 20:         # the update itself is broken: fall back and start again
            roll_back("it crashed at startup"); run(choose())
        else: raise

if __name__ == "__main__":
    main()
