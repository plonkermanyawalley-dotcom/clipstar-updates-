# Clipstar updates

Update feed for Clipstar. The app reads `latest.json` on the `main` branch and downloads `clipstar.py` when the version there is newer than the one installed.

- `clipstar.py` - the app
- `latest.json` - version, notes and SHA-256 of `clipstar.py`
- `launcher.py`, `build.bat` - used once to build `Clipstar.exe`
- `make_release.py` - regenerates `latest.json` for a new version
