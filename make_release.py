"""Publish helper: python make_release.py "What changed in this version"
Reads APP_VERSION from clipstar.py, writes latest.json (version, notes, sha256) next to it. Commit both to the repo's main branch."""
import sys, re, json, hashlib
from pathlib import Path
here = Path(__file__).resolve().parent; src = (here / "clipstar.py").read_bytes().decode("utf-8")
ver = re.search(r'^APP_VERSION = "([\d.]+)"', src, re.M).group(1); compile(src, "clipstar.py", "exec")
manifest = {"version": ver, "notes": " ".join(sys.argv[1:]).strip(), "file": "clipstar.py",
            "sha256": hashlib.sha256((here / "clipstar.py").read_bytes()).hexdigest(), "min_launcher": 1}
(here / "latest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8"); print(json.dumps(manifest, indent=2))
