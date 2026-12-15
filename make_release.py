"""Publish helper: python make_release.py "What changed in this version"
Reads APP_VERSION from clipstar.py, saves a copy at releases/clipstar-<version>.py (a fresh path per version, so GitHub's cache can never
serve a stale file) and writes latest.json pointing at it. Commit clipstar.py, latest.json and releases/ to the repo's main branch."""
import sys, re, json, hashlib, shutil
from pathlib import Path
here = Path(__file__).resolve().parent; raw = (here / "clipstar.py").read_bytes(); src = raw.decode("utf-8")
ver = re.search(r'^APP_VERSION = "([\d.]+)"', src, re.M).group(1); compile(src, "clipstar.py", "exec")
(here / "releases").mkdir(exist_ok=True); (here / "releases" / f"clipstar-{ver}.py").write_bytes(raw)
manifest = {"version": ver, "notes": " ".join(sys.argv[1:]).strip(), "file": f"releases/clipstar-{ver}.py",
            "sha256": hashlib.sha256(raw).hexdigest(), "min_launcher": 1}
(here / "latest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8"); print(json.dumps(manifest, indent=2))
