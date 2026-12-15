"""
Clipstar - lightweight instant-replay clipper for any game or your whole desktop (Windows).
Hardware-encoded rolling buffer -> hotkey -> last N seconds saved as MP4.
Built-in clip gallery/player, audio mixer (game + mic), settings and themes.
Config: %APPDATA%\\Clipstar\\settings.json
"""
import os, sys, json, math, time, glob, shutil, subprocess, threading, socket, ctypes, struct, re, wave, hashlib, urllib.request, urllib.parse
from datetime import date
from collections import deque
from pathlib import Path
import numpy as np
import psutil, keyboard
try:
    import pyaudiowpatch as pyaudio
    AUDIO_OK = True
except Exception:
    pyaudio, AUDIO_OK = None, False
try:
    import winreg, winsound
except ImportError:
    winreg = winsound = None
from PySide6.QtCore import Qt, QUrl, QSize, Signal, QObject, QEvent, QVariantAnimation, QTimer, QMimeData, QRectF
from PySide6.QtGui import QIcon, QPixmap, QPainter, QPolygonF, QColor, QFont, QLinearGradient, QPainterPath, QPen
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout, QTabWidget, QLabel,
    QPushButton, QListWidget, QListWidgetItem, QSlider, QComboBox, QSpinBox, QCheckBox, QLineEdit,
    QFormLayout, QScrollArea, QFileDialog, QMessageBox, QSystemTrayIcon, QMenu, QGraphicsDropShadowEffect,
    QFrame, QGridLayout, QButtonGroup, QStackedWidget, QDoubleSpinBox)
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from PySide6.QtMultimediaWidgets import QVideoWidget

APP_VERSION = "1.0.1"
DEFAULT_UPDATE_REPO = "plonkermanyawalley-dotcom/clipstar-updates-"          # "owner/repo" on GitHub
FROZEN = getattr(sys, "frozen", False)
APP_DIR = Path(sys.executable).parent if FROZEN else Path(__file__).resolve().parent
CONFIG_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "Clipstar"
CONFIG_DIR.mkdir(parents=True, exist_ok=True)
UPD_DIR = CONFIG_DIR / "app"          # where the launcher looks for updated copies of this file
CONFIG_FILE, LOG_FILE, THUMB_DIR = CONFIG_DIR / "settings.json", CONFIG_DIR / "clipstar.log", CONFIG_DIR / "thumbs"
THUMB_DIR.mkdir(exist_ok=True)
LOG = open(LOG_FILE, "w", buffering=1, encoding="utf-8")
if FROZEN:
    sys.stdout = sys.stderr = LOG

DEFAULTS = {
    "hotkey": "f8", "clip_seconds": 60, "fps": 60, "width": 1280, "height": 960,
    "encoder": "h264_nvenc", "bitrate": "12M", "monitor": 0,
    "system_audio": "__default__", "mic_audio": None, "system_volume": 1.0, "mic_volume": 1.0,
    "record_mode": "auto", "app_list": ["cs2.exe"], "game_names": {}, "steam_detect": True, "update_repo": "", "auto_update": True, "storage_limit_gb": 50.0, "when_full": "stop", "sound_volume": 0.7, "clips_dir": str(Path.home() / "Videos" / "clipstar"),
    "beep": True, "theme": "Clipstar",
}
def load_config():
    cfg = dict(DEFAULTS)
    if CONFIG_FILE.exists():
        try:
            saved = json.loads(CONFIG_FILE.read_text(encoding="utf-8")); cfg.update(saved)
            if saved.get("only_when_cs2") is False and "record_mode" not in saved: cfg["record_mode"] = "always"
            cfg.pop("only_when_cs2", None)
        except Exception as e: print("settings unreadable:", e)
    cfg["clip_seconds"] = max(30, min(180, int(cfg["clip_seconds"])))
    return cfg
CFG = load_config()
def save_config(): CONFIG_FILE.write_text(json.dumps(CFG, indent=2), encoding="utf-8")
save_config()
def clips_dir():
    p = Path(CFG["clips_dir"]); p.mkdir(parents=True, exist_ok=True); return p

BUFFER_DIR = Path(os.environ.get("TEMP", str(CONFIG_DIR))) / "clipstar_buffer"
SEG = 2
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
LOWPRIO = 0x00004000 if sys.platform == "win32" else 0   # BELOW_NORMAL_PRIORITY_CLASS: keep the recorder out of the game's way
FFMPEG = str(APP_DIR / "ffmpeg.exe") if (APP_DIR / "ffmpeg.exe").exists() else (shutil.which("ffmpeg") or "ffmpeg")

RESOLUTIONS = [("Match my screen  (native, no scaling)", 0, 0), ("1280 x 960  (4:3)", 1280, 960), ("1440 x 1080  (4:3)", 1440, 1080), ("1920 x 1080  (16:9)", 1920, 1080),
               ("1280 x 720  (16:9)", 1280, 720), ("2560 x 1440  (16:9)", 2560, 1440)]
QUALITIES = [("Low  (6 Mbps)", "6M"), ("Medium  (8 Mbps)", "8M"), ("Balanced  (12 Mbps)", "12M"),
             ("High  (16 Mbps)", "16M"), ("Ultra  (24 Mbps)", "24M")]
ENCODERS = [("NVIDIA GPU  (NVENC)", "h264_nvenc"), ("AMD GPU  (AMF)", "h264_amf"),
            ("Intel GPU  (QuickSync)", "h264_qsv"), ("CPU  (x264, heavier on FPS)", "libx264")]
IS_WIN = sys.platform == "win32"
THEMES = {  # every theme uses the same glass design; only colours and the background gradient differ
    "Clipstar": dict(glass=True, bg="#0b0d13", text="#eef1f6", accent="#ffb02e", accent2="#5b9bff", stops=("#1c1234", "#1a2944", "#4a2b38")),
    "Gold":     dict(glass=True, bg="#0d0b07", text="#f2efe8", accent="#ffb629", accent2="#ff7a18", stops=("#1a140a", "#17130d", "#2c2010")),
    "Midnight": dict(glass=True, bg="#0a0f1a", text="#e9eef8", accent="#58a6ff", accent2="#8b7bff", stops=("#0b1324", "#0e1b35", "#18285a")),
    "Crimson":  dict(glass=True, bg="#12080b", text="#f4e9ec", accent="#ff4d5e", accent2="#ff9a5c", stops=("#1a0a10", "#220f17", "#3b1420")),
    "Emerald":  dict(glass=True, bg="#07110d", text="#e9f4ee", accent="#3ddc97", accent2="#3bb4ff", stops=("#08170f", "#0b2018", "#0e3226")),
}
def rgba(h, a):
    h = h.lstrip("#"); return f"rgba({int(h[0:2], 16)},{int(h[2:4], 16)},{int(h[4:6], 16)},{a})"

def stylesheet_glass(t, solid=False):
    a, b = t["accent"], t.get("accent2", t["accent"])
    root = "transparent"
    card, edge, field = "rgba(255,255,255,0.05)", "rgba(255,255,255,0.10)", "rgba(255,255,255,0.07)"
    return f"""
    QWidget{{background:transparent;color:{t['text']};font-size:13px}}
    #root{{background:{root}}}
    QDialog,QMessageBox{{background:#171a21}}
    QMenu{{background:#171a21;border:1px solid {edge};padding:4px}}
    QMenu::item{{padding:6px 18px;border-radius:6px;background:transparent}}
    QMenu::item:selected{{background:{rgba(a, .25)}}}
    QToolTip{{background:#171a21;color:{t['text']};border:1px solid {edge}}}
    QVideoWidget{{background:#000000}}
    #title{{color:{a}}} #status{{color:{a};font-weight:bold}} #hint{{color:#98a0b0}} #sub{{color:#7f8797;font-size:10px}}
    #card{{background:{card};border:1px solid {edge};border-radius:14px}}
    QTabWidget::pane{{border:0}}
    QTabBar::tab{{background:rgba(255,255,255,0.06);border:1px solid {edge};padding:7px 26px;margin-right:6px;border-radius:15px;color:#c3c9d6}}
    QTabBar::tab:selected{{background:{rgba(a, .20)};border:1px solid {rgba(a, .70)};color:{a};font-weight:bold}}
    QTabBar::tab:hover:!selected{{background:rgba(255,255,255,0.11)}}
    QPushButton{{background:{field};border:1px solid {edge};padding:7px 16px;border-radius:9px}}
    QPushButton:hover{{border:1px solid {rgba(a, .8)};background:{rgba(a, .12)}}}
    QPushButton:pressed{{background:{rgba(a, .25)}}}
    QPushButton#primary{{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {a},stop:1 {b});color:#0b0d12;font-weight:bold;border:0;padding:8px 22px}}
    QComboBox,QSpinBox,QLineEdit{{background:{field};border:1px solid {edge};padding:5px 10px;border-radius:9px;min-height:20px}}
    QComboBox:hover,QSpinBox:hover,QLineEdit:hover{{border:1px solid {rgba(a, .6)}}}
    QComboBox:focus,QSpinBox:focus,QLineEdit:focus{{border:1px solid {a}}}
    QComboBox::drop-down{{border:0;width:24px}}
    QComboBox QAbstractItemView{{background:#171a21;border:1px solid {edge};selection-background-color:{rgba(a, .30)};selection-color:{t['text']};outline:0}}
    QListWidget{{background:{card};border:1px solid {edge};border-radius:14px;padding:6px;outline:0}}
    QListWidget::item{{padding:4px;border-radius:10px;border:1px solid transparent}}
    QListWidget::item:hover{{background:rgba(255,255,255,0.07)}}
    QListWidget::item:selected{{background:{rgba(a, .16)};border:1px solid {rgba(a, .85)};color:{t['text']}}}
    QSlider::groove:horizontal{{height:5px;background:rgba(255,255,255,0.14);border-radius:2px}}
    QSlider::sub-page:horizontal{{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {a},stop:1 {b});border-radius:2px}}
    QSlider::handle:horizontal{{background:#ffffff;width:14px;margin:-5px 0;border-radius:7px}}
    QScrollArea{{border:0}}
    QScrollBar:vertical{{background:transparent;width:10px;margin:2px}}
    QScrollBar::handle:vertical{{background:rgba(255,255,255,0.22);border-radius:4px;min-height:30px}}
    QScrollBar::add-line,QScrollBar::sub-line{{height:0;width:0}}
    QScrollBar::add-page,QScrollBar::sub-page{{background:transparent}}
    QCheckBox::indicator{{width:16px;height:16px;border-radius:5px;border:1px solid {edge};background:{field}}}
    QCheckBox::indicator:checked{{background:{a};border:1px solid {a}}}
    QScrollArea{{background:transparent}} QScrollArea > QWidget > QWidget{{background:transparent}}
    #sidebar{{background:rgba(0,0,0,0.30);border-right:1px solid {edge}}}
    QPushButton#nav{{text-align:left;padding:10px 14px;border:0;background:transparent;border-radius:11px;color:#c3c9d6;font-size:13px}}
    QPushButton#nav:hover{{background:rgba(255,255,255,0.07)}}
    QPushButton#nav:checked{{background:{rgba(a, .18)};color:{a};font-weight:bold}}
    #pill{{background:rgba(255,255,255,0.06);border:1px solid {edge};border-radius:16px;padding:7px 16px;font-weight:bold;color:#98a0b0}}
    #chip{{background:rgba(255,255,255,0.04);border:1px solid {edge};border-radius:16px;padding:7px 14px;color:#c3c9d6}}
    QLineEdit#search{{border-radius:16px;padding:7px 14px}}
    #clipcard{{background:{card};border:1px solid {edge};border-radius:15px}}
    #clipcard:hover{{border:1px solid {rgba(a, .65)}}}
    #cardtitle{{font-weight:bold;font-size:14px}} #meta{{color:#98a0b0;font-size:12px}}
    #section{{font-size:17px;font-weight:bold;padding-top:6px}}
    QPushButton#flat{{padding:6px 12px;border-radius:9px}}
    QPushButton#danger{{padding:6px 12px;border-radius:9px}}
    QPushButton#danger:hover{{border:1px solid #ff4d5e;color:#ff6b78;background:rgba(255,77,94,0.12)}}
    #empty{{color:#98a0b0;font-size:15px}}
    """

import re
def _int_alpha(css):
    """Qt style sheets are only reliable with 0-255 alpha; turn rgba(r,g,b,0.4) into rgba(r,g,b,102)."""
    def f(m):
        a = float(m.group(4)); a = round(a * 255) if ("." in m.group(4) or a <= 1) else a
        return f"rgba({m.group(1)},{m.group(2)},{m.group(3)},{int(a)})"
    return re.sub(r"rgba\((\d+),\s*(\d+),\s*(\d+),\s*([0-9.]+)\)", f, css)

def stylesheet(t, solid=False):
    return _int_alpha(stylesheet_glass(t, solid))

def enable_backdrop(hwnd, kind=3):
    """Windows 11 acrylic (3) / mica (2) behind the window + dark title bar. False if unsupported."""
    try:
        import ctypes, ctypes.wintypes
        dwm = ctypes.windll.dwmapi; h = ctypes.wintypes.HWND(hwnd)
        one = ctypes.c_int(1); dwm.DwmSetWindowAttribute(h, 20, ctypes.byref(one), 4)
        k = ctypes.c_int(kind); ok = dwm.DwmSetWindowAttribute(h, 38, ctypes.byref(k), 4) == 0
        class M(ctypes.Structure): _fields_ = [(n, ctypes.c_int) for n in ("l", "r", "t", "b")]
        dwm.DwmExtendFrameIntoClientArea(h, ctypes.byref(M(-1, -1, -1, -1)))
        return ok
    except Exception as e:
        print("backdrop error:", e); return False

def shadow(parent, color, blur):
    fx = QGraphicsDropShadowEffect(parent); fx.setColor(QColor(color)); fx.setBlurRadius(blur); fx.setOffset(0, 0); return fx

def rounded_pixmap(src, w=220, h=124, r=10):
    pm = QPixmap(src) if isinstance(src, str) else None
    if pm is not None: pm = pm.scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    out = QPixmap(w, h); out.fill(Qt.transparent)
    p = QPainter(out); p.setRenderHint(QPainter.Antialiasing); p.setRenderHint(QPainter.SmoothPixmapTransform)
    path = QPainterPath(); path.addRoundedRect(0, 0, w, h, r, r); p.setClipPath(path)
    p.fillRect(0, 0, w, h, QColor(14, 15, 20))
    if pm is not None: p.drawPixmap((w - pm.width()) // 2, (h - pm.height()) // 2, pm)
    p.end(); return out

def thumb_icon(src):
    pm = rounded_pixmap(src); ic = QIcon()
    for mode in (QIcon.Normal, QIcon.Selected, QIcon.Active): ic.addPixmap(pm, mode)
    return ic

class GradientLabel(QLabel):
    def __init__(self, text, font):
        super().__init__(text); self.c1 = self.c2 = "#ffffff"; self.setFont(font); self.refit()
    def refit(self):
        path = QPainterPath(); path.addText(0, 0, self.font(), self.text())
        br = path.boundingRect(); self.setMinimumSize(int(br.right()) + 10, self.fontMetrics().height() + 4)
    def set_colors(self, c1, c2): self.c1, self.c2 = c1, c2; self.update()
    def paintEvent(self, e):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        fm = self.fontMetrics(); path = QPainterPath()
        path.addText(0, (self.height() - fm.height()) // 2 + fm.ascent(), self.font(), self.text())
        g = QLinearGradient(0, 0, path.boundingRect().right(), 0)
        g.setColorAt(0, QColor(self.c1)); g.setColorAt(1, QColor(self.c2)); p.fillPath(path, g)

class AccentLine(QWidget):
    def __init__(self):
        super().__init__(); self.setFixedHeight(3); self.c1 = self.c2 = "#ffffff"
    def set_colors(self, c1, c2): self.c1, self.c2 = c1, c2; self.update()
    def paintEvent(self, e):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        g = QLinearGradient(0, 0, self.width(), 0); g.setColorAt(0, QColor(self.c1)); g.setColorAt(1, QColor(self.c2))
        p.setPen(Qt.NoPen); p.setBrush(g); p.drawRoundedRect(self.rect(), 1.5, 1.5)

class HoverGlow(QObject):
    def __init__(self, color): super().__init__(); self.color = color
    def eventFilter(self, o, e):
        if e.type() == QEvent.Enter: o.setGraphicsEffect(shadow(o, self.color, 22))
        elif e.type() == QEvent.Leave: o.setGraphicsEffect(None)
        return False


IGNORE_APPS = {"explorer.exe", "searchhost.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe",
               "lockapp.exe", "applicationframehost.exe", "textinputhost.exe", "widgets.exe"}

def fullscreen_app():
    """Name of the foreground app if it covers a whole monitor (games, borderless/fullscreen video), else None."""
    if sys.platform != "win32": return None
    try:
        import ctypes.wintypes as wt
        u = ctypes.windll.user32; hwnd = u.GetForegroundWindow()
        if not hwnd: return None
        cls = ctypes.create_unicode_buffer(64); u.GetClassNameW(hwnd, cls, 64)
        if cls.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"): return None
        r = wt.RECT(); u.GetWindowRect(hwnd, ctypes.byref(r))
        class MI(ctypes.Structure):
            _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]
        mi = MI(); mi.cbSize = ctypes.sizeof(MI)
        if not u.GetMonitorInfoW(u.MonitorFromWindow(hwnd, 2), ctypes.byref(mi)): return None
        m = mi.rcMonitor
        if not (r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom): return None
        pid = wt.DWORD(); u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == os.getpid(): return None
        name = psutil.Process(pid.value).name().lower()
        return None if name in IGNORE_APPS else name
    except Exception:
        return None

def list_window_apps():
    """Programs that currently have a visible window (for the 'add app' picker)."""
    if sys.platform != "win32": return []
    try:
        import ctypes.wintypes as wt
        u = ctypes.windll.user32; found = set()
        proto = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
        def cb(hwnd, lp):
            if u.IsWindowVisible(hwnd) and u.GetWindowTextLengthW(hwnd) > 0:
                pid = wt.DWORD(); u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                try: found.add(psutil.Process(pid.value).name())
                except Exception: pass
            return True
        u.EnumWindows(proto(cb), 0)
        skip = IGNORE_APPS | {Path(sys.executable).name.lower()}
        return sorted((n for n in found if n.lower() not in skip), key=str.lower)
    except Exception:
        return []


KNOWN_GAMES = {
    "cs2.exe": "Counter-Strike 2", "csgo.exe": "CS:GO", "huntgame.exe": "Hunt: Showdown",
    "valorant-win64-shipping.exe": "VALORANT", "fortniteclient-win64-shipping.exe": "Fortnite",
    "r5apex.exe": "Apex Legends", "overwatch.exe": "Overwatch 2", "rocketleague.exe": "Rocket League",
    "gta5.exe": "Grand Theft Auto V", "eldenring.exe": "Elden Ring", "league of legends.exe": "League of Legends",
    "dota2.exe": "Dota 2", "rainbowsix.exe": "Rainbow Six Siege", "rainbowsix_vulkan.exe": "Rainbow Six Siege",
    "escapefromtarkov.exe": "Escape from Tarkov", "tslgame.exe": "PUBG", "helldivers2.exe": "Helldivers 2",
    "destiny2.exe": "Destiny 2", "marvel-win64-shipping.exe": "Marvel Rivals", "project8.exe": "Deadlock",
    "cod.exe": "Call of Duty",
}
NAME_CACHE = {}

def exe_product_name(path):
    """Game name from the exe's Windows version info (ProductName / FileDescription)."""
    if sys.platform != "win32" or not path: return None
    try:
        v = ctypes.windll.version
        size = v.GetFileVersionInfoSizeW(path, None)
        if not size: return None
        buf = ctypes.create_string_buffer(size)
        if not v.GetFileVersionInfoW(path, 0, size, buf): return None
        lp, ln = ctypes.c_void_p(), ctypes.c_uint()
        if not v.VerQueryValueW(buf, "\\VarFileInfo\\Translation", ctypes.byref(lp), ctypes.byref(ln)) or ln.value < 4: return None
        lang, cp = struct.unpack("<HH", ctypes.string_at(lp.value, 4))
        for key in ("ProductName", "FileDescription"):
            if v.VerQueryValueW(buf, f"\\StringFileInfo\\{lang:04x}{cp:04x}\\{key}", ctypes.byref(lp), ctypes.byref(ln)) and ln.value:
                val = ctypes.wstring_at(lp.value, ln.value).strip("\x00 ").strip()
                if len(val) > 1 and not any(b in val.lower() for b in ("unreal", "unity", "microsoft", "electron", "chromium")):
                    return val
    except Exception:
        pass
    return None

def pretty_exe(exe):
    n = re.sub(r"\.exe$", "", exe, flags=re.I)
    n = re.sub(r"[-_ ]?(win64|win32|x64|x86)([-_ ]?shipping)?$", "", n, flags=re.I)
    return re.sub(r"[-_]+", " ", n).strip().title() or exe

def friendly_name(exe):
    """exe name -> nice game name: your overrides, built-in list, exe version info, then a tidy-up of the file name."""
    key = exe.lower()
    if key in NAME_CACHE: return NAME_CACHE[key]
    name = CFG.get("game_names", {}).get(key) or KNOWN_GAMES.get(key)
    if not name:
        path = None
        try:
            for pr in psutil.process_iter(["name", "exe"]):
                if (pr.info["name"] or "").lower() == key: path = pr.info.get("exe"); break
        except Exception: pass
        name = (steam_game_for(path) if CFG.get("steam_detect", True) else None) or exe_product_name(path) or pretty_exe(exe)
    NAME_CACHE[key] = name
    return name


# --- Steam integration: read the installed-games list so any Steam game is recognised and named correctly ---
STEAM_CACHE = {"t": 0.0, "games": {}, "libs": 0, "by": {}}
STEAM_SKIP = ("steamworks", "steamvr", "proton", "linux runtime", "wallpaper engine", "dedicated server", "redistributable")

def parse_vdf(text):
    """Tiny parser for Valve's key/value format (libraryfolders.vdf, appmanifest_*.acf)."""
    stack, key = [{}], None
    for q, b in re.findall(r'"((?:[^"\\]|\\.)*)"|([{}])', text):
        if b == "{":
            d = {}; stack[-1][key] = d; stack.append(d); key = None
        elif b == "}":
            if len(stack) > 1: stack.pop()
            key = None
        else:
            q = q.replace("\\\\", "\\")
            if key is None: key = q
            else: stack[-1][key] = q; key = None
    return stack[0]

def steam_root():
    if winreg:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                return Path(winreg.QueryValueEx(k, "SteamPath")[0])
        except OSError: pass
    for guess in (r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam"):
        if Path(guess).exists(): return Path(guess)
    return None

def steam_games(force=False):
    """{lower-case install folder: official game name} across every Steam library drive. Cached for 5 minutes."""
    if not force and STEAM_CACHE["games"] and time.time() - STEAM_CACHE["t"] < 300: return STEAM_CACHE["games"]
    games, libs = {}, []
    try:
        root = steam_root()
        if root:
            libs.append(root / "steamapps")
            vdf = root / "steamapps" / "libraryfolders.vdf"
            if vdf.exists():
                for v in parse_vdf(vdf.read_text(encoding="utf-8", errors="ignore")).get("libraryfolders", {}).values():
                    if isinstance(v, dict) and v.get("path"): libs.append(Path(v["path"]) / "steamapps")
        seen = set()
        for lib in libs:
            if os.path.normcase(str(lib)) in seen: continue
            seen.add(os.path.normcase(str(lib)))
            for acf in lib.glob("appmanifest_*.acf"):
                try: d = parse_vdf(acf.read_text(encoding="utf-8", errors="ignore")).get("AppState", {})
                except OSError: continue
                name, inst = d.get("name"), d.get("installdir")
                if name and inst and not any(b in name.lower() for b in STEAM_SKIP):
                    games[os.path.normcase(os.path.normpath(str(lib / "common" / inst)))] = name
    except Exception as e:
        print("steam scan error:", e, flush=True)
    by = {"Steam": len(games)}
    for label, scan in (("Epic", epic_games), ("Xbox", xbox_games)):
        found = scan(); by[label] = len(found)
        for k, v in found.items(): games.setdefault(k, v)
    STEAM_CACHE.update(t=time.time(), games=games, by=by, libs=len({os.path.normcase(str(l)) for l in libs}))
    return games

EPIC_SKIP = ("unreal engine", "epic online services", "easyanticheat", "easy anti-cheat", "eos overlay")
XBOX_RE = re.compile(r"\\xboxgames\\([^\\]+)\\content\\", re.I)

def _norm(p): return os.path.normcase(os.path.normpath(str(p)))

def epic_manifest_dir():
    return Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"

def epic_games():
    """{install folder: name} for every game the Epic Games launcher has installed (reads its .item manifests)."""
    out = {}
    try:
        for f in epic_manifest_dir().glob("*.item"):
            try: m = json.loads(f.read_text(encoding="utf-8", errors="ignore"))
            except (OSError, ValueError): continue
            name, loc = m.get("DisplayName"), m.get("InstallLocation")
            cats = [str(c).lower() for c in (m.get("AppCategories") or [])]
            if not name or not loc or m.get("bIsIncompleteInstall"): continue
            if cats and "games" not in cats: continue              # add-ons, engine, tools
            if any(b in name.lower() for b in EPIC_SKIP): continue
            out[_norm(loc)] = name
    except Exception as e:
        print("epic scan error:", e, flush=True)
    return out

def xbox_roots():
    roots = []
    try:
        for part in psutil.disk_partitions(all=False):
            if "cdrom" in (part.opts or "").lower(): continue
            r = Path(part.mountpoint) / "XboxGames"
            if r.is_dir(): roots.append(r)
    except Exception: pass
    return roots

def xbox_games():
    """{install folder: name} for Xbox app / Game Pass PC games (installed under <drive>:\\XboxGames\\<Game>\\Content)."""
    out = {}
    for r in xbox_roots():
        try:
            for g in r.iterdir():
                if g.is_dir() and (g / "Content").is_dir(): out[_norm(g / "Content")] = g.name
        except OSError: pass
    return out

def steam_game_for(exe_path):
    """Official Steam name if this exe lives inside a Steam game's install folder, else None."""
    if not exe_path: return None
    p = os.path.normcase(os.path.normpath(exe_path))
    for folder, name in steam_games().items():
        if p.startswith(folder + os.sep): return name
    m = XBOX_RE.search(str(exe_path).replace("/", "\\"))
    return m.group(1) if m else None

def foreground_proc():
    """(exe name, exe path) of the window you're using right now, or None."""
    if sys.platform != "win32": return None
    try:
        import ctypes.wintypes as wt
        u = ctypes.windll.user32; hwnd = u.GetForegroundWindow()
        if not hwnd: return None
        pid = wt.DWORD(); u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == os.getpid(): return None
        pr = psutil.Process(pid.value); name = pr.name().lower()
        return None if name in IGNORE_APPS else (name, pr.exe())
    except Exception:
        return None

def safe_tag(name):
    return re.sub(r"\s+", " ", re.sub(r"[^\w .\-]", "", name.replace("__", "_"))).strip()

def parse_clip(stem):
    """clip_YYYYMMDD_HHMMSS[__Game Name] -> (display time, game or None)"""
    m = re.match(r"clip_(\d{8}_\d{6})(?:__(.+))?$", stem)
    if not m: return stem, None
    try: label = time.strftime("%d %b   %H:%M:%S", time.strptime(m.group(1), "%Y%m%d_%H%M%S"))
    except ValueError: label = stem
    return label, m.group(2)


GB = 1024 ** 3
def clip_files():
    try: return list(clips_dir().glob("*.mp4"))
    except OSError: return []
def storage_used():
    t = 0
    for f in clip_files():
        try: t += f.stat().st_size
        except OSError: pass
    return t
def fmt_size(b):
    return f"{b / GB:.1f} GB" if b >= GB else f"{b / 1024 ** 2:.0f} MB"
def fmt_ago(ts):
    d = max(0, time.time() - ts)
    for n, u in ((86400 * 365, "year"), (86400 * 30, "month"), (86400, "day"), (3600, "hour"), (60, "min")):
        if d >= n:
            k = int(d // n); return f"{k} {u}{'' if (k == 1 or u == 'min') else 's'} ago"
    return "just now"
def day_label(ts):
    d, today = date.fromtimestamp(ts), date.today(); delta = (today - d).days
    if delta == 0: return "Today"
    if delta == 1: return "Yesterday"
    return f"{d:%A} {d.day} {d:%B}" + (f" {d.year}" if d.year != today.year else "")
def bitrate_bps(b):
    t = str(b).strip().lower(); mult = 1e6 if t.endswith("m") else 1e3 if t.endswith("k") else 1.0
    try: return float(t.rstrip("mk")) * mult
    except ValueError: return 12e6
def est_clip_bytes():
    return int(bitrate_bps(CFG["bitrate"]) * int(CFG["clip_seconds"]) / 8 * 1.05)
def remove_clip_files(path):
    stem = Path(path).stem
    try: os.remove(path)
    except OSError as e: print("delete failed:", e); return False
    for ext in (".jpg", ".dur"):
        try: os.remove(THUMB_DIR / (stem + ext))
        except OSError: pass
    return True
def get_dur(path):
    try: return float((THUMB_DIR / (Path(path).stem + ".dur")).read_text())
    except Exception: return None
def probe_duration(path):
    try:
        r = subprocess.run([FFMPEG, "-hide_banner", "-i", str(path)], capture_output=True, creationflags=NOWIN)
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr.decode(errors="ignore"))
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else None
    except Exception:
        return None

# --- sounds: short synthesized chimes (played from small wav files; no external assets) ---
SOUND_DIR = CONFIG_DIR / "sounds"; SOUND_DIR.mkdir(exist_ok=True)
SOUNDS = {  # (start s, Hz, length s, level)
    "clip": [(0.00, 880.0, 0.16, 0.9), (0.085, 1318.5, 0.34, 1.0)],      # quick rising two-note "ding"
    "full": [(0.00, 311.1, 0.20, 1.0), (0.13, 233.1, 0.36, 1.0)],        # low falling "nope"
}
def synth(notes, sr=44100):
    out = np.zeros(int(sr * (max(st + ln for st, _, ln, _ in notes) + 0.05)), np.float32)
    for st, hz, ln, amp in notes:
        n = int(sr * ln); t = np.arange(n) / sr
        env = np.minimum(1.0, t / 0.006) * np.exp(-5.0 * t / ln) * np.minimum(1.0, (ln - t) / 0.01)
        w = (np.sin(2 * np.pi * hz * t) + 0.28 * np.sin(4 * np.pi * hz * t) + 0.08 * np.sin(6 * np.pi * hz * t)) / 1.36
        i = int(sr * st); out[i:i + n] += (w * env * amp).astype(np.float32)
    return out / max(1.0, float(np.max(np.abs(out))))
def write_wav(path, samples, vol, sr=44100):
    pcm = (np.clip(samples * max(0.0, min(1.0, vol)) * 0.9, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(pcm.tobytes())
def ensure_sounds(vol=None):
    v = float(CFG.get("sound_volume", 0.7) if vol is None else vol)
    for name, notes in SOUNDS.items():
        try: write_wav(SOUND_DIR / f"{name}.wav", synth(notes), v)
        except Exception as e: print("sound error:", e)
def play_sound(name):
    if not winsound: return
    try: winsound.PlaySound(str(SOUND_DIR / f"{name}.wav"), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
    except Exception as e: print("play error:", e)

# --- Updates: a tiny manifest (latest.json) + the new clipstar.py, fetched over https and checksum-verified ---
def ver_tuple(v): return tuple(int(x) for x in re.findall(r"\d+", str(v))[:4]) or (0,)

def safe_url(u): return bool(re.match(r"https://", u) or re.match(r"http://(127\.0\.0\.1|localhost)[:/]", u))

def update_manifest_url():
    src = (CFG.get("update_repo") or DEFAULT_UPDATE_REPO or "").strip()
    if re.fullmatch(r"[\w.-]+/[\w.-]+", src): return f"https://raw.githubusercontent.com/{src}/main/latest.json"
    return src if src and safe_url(src) else None

def http_get(url, timeout=20):
    if not safe_url(url): raise RuntimeError("Updates must come from an https address.")
    req = urllib.request.Request(url, headers={"User-Agent": f"Clipstar/{APP_VERSION}", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=timeout) as r: return r.read()

def check_update():
    """The manifest dict if a newer version is published, None if you're up to date. Raises with a readable message on any problem."""
    url = update_manifest_url()
    if not url: raise RuntimeError("Enter your update source first (GitHub owner/repo, e.g. myname/clipstar).")
    try: m = json.loads(http_get(url).decode("utf-8"))
    except (OSError, ValueError) as e: raise RuntimeError(f"Couldn't read the update list ({e}).")
    ver, sha = str(m.get("version", "")), str(m.get("sha256", "")).lower()
    if not re.fullmatch(r"\d+(\.\d+){1,3}", ver) or not re.fullmatch(r"[0-9a-f]{64}", sha): raise RuntimeError("The update list is invalid.")
    m["url"] = urllib.parse.urljoin(url, str(m.get("file", "clipstar.py")))
    if not safe_url(m["url"]): raise RuntimeError("The update points to a non-https address, so it was ignored.")
    if ver_tuple(ver) <= ver_tuple(APP_VERSION): return None
    need = int(m.get("min_launcher", 0) or 0)
    if FROZEN and need > int(os.environ.get("CLIPSTAR_LAUNCHER", "0") or 0):
        raise RuntimeError(f"Version {ver} needs a fresh build - run build.bat with the newest files first.")
    return m

def verify_update(data, version=None):
    """Make sure the bytes are a valid Clipstar file; returns its version string."""
    try: src = data.decode("utf-8"); compile(src, "clipstar.py", "exec")
    except (UnicodeDecodeError, SyntaxError): raise RuntimeError("That file isn't a valid Clipstar update.")
    mm = re.search(r'^APP_VERSION = "(\d+(?:\.\d+){1,3})"', src, re.M)
    if not mm or "def main()" not in src: raise RuntimeError("That file isn't a Clipstar update.")
    if version and mm.group(1) != version: raise RuntimeError("The download doesn't match the announced version.")
    return mm.group(1)

def download_update(m):
    data = http_get(m["url"], 90)
    if hashlib.sha256(data).hexdigest() != str(m["sha256"]).lower(): raise RuntimeError("The download failed its checksum check, so nothing was installed.")
    verify_update(data, m["version"]); return data

def installed_target(): return UPD_DIR / "clipstar.py" if FROZEN else Path(__file__).resolve()

def install_update(data, version):
    """Put the verified file where the launcher loads it, keeping the running copy as clipstar.prev.py for rollback."""
    tgt = installed_target(); tgt.parent.mkdir(parents=True, exist_ok=True)
    running = Path(__file__).resolve()
    if running.exists(): shutil.copyfile(running, tgt.with_name("clipstar.prev.py"))
    tmp = tgt.with_name("clipstar.new.py"); tmp.write_bytes(data); os.replace(tmp, tgt)
    if FROZEN: (UPD_DIR / "pending.json").write_text(json.dumps({"version": version, "boots": 0}))

RESTARTING = False
def restart_app():
    global RESTARTING; RESTARTING = True
    args = [sys.executable, "--updated"] if FROZEN else [sys.executable, str(Path(__file__).resolve()), "--updated"]
    subprocess.Popen(args, creationflags=NOWIN, close_fds=True)

def confirm_boot():
    """Called ~20 s after a start: the new version came up fine, so the launcher doesn't need to roll it back."""
    try: (UPD_DIR / "pending.json").unlink()
    except OSError: pass

class Bus(QObject):
    game = Signal(str); storage_full = Signal(); settings_changed = Signal(); toast = Signal(str)
    clip_saved = Signal(str); status = Signal(str); thumb_ready = Signal(str); hotkey_set = Signal(str); update_state = Signal(object)

LOGO_PNG_B64 = (
    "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"
)

def make_icon():
    """The Clipstar logo (gold star with a play button) for the tray and window; falls back to a plain star if it can't load."""
    try:
        import base64
        pm = QPixmap(); 
        if pm.loadFromData(base64.b64decode("".join(LOGO_PNG_B64.split()))) and not pm.isNull(): return QIcon(pm)
    except Exception as e: print("logo error:", e, flush=True)
    pm = QPixmap(64, 64); pm.fill(Qt.transparent)
    p = QPainter(pm); p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(22, 22, 22)); p.setPen(Qt.NoPen); p.drawEllipse(1, 1, 62, 62)
    pts = QPolygonF()
    for i in range(10):
        r = 28 if i % 2 == 0 else 12; a = -math.pi / 2 + i * math.pi / 5
        pts.append(QPointF(32 + r * math.cos(a), 33 + r * math.sin(a)))
    p.setBrush(QColor(255, 190, 40)); p.drawPolygon(pts); p.end()
    return QIcon(pm)

# ---------------- audio (WASAPI loopback + mic, mixed, piped to ffmpeg) ----------------
RATE = 48000
def to_stereo48(raw, ch, rate):
    x = np.frombuffer(raw, dtype=np.float32).reshape(-1, ch)
    x = np.repeat(x, 2, axis=1) if ch == 1 else x[:, :2]
    if rate != RATE and len(x) > 1:
        idx = np.linspace(0, len(x) - 1, int(len(x) * RATE / rate)); base = np.arange(len(x))
        x = np.stack([np.interp(idx, base, x[:, c]) for c in (0, 1)], axis=1)
    return x.astype(np.float32)

def list_audio():
    if not AUDIO_OK: return [], []
    p = pyaudio.PyAudio()
    try:
        loops = [d["name"] for d in p.get_loopback_device_info_generator()]
        wi = p.get_host_api_info_by_type(pyaudio.paWASAPI)["index"]
        mics = []
        for i in range(p.get_device_count()):
            d = p.get_device_info_by_index(i)
            if d["hostApi"] == wi and d["maxInputChannels"] > 0 and not d.get("isLoopbackDevice"):
                mics.append(d["name"])
        return loops, mics
    finally:
        p.terminate()

class AudioCapture:
    def __init__(self, sys_dev, mic_dev, sys_vol, mic_vol):
        self.p = pyaudio.PyAudio(); self.srcs = []; self.running = False; self.thread = None
        for name, vol, loop in ((sys_dev, sys_vol, True), (mic_dev, mic_vol, False)):
            if not name: continue
            try: self._open(self._find(name, loop), vol)
            except Exception as e: print("audio device error:", name, e)

    def _find(self, name, loop):
        if loop:
            if name == "__default__": return self.p.get_default_wasapi_loopback()
            for d in self.p.get_loopback_device_info_generator():
                if d["name"] == name: return d
        else:
            wi = self.p.get_host_api_info_by_type(pyaudio.paWASAPI)["index"]
            for i in range(self.p.get_device_count()):
                d = self.p.get_device_info_by_index(i)
                if d["name"] == name and d["hostApi"] == wi and d["maxInputChannels"] > 0 and not d.get("isLoopbackDevice"):
                    return d
        raise RuntimeError("device not found")

    def _open(self, info, vol):
        ch, rate = int(info["maxInputChannels"]), int(info["defaultSampleRate"])
        src = {"buf": np.zeros((0, 2), np.float32), "vol": float(vol), "lock": threading.Lock()}
        def cb(data, frames, ti, st, src=src, ch=ch, rate=rate):
            x = to_stereo48(data, ch, rate) * src["vol"]
            with src["lock"]: src["buf"] = np.concatenate((src["buf"], x))
            return (None, pyaudio.paContinue)
        src["stream"] = self.p.open(format=pyaudio.paFloat32, channels=ch, rate=rate, input=True,
                                    input_device_index=info["index"], frames_per_buffer=int(rate * 0.01),
                                    stream_callback=cb)
        self.srcs.append(src)

    def start(self, sink):
        self.running = True
        self.thread = threading.Thread(target=self._mix, args=(sink,), daemon=True); self.thread.start()

    def _mix(self, sink):
        N, period = 960, 0.02; nxt = time.monotonic()
        while self.running:
            mix = np.zeros((N, 2), np.float32)
            for s in self.srcs:
                with s["lock"]:
                    b = s["buf"]
                    if len(b) > RATE * 0.4: b = b[-int(RATE * 0.05):]  # fell behind: skip ahead
                    take = b[:N]; s["buf"] = b[N:]
                mix[:len(take)] += take
            try:
                sink.write((np.clip(mix, -1, 1) * 32767).astype("<i2").tobytes()); sink.flush()
            except (OSError, ValueError): break
            nxt += period; d = nxt - time.monotonic()
            if d > 0: time.sleep(d)
            elif d < -0.5: nxt = time.monotonic()

    def close(self):
        self.running = False
        if self.thread: self.thread.join(timeout=1)
        for s in self.srcs:
            try: s["stream"].stop_stream(); s["stream"].close()
            except Exception: pass
        try: self.p.terminate()
        except Exception: pass

# ---------------- recorder ----------------
def segments(): return sorted(glob.glob(str(BUFFER_DIR / "seg_*.ts")))
def cs2_running():
    return any((p.info["name"] or "").lower() == "cs2.exe" for p in psutil.process_iter(["name"]))

class Recorder:
    def __init__(self, bus):
        self.bus, self.proc, self.audio = bus, None, None
        self.quit, self.restart_req, self.last_status, self.last_hit = threading.Event(), False, "", 0.0
        self.game_exe, self.game_shown = None, ""
        self.fail_count, self.started, self.log_start = 0, 0.0, 0

    def build_cmd(self, with_audio):
        c, fps, enc = CFG, int(CFG["fps"]), CFG["encoder"]
        cmd = [FFMPEG, "-loglevel", "error", "-f", "lavfi", "-i",
               f"ddagrab={c['monitor']}:framerate={fps},hwdownload,format=bgra,"
               + (f"scale={c['width']}:{c['height']}," if int(c['width']) > 0 else "") + "format=nv12"]
        if with_audio:
            cmd += ["-f", "s16le", "-ar", "48000", "-ac", "2", "-i", "pipe:0",
                    "-c:a", "aac", "-b:a", "160k"]
        cmd += ["-c:v", enc]
        if enc == "h264_nvenc": cmd += ["-preset", "p4", "-rc", "cbr"]
        if enc == "libx264": cmd += ["-preset", "ultrafast", "-tune", "zerolatency"]
        b = c["bitrate"]
        cmd += ["-b:v", b, "-maxrate", b, "-bufsize", b, "-g", str(fps * SEG),
                "-force_key_frames", f"expr:gte(t,n_forced*{SEG})", "-f", "segment", "-segment_time", str(SEG),
                "-segment_format", "mpegts", "-reset_timestamps", "1", str(BUFFER_DIR / "seg_%06d.ts")]
        return cmd

    def start_ffmpeg(self):
        BUFFER_DIR.mkdir(parents=True, exist_ok=True)          # (rmtree + mkdir crashed on Windows when a file was still locked)
        for f in glob.glob(str(BUFFER_DIR / "*")):
            try: os.remove(f)
            except OSError: pass
        try: self.log_start = os.path.getsize(LOG_FILE)
        except OSError: self.log_start = 0
        self.audio = None
        if AUDIO_OK and (CFG["system_audio"] or CFG["mic_audio"]):
            try:
                a = AudioCapture(CFG["system_audio"], CFG["mic_audio"], CFG["system_volume"], CFG["mic_volume"])
                if a.srcs: self.audio = a
                else: a.close()
            except Exception as e: print("audio init failed:", e)
        self.proc = subprocess.Popen(self.build_cmd(self.audio is not None), creationflags=NOWIN | LOWPRIO,
                                     stdin=subprocess.PIPE if self.audio else None, stdout=LOG, stderr=LOG)
        if self.audio: self.audio.start(self.proc.stdin)
        self.started = time.monotonic(); print("recording started", flush=True)

    def stop_ffmpeg(self):
        if self.audio: self.audio.close(); self.audio = None
        if self.proc:
            try: self.proc.stdin and self.proc.stdin.close()
            except Exception: pass
            try:
                self.proc.terminate(); self.proc.wait(timeout=3)
            except Exception:
                try: self.proc.kill()
                except Exception: pass
            self.proc = None; self.game_exe = None; print("recording stopped", flush=True)

    def capture_interrupted(self):
        try:
            with open(LOG_FILE, "rb") as f:
                f.seek(self.log_start); tail = f.read().decode(errors="ignore").lower()
            return "887a0026" in tail or "acquirenextframe failed" in tail
        except OSError:
            return False

    def storage_ok(self):
        """False (and a 'nope' sound) when the storage cap is reached; with 'delete oldest' it makes room instead."""
        limit = float(CFG.get("storage_limit_gb", 0)) * GB
        if limit <= 0: return True
        used = storage_used()
        if used < limit: return True
        if CFG.get("when_full") == "oldest":
            need = est_clip_bytes()
            for f in sorted(clip_files(), key=lambda f: f.stat().st_mtime):
                if used + need <= limit: break
                try: size = f.stat().st_size
                except OSError: continue
                if remove_clip_files(f): used -= size
            return True
        if CFG["beep"]: play_sound("full")
        self.bus.storage_full.emit()
        return False

    def save_clip(self):
        if not self.proc: return
        if not self.storage_ok(): return
        segs = segments()[:-1][-(int(CFG["clip_seconds"]) // SEG):]  # skip the segment still being written
        if not segs: return
        lst = BUFFER_DIR / "list.txt"
        lst.write_text("".join(f"file '{Path(s).as_posix()}'\n" for s in segs))
        tag = safe_tag(self.game_shown)
        out = clips_dir() / (time.strftime("clip_%Y%m%d_%H%M%S") + (f"__{tag}" if tag else "") + ".mp4")
        subprocess.run([FFMPEG, "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                        "-c", "copy", "-movflags", "+faststart", str(out)], creationflags=NOWIN, stderr=LOG)
        if out.exists():
            print("saved", out, flush=True)
            if CFG["beep"]: play_sound("clip")
            self.bus.clip_saved.emit(str(out))

    def wanted(self):
        mode = CFG["record_mode"]
        names = {str(a).strip().lower() for a in CFG["app_list"] if str(a).strip()}
        hit = None
        if mode != "always" and names:
            for p in psutil.process_iter(["name"]):
                n = (p.info["name"] or "").lower()
                if n in names: hit = n; break
        fs = fullscreen_app() if mode in ("auto", "always") else None
        steam = None
        if mode == "auto" and CFG.get("steam_detect", True):   # the window you're in belongs to a Steam game
            fg = foreground_proc()
            if fg and steam_game_for(fg[1]): steam = fg[0]
        game = fs or steam or hit             # what you're actually playing right now
        if mode == "always": self.game_exe = game; return True
        ok = bool(hit) or (mode == "auto" and (fs is not None or steam is not None))
        now = time.monotonic()
        if ok: self.last_hit = now
        if game: self.game_exe = game          # sticks through the 15s grace period
        return ok or (self.proc is not None and now - self.last_hit < 15)  # grace: alt-tab doesn't cut the buffer

    def set_status(self, s):
        if s != self.last_status: self.last_status = s; self.bus.status.emit(s)

    def loop(self):
        while not self.quit.is_set():
            try:
                if self.restart_req: self.stop_ffmpeg(); self.restart_req = False
                want = self.wanted()
                if want and not self.proc: self.start_ffmpeg()
                elif not want and self.proc: self.stop_ffmpeg()
                elif self.proc and self.proc.poll() is not None:
                    ran = time.monotonic() - self.started
                    if self.capture_interrupted():   # screen locked / display asleep / game changed the display mode: normal, just retry
                        print("screen capture was interrupted (lock screen, sleep or display change) - retrying", flush=True)
                        self.stop_ffmpeg(); self.set_status("Capture interrupted - retrying"); time.sleep(4)
                        continue
                    self.fail_count = 1 if ran > 20 else self.fail_count + 1
                    print(f"ffmpeg exited after {ran:.1f}s - check encoder/monitor/audio settings", flush=True)
                    self.stop_ffmpeg(); self.set_status("Recorder stopped - check log")
                    if self.fail_count == 1: self.bus.toast.emit("Recorder stopped - right-click the tray star > Open log file")
                    time.sleep(min(6 * 2 ** (self.fail_count - 1), 60))   # 6s, 12s, 24s ... max 60s
                    continue
                self.set_status("●  Recording" if self.proc else "Waiting for a game")
                label = (friendly_name(self.game_exe) if self.game_exe else ("Desktop" if CFG["record_mode"] == "always" else "")) if self.proc else ""
                if label != self.game_shown: self.game_shown = label; self.bus.game.emit(label)
            except Exception as e:
                print("recorder error:", e, flush=True); self.stop_ffmpeg(); time.sleep(5)
            time.sleep(2)

    def cleanup(self):
        while not self.quit.is_set():
            time.sleep(SEG)
            for f in segments()[:-(int(CFG["clip_seconds"]) // SEG + 5)]:
                try: os.remove(f)
                except OSError: pass

    def start(self):
        threading.Thread(target=self.loop, daemon=True).start()
        threading.Thread(target=self.cleanup, daemon=True).start()
    def restart(self): self.restart_req = True
    def shutdown(self): self.quit.set(); self.stop_ffmpeg()

HK_HANDLE = None
def register_hotkey(rec):
    global HK_HANDLE
    try:
        if HK_HANDLE is not None:
            try: keyboard.remove_hotkey(HK_HANDLE)
            except Exception: pass
            HK_HANDLE = None
        HK_HANDLE = keyboard.add_hotkey(CFG["hotkey"], lambda: threading.Thread(target=rec.save_clip, daemon=True).start())
        print("hotkey registered:", CFG["hotkey"], flush=True); return True
    except Exception as e:
        print("hotkey error:", e, flush=True); return False

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
def startup_enabled():
    if not winreg: return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k: winreg.QueryValueEx(k, "Clipstar"); return True
    except OSError: return False
def set_startup(on):
    if not winreg: return
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            exe = sys.executable
            cmd = f'"{exe}" --minimized' if FROZEN else f'"{exe.replace("python.exe", "pythonw.exe")}" "{Path(__file__).resolve()}" --minimized'
            winreg.SetValueEx(k, "Clipstar", 0, winreg.REG_SZ, cmd)
        elif startup_enabled(): winreg.DeleteValue(k, "Clipstar")

# ---------------- UI ----------------
def fmt_ms(ms):
    s = max(0, int(ms // 1000)); return f"{s // 60}:{s % 60:02d}"

CARD_W = 292
THUMB_W, THUMB_H = CARD_W - 16, 154

def thumb_pixmap(jpg, dur, w=THUMB_W, h=THUMB_H, r=10):
    out = QPixmap(w, h); out.fill(Qt.transparent)
    p = QPainter(out); p.setRenderHint(QPainter.Antialiasing); p.setRenderHint(QPainter.SmoothPixmapTransform)
    path = QPainterPath(); path.addRoundedRect(0, 0, w, h, r, r); p.setClipPath(path)
    p.fillRect(0, 0, w, h, QColor(10, 11, 15))
    if jpg and Path(jpg).exists():
        pm = QPixmap(str(jpg)).scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        p.drawPixmap((w - pm.width()) // 2, (h - pm.height()) // 2, pm)
    if dur:
        txt = f"{int(dur // 60)}:{int(dur % 60):02d}"; f = QFont(); f.setBold(True); f.setPointSize(9); p.setFont(f)
        bw = p.fontMetrics().horizontalAdvance(txt) + 16
        p.setClipping(False); p.setPen(Qt.NoPen); p.setBrush(QColor(0, 0, 0, 175)); p.drawRoundedRect(w - bw - 8, h - 28, bw, 20, 6, 6)
        p.setPen(QColor("white")); p.drawText(QRectF(w - bw - 8, h - 28, bw, 20), Qt.AlignCenter, txt)
    p.end(); return out

class ClickLabel(QLabel):
    clicked = Signal()
    def __init__(self): super().__init__(); self.setCursor(Qt.PointingHandCursor)
    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton: self.clicked.emit()
        super().mouseReleaseEvent(e)

class ClipCard(QFrame):
    watch = Signal(str); delete = Signal(str)
    def __init__(self, path, game, bus):
        super().__init__(); self.setObjectName("clipcard"); self.setFixedWidth(CARD_W)
        self.path, self.game, self.bus = str(path), game, bus
        st = Path(path).stat(); self.mtime, self.size = st.st_mtime, st.st_size
        self.thumb = ClickLabel(); self.thumb.setFixedSize(THUMB_W, THUMB_H); self.thumb.clicked.connect(lambda: self.watch.emit(self.path))
        self.title = QLabel(game or "Clip"); self.title.setObjectName("cardtitle")
        self.meta = QLabel(""); self.meta.setObjectName("meta")
        copy = QPushButton("Copy clip"); copy.setObjectName("flat"); copy.clicked.connect(self.copy_clip)
        folder = QPushButton("Folder"); folder.setObjectName("flat"); folder.clicked.connect(self.show_folder)
        trash = QPushButton("Delete"); trash.setObjectName("flat"); trash.setProperty("class", "danger"); trash.setObjectName("danger")
        trash.clicked.connect(lambda: self.delete.emit(self.path))
        row = QHBoxLayout(); row.setSpacing(6); row.addWidget(copy, 1); row.addWidget(folder); row.addWidget(trash)
        lay = QVBoxLayout(self); lay.setContentsMargins(8, 8, 8, 10); lay.setSpacing(5)
        lay.addWidget(self.thumb); lay.addSpacing(4); lay.addWidget(self.title); lay.addWidget(self.meta); lay.addSpacing(2); lay.addLayout(row)
        self.update_meta(); self.refresh_thumb()
    def update_meta(self): self.meta.setText(f"{fmt_size(self.size)}   •   {fmt_ago(self.mtime)}")
    def refresh_thumb(self):
        self.thumb.setPixmap(thumb_pixmap(THUMB_DIR / (Path(self.path).stem + ".jpg"), get_dur(self.path)))
    def copy_clip(self):
        md = QMimeData(); md.setUrls([QUrl.fromLocalFile(self.path)]); QApplication.clipboard().setMimeData(md)
        self.bus.toast.emit("Clip copied - paste it into Discord or a message")
    def show_folder(self):
        if sys.platform == "win32": subprocess.Popen(["explorer", "/select,", os.path.normpath(self.path)])
        else: print("show in folder:", self.path)

class LibraryPage(QWidget):
    open_clip = Signal(str); summary = Signal(int, dict)
    def __init__(self, bus):
        super().__init__(); self.bus, self.cards, self.order, self.headers = bus, {}, [], []
        self.filter, self.search, self.cols = None, "", 0
        self.content = QWidget(); self.grid = QGridLayout(self.content)
        self.grid.setContentsMargins(2, 2, 2, 24); self.grid.setHorizontalSpacing(16); self.grid.setVerticalSpacing(14)
        self.grid.setAlignment(Qt.AlignTop | Qt.AlignLeft); self.grid.setRowStretch(9999, 1)
        self.scroll = QScrollArea(); self.scroll.setWidgetResizable(True); self.scroll.setWidget(self.content)
        self.scroll.setFrameShape(QFrame.NoFrame); self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.empty = QLabel(""); self.empty.setObjectName("empty"); self.empty.setAlignment(Qt.AlignCenter)
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.addWidget(self.scroll); lay.addWidget(self.empty, 1)
        self.timer = QTimer(self); self.timer.setSingleShot(True); self.timer.timeout.connect(self.relayout)
        bus.thumb_ready.connect(self.on_thumb); bus.clip_saved.connect(lambda p: self.refresh())

    def refresh(self):
        files = sorted(clip_files(), key=lambda f: f.stat().st_mtime, reverse=True)
        live = {str(f) for f in files}; missing = []
        for path in [k for k in self.cards if k not in live]:
            old = self.cards.pop(path); old.hide(); old.setParent(None); old.deleteLater()
        for f in files:
            sp = str(f)
            if sp not in self.cards:
                game = parse_clip(f.stem)[1]
                c = ClipCard(f, game, self.bus); c.watch.connect(self.open_clip); c.delete.connect(self.delete_clip)
                self.cards[sp] = c
                if not (THUMB_DIR / (f.stem + ".jpg")).exists() or get_dur(f) is None: missing.append(f)
            else: self.cards[sp].update_meta()
        self.order = [str(f) for f in files]
        counts = {}
        for c in self.cards.values(): k = c.game or "Other"; counts[k] = counts.get(k, 0) + 1
        self.summary.emit(len(files), counts); self.relayout()
        if missing: threading.Thread(target=self.make_thumbs, args=(missing,), daemon=True).start()

    def make_thumbs(self, files):
        for f in files:
            out = THUMB_DIR / (f.stem + ".jpg")
            if not out.exists():
                for ss in ("1", "0"):
                    subprocess.run([FFMPEG, "-loglevel", "error", "-y", "-ss", ss, "-i", str(f), "-frames:v", "1", "-vf", "scale=560:-1", str(out)], creationflags=NOWIN)
                    if out.exists(): break
            d = probe_duration(f)
            if d: (THUMB_DIR / (f.stem + ".dur")).write_text(str(d))
            self.bus.thumb_ready.emit(str(f))

    def on_thumb(self, path):
        c = self.cards.get(path)
        if c: c.refresh_thumb()

    def set_filter(self, game): self.filter = game; self.relayout()
    def set_search(self, text): self.search = text.strip().lower(); self.relayout()

    def matches(self, c):
        if self.filter is not None and (c.game or "Other") != self.filter: return False
        return not self.search or self.search in (c.game or "").lower() or self.search in Path(c.path).name.lower()

    def relayout(self):
        while self.grid.count(): self.grid.takeAt(0)
        for h in self.headers: h.hide(); h.setParent(None); h.deleteLater()
        self.headers = []
        for c in self.cards.values(): c.hide()
        visible = [self.cards[k] for k in self.order if k in self.cards and self.matches(self.cards[k])]
        self.cols = max(1, (self.scroll.viewport().width() - 8) // (CARD_W + 16))
        row = col = 0; last = None
        for c in visible:
            day = date.fromtimestamp(c.mtime)
            if day != last:
                if col: row += 1; col = 0
                h = QLabel(day_label(c.mtime), self.content); h.setObjectName("section"); h.show(); self.headers.append(h)
                self.grid.addWidget(h, row, 0, 1, self.cols); row += 1; last = day
            self.grid.addWidget(c, row, col); c.show(); col += 1
            if col >= self.cols: col = 0; row += 1
        have_any = bool(self.cards)
        self.scroll.setVisible(bool(visible)); self.empty.setVisible(not visible)
        if not visible:
            self.empty.setText("No clips match your search." if (have_any and (self.search or self.filter)) else
                               f"No clips yet\n\nPress  {CFG['hotkey'].upper()}  during a game to save your last {int(CFG['clip_seconds'])} seconds.")

    def resizeEvent(self, e):
        super().resizeEvent(e); self.timer.start(40)  # re-measure after Qt has resized the scroll area
    def showEvent(self, e): super().showEvent(e); self.timer.start(40)

    def delete_clip(self, path):
        if QMessageBox.question(self, "Delete clip", f"Delete {Path(path).name}?") != QMessageBox.Yes: return
        remove_clip_files(path); self.refresh()

class PlayerPage(QWidget):
    back = Signal(); deleted = Signal(str)
    def __init__(self, bus):
        super().__init__(); self.path = None
        self.video = QVideoWidget(); self.video.setMinimumSize(480, 270)
        self.player = QMediaPlayer(self); self.aout = QAudioOutput(self)
        self.player.setAudioOutput(self.aout); self.player.setVideoOutput(self.video)
        back = QPushButton("←  Back to clips"); back.setObjectName("flat"); back.clicked.connect(lambda: self.back.emit())
        self.name = QLabel(""); self.name.setObjectName("section")
        folder = QPushButton("Show in folder"); folder.setObjectName("flat"); folder.clicked.connect(self.show_folder)
        trash = QPushButton("Delete"); trash.setObjectName("danger"); trash.clicked.connect(self.delete)
        top = QHBoxLayout(); top.addWidget(back); top.addSpacing(8); top.addWidget(self.name, 1); top.addWidget(folder); top.addWidget(trash)
        self.play_btn = QPushButton("Pause"); self.play_btn.setFixedWidth(80); self.play_btn.clicked.connect(self.toggle)
        self.seek = QSlider(Qt.Horizontal); self.time = QLabel("0:00 / 0:00")
        self.vol = QSlider(Qt.Horizontal); self.vol.setRange(0, 100); self.vol.setValue(70); self.vol.setFixedWidth(110)
        self.aout.setVolume(0.7); self.vol.valueChanged.connect(lambda v: self.aout.setVolume(v / 100))
        self.seek.sliderMoved.connect(self.player.setPosition)
        self.player.positionChanged.connect(self.on_pos); self.player.durationChanged.connect(lambda d: self.seek.setRange(0, d))
        ctrl = QHBoxLayout(); ctrl.setSpacing(12); ctrl.addWidget(self.play_btn); ctrl.addWidget(self.seek, 1); ctrl.addWidget(self.time)
        ctrl.addWidget(QLabel("Volume")); ctrl.addWidget(self.vol)
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(12)
        lay.addLayout(top); lay.addWidget(self.video, 1); lay.addLayout(ctrl)

    def open(self, path):
        self.path = path; label, game = parse_clip(Path(path).stem)
        self.name.setText(f"{game}   ·   {label}" if game else label)
        self.player.setSource(QUrl.fromLocalFile(path)); self.player.play(); self.play_btn.setText("Pause")
    def close_clip(self):
        self.player.stop(); self.player.setSource(QUrl()); self.path = None
    def toggle(self):
        if self.player.playbackState() == QMediaPlayer.PlayingState: self.player.pause(); self.play_btn.setText("Play")
        else: self.player.play(); self.play_btn.setText("Pause")
    def on_pos(self, pos):
        if not self.seek.isSliderDown(): self.seek.setValue(pos)
        self.time.setText(f"{fmt_ms(pos)} / {fmt_ms(self.player.duration())}")
    def show_folder(self):
        if self.path and sys.platform == "win32": subprocess.Popen(["explorer", "/select,", os.path.normpath(self.path)])
    def delete(self):
        if not self.path: return
        p = self.path
        if QMessageBox.question(self, "Delete clip", f"Delete {Path(p).name}?") != QMessageBox.Yes: return
        self.close_clip()  # release the file lock first (Windows)
        remove_clip_files(p); self.deleted.emit(p)

class SettingsPage(QWidget):
    def __init__(self, bus, rec, apply_theme):
        super().__init__(); self.bus, self.rec, self.apply_theme = bus, rec, apply_theme
        self.hotkey = CFG["hotkey"]
        form = QFormLayout(); form.setLabelAlignment(Qt.AlignRight); form.setVerticalSpacing(12)
        self.hk = QPushButton(self.hotkey.upper()); self.hk.clicked.connect(self.capture_hotkey)
        bus.hotkey_set.connect(self.on_hotkey)
        self.secs = QSpinBox(); self.secs.setRange(30, 180); self.secs.setSingleStep(5); self.secs.setSuffix(" s")
        self.secs.setValue(int(CFG["clip_seconds"])); self.secs.setFixedWidth(90)
        self.secs_slider = QSlider(Qt.Horizontal); self.secs_slider.setRange(30, 180); self.secs_slider.setSingleStep(5)
        self.secs_slider.setPageStep(15); self.secs_slider.setValue(self.secs.value())
        self.secs_slider.valueChanged.connect(self.secs.setValue); self.secs.valueChanged.connect(self.secs_slider.setValue)
        self.len_row = QWidget(); lr = QHBoxLayout(self.len_row); lr.setContentsMargins(0, 0, 0, 0)
        lr.addWidget(self.secs_slider, 1); lr.addWidget(self.secs)
        self.buf_lbl = QLabel(""); self.buf_lbl.setObjectName("hint")
        self.res = self.combo([(a, f"{w}x{h}") for a, w, h in RESOLUTIONS], f"{CFG['width']}x{CFG['height']}")
        self.fps = self.combo([("30 FPS", 30), ("60 FPS", 60)], int(CFG["fps"]))
        self.qual = self.combo(QUALITIES, CFG["bitrate"])
        self.enc = self.combo(ENCODERS, CFG["encoder"])
        self.mon = QSpinBox(); self.mon.setRange(0, 5); self.mon.setValue(int(CFG["monitor"]))
        self.sysdev = QComboBox(); self.micdev = QComboBox()
        self.sysvol = QSlider(Qt.Horizontal); self.sysvol.setRange(0, 200); self.sysvol.setValue(int(CFG["system_volume"] * 100))
        self.micvol = QSlider(Qt.Horizontal); self.micvol.setRange(0, 200); self.micvol.setValue(int(CFG["mic_volume"] * 100))
        refresh = QPushButton("Refresh devices"); refresh.clicked.connect(self.fill_audio)
        self.mode = self.combo([("Auto: my apps + any fullscreen game", "auto"), ("Only the apps in my list", "apps"),
                                ("Always record (whole desktop)", "always")], CFG["record_mode"])
        self.apps = QLineEdit(", ".join(CFG["app_list"])); self.apps.setPlaceholderText("cs2.exe, valorant.exe")
        self.gnames = QLineEdit(", ".join(f"{k}={v}" for k, v in CFG.get("game_names", {}).items()))
        self.gnames.setPlaceholderText("huntgame.exe=Hunt: Showdown   (only if a name shows wrong)")
        self.running = QComboBox(); self.running.setMinimumWidth(180)
        add_b = QPushButton("Add"); add_b.clicked.connect(self.add_app)
        scan_b = QPushButton("Scan"); scan_b.clicked.connect(self.scan_apps)
        add_row = QHBoxLayout(); add_row.addWidget(self.running, 1); add_row.addWidget(add_b); add_row.addWidget(scan_b)
        self.mode_hint = QLabel(""); self.mode_hint.setObjectName("hint"); self.mode_hint.setWordWrap(True)
        self.mode.currentIndexChanged.connect(self.on_mode)
        self.steam = QCheckBox("Recognise games from Steam, Epic and Xbox"); self.steam.setChecked(bool(CFG.get("steam_detect", True)))
        self.steam_lbl = QLabel(""); self.steam_lbl.setObjectName("hint"); self.steam_lbl.setWordWrap(True)
        self.steam.toggled.connect(self.update_steam_lbl)
        self.beep = QCheckBox("Play a sound when a clip is saved"); self.beep.setChecked(bool(CFG["beep"]))
        self.svol = QSlider(Qt.Horizontal); self.svol.setRange(0, 100); self.svol.setValue(int(float(CFG.get("sound_volume", 0.7)) * 100))
        test_b = QPushButton("Test"); test_b.clicked.connect(lambda: (ensure_sounds(self.svol.value() / 100), play_sound("clip")))
        sv = QHBoxLayout(); sv.addWidget(self.svol, 1); sv.addWidget(test_b); self.sound_row = QWidget(); self.sound_row.setLayout(sv)
        lim0 = float(CFG.get("storage_limit_gb", 50))
        self.limit = QDoubleSpinBox(); self.limit.setRange(1, 5000); self.limit.setDecimals(0); self.limit.setSingleStep(5)
        self.limit.setSuffix(" GB"); self.limit.setValue(lim0 if lim0 > 0 else 50); self.limit.setFixedWidth(120)
        self.nolimit = QCheckBox("No limit"); self.nolimit.setChecked(lim0 <= 0)
        self.nolimit.toggled.connect(lambda c: self.limit.setEnabled(not c)); self.limit.setEnabled(lim0 > 0)
        lrow = QHBoxLayout(); lrow.addWidget(self.limit); lrow.addWidget(self.nolimit); lrow.addStretch()
        self.limit_row = QWidget(); self.limit_row.setLayout(lrow)
        self.whenfull = self.combo([("Stop clipping  (nothing gets deleted)", "stop"), ("Delete my oldest clips to make room", "oldest")], CFG.get("when_full", "stop"))
        self.store_lbl = QLabel(f"Currently using {fmt_size(storage_used())}"); self.store_lbl.setObjectName("hint")
        self.start = QCheckBox("Start Clipstar with Windows (in tray)"); self.start.setChecked(startup_enabled())
        self.folder = QLineEdit(CFG["clips_dir"]); br = QPushButton("Browse"); br.clicked.connect(self.browse)
        fr = QHBoxLayout(); fr.addWidget(self.folder); fr.addWidget(br)
        self.theme = self.combo([(k, k) for k in THEMES], CFG["theme"]); self.theme.currentIndexChanged.connect(
            lambda: self.apply_theme(self.theme.currentData()))
        def head(t): l = QLabel(t); l.setObjectName("status"); return l
        form.addRow(head("RECORDING"))
        for lab, w in (("Clip hotkey", self.hk), ("Clip length", self.len_row), ("", self.buf_lbl), ("Resolution", self.res), ("Frame rate", self.fps),
                       ("Quality", self.qual), ("Encoder", self.enc), ("Monitor #", self.mon)): form.addRow(lab, w)
        form.addRow(head("WHAT TO RECORD"))
        form.addRow("Record when", self.mode); form.addRow("Apps in my list", self.apps); form.addRow("Game names (optional)", self.gnames)
        form.addRow("Add a running app", add_row); form.addRow("", self.mode_hint)
        form.addRow("", self.steam); form.addRow("", self.steam_lbl)
        form.addRow(head("AUDIO"))
        if not AUDIO_OK:
            n = QLabel("Audio capture library not installed - clips will have no sound."); n.setObjectName("hint"); form.addRow(n)
        form.addRow("Game / system audio", self.sysdev); form.addRow("  Volume", self.sysvol)
        form.addRow("Microphone", self.micdev); form.addRow("  Volume", self.micvol); form.addRow("", refresh)
        form.addRow(head("STORAGE & SOUND"))
        form.addRow("Max storage for clips", self.limit_row); form.addRow("When it's full", self.whenfull); form.addRow("", self.store_lbl)
        form.addRow("", self.beep); form.addRow("  Sound volume", self.sound_row)
        form.addRow(head("GENERAL"))
        form.addRow("Clips folder", fr); form.addRow("Theme", self.theme)
        form.addRow("", self.start)
        form.addRow(head("UPDATES"))
        self.repo = QLineEdit(CFG.get("update_repo") or DEFAULT_UPDATE_REPO); self.repo.setPlaceholderText("your-github-name/clipstar")
        self.autoupd = QCheckBox("Check for updates when Clipstar starts"); self.autoupd.setChecked(bool(CFG.get("auto_update", True)))
        self.upd_btn = QPushButton("Check for updates"); self.upd_btn.clicked.connect(self.check_updates)
        self.inst_btn = QPushButton("Install && restart"); self.inst_btn.setObjectName("primary"); self.inst_btn.clicked.connect(self.install_now); self.inst_btn.hide()
        self.file_btn = QPushButton("Update from file..."); self.file_btn.clicked.connect(self.update_from_file)
        self.upd_lbl = QLabel("You're on version " + APP_VERSION + "."); self.upd_lbl.setObjectName("hint"); self.upd_lbl.setWordWrap(True)
        urow = QHBoxLayout(); urow.addWidget(self.upd_btn); urow.addWidget(self.inst_btn); urow.addWidget(self.file_btn); urow.addStretch()
        form.addRow("Version", QLabel(APP_VERSION)); form.addRow("Update source", self.repo); form.addRow("", self.autoupd)
        form.addRow("", urow); form.addRow("", self.upd_lbl)
        self.pending_m = None; self.bus.update_state.connect(self.on_update_state)
        self.save_btn = QPushButton("Save && apply"); self.save_btn.setObjectName("primary"); self.save_btn.clicked.connect(self.save)
        self.msg = QLabel(""); self.msg.setObjectName("hint")
        bar = QHBoxLayout(); bar.addWidget(self.save_btn); bar.addWidget(self.msg); bar.addStretch()
        inner = QWidget(); inner.setObjectName("card"); inner.setAttribute(Qt.WA_StyledBackground, True)
        il = QVBoxLayout(inner); il.setContentsMargins(28, 22, 28, 22); il.addLayout(form); il.addLayout(bar); il.addStretch()
        sc = QScrollArea(); sc.setWidgetResizable(True); sc.setWidget(inner)
        QVBoxLayout(self).addWidget(sc)
        self.fill_audio(); self.scan_apps(); self.on_mode(); self.update_steam_lbl()
        self.secs.valueChanged.connect(self.update_buf); self.qual.currentIndexChanged.connect(self.update_buf); self.update_buf()

    def check_updates(self):
        CFG["update_repo"] = self.repo.text().strip(); save_config()
        self.upd_btn.setEnabled(False); self.inst_btn.hide(); self.upd_lbl.setText("Checking...")
        def work():
            try: m = check_update(); self.bus.update_state.emit({"kind": "available" if m else "current", "m": m})
            except Exception as e: self.bus.update_state.emit({"kind": "error", "msg": str(e)})
        threading.Thread(target=work, daemon=True).start()

    def on_update_state(self, st):
        k = st.get("kind"); self.upd_btn.setEnabled(True)
        if k == "available":
            m = st["m"]; self.pending_m = m; notes = str(m.get("notes", "")).strip()
            self.upd_lbl.setText(f"Version {m['version']} is available (you have {APP_VERSION})." + (f"\n{notes}" if notes else ""))
            self.inst_btn.show(); self.inst_btn.setEnabled(True)
        elif k == "current": self.pending_m = None; self.inst_btn.hide(); self.upd_lbl.setText(f"You're up to date - version {APP_VERSION}.")
        elif k == "error": self.inst_btn.setEnabled(True); self.file_btn.setEnabled(True); self.upd_lbl.setText("Update problem: " + st.get("msg", "unknown error"))
        elif k == "working": self.upd_lbl.setText(st.get("msg", "Working..."))
        elif k == "installed": self.upd_lbl.setText(f"Installed version {st['version']} - restarting..."); self.restart_now()

    def install_now(self):
        m = self.pending_m
        if not m: return
        self.inst_btn.setEnabled(False); self.upd_btn.setEnabled(False); self.bus.update_state.emit({"kind": "working", "msg": f"Downloading {m['version']}..."})
        def work():
            try: data = download_update(m); install_update(data, m["version"]); self.bus.update_state.emit({"kind": "installed", "version": m["version"]})
            except Exception as e: self.bus.update_state.emit({"kind": "error", "msg": str(e)})
        threading.Thread(target=work, daemon=True).start()

    def update_from_file(self):
        f, _ = QFileDialog.getOpenFileName(self, "Choose a Clipstar update (clipstar.py)", str(Path.home() / "Downloads"), "Clipstar update (*.py)")
        if not f: return
        try:
            data = Path(f).read_bytes(); ver = verify_update(data)
            if ver_tuple(ver) < ver_tuple(APP_VERSION) and QMessageBox.question(self, "Clipstar", f"That file is version {ver}, older than the {APP_VERSION} you have. Install it anyway?") != QMessageBox.Yes: return
            install_update(data, ver); self.bus.update_state.emit({"kind": "installed", "version": ver})
        except Exception as e: self.bus.update_state.emit({"kind": "error", "msg": str(e)})

    def restart_now(self):
        try: restart_app()
        except OSError as e: self.upd_lbl.setText(f"Installed, but couldn't restart automatically ({e}). Quit and reopen Clipstar."); return
        self.rec.shutdown(); QApplication.quit()

    def update_buf(self):
        mbps = int(str(self.qual.currentData()).rstrip("M")); mb = int(mbps * self.secs.value() / 8)
        m, s = divmod(self.secs.value(), 60)
        self.buf_lbl.setText(f"{m}:{s:02d} per clip  -  uses about {mb} MB of temporary disk space while recording")

    def update_steam_lbl(self):
        if not self.steam.isChecked(): self.steam_lbl.setText("Off - only your app list and fullscreen detection are used."); return
        g = steam_games(force=True)
        by = STEAM_CACHE.get("by", {}); parts = [f"{n} {k}" for k, n in by.items() if n]
        self.steam_lbl.setText(f"Found {len(g)} games ({', '.join(parts)}). "
                               "In Auto mode, whichever of them you're playing is recorded and named automatically." if g else
                               "No Steam, Epic or Xbox games found. Auto mode still records anything fullscreen.")

    def on_mode(self):
        m = self.mode.currentData()
        self.mode_hint.setText({"auto": "Records whenever a listed app is running, or any app goes fullscreen (games, borderless windows). Stops 15s after it ends.",
                                "apps": "Records only while one of the listed programs is running.",
                                "always": "Records your whole screen the entire time Clipstar is running (uses more disk and GPU)."}[m])
        for w in (self.apps, self.running): w.setEnabled(m != "always")
        self.steam.setEnabled(m == "auto")

    def scan_apps(self):
        self.running.clear()
        for n in list_window_apps(): self.running.addItem(n)

    def add_app(self):
        n = self.running.currentText().strip()
        cur = [a.strip() for a in self.apps.text().split(",") if a.strip()]
        if n and n.lower() not in [a.lower() for a in cur]: cur.append(n)
        self.apps.setText(", ".join(cur))

    def combo(self, items, current):
        c = QComboBox()
        for label, data in items: c.addItem(label, data)
        i = c.findData(current); c.setCurrentIndex(max(0, i)); return c

    def fill_audio(self):
        try: loops, mics = list_audio()
        except Exception as e: print("audio list error:", e); loops, mics = [], []
        self.sysdev.clear(); self.micdev.clear()
        self.sysdev.addItem("Default output (auto)", "__default__"); self.sysdev.addItem("None (no game audio)", None)
        for n in loops: self.sysdev.addItem(n, n)
        self.micdev.addItem("None (no mic)", None)
        for n in mics: self.micdev.addItem(n, n)
        for combo, key in ((self.sysdev, "system_audio"), (self.micdev, "mic_audio")):
            i = combo.findData(CFG[key])
            if i < 0 and CFG[key]: combo.addItem(str(CFG[key]) + "  (not found)", CFG[key]); i = combo.count() - 1
            combo.setCurrentIndex(max(0, i))

    def capture_hotkey(self):
        self.hk.setText("Press a key...")
        def work():
            try: k = keyboard.read_hotkey(suppress=False)
            except Exception: k = self.hotkey
            self.bus.hotkey_set.emit(k)
        threading.Thread(target=work, daemon=True).start()
    def on_hotkey(self, k): self.hotkey = k; self.hk.setText(k.upper())
    def browse(self):
        d = QFileDialog.getExistingDirectory(self, "Clips folder", self.folder.text())
        if d: self.folder.setText(d)

    def save(self):
        w, h = (int(v) for v in self.res.currentData().split("x"))
        CFG.update(hotkey=self.hotkey, clip_seconds=self.secs.value(), width=w, height=h, fps=self.fps.currentData(),
                   bitrate=self.qual.currentData(), encoder=self.enc.currentData(), monitor=self.mon.value(),
                   system_audio=self.sysdev.currentData(), mic_audio=self.micdev.currentData(),
                   system_volume=self.sysvol.value() / 100, mic_volume=self.micvol.value() / 100,
                   record_mode=self.mode.currentData(), app_list=[a.strip() for a in self.apps.text().split(",") if a.strip()],
                   game_names={k.strip().lower(): v.strip() for k, _, v in (x.partition("=") for x in self.gnames.text().split(",")) if k.strip() and v.strip()},
                   steam_detect=self.steam.isChecked(), beep=self.beep.isChecked(), sound_volume=self.svol.value() / 100, when_full=self.whenfull.currentData(),
                   storage_limit_gb=(0.0 if self.nolimit.isChecked() else float(self.limit.value())),
                   clips_dir=self.folder.text(), theme=self.theme.currentData(),
                   update_repo=self.repo.text().strip(), auto_update=self.autoupd.isChecked())
        NAME_CACHE.clear(); save_config(); clips_dir(); ensure_sounds()
        try: set_startup(self.start.isChecked())
        except OSError as e: print("startup error:", e)
        ok = register_hotkey(self.rec); self.rec.restart()
        self.msg.setText("Saved - recorder restarting." if ok else "Saved, but that hotkey is invalid.")
        self.store_lbl.setText(f"Currently using {fmt_size(storage_used())}")
        self.bus.clip_saved.emit(""); self.bus.settings_changed.emit()

class StorageRing(QWidget):
    def __init__(self):
        super().__init__(); self.setFixedSize(78, 78); self.frac, self.state, self.unlimited = 0.0, "ok", False
        self.c1, self.c2 = "#ffb02e", "#5b9bff"
    def set_state(self, frac, state, unlimited): self.frac, self.state, self.unlimited = frac, state, unlimited; self.update()
    def paintEvent(self, e):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing); r = QRectF(8, 8, 62, 62)
        pen = QPen(QColor(255, 255, 255, 32), 7); pen.setCapStyle(Qt.RoundCap); p.setPen(pen); p.drawEllipse(r)
        frac = max(0.0, min(1.0, self.frac))
        if frac > 0:
            g = QLinearGradient(0, 0, 78, 78)
            c1, c2 = {"full": ("#ff4d5e", "#ff7a5c"), "warn": ("#ff9f43", "#ffc857")}.get(self.state, (self.c1, self.c2))
            g.setColorAt(0, QColor(c1)); g.setColorAt(1, QColor(c2))
            pen = QPen(g, 7); pen.setCapStyle(Qt.RoundCap); p.setPen(pen); p.drawArc(r, 90 * 16, -int(360 * 16 * frac))
        f = QFont(); f.setBold(True); f.setPointSize(12); p.setFont(f); p.setPen(QColor("#ff6b78") if self.state == "full" else QColor("#f2f4f8"))
        p.drawText(self.rect(), Qt.AlignCenter, "∞" if self.unlimited else f"{int(round(frac * 100))}%")

class MainWindow(QWidget):
    def __init__(self, bus, rec, icon, app):
        super().__init__(); self.app, self.first_hide, self.glow_filter, self.bus = app, True, None, bus
        self.glass_alpha, self.glass_stops = None, THEMES["Clipstar"]["stops"]
        self._status, self._game, self.cur_filter, self.game_btns = "Starting...", "", None, {}
        self.setObjectName("root"); self.setAttribute(Qt.WA_StyledBackground, True)
        self.setWindowTitle("Clipstar"); self.setWindowIcon(icon); self.resize(1280, 800); self.setMinimumSize(1020, 640)
        # ---- sidebar
        tf = QFont("Bahnschrift", 17); tf.setBold(True); tf.setLetterSpacing(QFont.AbsoluteSpacing, 3)
        self.title = GradientLabel("★  CLIPSTAR", tf)
        sf = QFont("Bahnschrift", 8); sf.setLetterSpacing(QFont.AbsoluteSpacing, 2)
        self.sub = QLabel("INSTANT REPLAY  ·  ANY GAME"); self.sub.setObjectName("sub"); self.sub.setFont(sf); self.sub.setWordWrap(True)
        self.line = AccentLine()
        self.nav_group = QButtonGroup(self); self.nav_group.setExclusive(True)
        self.btn_clips = self.nav("All clips"); self.btn_clips.setChecked(True); self.btn_clips.clicked.connect(lambda: self.show_library(None))
        self.btn_settings = self.nav("Settings"); self.btn_settings.clicked.connect(self.show_settings)
        self.games_lbl = QLabel("GAMES"); self.games_lbl.setObjectName("sub"); self.games_lbl.setFont(sf)
        self.games_box = QVBoxLayout(); self.games_box.setSpacing(2)
        self.ring = StorageRing()
        self.st_title = QLabel("STORAGE"); self.st_title.setObjectName("sub"); self.st_title.setFont(sf)
        self.st_used = QLabel("0 MB"); self.st_used.setObjectName("cardtitle")
        self.st_of = QLabel(""); self.st_of.setObjectName("meta")
        self.st_state = QLabel(""); self.st_state.setObjectName("meta"); self.st_state.setWordWrap(True)
        txt = QVBoxLayout(); txt.setSpacing(1)
        for w in (self.st_title, self.st_used, self.st_of, self.st_state): txt.addWidget(w)
        self.store_card = QFrame(); self.store_card.setObjectName("card")
        sr = QHBoxLayout(self.store_card); sr.setContentsMargins(10, 10, 12, 10); sr.setSpacing(8); sr.addWidget(self.ring); sr.addLayout(txt, 1)
        sb = QVBoxLayout(); sb.setContentsMargins(16, 18, 16, 16); sb.setSpacing(4)
        sb.addWidget(self.title); sb.addWidget(self.sub); sb.addSpacing(6); sb.addWidget(self.line); sb.addSpacing(14)
        sb.addWidget(self.btn_clips); sb.addWidget(self.btn_settings); sb.addSpacing(14); sb.addWidget(self.games_lbl); sb.addSpacing(2)
        sb.addLayout(self.games_box); sb.addStretch(); sb.addWidget(self.store_card)
        self.sidebar = QFrame(); self.sidebar.setObjectName("sidebar"); self.sidebar.setFixedWidth(244); self.sidebar.setLayout(sb)
        # ---- top bar
        self.status = QLabel(""); self.status.setObjectName("pill")
        self.rec_fx = shadow(self.status, "#ff4646", 0); self.status.setGraphicsEffect(self.rec_fx)
        self.pulse = QVariantAnimation(self); self.pulse.setDuration(1400); self.pulse.setLoopCount(-1)
        for k, v in ((0.0, 2.0), (0.5, 22.0), (1.0, 2.0)): self.pulse.setKeyValueAt(k, v)
        self.pulse.valueChanged.connect(lambda v: self.rec_fx.setBlurRadius(float(v)))
        self.chip = QLabel(""); self.chip.setObjectName("chip")
        self.searchbox = QLineEdit(); self.searchbox.setObjectName("search"); self.searchbox.setPlaceholderText("Search clips")
        self.searchbox.setFixedWidth(250); self.searchbox.setClearButtonEnabled(True)
        top = QHBoxLayout(); top.setSpacing(10); top.addWidget(self.status); top.addWidget(self.chip); top.addStretch(); top.addWidget(self.searchbox)
        # ---- pages
        self.library = LibraryPage(bus); self.player = PlayerPage(bus); self.settings = SettingsPage(bus, rec, self.set_theme)
        self.stack = QStackedWidget()
        for w in (self.library, self.player, self.settings): self.stack.addWidget(w)
        right = QVBoxLayout(); right.setContentsMargins(24, 16, 24, 18); right.setSpacing(14); right.addLayout(top); right.addWidget(self.stack, 1)
        root = QHBoxLayout(self); root.setContentsMargins(0, 0, 0, 0); root.setSpacing(0); root.addWidget(self.sidebar); root.addLayout(right, 1)
        # ---- wiring
        bus.status.connect(self.on_status); bus.game.connect(self.on_game); bus.settings_changed.connect(self.on_settings_changed)
        self.library.summary.connect(self.on_summary); self.library.open_clip.connect(self.open_clip)
        self.player.back.connect(lambda: self.stack.setCurrentIndex(0)); self.player.deleted.connect(self.on_deleted)
        self.searchbox.textChanged.connect(self.on_search)
        self.store_timer = QTimer(self); self.store_timer.timeout.connect(self.update_storage); self.store_timer.start(20000)
        self.set_theme(CFG["theme"]); self.refresh_chip(); self.render_pill(); self.library.refresh()

    def nav(self, text):
        b = QPushButton(text); b.setObjectName("nav"); b.setCheckable(True); b.setCursor(Qt.PointingHandCursor)
        self.nav_group.addButton(b); return b

    # ---- navigation
    def show_library(self, game):
        self.cur_filter = game; self.player.close_clip(); self.library.set_filter(game); self.stack.setCurrentIndex(0)
        (self.btn_clips if game is None or game not in self.game_btns else self.game_btns[game]).setChecked(True)
    def show_settings(self):
        self.player.close_clip(); self.stack.setCurrentIndex(2); self.btn_settings.setChecked(True)
    def open_clip(self, path): self.player.open(path); self.stack.setCurrentIndex(1)
    def on_deleted(self, path): self.library.refresh(); self.stack.setCurrentIndex(0)
    def on_search(self, text):
        self.library.set_search(text)
        if text and self.stack.currentIndex() != 0: self.show_library(self.cur_filter)
    def on_summary(self, total, counts):
        self.btn_clips.setText(f"All clips   ·   {total}")
        for b in self.game_btns.values(): self.nav_group.removeButton(b); b.hide(); b.setParent(None); b.deleteLater()
        self.game_btns = {}
        while self.games_box.count(): self.games_box.takeAt(0)
        for name, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0].lower())):
            b = self.nav(f"{name}   ·   {n}"); b.clicked.connect(lambda _=False, g=name: self.show_library(g))
            self.games_box.addWidget(b); self.game_btns[name] = b
        if self.cur_filter is not None and self.cur_filter not in self.game_btns: self.cur_filter = None; self.library.set_filter(None)
        if self.stack.currentIndex() != 2: (self.game_btns.get(self.cur_filter) or self.btn_clips).setChecked(True)
        self.games_lbl.setVisible(bool(self.game_btns)); self.update_storage()

    # ---- header widgets
    def on_status(self, s): self._status = s; self.render_pill()
    def on_game(self, name):
        self._game = name; self.render_pill()
        self.sub.setText(f"INSTANT REPLAY\n{name.upper()}" if name else "INSTANT REPLAY  ·  ANY GAME")
    def render_pill(self):
        if self._status.startswith("●"):
            self.status.setText("●  REC" + (f"   ·   {self._game}" if self._game else ""))
            self.status.setStyleSheet("color:#ff5d5d"); self.pulse.start()
        else:
            self.pulse.stop(); self.rec_fx.setBlurRadius(0); self.status.setText(self._status); self.status.setStyleSheet("")
    def refresh_chip(self):
        m, sec = divmod(int(CFG["clip_seconds"]), 60)
        self.chip.setText(f"{CFG['hotkey'].upper()}   ·   Clip {m}:{sec:02d}")
    def on_settings_changed(self): self.refresh_chip(); self.update_storage(); self.library.refresh()

    def update_storage(self):
        used = storage_used(); lim = float(CFG.get("storage_limit_gb", 0)) * GB; stop = CFG.get("when_full", "stop") == "stop"
        self.st_used.setText(fmt_size(used))
        if lim <= 0:
            self.ring.set_state(0.0, "ok", True); self.st_of.setText("No limit"); self.st_state.setText(""); return
        frac = used / lim; self.st_of.setText(f"of {CFG['storage_limit_gb']:g} GB")
        if used >= lim:
            self.ring.set_state(1.0, "full" if stop else "warn", False)
            self.st_state.setText("Full - paused" if stop else "Full - recycling"); color = "#ff6b78" if stop else "#ffb15c"
        elif frac >= 0.85:
            self.ring.set_state(frac, "warn", False); self.st_state.setText("Almost full"); color = "#ffb15c"
        else:
            self.ring.set_state(frac, "ok", False); self.st_state.setText(""); color = ""
        self.st_state.setStyleSheet(f"color:{color}" if color else "")

    def paintEvent(self, e):
        if self.glass_alpha is not None:
            p = QPainter(self); p.setCompositionMode(QPainter.CompositionMode_Source)
            g = QLinearGradient(0, 0, self.width(), self.height())
            for pos, col in zip((0.0, 0.5, 1.0), self.glass_stops):
                c = QColor(col); c.setAlphaF(self.glass_alpha); g.setColorAt(pos, c)
            p.fillRect(self.rect(), g); p.end()
        super().paintEvent(e)

    def set_theme(self, name):
        t = THEMES.get(name, THEMES["Clipstar"]); a, b = t["accent"], t.get("accent2", t["accent"])
        want = IS_WIN
        if want != self.testAttribute(Qt.WA_TranslucentBackground):
            vis = self.isVisible(); self.setAttribute(Qt.WA_TranslucentBackground, want)
            if vis: self.hide(); self.show()
        backdrop = False
        if want:
            backdrop = enable_backdrop(int(self.winId()))
            if not backdrop:  # no acrylic support (e.g. Windows 10): fall back to a solid window
                vis = self.isVisible(); self.setAttribute(Qt.WA_TranslucentBackground, False)
                if vis: self.hide(); self.show()
        f = QFont(); f.setFamilies(["Segoe UI Variable Display", "Segoe UI", "Inter"]); f.setPointSize(10); self.app.setFont(f)
        self.glass_stops = t["stops"]; self.glass_alpha = 0.93 if backdrop else 1.0
        self.app.setStyleSheet(stylesheet(t, solid=not backdrop)); self.update()
        self.title.set_colors(a, b); self.line.set_colors(a, b); self.ring.c1, self.ring.c2 = a, b; self.ring.update()
        self.title.setGraphicsEffect(shadow(self.title, a, 14)); self.line.setGraphicsEffect(shadow(self.line, a, 20))
        self.settings.save_btn.setGraphicsEffect(shadow(self.settings.save_btn, a, 24))
        if self.glow_filter:
            for btn in self.findChildren(QPushButton): btn.removeEventFilter(self.glow_filter)
        self.glow_filter = HoverGlow(a)
        for btn in self.findChildren(QPushButton):
            if btn.objectName() not in ("primary", "nav", "flat", "danger"): btn.installEventFilter(self.glow_filter)

    def closeEvent(self, e):  # keep recording in the tray
        e.ignore(); self.hide(); self.player.close_clip()
        if self.first_hide and hasattr(self, "tray"):
            self.tray.showMessage("Clipstar", "Still running in the tray. Right-click the star to quit.", QSystemTrayIcon.Information, 3000)
            self.first_hide = False

def msgbox(text):
    QMessageBox.information(None, "Clipstar", text)

def main():
    print(f"Clipstar {APP_VERSION} starting (running {Path(__file__).name} from {Path(__file__).resolve().parent})", flush=True)
    app = QApplication(sys.argv); app.setQuitOnLastWindowClosed(False)
    if not (APP_DIR / "ffmpeg.exe").exists() and not shutil.which("ffmpeg"):
        msgbox("ffmpeg not found. Put ffmpeg.exe next to Clipstar.exe."); return 1
    lock = socket.socket()
    for attempt in range(30 if "--updated" in sys.argv else 1):      # after an update the old copy needs a moment to exit
        try: lock.bind(("127.0.0.1", 47653)); break
        except OSError:
            if attempt >= (29 if "--updated" in sys.argv else 0): msgbox("Clipstar is already running (check the system tray)."); return 0
            time.sleep(0.5)
    bus = Bus(); rec = Recorder(bus); icon = make_icon(); ensure_sounds()
    win = MainWindow(bus, rec, icon, app)
    tray = QSystemTrayIcon(icon, app); tray.setToolTip("Clipstar"); win.tray = tray
    menu = QMenu()
    menu.addAction("Open Clipstar", lambda: (win.show(), win.raise_(), win.activateWindow()))
    menu.addAction("Save clip now", lambda: threading.Thread(target=rec.save_clip, daemon=True).start())
    menu.addAction("Open log file", lambda: os.startfile(str(LOG_FILE)) if sys.platform == "win32" else None)
    menu.addSeparator()
    menu.addAction("Quit Clipstar", lambda: (rec.shutdown(), app.quit()))
    tray.setContextMenu(menu)
    tray.activated.connect(lambda r: (win.show(), win.activateWindow()) if r in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick) else None)
    tray.show()
    bus.storage_full.connect(lambda: tray.showMessage("Storage full", f"Clipstar reached your {CFG['storage_limit_gb']:g} GB limit, so new clips are paused. "
                                                      "Delete some clips or raise the limit in Settings.", QSystemTrayIcon.Warning, 6000))
    bus.toast.connect(lambda t: tray.showMessage("Clipstar", t, QSystemTrayIcon.Information, 2000))
    bus.clip_saved.connect(lambda p: tray.showMessage("Clip saved", Path(p).name, QSystemTrayIcon.Information, 2500) if p else None)
    if not register_hotkey(rec):
        tray.showMessage("Clipstar", f"Couldn't register the {CFG['hotkey'].upper()} hotkey. Try another key in Settings.", QSystemTrayIcon.Warning, 6000)
    rec.start()
    if "--minimized" not in sys.argv: win.show()
    QTimer.singleShot(20000, confirm_boot)
    rb = UPD_DIR / "rollback.txt"
    if rb.exists():
        try: tray.showMessage("Clipstar", rb.read_text(encoding="utf-8").strip(), QSystemTrayIcon.Warning, 8000); rb.unlink()
        except OSError: pass
    def on_update(st):
        if st.get("kind") == "available" and st.get("auto"):
            tray.showMessage("Clipstar update", f"Version {st['m']['version']} is ready. Click here to install it.", QSystemTrayIcon.Information, 8000)
            tray.messageClicked.connect(lambda: (win.show(), win.raise_(), win.show_settings()))
    bus.update_state.connect(on_update)
    def auto_check():
        try: m = check_update()
        except Exception as e: print("update check:", e, flush=True); return
        if m: bus.update_state.emit({"kind": "available", "m": m, "auto": True})
    if CFG.get("auto_update", True) and update_manifest_url() and "--updated" not in sys.argv:
        QTimer.singleShot(8000, lambda: threading.Thread(target=auto_check, daemon=True).start())
    code = app.exec(); rec.shutdown()
    if not RESTARTING: confirm_boot()          # a clean quit means this version started fine
    return code

if __name__ == "__main__":
    sys.exit(main())
