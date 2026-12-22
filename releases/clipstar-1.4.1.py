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
from PySide6.QtGui import QIcon, QPixmap, QPainter, QPolygonF, QColor, QFont, QLinearGradient, QPainterPath, QPen, QBrush, QImage, QRegion
from PySide6.QtCore import QPointF, QEasingCurve, QRect, QPoint
from PySide6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout, QTabWidget, QLabel,
    QPushButton, QListWidget, QListWidgetItem, QSlider, QComboBox, QSpinBox, QCheckBox, QLineEdit,
    QFormLayout, QScrollArea, QFileDialog, QMessageBox, QSystemTrayIcon, QMenu, QGraphicsDropShadowEffect,
    QFrame, QGridLayout, QButtonGroup, QStackedWidget, QDoubleSpinBox,
    QGraphicsScene, QGraphicsPixmapItem, QGraphicsBlurEffect)
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from PySide6.QtMultimediaWidgets import QVideoWidget

APP_VERSION = "1.4.1"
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
    "record_mode": "auto", "app_list": ["cs2.exe"], "game_names": {}, "steam_detect": True, "update_repo": "", "auto_update": True, "auto_clip": False, "auto_events": ["multi3", "multi4", "ace", "quick"], "auto_pre": 12, "auto_post": 6, "quick_n": 3, "quick_window": 8, "auto_sound": False, "gsi_token": "", "hotkey2": "", "short_seconds": 15, "bg_dim": 45, "bg_blur": 20, "bg_name": "", "native_titlebar": False, "toast_on": True, "toast_pos": "bottom-right", "toast_secs": 4, "storage_limit_gb": 50.0, "when_full": "stop", "sound_volume": 0.7, "clips_dir": str(Path.home() / "Videos" / "clipstar"),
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
NATIVE_BAR = bool(CFG.get("native_titlebar", False))      # read once at start: a window's frame can't change while it is open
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
    #fav{{background:rgba(0,0,0,0.42);border:none;border-radius:15px;color:rgba(255,255,255,0.78);font-size:17px;padding:0}}
    #fav:hover{{background:rgba(0,0,0,0.66);color:{a}}}
    #fav[on="true"]{{background:rgba(0,0,0,0.62);color:{a}}}
    #badge{{background:{a};color:#10131a;border-radius:9px;padding:2px 9px;font-weight:bold;font-size:11px}}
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
    game = next((x for x in (m.group(2) or "").split("__") if x and not x.startswith("ev-")), None)
    return label, game

def clip_event(stem):
    """The auto-clip badge (ACE, 3K, ...) stored in a clip's file name, or None."""
    m = re.search(r"__ev-([A-Z0-9]+)$", stem); return m.group(1) if m else None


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
FAV_FILE = CONFIG_DIR / "favorites.json"; FAV_KEY = "\u2605 Favourites"
def _load_favs():
    try: return {str(x) for x in json.loads(FAV_FILE.read_text(encoding="utf-8"))}
    except Exception: return set()
FAVS = _load_favs()
def is_fav(path): return Path(path).name in FAVS
def set_fav(path, on):
    """Favourite clips are never removed by 'delete my oldest clips'. Saved next to settings.json."""
    (FAVS.add if on else FAVS.discard)(Path(path).name)
    try:
        tmp = FAV_FILE.with_suffix(".tmp"); tmp.write_text(json.dumps(sorted(FAVS)), encoding="utf-8"); os.replace(tmp, FAV_FILE)
    except OSError as e: print("favourites save failed:", e)

def remove_clip_files(path):
    stem = Path(path).stem
    try: os.remove(path)
    except OSError as e: print("delete failed:", e); return False
    if is_fav(path): set_fav(path, False)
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

def make_thumb(f):
    """Make (or reuse) a clip's thumbnail and length. Safe to call from several threads at once. Returns (jpg path or None, seconds or None)."""
    f = Path(f); out = THUMB_DIR / (f.stem + ".jpg")
    if not out.exists():
        tmp = THUMB_DIR / f"{f.stem}.{threading.get_ident()}.tmp.jpg"
        try:
            for ss in ("1", "0"):
                subprocess.run([FFMPEG, "-loglevel", "error", "-y", "-ss", ss, "-i", str(f), "-frames:v", "1", "-vf", "scale=560:-1", str(tmp)], creationflags=NOWIN)
                if tmp.exists(): break
            if tmp.exists():
                try: os.replace(tmp, out)
                except OSError: pass
        finally:
            try: tmp.unlink()
            except OSError: pass
    d = get_dur(f)
    if d is None:
        d = probe_duration(f)
        if d:
            try: (THUMB_DIR / (f.stem + ".dur")).write_text(str(d))
            except OSError: pass
    return (out if out.exists() else None), d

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

# --- Auto-clip: CS2 Game State Integration (Valve's official feed) -> moments -> clips ---
AUTO_MAX = 150                      # longest auto clip in seconds
GSI_PORT = 47654
GSI_CFG_NAME = "gamestate_integration_clipstar.cfg"
AUTO_EVENTS = [   # key, what you see in Settings, badge on the clip
    ("kill", "Every kill", "KILL"), ("headshot", "Headshot kills", "HS"),
    ("multi2", "2K - two kills in a round", "2K"), ("multi3", "3K - three kills in a round", "3K"),
    ("multi4", "4K - four kills in a round", "4K"), ("ace", "Ace - five kills in a round", "ACE"),
    ("quick", "Quick kills (you set how many, and how fast)", "QUICK"), ("sniper", "Sniper rifle kills", "AWP"),
    ("knife", "Knife or Zeus kills", "KNIFE"), ("round_win", "Rounds your team wins", "ROUND"),
    ("close", "Close call - won a round on 20 HP or less", "CLOSE"), ("mvp", "Round MVP", "MVP"),
]
BADGE_OF = {k: b for k, _, b in AUTO_EVENTS}; BADGE_OF["test"] = "TEST"
BADGE_ORDER = ["ACE", "4K", "3K", "QUICK", "CLOSE", "2K", "KNIFE", "AWP", "MVP", "HS", "ROUND", "KILL", "TEST"]

def best_badge(keys):
    bs = [BADGE_OF.get(k) for k in keys if BADGE_OF.get(k)]
    return min(bs, key=lambda b: BADGE_ORDER.index(b)) if bs else None

def steam_library_dirs():
    out, seen, root = [], set(), steam_root()
    if not root: return out
    cand = [root / "steamapps"]
    try:
        for v in parse_vdf((root / "steamapps" / "libraryfolders.vdf").read_text(encoding="utf-8", errors="ignore")).get("libraryfolders", {}).values():
            if isinstance(v, dict) and v.get("path"): cand.append(Path(v["path"]) / "steamapps")
    except OSError: pass
    for c in cand:
        k = os.path.normcase(os.path.normpath(str(c)))
        if k not in seen: seen.add(k); out.append(c)
    return out

def cs2_cfg_dir():
    """<CS2 install>/game/csgo/cfg, found through the Steam libraries (appid 730)."""
    for lib in steam_library_dirs():
        mf = lib / "appmanifest_730.acf"
        if not mf.exists(): continue
        try: inst = parse_vdf(mf.read_text(encoding="utf-8", errors="ignore")).get("AppState", {}).get("installdir")
        except OSError: continue
        d = lib / "common" / inst / "game" / "csgo" / "cfg" if inst else None
        if d and d.is_dir(): return d
    return None

def cs2_cfg_text(token):
    return ('"Clipstar"\n{\n\t"uri" "http://127.0.0.1:%d"\n\t"timeout" "5.0"\n\t"buffer" "0.05"\n\t"throttle" "0.1"\n\t"heartbeat" "15.0"\n'
            '\t"auth"\n\t{\n\t\t"token" "%s"\n\t}\n\t"data"\n\t{\n\t\t"provider" "1"\n\t\t"map" "1"\n\t\t"round" "1"\n\t\t"player_id" "1"\n'
            '\t\t"player_state" "1"\n\t\t"player_weapons" "1"\n\t\t"player_match_stats" "1"\n\t}\n}\n') % (GSI_PORT, token)

def link_cs2():
    """Write the one small config file that makes CS2 send its events to Clipstar. Returns (ok, message)."""
    d = cs2_cfg_dir()
    if not d: return False, "Couldn't find Counter-Strike 2 in your Steam libraries."
    if not CFG.get("gsi_token"): CFG["gsi_token"] = os.urandom(16).hex(); save_config()
    try: (d / GSI_CFG_NAME).write_text(cs2_cfg_text(CFG["gsi_token"]), encoding="utf-8")
    except OSError as e: return False, f"Couldn't write the link file ({e})."
    return True, "CS2 is linked. If CS2 is open right now, restart it once."

def cs2_linked():
    d = cs2_cfg_dir()
    try: return bool(d and CFG.get("gsi_token") and CFG["gsi_token"] in (d / GSI_CFG_NAME).read_text(encoding="utf-8"))
    except OSError: return False

class CS2Events:
    """Turns CS2 Game State Integration snapshots into moments (kills, multi-kills, round wins...) by comparing each one with the last."""
    def __init__(self, emit, clock=time.monotonic): self.emit, self.clock = emit, clock; self.reset()
    def reset(self):
        self.kills = self.hs = self.mvps = None; self.rk = 0; self.round_phase = None; self.team = None; self.kill_times = deque(maxlen=12)

    def feed(self, d):
        prov, ply, rnd, mp = d.get("provider") or {}, d.get("player") or {}, d.get("round") or {}, d.get("map") or {}
        if not mp: self.reset(); return                       # main menu / between matches: forget the old match
        mine = bool(ply) and str(ply.get("steamid", "")) == str(prov.get("steamid", "x")) and ply.get("activity", "playing") == "playing"
        state = ply.get("state") or {} if mine else {}
        if mine:
            if ply.get("team"): self.team = ply["team"]
            self._player(ply, state, ply.get("match_stats") or {}, mp.get("phase") == "warmup")
        self._round(rnd, state, mine)

    def _player(self, ply, state, ms, warm):
        k, rk, hs = ms.get("kills"), state.get("round_kills"), state.get("round_killhs")
        if k is not None:
            if self.kills is None or k < self.kills: self.kills = k                   # first snapshot, or a new match: just sync
            elif k > self.kills:
                if not warm:
                    weapon = next((w for w in (ply.get("weapons") or {}).values() if w.get("state") == "active"), {})
                    typ, name = weapon.get("type", ""), weapon.get("name", "")
                    new_hs = max(0, hs - self.hs) if hs is not None and self.hs is not None else 0
                    qn, qw = int(CFG.get("quick_n", 3)), float(CFG.get("quick_window", 8))
                    for i in range(k - self.kills):
                        now = self.clock(); self.kill_times.append(now); self.emit("kill")
                        if i < new_hs: self.emit("headshot")
                        if typ == "SniperRifle": self.emit("sniper")
                        if typ == "Knife" or name == "weapon_taser": self.emit("knife")
                        if len([t for t in self.kill_times if now - t <= qw]) >= qn: self.emit("quick")
                    if rk is not None:
                        for v in range(self.rk + 1, rk + 1):
                            ev = {2: "multi2", 3: "multi3", 4: "multi4"}.get(v) or ("ace" if v >= 5 else None)
                            if ev: self.emit(ev)
                self.kills = k
        if rk is not None: self.rk = rk
        if hs is not None: self.hs = hs
        mv = ms.get("mvps")
        if mv is not None:
            if self.mvps is not None and mv > self.mvps: self.emit("mvp")
            self.mvps = mv

    def _round(self, rnd, state, mine):
        ph = rnd.get("phase")
        if ph == "over" and self.round_phase != "over" and self.team and rnd.get("win_team") == self.team:
            self.emit("round_win")
            hp = state.get("health") if mine else None
            if hp is not None and 0 < hp <= 20: self.emit("close")
        if ph: self.round_phase = ph

class GSIServer:
    """A tiny local web listener (127.0.0.1 only) that CS2 posts its game state to. Plain sockets, so no extra modules are needed."""
    def __init__(self, handler, token): self.handler, self.token, self.sock, self.running = handler, token, None, False
    def start(self):
        if self.running: return True
        try:
            self.sock = socket.socket()
            if os.name != "nt": self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # on Windows this would let other programs share the port
            self.sock.bind(("127.0.0.1", GSI_PORT)); self.sock.listen(8); self.sock.settimeout(1.0)
        except OSError as e: print("gsi server error:", e, flush=True); self.sock = None; return False
        self.running = True; threading.Thread(target=self.serve, daemon=True).start(); return True
    def stop(self):
        self.running = False
        try: self.sock.shutdown(socket.SHUT_RDWR)   # wakes a blocked accept() (close() alone doesn't on Linux/macOS)
        except Exception: pass
        try: self.sock.close()
        except Exception: pass
    def serve(self):
        while self.running:
            try: conn, _ = self.sock.accept()
            except socket.timeout: continue
            except OSError: break
            threading.Thread(target=self.handle, args=(conn,), daemon=True).start()
    def handle(self, conn):
        try:
            conn.settimeout(3); buf = b""
            while b"\r\n\r\n" not in buf and len(buf) < 65536:
                chunk = conn.recv(8192)
                if not chunk: break
                buf += chunk
            head, _, body = buf.partition(b"\r\n\r\n")
            heads = head.decode("latin-1").lower()
            if "expect: 100-continue" in heads: conn.sendall(b"HTTP/1.1 100 Continue\r\n\r\n")
            m = re.search(r"content-length:\s*(\d+)", heads); need = min(int(m.group(1)), 2_000_000) if m else 0
            while len(body) < need:
                chunk = conn.recv(65536)
                if not chunk: break
                body += chunk
            try: d = json.loads(body.decode("utf-8", "ignore") or "{}"); ok = isinstance(d, dict) and (d.get("auth") or {}).get("token") == self.token
            except ValueError: d, ok = {}, False
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n" if ok else b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            if ok:
                try: self.handler(d)
                except Exception as e: print("gsi handler error:", e, flush=True)
        except OSError: pass
        finally:
            try: conn.close()
            except OSError: pass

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
    if hashlib.sha256(data).hexdigest() != str(m["sha256"]).lower(): raise RuntimeError("The download didn't match its checksum, so nothing was installed. If an update was only just published, wait a few minutes and try again.")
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

# --- custom background picture ---
BG_FILE = CONFIG_DIR / "background.jpg"
def import_background(src):
    """Copy a picture into Clipstar's data folder (shrunk to at most 2560 px) so moving or deleting the original never breaks it. Returns (ok, message)."""
    img = QImage(str(src))                       # animated files give their first frame
    if img.isNull(): return False, "Couldn't open that picture. Try a PNG or JPG."
    if max(img.width(), img.height()) > 2560: img = img.scaled(2560, 2560, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    flat = QImage(img.size(), QImage.Format_RGB32); flat.fill(QColor(10, 11, 15))        # see-through pictures go on dark
    q = QPainter(flat); q.drawImage(0, 0, img); q.end()
    tmp = BG_FILE.with_suffix(".tmp.jpg")
    try:
        if not flat.save(str(tmp), "JPG", 92): return False, "Couldn't save that picture."
        os.replace(tmp, BG_FILE)
    except OSError as e: return False, f"Couldn't save that picture ({e})."
    return True, ""

def blur_pixmap(pm, radius):
    """Soft blur with Qt's own blur effect. The picture is first padded with a stretched copy of itself so its edges don't fade out."""
    if radius < 0.5: return pm
    pad = int(radius * 2) + 2; W, H = pm.width() + 2 * pad, pm.height() + 2 * pad
    canvas = QPixmap(W, H); canvas.fill(Qt.transparent); q = QPainter(canvas); q.setRenderHint(QPainter.SmoothPixmapTransform)
    q.drawPixmap(QRectF(0, 0, W, H), pm, QRectF(pm.rect())); q.drawPixmap(pad, pad, pm); q.end()
    scene = QGraphicsScene(); item = QGraphicsPixmapItem(canvas); eff = QGraphicsBlurEffect(); eff.setBlurRadius(radius); eff.setBlurHints(QGraphicsBlurEffect.QualityHint)
    item.setGraphicsEffect(eff); scene.addItem(item)
    out = QPixmap(W, H); out.fill(Qt.transparent); q = QPainter(out); scene.render(q, QRectF(0, 0, W, H), QRectF(0, 0, W, H)); q.end()
    return out.copy(pad, pad, pm.width(), pm.height())

def load_background(blur):
    """The saved background picture, blurred and ready to paint (None when there isn't one or the file is broken)."""
    if not BG_FILE.exists(): return None
    pm = QPixmap(str(BG_FILE))
    if pm.isNull(): return None
    if pm.width() > 1600: pm = pm.scaledToWidth(1600, Qt.SmoothTransformation)
    return blur_pixmap(pm, max(0, min(100, int(blur))) * 0.45)

class Bus(QObject):
    game = Signal(str); storage_full = Signal(); settings_changed = Signal(); toast = Signal(str); bg_changed = Signal(bool)
    clip_saved = Signal(str); test_result = Signal(object); status = Signal(str); thumb_ready = Signal(str); hotkey_set = Signal(str); update_state = Signal(object)

LOGO_PNG_B64 = (
    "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"
    "cG03kPlN2wAAAABJRU5ErkJggg=="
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
        self.auto_pending, self.auto_lock, self.gsi_lock, self.gsi = None, threading.Lock(), threading.Lock(), None
        self.tracker = CS2Events(self.auto_event)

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
                if f.name in FAVS: continue          # favourites are never deleted to make room
                try: size = f.stat().st_size
                except OSError: continue
                if remove_clip_files(f): used -= size
            if used < limit: return True             # otherwise only favourites are left: behave like 'stop clipping'
        if CFG["beep"]: play_sound("full")
        self.bus.storage_full.emit()
        return False

    def ensure_gsi(self):
        """Start the CS2 listener once auto-clip is on."""
        if not CFG.get("auto_clip") or self.gsi: return
        if not CFG.get("gsi_token"): CFG["gsi_token"] = os.urandom(16).hex(); save_config()
        g = GSIServer(self.gsi_feed, CFG["gsi_token"])
        if g.start(): self.gsi = g; print("CS2 listener on port", GSI_PORT, flush=True)

    def gsi_feed(self, d):
        with self.gsi_lock: self.tracker.feed(d)

    def auto_event(self, key, force=False):
        """A moment happened. Moments that follow each other join into one clip."""
        if not force and (not CFG.get("auto_clip") or key not in CFG.get("auto_events", [])): return
        if not self.proc: return
        now = time.monotonic()
        with self.auto_lock:
            if self.auto_pending: self.auto_pending["last"] = now; self.auto_pending["keys"].append(key)
            else: self.auto_pending = {"first": now, "last": now, "keys": [key]}
        print("moment:", key, flush=True)

    def auto_tick(self):
        with self.auto_lock:
            p = self.auto_pending
            if not p: return
            now = time.monotonic()
            pre = min(40, max(3, int(CFG.get("auto_pre", 12)))); post = min(30, max(2, int(CFG.get("auto_post", 6))))
            if now < p["last"] + post + SEG + 0.5 and now - p["first"] + pre + SEG < AUTO_MAX: return   # still inside the "after" window
            self.auto_pending = None
        self.save_clip(seconds=min(AUTO_MAX, max(pre + 4, now - p["first"] + pre)), event=best_badge(p["keys"]))

    def auto_loop(self):
        while not self.quit.is_set():
            try: self.auto_tick()
            except Exception as e: print("auto-clip error:", e, flush=True)
            time.sleep(0.4)

    def save_clip(self, seconds=None, event=None):
        if not self.proc: return
        if not self.storage_ok(): return
        n = max(1, math.ceil((seconds or int(CFG["clip_seconds"])) / SEG))
        segs = segments()[:-1][-n:]  # skip the segment still being written
        if not segs: return
        lst = BUFFER_DIR / "list.txt"
        lst.write_text("".join(f"file '{Path(s).as_posix()}'\n" for s in segs))
        tag = safe_tag(self.game_shown)
        out = clips_dir() / (time.strftime("clip_%Y%m%d_%H%M%S") + (f"__{tag}" if tag else "") + (f"__ev-{event}" if event else "") + ".mp4")
        subprocess.run([FFMPEG, "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                        "-c", "copy", "-movflags", "+faststart", str(out)], creationflags=NOWIN, stderr=LOG)
        if out.exists():
            print("saved", out, flush=True)
            if CFG["beep"] and (not event or CFG.get("auto_sound")): play_sound("clip")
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
            keep = max(int(CFG["clip_seconds"]), AUTO_MAX if CFG.get("auto_clip") else 0)     # auto clips need a longer buffer
            for f in segments()[:-(keep // SEG + 5)]:
                try: os.remove(f)
                except OSError: pass

    def start(self):
        threading.Thread(target=self.loop, daemon=True).start()
        threading.Thread(target=self.cleanup, daemon=True).start()
        threading.Thread(target=self.auto_loop, daemon=True).start()
    def restart(self): self.restart_req = True
    def shutdown(self):
        self.quit.set(); self.stop_ffmpeg()
        if self.gsi: self.gsi.stop()

def explain_ffmpeg_error(text, enc=""):
    """Plain-language reason for a failed ffmpeg run -> (what happened, what to try)."""
    t = (text or "").lower()
    if "no such filter" in t or "unknown filter" in t or "filter not found" in t:
        return "This ffmpeg is too old to capture the screen (it needs version 6 or newer).", "Reinstall the newest Clipstar, or replace ffmpeg.exe with a recent build."
    if "unknown encoder" in t or "encoder not found" in t:
        m = re.search(r"unknown encoder '([^']+)'", text or "", re.I); name = m.group(1) if m else enc
        return f"This ffmpeg doesn't include the '{name}' encoder.", "Pick a different encoder in Settings. CPU (libx264) always works."
    if "887a0026" in t or "access_lost" in t or "access lost" in t:
        return "Windows interrupted the screen capture (lock screen, display change or another recorder).", "Close other recording tools and run the test again."
    if "nvenc" in t or "nvcuda" in t or "cuda" in t:
        return "The NVIDIA encoder couldn't start.", "Update your GeForce driver, or pick another encoder in Settings."
    if "amf" in t:
        return "The AMD encoder couldn't start.", "Update your Radeon driver, or pick another encoder in Settings."
    if "qsv" in t or "mfx" in t:
        return "The Intel encoder couldn't start.", "Update your graphics driver, or pick another encoder in Settings."
    if "output_idx" in t or "output index" in t or "no such output" in t:
        return "Screen capture couldn't open that monitor.", "Set 'Monitor #' to 0 (your main screen) and try again."
    if "no space left" in t:
        return "The disk is full.", "Free some space on the drive that holds your temp folder."
    if "permission denied" in t or "access is denied" in t:
        return "Windows blocked writing the test file.", "Check that no security software is blocking Clipstar or ffmpeg."
    return "Recording didn't start.", "Open the log from the tray menu (Open log file) and send me the last few lines."

def run_recording_test(rec, seconds=3):
    """Record a few seconds with the SAVED settings into a temp folder and check the result. Returns (ok, headline, detail)."""
    d = BUFFER_DIR.parent / "clipstar_test"
    try:
        shutil.rmtree(d, ignore_errors=True); d.mkdir(parents=True, exist_ok=True)
        cmd = rec.build_cmd(False); cmd = cmd[:-1] + ["-t", str(seconds), str(d / "t_%06d.ts")]
        r = subprocess.run(cmd, capture_output=True, creationflags=NOWIN | LOWPRIO, timeout=seconds + 25)
        err = r.stderr.decode(errors="replace"); outs = sorted(d.glob("t_*.ts")); size = sum(f.stat().st_size for f in outs); dur = sum((probe_duration(f) or 0) for f in outs)
        if r.returncode == 0 and outs and size > 20000 and dur >= seconds * 0.6:
            res = f"{CFG['width']}x{CFG['height']}" if int(CFG["width"]) > 0 else "your screen's size"
            return True, f"Recording works: {dur:.1f} s captured with {CFG['encoder']} at {res}, {CFG['fps']} fps.", ""
        what, fix = explain_ffmpeg_error(err, CFG["encoder"]); tail = "\n".join(err.strip().splitlines()[-5:])
        return False, what, fix + (("\n\nDetails: " + tail) if tail else "")
    except FileNotFoundError: return False, "ffmpeg.exe wasn't found.", "Reinstall Clipstar, or put ffmpeg.exe next to Clipstar.exe."
    except subprocess.TimeoutExpired: return False, "The test took too long and was stopped.", "Close other recording tools and try again."
    except Exception as e: return False, "The test couldn't run.", str(e)
    finally: shutil.rmtree(d, ignore_errors=True)

HK_HANDLE = HK_HANDLE2 = None
def short_seconds(): return max(5, min(120, int(CFG.get("short_seconds", 15) or 15)))
def register_hotkey(rec):
    """The main clip hotkey, plus an optional second one that saves a shorter clip (e.g. F7 = last 15 s). True if every hotkey you set registered."""
    global HK_HANDLE, HK_HANDLE2
    ok = True
    for h in (HK_HANDLE, HK_HANDLE2):
        if h is not None:
            try: keyboard.remove_hotkey(h)
            except Exception: pass
    HK_HANDLE = HK_HANDLE2 = None
    try:
        HK_HANDLE = keyboard.add_hotkey(CFG["hotkey"], lambda: threading.Thread(target=rec.save_clip, daemon=True).start())
        print("hotkey registered:", CFG["hotkey"], flush=True)
    except Exception as e:
        print("hotkey error:", e, flush=True); ok = False
    k2 = str(CFG.get("hotkey2") or "").strip().lower()
    if k2 and k2 != str(CFG["hotkey"]).lower():
        try:
            HK_HANDLE2 = keyboard.add_hotkey(k2, lambda: threading.Thread(target=rec.save_clip, kwargs=dict(seconds=short_seconds()), daemon=True).start())
            print("short-clip hotkey registered:", k2, flush=True)
        except Exception as e:
            print("short-clip hotkey error:", e, flush=True); ok = False
    return ok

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
    watch = Signal(str); delete = Signal(str); faved = Signal(str)
    def __init__(self, path, game, bus):
        super().__init__(); self.setObjectName("clipcard"); self.setFixedWidth(CARD_W)
        self.path, self.game, self.bus = str(path), game, bus
        st = Path(path).stat(); self.mtime, self.size = st.st_mtime, st.st_size
        self.thumb = ClickLabel(); self.thumb.setFixedSize(THUMB_W, THUMB_H); self.thumb.clicked.connect(lambda: self.watch.emit(self.path))
        self.title = QLabel(game or "Clip"); self.title.setObjectName("cardtitle")
        ev = clip_event(Path(path).stem)
        if ev: self.badge = QLabel(ev, self.thumb); self.badge.setObjectName("badge"); self.badge.move(8, 8); self.badge.adjustSize()
        self.star = QPushButton("\u2606", self.thumb); self.star.setObjectName("fav"); self.star.setCursor(Qt.PointingHandCursor); self.star.setFixedSize(30, 30)
        self.star.move(THUMB_W - 38, 8); self.star.setToolTip("Favourite: never deleted by 'delete my oldest clips'"); self.star.clicked.connect(self.toggle_fav); self.paint_star()
        self.meta = QLabel(""); self.meta.setObjectName("meta")
        copy = QPushButton("Copy clip"); copy.setObjectName("flat"); copy.clicked.connect(self.copy_clip)
        folder = QPushButton("Folder"); folder.setObjectName("flat"); folder.clicked.connect(self.show_folder)
        trash = QPushButton("Delete"); trash.setObjectName("flat"); trash.setProperty("class", "danger"); trash.setObjectName("danger")
        trash.clicked.connect(lambda: self.delete.emit(self.path))
        row = QHBoxLayout(); row.setSpacing(6); row.addWidget(copy, 1); row.addWidget(folder); row.addWidget(trash)
        lay = QVBoxLayout(self); lay.setContentsMargins(8, 8, 8, 10); lay.setSpacing(5)
        lay.addWidget(self.thumb); lay.addSpacing(4); lay.addWidget(self.title); lay.addWidget(self.meta); lay.addSpacing(2); lay.addLayout(row)
        self.update_meta(); self.refresh_thumb()
    def paint_star(self):
        on = is_fav(self.path); self.star.setText("\u2605" if on else "\u2606"); self.star.setProperty("on", "true" if on else "false")
        self.star.style().unpolish(self.star); self.star.style().polish(self.star)
    def toggle_fav(self): set_fav(self.path, not is_fav(self.path)); self.paint_star(); self.faved.emit(self.path)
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
                c = ClipCard(f, game, self.bus); c.watch.connect(self.open_clip); c.delete.connect(self.delete_clip); c.faved.connect(self.on_fav)
                self.cards[sp] = c
                if not (THUMB_DIR / (f.stem + ".jpg")).exists() or get_dur(f) is None: missing.append(f)
            else: self.cards[sp].update_meta()
        self.order = [str(f) for f in files]
        self.emit_summary(len(files)); self.relayout()
        if missing: threading.Thread(target=self.make_thumbs, args=(missing,), daemon=True).start()

    def emit_summary(self, total=None):
        counts = {}
        for c in self.cards.values(): k = c.game or "Other"; counts[k] = counts.get(k, 0) + 1
        nf = sum(1 for c in self.cards.values() if is_fav(c.path))
        if nf: counts[FAV_KEY] = nf
        self.summary.emit(len(self.cards) if total is None else total, counts)

    def on_fav(self, path): self.emit_summary(); self.relayout()

    def make_thumbs(self, files):
        for f in files:
            make_thumb(f)
            self.bus.thumb_ready.emit(str(f))

    def on_thumb(self, path):
        c = self.cards.get(path)
        if c: c.refresh_thumb()

    def set_filter(self, game): self.filter = game; self.relayout()
    def set_search(self, text): self.search = text.strip().lower(); self.relayout()

    def matches(self, c):
        if self.filter == FAV_KEY:
            if not is_fav(c.path): return False
        elif self.filter is not None and (c.game or "Other") != self.filter: return False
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
        note = "\n\nThis clip is one of your favourites." if is_fav(path) else ""
        if QMessageBox.question(self, "Delete clip", f"Delete {Path(path).name}?{note}") != QMessageBox.Yes: return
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
        bus.hotkey_set.connect(self.on_hotkey); self._cap = "hk"
        self.hotkey2 = str(CFG.get("hotkey2") or "").lower()
        self.hk2 = QPushButton(self.hotkey2.upper() if self.hotkey2 else "Off"); self.hk2.clicked.connect(self.capture_hotkey2)
        self.hk2_off = QPushButton("Turn off"); self.hk2_off.clicked.connect(lambda: self.on_hotkey2(""))
        self.short_s = QSpinBox(); self.short_s.setRange(5, 120); self.short_s.setSuffix(" s"); self.short_s.setValue(int(CFG.get("short_seconds", 15)))
        h2 = QHBoxLayout(); h2.setContentsMargins(0, 0, 0, 0); h2.addWidget(self.hk2); h2.addWidget(QLabel("saves the last")); h2.addWidget(self.short_s); h2.addWidget(self.hk2_off); h2.addStretch()
        self.hk2_row = QWidget(); self.hk2_row.setLayout(h2)
        self.rt_btn = QPushButton("Test recording"); self.rt_btn.clicked.connect(self.run_rec_test)
        self.rt_lbl = QLabel("Records 3 seconds with your saved settings and tells you what's wrong if it can't. Press Save & apply first."); self.rt_lbl.setObjectName("hint"); self.rt_lbl.setWordWrap(True)
        bus.test_result.connect(self.on_rec_test)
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
        self.bg_pick = QPushButton("Choose picture..."); self.bg_pick.clicked.connect(self.pick_background)
        self.bg_clear = QPushButton("Remove"); self.bg_clear.clicked.connect(self.clear_background)
        self.bg_name = QLabel(""); self.bg_name.setObjectName("hint")
        bl = QHBoxLayout(); bl.setContentsMargins(0, 0, 0, 0); bl.addWidget(self.bg_pick); bl.addWidget(self.bg_clear); bl.addWidget(self.bg_name, 1)
        self.bg_row = QWidget(); self.bg_row.setLayout(bl)
        def slider_row(lo, hi, val):
            sl = QSlider(Qt.Horizontal); sl.setRange(lo, hi); sl.setValue(val); lb = QLabel(f"{val}%"); lb.setFixedWidth(44)
            h = QHBoxLayout(); h.setContentsMargins(0, 0, 0, 0); h.addWidget(sl, 1); h.addWidget(lb); w = QWidget(); w.setLayout(h); return sl, lb, w
        self.bg_dim, self.bg_dim_lbl, self.bg_dim_row = slider_row(0, 90, int(CFG.get("bg_dim", 45)))
        self.bg_blur, self.bg_blur_lbl, self.bg_blur_row = slider_row(0, 100, int(CFG.get("bg_blur", 20)))
        self.bg_hint = QLabel("Changes apply straight away. Dim keeps text readable; blur softens busy pictures. The picture is copied into Clipstar's data folder, so you can move or delete the original. Still pictures only (animated files use their first frame)."); self.bg_hint.setObjectName("hint"); self.bg_hint.setWordWrap(True)
        self.bg_timer = QTimer(self); self.bg_timer.setSingleShot(True); self.bg_timer.setInterval(140); self.bg_timer.timeout.connect(self.bg_apply); self._bg_reblur = False
        self.bg_dim.valueChanged.connect(lambda v: self.bg_slid("bg_dim", v, self.bg_dim_lbl, False)); self.bg_blur.valueChanged.connect(lambda v: self.bg_slid("bg_blur", v, self.bg_blur_lbl, True))
        self.refresh_bg_ui()
        self.bar_on = QCheckBox("Use the standard Windows title bar"); self.bar_on.setChecked(NATIVE_BAR)
        self.bar_restart = QPushButton("Restart now"); self.bar_restart.hide(); self.bar_restart.clicked.connect(self.restart_for_bar)
        self.bar_lbl = QLabel(""); self.bar_lbl.setObjectName("hint"); self.bar_lbl.setWordWrap(True)
        tb = QHBoxLayout(); tb.setContentsMargins(0, 0, 0, 0); tb.addWidget(self.bar_on); tb.addWidget(self.bar_restart); tb.addStretch()
        self.bar_row = QWidget(); self.bar_row.setLayout(tb); self.bar_on.toggled.connect(self.bar_toggled); self.refresh_bar_ui()
        def head(t): l = QLabel(t); l.setObjectName("status"); return l
        form.addRow(head("RECORDING"))
        for lab, w in (("Clip hotkey", self.hk), ("Short-clip hotkey", self.hk2_row), ("Clip length", self.len_row), ("", self.buf_lbl), ("Resolution", self.res), ("Frame rate", self.fps),
                       ("Quality", self.qual), ("Encoder", self.enc), ("Monitor #", self.mon), ("Check it works", self.rt_btn), ("", self.rt_lbl)): form.addRow(lab, w)
        form.addRow(head("WHAT TO RECORD"))
        form.addRow("Record when", self.mode); form.addRow("Apps in my list", self.apps); form.addRow("Game names (optional)", self.gnames)
        form.addRow("Add a running app", add_row); form.addRow("", self.mode_hint)
        form.addRow("", self.steam); form.addRow("", self.steam_lbl)
        form.addRow(head("AUDIO"))
        if not AUDIO_OK:
            n = QLabel("Audio capture library not installed - clips will have no sound."); n.setObjectName("hint"); form.addRow(n)
        form.addRow("Game / system audio", self.sysdev); form.addRow("  Volume", self.sysvol)
        form.addRow("Microphone", self.micdev); form.addRow("  Volume", self.micvol); form.addRow("", refresh)
        form.addRow(head("AUTO-CLIP  (CS2)"))
        self.auto_on = QCheckBox("Automatically save a clip when one of these moments happens"); self.auto_on.setChecked(bool(CFG.get("auto_clip", False)))
        self.cs2_lbl = QLabel(""); self.cs2_lbl.setObjectName("hint"); self.cs2_lbl.setWordWrap(True)
        self.cs2_btn = QPushButton("Set up CS2 link"); self.cs2_btn.clicked.connect(self.setup_cs2)
        self.test_btn = QPushButton("Test auto-clip"); self.test_btn.clicked.connect(self.test_auto)
        link_row = QHBoxLayout(); link_row.addWidget(self.cs2_btn); link_row.addWidget(self.test_btn); link_row.addStretch()
        evw = QWidget(); evg = QGridLayout(evw); evg.setContentsMargins(0, 0, 0, 0); evg.setHorizontalSpacing(26); evg.setVerticalSpacing(6)
        self.ev_boxes = {}
        for i, (key, label, badge) in enumerate(AUTO_EVENTS):
            cb = QCheckBox(label); cb.setChecked(key in CFG.get("auto_events", [])); self.ev_boxes[key] = cb; evg.addWidget(cb, i // 2, i % 2)
        self.a_pre = QSpinBox(); self.a_pre.setRange(3, 40); self.a_pre.setSuffix(" s before"); self.a_pre.setValue(int(CFG.get("auto_pre", 12)))
        self.a_post = QSpinBox(); self.a_post.setRange(2, 30); self.a_post.setSuffix(" s after"); self.a_post.setValue(int(CFG.get("auto_post", 6)))
        trow = QHBoxLayout(); trow.addWidget(self.a_pre); trow.addWidget(self.a_post); trow.addStretch()
        self.q_n = QSpinBox(); self.q_n.setRange(2, 5); self.q_n.setSuffix(" kills"); self.q_n.setValue(int(CFG.get("quick_n", 3)))
        self.q_win = QSpinBox(); self.q_win.setRange(3, 20); self.q_win.setSuffix(" seconds"); self.q_win.setValue(int(CFG.get("quick_window", 8)))
        qrow = QHBoxLayout(); qrow.addWidget(self.q_n); qrow.addWidget(QLabel("within")); qrow.addWidget(self.q_win); qrow.addStretch()
        self.a_sound = QCheckBox("Play a sound and show a popup when an auto clip is saved"); self.a_sound.setChecked(bool(CFG.get("auto_sound", False)))
        ahint = QLabel("Moments that follow each other join into one clip. Auto clips get a badge in the gallery and count towards your storage limit. "
                       "Press Save & apply before using Test auto-clip.")
        ahint.setObjectName("hint"); ahint.setWordWrap(True)
        form.addRow("", self.auto_on); form.addRow("CS2 link", link_row); form.addRow("", self.cs2_lbl); form.addRow("Save a clip for", evw)
        form.addRow("Clip around the moment", trow); form.addRow("Quick kills means", qrow); form.addRow("", self.a_sound); form.addRow("", ahint)
        form.addRow(head("STORAGE & SOUND"))
        form.addRow("Max storage for clips", self.limit_row); form.addRow("When it's full", self.whenfull); form.addRow("", self.store_lbl)
        form.addRow("", self.beep); form.addRow("  Sound volume", self.sound_row)
        self.t_on = QCheckBox("Show a popup with the clip's thumbnail when a clip is saved"); self.t_on.setChecked(bool(CFG.get("toast_on", True)))
        self.t_pos = QComboBox()
        for lbl, val in TOAST_POS: self.t_pos.addItem(lbl, val)
        self.t_pos.setCurrentIndex(max(0, self.t_pos.findData(CFG.get("toast_pos", "bottom-right"))))
        self.t_secs = QSpinBox(); self.t_secs.setRange(2, 10); self.t_secs.setSuffix(" seconds"); self.t_secs.setValue(int(CFG.get("toast_secs", 4)))
        self.t_test = QPushButton("Preview popup"); self.t_test.clicked.connect(self.preview_toast)
        trow2 = QHBoxLayout(); trow2.addWidget(self.t_pos); trow2.addWidget(self.t_secs); trow2.addWidget(self.t_test); trow2.addStretch()
        form.addRow("", self.t_on); form.addRow("  Popup corner / time", trow2)
        form.addRow(head("GENERAL"))
        form.addRow("Clips folder", fr); form.addRow("Theme", self.theme)
        form.addRow("Background", self.bg_row); form.addRow("  Dim", self.bg_dim_row); form.addRow("  Blur", self.bg_blur_row); form.addRow("", self.bg_hint)
        form.addRow("Title bar", self.bar_row); form.addRow("", self.bar_lbl)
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
        self.fill_audio(); self.scan_apps(); self.on_mode(); self.update_steam_lbl(); self.update_cs2_lbl()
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

    def bar_toggled(self, on): CFG["native_titlebar"] = bool(on); save_config(); self.refresh_bar_ui()
    def refresh_bar_ui(self):
        changed = self.bar_on.isChecked() != NATIVE_BAR; self.bar_restart.setVisible(changed)
        self.bar_lbl.setText("Restart Clipstar to switch the title bar." if changed else "You're using the standard Windows title bar." if NATIVE_BAR else
                             "Clipstar draws its own title bar so it follows your theme and background. Tick this to go back to the Windows one (needs a restart).")
    def restart_for_bar(self):
        try: restart_app()
        except OSError as e: self.bar_lbl.setText(f"Couldn't restart automatically ({e}). Quit and reopen Clipstar."); return
        self.rec.shutdown(); QApplication.quit()

    def refresh_bg_ui(self):
        has = BG_FILE.exists()
        for w in (self.bg_clear, self.bg_dim, self.bg_blur): w.setEnabled(has)
        self.bg_name.setText((CFG.get("bg_name") or "Custom picture") if has else "None - using the theme's own background")
    def pick_background(self):
        f, _ = QFileDialog.getOpenFileName(self, "Choose a background picture", str(Path.home() / "Pictures"), "Pictures (*.png *.jpg *.jpeg *.webp *.bmp *.gif)")
        if not f: return
        ok, msg = import_background(f)
        if not ok: self.bg_name.setText(msg); return
        CFG["bg_name"] = Path(f).name; save_config(); self.refresh_bg_ui(); self.bus.bg_changed.emit(True)
    def clear_background(self):
        try: BG_FILE.unlink()
        except OSError: pass
        CFG["bg_name"] = ""; save_config(); self.refresh_bg_ui(); self.bus.bg_changed.emit(True)
    def bg_slid(self, key, v, lbl, reblur):
        lbl.setText(f"{v}%"); CFG[key] = int(v); self._bg_reblur = self._bg_reblur or reblur; self.bg_timer.start()      # wait for the slider to settle
    def bg_apply(self):
        save_config(); r, self._bg_reblur = self._bg_reblur, False; self.bus.bg_changed.emit(r)

    def preview_toast(self):
        tm = getattr(self.bus, "toaster", None)
        if tm: tm.preview(pos=self.t_pos.currentData(), secs=self.t_secs.value())

    def update_cs2_lbl(self):
        if not cs2_cfg_dir(): self.cs2_lbl.setText("Counter-Strike 2 wasn't found in your Steam libraries.")
        elif cs2_linked(): self.cs2_lbl.setText("CS2 is linked. If CS2 was open when you linked it, restart the game once.")
        else: self.cs2_lbl.setText("Not linked yet. Click Set up CS2 link - it adds one small file to your CS2 folder (Valve's official game-state feature).")

    def setup_cs2(self):
        ok, msg = link_cs2(); self.cs2_lbl.setText(msg)
        if ok: self.update_cs2_lbl(); self.cs2_lbl.setText(msg)

    def test_auto(self):
        if not self.rec.proc: self.bus.toast.emit("Start a game first (or set What to record to Always), then press Test auto-clip"); return
        self.rec.auto_event("test", force=True); self.bus.toast.emit("Test moment captured - the clip appears in the gallery in a few seconds")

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

    def run_rec_test(self):
        self.rt_btn.setEnabled(False); self.rt_lbl.setStyleSheet(""); self.rt_lbl.setText("Testing... this takes a few seconds.")
        threading.Thread(target=lambda: self.bus.test_result.emit(run_recording_test(self.rec)), daemon=True).start()
    def on_rec_test(self, res):
        ok, head, detail = res; self.rt_btn.setEnabled(True)
        self.rt_lbl.setText(("\u2713  " if ok else "\u2717  ") + head + (("\n" + detail) if detail else "")); self.rt_lbl.setStyleSheet("color:#4ade80" if ok else "color:#ff6b6b")
    def capture_hotkey(self): self._capture("hk")
    def capture_hotkey2(self): self._capture("hk2")
    def _capture(self, which):
        self._cap = which; (self.hk if which == "hk" else self.hk2).setText("Press a key..."); cur = self.hotkey if which == "hk" else self.hotkey2
        def work():
            try: k = keyboard.read_hotkey(suppress=False)
            except Exception: k = cur
            self.bus.hotkey_set.emit(k)
        threading.Thread(target=work, daemon=True).start()
    def on_hotkey(self, k):
        if self._cap == "hk2": self.on_hotkey2(k)
        else: self.hotkey = k; self.hk.setText(k.upper())
    def on_hotkey2(self, k): self.hotkey2 = k; self.hk2.setText(k.upper() if k else "Off")
    def browse(self):
        d = QFileDialog.getExistingDirectory(self, "Clips folder", self.folder.text())
        if d: self.folder.setText(d)

    def save(self):
        w, h = (int(v) for v in self.res.currentData().split("x"))
        if self.hotkey2 and self.hotkey2.lower() == self.hotkey.lower(): self.on_hotkey2("")   # the same key can't do both
        CFG.update(hotkey=self.hotkey, hotkey2=self.hotkey2, short_seconds=self.short_s.value(), clip_seconds=self.secs.value(), width=w, height=h, fps=self.fps.currentData(),
                   bitrate=self.qual.currentData(), encoder=self.enc.currentData(), monitor=self.mon.value(),
                   system_audio=self.sysdev.currentData(), mic_audio=self.micdev.currentData(),
                   system_volume=self.sysvol.value() / 100, mic_volume=self.micvol.value() / 100,
                   record_mode=self.mode.currentData(), app_list=[a.strip() for a in self.apps.text().split(",") if a.strip()],
                   game_names={k.strip().lower(): v.strip() for k, _, v in (x.partition("=") for x in self.gnames.text().split(",")) if k.strip() and v.strip()},
                   steam_detect=self.steam.isChecked(), beep=self.beep.isChecked(), sound_volume=self.svol.value() / 100, when_full=self.whenfull.currentData(),
                   storage_limit_gb=(0.0 if self.nolimit.isChecked() else float(self.limit.value())),
                   clips_dir=self.folder.text(), theme=self.theme.currentData(),
                   update_repo=self.repo.text().strip(), auto_update=self.autoupd.isChecked(),
                   auto_clip=self.auto_on.isChecked(), auto_events=[k for k, cb in self.ev_boxes.items() if cb.isChecked()],
                   auto_pre=self.a_pre.value(), auto_post=self.a_post.value(), quick_n=self.q_n.value(), quick_window=self.q_win.value(),
                   auto_sound=self.a_sound.isChecked(), toast_on=self.t_on.isChecked(), toast_pos=self.t_pos.currentData(), toast_secs=self.t_secs.value())
        NAME_CACHE.clear(); save_config(); clips_dir(); ensure_sounds()
        try: set_startup(self.start.isChecked())
        except OSError as e: print("startup error:", e)
        ok = register_hotkey(self.rec); self.rec.ensure_gsi(); self.rec.restart()
        self.msg.setText("Saved - recorder restarting." if ok else "Saved, but one of the hotkeys is invalid.")
        self.store_lbl.setText(f"Currently using {fmt_size(storage_used())}")
        self.bus.clip_saved.emit(""); self.bus.settings_changed.emit()

# --- pop-up when a clip is saved: slides in, counts down, fades out; drawn in the active theme's colours ---
TOAST_POS = [("Bottom right", "bottom-right"), ("Bottom left", "bottom-left"), ("Top right", "top-right"), ("Top left", "top-left")]

class ClipToast(QWidget):
    """Click-through, never takes focus, and is hidden from screen capture so it doesn't end up in your clips.
    Everything is painted by hand inside one fixed transparent window, so animating it never moves or resizes the window (that is what keeps it smooth)."""
    CW, CH, M, SL = 404, 112, 26, 48      # card size, shadow margin, slide distance
    TW, TH = 144, 81                       # thumbnail

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_TranslucentBackground); self.setAttribute(Qt.WA_ShowWithoutActivating); self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFixedSize(self.CW + 2 * self.M + self.SL, self.CH + 2 * self.M)
        self.vis = self.bar = self.pulse = 0.0; self.dir = 1; self.x_rest = self.M; self.hiding = False
        self.t = THEMES["Clipstar"]; self.kind = "ok"; self.title = self.l2 = self.l3 = self.l4 = ""; self.thumb_pm = None; self.affinity_set = False
        self.a_vis = QVariantAnimation(self); self.a_vis.valueChanged.connect(self._set_vis)
        self.a_bar = QVariantAnimation(self); self.a_bar.setStartValue(0.0); self.a_bar.setEndValue(1.0); self.a_bar.setEasingCurve(QEasingCurve.Linear); self.a_bar.valueChanged.connect(self._set_bar)
        self.a_pulse = QVariantAnimation(self); self.a_pulse.setStartValue(1.0); self.a_pulse.setEndValue(0.0); self.a_pulse.setDuration(750)
        self.a_pulse.setEasingCurve(QEasingCurve.OutCubic); self.a_pulse.valueChanged.connect(self._set_pulse)

    # --- animation plumbing ---
    def _set_vis(self, v):
        self.vis = float(v); self.update()
        if self.hiding and self.vis <= 0.001: self.hide()
    def _set_bar(self, v):
        self.bar = float(v); self.update()
        if self.bar >= 0.999 and not self.hiding: self.dismiss()
    def _set_pulse(self, v): self.pulse = float(v); self.update()

    @staticmethod
    def _run(a, start, end, ms, curve):
        """(Re)start an animation from the beginning. Qt emits the END value the moment you change the target of a stopped animation,
        which would make the slide snap or the fade skip, so it is configured silently first."""
        a.stop(); a.blockSignals(True)
        a.setEasingCurve(curve); a.setDuration(max(1, int(ms))); a.setStartValue(float(start)); a.setEndValue(float(end)); a.setCurrentTime(0)
        a.blockSignals(False); a.start()

    def dismiss(self):
        if self.hiding or not self.isVisible(): return
        self.hiding = True; self.a_bar.stop()
        self._run(self.a_vis, self.vis, 0.0, 360 * max(self.vis, 0.15), QEasingCurve.InOutCubic)

    def place(self, pos):
        right = str(pos).endswith("right") if pos else True; top = str(pos).startswith("top")
        self.dir = 1 if right else -1; self.x_rest = self.M if right else self.M + self.SL
        scs = QApplication.screens(); idx = int(CFG.get("monitor", 0) or 0)
        scr = scs[idx] if 0 <= idx < len(scs) else QApplication.primaryScreen()
        g = scr.availableGeometry(); mg = 22
        x = g.right() + 1 - mg - (self.x_rest + self.CW) if right else g.left() + mg - self.x_rest
        y = g.top() + mg - self.M if top else g.bottom() + 1 - mg - self.CH - self.M
        self.move(int(x), int(y))

    def popup(self, title="Clip saved", l2="", l3="", l4="", jpg=None, badge=None, dur=None, kind="ok", pos=None, secs=None):
        self.t = THEMES.get(CFG.get("theme"), THEMES["Clipstar"]); self.kind = kind
        self.title, self.l2, self.l3, self.l4 = title, l2, l3, l4
        ca = QColor("#ff5a5f" if kind == "warn" else self.t["accent"])
        self.thumb_pm = self._build_thumb(jpg, dur, badge, ca)
        self.place(pos or CFG.get("toast_pos", "bottom-right"))
        secs = max(1.5, float(secs or CFG.get("toast_secs", 4)))
        if not self.isVisible(): self.vis = 0.0
        self.hiding = False
        self.bar = 0.0
        self._run(self.a_bar, 0.0, 1.0, secs * 1000, QEasingCurve.Linear)
        self._run(self.a_vis, self.vis, 1.0, 460 * (1.0 - self.vis) + 60, QEasingCurve.OutCubic)
        self._run(self.a_pulse, 1.0, 0.0, 750, QEasingCurve.OutCubic)
        if not self.isVisible(): self.show()
        self.raise_()
        if IS_WIN and not self.affinity_set:
            try: ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), 0x11); self.affinity_set = True   # WDA_EXCLUDEFROMCAPTURE: keeps the popup out of your recordings
            except Exception: pass
        self.update()

    def _build_thumb(self, jpg, dur, badge, ca):
        r = self.devicePixelRatioF() or 1.0; TW, TH = self.TW, self.TH
        out = QPixmap(int(TW * r), int(TH * r)); out.setDevicePixelRatio(r); out.fill(Qt.transparent)
        q = QPainter(out); q.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        path = QPainterPath(); path.addRoundedRect(0, 0, TW, TH, 10, 10); q.setClipPath(path); q.fillRect(0, 0, TW, TH, QColor(10, 11, 15))
        pm = QPixmap(str(jpg)) if jpg and Path(jpg).exists() else QPixmap()
        if not pm.isNull():
            pm = pm.scaled(int(TW * r), int(TH * r), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            q.drawPixmap(QPointF((TW - pm.width() / r) / 2, (TH - pm.height() / r) / 2), pm)
        else:
            f = QFont(QApplication.font()); f.setPixelSize(34); q.setFont(f); q.setPen(QColor(ca.red(), ca.green(), ca.blue(), 190)); q.drawText(QRectF(0, 0, TW, TH), Qt.AlignCenter, "\u2605")
        f = QFont(QApplication.font()); f.setBold(True); f.setPixelSize(11); q.setFont(f); fm = q.fontMetrics(); q.setClipping(False)
        if dur:
            txt = f"{int(dur // 60)}:{int(dur % 60):02d}"; bw = fm.horizontalAdvance(txt) + 14
            q.setPen(Qt.NoPen); q.setBrush(QColor(0, 0, 0, 175)); q.drawRoundedRect(QRectF(TW - bw - 6, TH - 24, bw, 18), 6, 6)
            q.setPen(QColor("white")); q.drawText(QRectF(TW - bw - 6, TH - 24, bw, 18), Qt.AlignCenter, txt)
        if badge:
            f.setPixelSize(10); q.setFont(f); fm = q.fontMetrics(); bw = fm.horizontalAdvance(badge) + 14
            q.setPen(Qt.NoPen); q.setBrush(ca); q.drawRoundedRect(QRectF(6, 6, bw, 17), 6, 6)
            q.setPen(QColor(20, 16, 8)); q.drawText(QRectF(6, 6, bw, 17), Qt.AlignCenter, badge)
        q.end(); return out

    def paintEvent(self, e):
        if self.vis <= 0.002: return
        t, warn = self.t, self.kind == "warn"
        ca, cb = QColor("#ff5a5f" if warn else t["accent"]), QColor("#ff9a5c" if warn else t.get("accent2", t["accent"]))
        W, H, R = self.CW, self.CH, 18
        x = self.x_rest + self.dir * (1.0 - self.vis) * self.SL; y = float(self.M)
        p = QPainter(self); p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        p.setOpacity(max(0.0, min(1.0, self.vis))); p.setPen(Qt.NoPen)
        for i in range(10):    # soft shadow, then a glow in the theme's accent colour that flares when a new clip arrives
            k = 1 - i / 10; sh = QColor(0, 0, 0, int(15 * k)); p.setBrush(sh)
            p.drawRoundedRect(QRectF(x - i * 2.2, y - i * 2.2 + 8, W + i * 4.4, H + i * 4.4), R + i * 2.2, R + i * 2.2)
        for i in range(8):
            k = 1 - i / 8; g = QColor(ca); g.setAlpha(int((9 + 34 * self.pulse) * k)); p.setBrush(g)
            p.drawRoundedRect(QRectF(x - i * 2.4, y - i * 2.4, W + i * 4.8, H + i * 4.8), R + i * 2.4, R + i * 2.4)
        card = QRectF(x, y, W, H)
        body = QLinearGradient(card.topLeft(), card.bottomRight())
        for pos, col in zip((0.0, 0.55, 1.0), t["stops"]): c = QColor(col); c.setAlpha(244); body.setColorAt(pos, c)
        p.setBrush(QBrush(body)); p.drawRoundedRect(card, R, R)
        glass = QLinearGradient(card.topLeft(), card.bottomLeft()); glass.setColorAt(0, QColor(255, 255, 255, 30)); glass.setColorAt(1, QColor(255, 255, 255, 5))
        p.setBrush(QBrush(glass)); p.drawRoundedRect(card, R, R)
        edge = QLinearGradient(card.topLeft(), card.bottomRight())
        ea, eb = QColor(ca), QColor(cb); ea.setAlpha(int(120 + 120 * self.pulse)); eb.setAlpha(int(70 + 110 * self.pulse)); edge.setColorAt(0, ea); edge.setColorAt(1, eb)
        pen = QPen(QBrush(edge), 1.4); p.setBrush(Qt.NoBrush); p.setPen(pen); p.drawRoundedRect(card.adjusted(0.7, 0.7, -0.7, -0.7), R - 0.7, R - 0.7)
        if self.thumb_pm is not None:
            p.drawPixmap(QPointF(x + 14, y + (H - self.TH) / 2), self.thumb_pm)
            p.setBrush(Qt.NoBrush); p.setPen(QPen(QColor(255, 255, 255, 46), 1)); p.drawRoundedRect(QRectF(x + 14.5, y + (H - self.TH) / 2 + 0.5, self.TW - 1, self.TH - 1), 10, 10)
        tx = x + 14 + self.TW + 14; tw = W - 14 - self.TW - 14 - 14
        ic = QLinearGradient(tx, y + 16, tx + 20, y + 36); ic.setColorAt(0, ca); ic.setColorAt(1, cb)
        p.setPen(Qt.NoPen); p.setBrush(QBrush(ic)); p.drawEllipse(QRectF(tx, y + 16, 20, 20))
        if warn:
            f = QFont(QApplication.font()); f.setBold(True); f.setPixelSize(13); p.setFont(f); p.setPen(QColor(30, 8, 10)); p.drawText(QRectF(tx, y + 16, 20, 20), Qt.AlignCenter, "!")
        else:
            ck = QPainterPath(); ck.moveTo(tx + 5.6, y + 26.2); ck.lineTo(tx + 8.7, y + 29.3); ck.lineTo(tx + 14.6, y + 22.6)
            p.setBrush(Qt.NoBrush); cp = QPen(QColor(22, 18, 10), 2.2); cp.setCapStyle(Qt.RoundCap); cp.setJoinStyle(Qt.RoundJoin); p.setPen(cp); p.drawPath(ck)
        txt = QColor(t["text"])
        f = QFont(QApplication.font()); f.setBold(True); f.setPixelSize(15); p.setFont(f); p.setPen(txt)
        p.drawText(QRectF(tx + 28, y + 14, tw - 28, 24), Qt.AlignVCenter | Qt.AlignLeft, p.fontMetrics().elidedText(self.title, Qt.ElideRight, int(tw - 28)))
        yy = y + 44
        for i, line in enumerate([l for l in (self.l2, self.l3, self.l4) if l]):
            f = QFont(QApplication.font()); f.setBold(False); f.setPixelSize(13 if i == 0 else 12); p.setFont(f)
            c = QColor(txt); c.setAlpha(235 if i == 0 else 160); p.setPen(c)
            el = Qt.ElideLeft if line.startswith("Saved to") else Qt.ElideRight
            p.drawText(QRectF(tx, yy, tw, 18), Qt.AlignVCenter | Qt.AlignLeft, p.fontMetrics().elidedText(line, el, int(tw))); yy += 18
        bx, by, bw = x + 18, y + H - 11, W - 36
        p.setPen(Qt.NoPen); p.setBrush(QColor(255, 255, 255, 30)); p.drawRoundedRect(QRectF(bx, by, bw, 3), 1.5, 1.5)
        fw = bw * max(0.0, 1.0 - self.bar)
        if fw > 1:
            bg = QLinearGradient(bx, 0, bx + bw, 0); bg.setColorAt(0, ca); bg.setColorAt(1, cb); p.setBrush(QBrush(bg)); p.drawRoundedRect(QRectF(bx, by, fw, 3), 1.5, 1.5)
        p.end()

class ToastManager(QObject):
    """Decides when a popup is shown, makes the thumbnail off the main thread, then shows it on the main thread."""
    ready = Signal(object)
    def __init__(self, bus):
        super().__init__(); self.bus = bus; self.toast = None; self.ready.connect(self._show)
        bus.clip_saved.connect(self.on_saved); bus.storage_full.connect(self.on_full)

    def on_saved(self, path):
        if not path or not CFG.get("toast_on", True): return
        if clip_event(Path(path).stem) and not CFG.get("auto_sound"): return   # auto clips only pop up if you asked for it
        threading.Thread(target=self._prepare, args=(path,), daemon=True).start()

    def on_full(self):
        if not CFG.get("toast_on", True): return
        self.ready.emit(dict(title="Storage full", l2="New clips are paused", l3=f"Limit reached: {CFG['storage_limit_gb']:g} GB", l4="Delete clips or raise the limit in Settings", kind="warn"))

    def preview(self, pos=None, secs=None):
        files = []
        try: files = sorted(clips_dir().glob("clip_*.mp4"), key=lambda f: f.stat().st_mtime)
        except OSError: pass
        if files: threading.Thread(target=self._prepare, args=(str(files[-1]),), kwargs=dict(pos=pos, secs=secs), daemon=True).start()
        else: self.ready.emit(dict(title="Clip saved", l2="Your game", l3="1:00  \u00b7  12 MB", l4="Saved to " + self._where(), pos=pos, secs=secs))

    @staticmethod
    def _where():
        try: return os.sep.join(Path(clips_dir()).parts[-2:])
        except Exception: return "your clips folder"

    def _prepare(self, path, **over):
        try:
            f = Path(path); jpg, dur = make_thumb(f); ev = clip_event(f.stem); _, game = parse_clip(f.stem)
            try: size = f.stat().st_size
            except OSError: size = 0
            l3 = "  \u00b7  ".join(x for x in ((f"{int(dur // 60)}:{int(dur % 60):02d}" if dur else ""), (fmt_size(size) if size else "")) if x)
            info = dict(title="Auto-clip saved" if ev else "Clip saved", l2=game or "", l3=l3, l4="Saved to " + self._where(), jpg=jpg, badge=ev, dur=dur); info.update(over)
            self.ready.emit(info)
        except Exception as e: print("popup error:", e, flush=True)

    def _show(self, info):
        try:
            if self.toast is None: self.toast = ClipToast()
            self.toast.popup(**info)
        except Exception as e: print("popup error:", e, flush=True)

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

# --- themed title bar: Clipstar draws its own window controls over the theme gradient / background picture ---
BAR_H, BTN_W = 30, 46                 # height of the top strip and width of each window button
TOP_PAD = 0 if NATIVE_BAR else 18     # everything below starts this much lower, to make room for the strip

class WinButtons(QWidget):
    """Minimise / maximise / close, drawn by hand so they follow the theme."""
    def __init__(self, win):
        super().__init__(win); self.win, self.hot, self.down = win, -1, -1
        self.setFixedSize(BTN_W * 3, BAR_H); self.setMouseTracking(True)
    def idx(self, x): return max(0, min(2, int(x) // BTN_W))
    def mouseMoveEvent(self, e):
        i = self.idx(e.position().x())
        if i != self.hot: self.hot = i; self.update()
    def leaveEvent(self, e): self.hot = self.down = -1; self.update()
    def hideEvent(self, e): self.hot = self.down = -1; super().hideEvent(e)
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton: self.down = self.hot = self.idx(e.position().x()); self.update()
    def mouseReleaseEvent(self, e):
        i, d = self.idx(e.position().x()), self.down; self.down = -1; self.update()
        if e.button() == Qt.LeftButton and d == i and self.rect().contains(e.position().toPoint()): (self.win.showMinimized, self.win.toggle_max, self.win.close)[i]()
    def paintEvent(self, e):
        p = QPainter(self); ink = QColor(self.win.bar_color); ink.setAlpha(225); mx = self.win.is_max()
        for i in range(3):
            r = QRect(i * BTN_W, 0, BTN_W, BAR_H); c = QColor(ink)
            if i == self.hot or i == self.down:
                if i == 2: p.fillRect(r, QColor(232, 17, 35, 190 if self.down == 2 else 255)); c = QColor(255, 255, 255)
                else: p.fillRect(r, QColor(255, 255, 255, 48 if self.down == i else 28))
            x, y = r.x() + (BTN_W - 10) // 2, BAR_H // 2
            p.setPen(QPen(c, 1)); p.setBrush(Qt.NoBrush); p.setRenderHint(QPainter.Antialiasing, True); p.save(); p.translate(0.5, 0.5)      # +0.5: a 1px line lands exactly on a pixel row
            if i == 0: p.drawLine(x, y, x + 10, y)
            elif i == 1:
                if mx:
                    p.drawRect(x, y - 3, 8, 8)
                    p.drawPolyline(QPolygonF([QPointF(x + 2, y - 3), QPointF(x + 2, y - 5), QPointF(x + 10, y - 5), QPointF(x + 10, y + 3), QPointF(x + 8, y + 3)]))
                else: p.drawRect(x, y - 5, 9, 9)
            else: p.drawLine(x, y - 5, x + 10, y + 5); p.drawLine(x + 10, y - 5, x, y + 5)
            p.restore()
        p.end()

class Grip(QWidget):
    """Invisible handle along a window edge or corner (the window has no frame of its own, so it brings its own resize handles)."""
    CURSORS = {"l": Qt.SizeHorCursor, "r": Qt.SizeHorCursor, "t": Qt.SizeVerCursor, "b": Qt.SizeVerCursor,
               "tl": Qt.SizeFDiagCursor, "br": Qt.SizeFDiagCursor, "tr": Qt.SizeBDiagCursor, "bl": Qt.SizeBDiagCursor}
    def __init__(self, win, edges):
        super().__init__(win); self.win, self.edges, self.tok = win, edges, None; self.setCursor(self.CURSORS[edges])
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton: self.tok = self.win.drag_begin("size", self.edges, e.globalPosition().toPoint())
    def mouseMoveEvent(self, e):
        if self.tok: self.win.drag_apply(self.tok, e.globalPosition().toPoint())
    def mouseReleaseEvent(self, e): self.tok = None

class EdgeFrame(QWidget):
    """A one-pixel outline around the whole window (following its rounded corners), so a window without a frame still has a visible edge."""
    def __init__(self, win): super().__init__(win); self.radius = 0; self.setAttribute(Qt.WA_TransparentForMouseEvents)
    def set_radius(self, r): self.radius = r; self.remask(); self.update()
    def remask(self):                                   # only the thin band along the edge belongs to this widget, so it never covers the content
        w, h, r = self.width(), self.height(), self.radius; rect = self.rect()
        if r <= 0: self.setMask(QRegion(rect).subtracted(QRegion(rect.adjusted(1, 1, -1, -1)))); return
        def shape(inset, rad):
            path = QPainterPath(); path.addRoundedRect(QRectF(inset, inset, w - 2 * inset, h - 2 * inset), rad, rad); return QRegion(path.toFillPolygon().toPolygon())
        self.setMask(shape(-1, r + 1).subtracted(shape(3, max(0, r - 3))))        # a generous band: Qt fills polygon regions about half a pixel off
    def resizeEvent(self, e): super().resizeEvent(e); self.remask()
    def paintEvent(self, e):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing); p.setPen(QPen(QColor(255, 255, 255, 46), 1)); p.setBrush(Qt.NoBrush)
        box = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        if self.radius > 0: p.drawRoundedRect(box, self.radius - 0.5, self.radius - 0.5)
        else: p.drawRect(box)
        p.end()

class MainWindow(QWidget):
    def __init__(self, bus, rec, icon, app):
        super().__init__(); self.app, self.first_hide, self.glow_filter, self.bus = app, True, None, bus
        self.btns, self.grips, self.edge, self._max, self._restore, self._drag, self.bar_color = None, [], None, False, None, None, QColor("#eef1f6")
        if not NATIVE_BAR: self.setWindowFlag(Qt.FramelessWindowHint, True)         # the themed title bar replaces the Windows one
        self.glass_alpha, self.glass_stops = None, THEMES["Clipstar"]["stops"]
        self.bg_src, self.bg_cache, self.bg_gen = None, None, 0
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
        sb = QVBoxLayout(); sb.setContentsMargins(16, 18 + TOP_PAD, 16, 16); sb.setSpacing(4)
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
        right = QVBoxLayout(); right.setContentsMargins(24, 16 + TOP_PAD, 24, 18); right.setSpacing(14); right.addLayout(top); right.addWidget(self.stack, 1)
        root = QHBoxLayout(self); root.setContentsMargins(0, 0, 0, 0); root.setSpacing(0); root.addWidget(self.sidebar); root.addLayout(right, 1)
        if not NATIVE_BAR: self.build_chrome()
        # ---- wiring
        bus.status.connect(self.on_status); bus.game.connect(self.on_game); bus.settings_changed.connect(self.on_settings_changed); bus.bg_changed.connect(self.on_bg_changed)
        self.library.summary.connect(self.on_summary); self.library.open_clip.connect(self.open_clip)
        self.player.back.connect(lambda: self.stack.setCurrentIndex(0)); self.player.deleted.connect(self.on_deleted)
        self.searchbox.textChanged.connect(self.on_search)
        self.store_timer = QTimer(self); self.store_timer.timeout.connect(self.update_storage); self.store_timer.start(20000)
        self.set_theme(CFG["theme"]); self.reload_background(); self.refresh_chip(); self.render_pill(); self.library.refresh()

    def nav(self, text):
        b = QPushButton(text); b.setObjectName("nav"); b.setCheckable(True); b.setCursor(Qt.PointingHandCursor)
        self.nav_group.addButton(b); return b

    # ---- themed title bar
    def build_chrome(self):
        self.grips = [Grip(self, k) for k in ("l", "r", "t", "b", "tl", "tr", "bl", "br")]
        self.btns = WinButtons(self); self.edge = EdgeFrame(self); self.place_chrome()
    def place_chrome(self):
        w, h, g, c = self.width(), self.height(), 5, 10                      # edge handle thickness, corner handle size
        geo = {"l": (0, c, g, h - 2 * c), "r": (w - g, c, g, h - 2 * c), "t": (c, 0, w - 2 * c, g), "b": (c, h - g, w - 2 * c, g),
               "tl": (0, 0, c, c), "tr": (w - c, 0, c, c), "bl": (0, h - c, c, c), "br": (w - c, h - c, c, c)}
        for gr in self.grips: gr.setGeometry(*geo[gr.edges])
        self.btns.move(w - self.btns.width(), 0); self.btns.hot = self.btns.down = -1; self.edge.setGeometry(0, 0, w, h)
    def sync_chrome(self):
        mx = self.is_max()
        for gr in self.grips: gr.setVisible(not mx)
        self.edge.setVisible(not mx); self.btns.update(); self.apply_corners()
    def apply_corners(self):
        """Windows 11 rounds the corners of normal windows, but a window without a frame has to ask for it (and gives it up when maximised)."""
        r = 0
        if IS_WIN and self.btns is not None:
            try:
                import ctypes, ctypes.wintypes
                pref = ctypes.c_int(1 if self.is_max() else 2)                  # DWMWCP_DONOTROUND / DWMWCP_ROUND
                ok = ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.wintypes.HWND(int(self.winId())), 33, ctypes.byref(pref), 4) == 0     # 33 = DWMWA_WINDOW_CORNER_PREFERENCE
                r = 8 if ok and not self.is_max() else 0                        # Windows 10 doesn't know the setting: corners stay square there
            except Exception as ex: print("corner error:", ex, flush=True)
        if self.edge is not None and self.edge.radius != r: self.edge.set_radius(r)
    def showEvent(self, e):
        super().showEvent(e)
        if self.btns is not None: self.apply_corners()          # also after coming back from the tray, in case Windows made a fresh window
    def is_max(self): return self._max or self.isMaximized()
    def toggle_max(self):
        """Maximise to the screen's usable area (so the taskbar stays visible) or go back to the previous size."""
        if self.isMaximized(): self.showNormal()
        elif self._max: self._max = False; self.setGeometry(self._restore)
        else: self._restore = self.geometry(); self._max = True; self.setGeometry((self.screen() or QApplication.primaryScreen()).availableGeometry())
        if self.btns is not None: self.sync_chrome()
    def drag_begin(self, mode, edges, gpos): return [mode, edges, gpos, self.geometry(), False]
    def drag_apply(self, tok, gpos):
        mode, edges, p0, g0, moving = tok; d = gpos - p0
        if mode == "move":
            if not moving:
                if abs(d.x()) + abs(d.y()) < 4: return                      # a click or double-click, not a drag
                tok[4] = True
                if self.is_max():                                           # dragging a maximised window brings it back, staying under the cursor
                    fx, fy = (p0.x() - g0.x()) / max(1, g0.width()), p0.y() - g0.y(); self.toggle_max(); g = self.geometry()
                    g.moveTo(int(p0.x() - fx * g.width()), p0.y() - fy); tok[3] = g0 = g
            scr = QApplication.screenAt(gpos); top = scr.availableGeometry().top() if scr else 0
            n = g0.topLeft() + d; self.move(n.x(), max(top, n.y())); return    # never lose the title strip above the screen
        x, y, w, h = g0.x(), g0.y(), g0.width(), g0.height(); mw, mh = self.minimumWidth(), self.minimumHeight()
        if "r" in edges: w = max(mw, g0.width() + d.x())
        if "b" in edges: h = max(mh, g0.height() + d.y())
        if "l" in edges: w = max(mw, g0.width() - d.x()); x = g0.right() + 1 - w
        if "t" in edges: h = max(mh, g0.height() - d.y()); y = g0.bottom() + 1 - h
        self.setGeometry(x, y, w, h)
    def _in_bar(self, p):
        """Empty space in the top strip / top bar (and the logo area of the sidebar) drags the window."""
        if p.x() < self.sidebar.width(): return p.y() < self.line.geometry().bottom() + 10
        return p.y() < self.stack.geometry().top() - 8
    def mousePressEvent(self, e):
        if self.btns is not None and e.button() == Qt.LeftButton and self._in_bar(e.position().toPoint()):
            self._drag = self.drag_begin("move", "", e.globalPosition().toPoint()); e.accept()
        else: super().mousePressEvent(e)
    def mouseMoveEvent(self, e):
        if self._drag: self.drag_apply(self._drag, e.globalPosition().toPoint())
        else: super().mouseMoveEvent(e)
    def mouseReleaseEvent(self, e): self._drag = None; super().mouseReleaseEvent(e)
    def mouseDoubleClickEvent(self, e):
        if self.btns is not None and e.button() == Qt.LeftButton and self._in_bar(e.position().toPoint()): self._drag = None; self.toggle_max()
        else: super().mouseDoubleClickEvent(e)
    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.btns is not None: self.place_chrome()
    def changeEvent(self, e):
        if e.type() == QEvent.WindowStateChange and self.btns is not None: self.sync_chrome()
        super().changeEvent(e)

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
        for name, n in sorted(counts.items(), key=lambda kv: (kv[0] != FAV_KEY, -kv[1], kv[0].lower())):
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
        extra = f"     {CFG['hotkey2'].upper()}   ·   {short_seconds()} s" if CFG.get("hotkey2") and str(CFG["hotkey2"]).lower() != str(CFG["hotkey"]).lower() else ""
        self.chip.setText(f"{CFG['hotkey'].upper()}   ·   Clip {m}:{sec:02d}{extra}")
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
        if self.bg_src is not None and self.glass_alpha is not None:       # custom background: picture, then a dim layer in the theme's colour
            p = QPainter(self); r = e.rect(); dpr = self.devicePixelRatioF() or 1.0
            p.drawPixmap(QPointF(r.x(), r.y()), self._bg_pixmap(), QRectF(r.x() * dpr, r.y() * dpr, r.width() * dpr, r.height() * dpr))
            d = QColor(self.glass_stops[0]); d.setAlpha(int(2.55 * max(0, min(90, int(CFG.get("bg_dim", 45)))))); p.fillRect(r, d); p.end()
        super().paintEvent(e)

    def reload_background(self):
        """(Re)load the custom background and repaint. Harmless if there is none or the file is broken."""
        try: self.bg_src = load_background(int(CFG.get("bg_blur", 20)))
        except Exception as ex: print("background error:", ex, flush=True); self.bg_src = None
        self.bg_gen += 1; self.bg_cache = None; self.update()
    def on_bg_changed(self, reblur):
        if reblur: self.reload_background()
        else: self.update()
    def _bg_pixmap(self):
        dpr = self.devicePixelRatioF() or 1.0; w, h = max(1, int(self.width() * dpr)), max(1, int(self.height() * dpr)); key = (w, h, self.bg_gen)
        if self.bg_cache and self.bg_cache[0] == key: return self.bg_cache[1]
        pm = self.bg_src.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)      # "cover" fit, centred
        pm = pm.copy((pm.width() - w) // 2, (pm.height() - h) // 2, w, h); pm.setDevicePixelRatio(dpr)
        self.bg_cache = (key, pm); return pm

    def set_theme(self, name):
        t = THEMES.get(name, THEMES["Clipstar"]); a, b = t["accent"], t.get("accent2", t["accent"])
        want = IS_WIN and self.btns is None      # the acrylic look needs the Windows frame; with Clipstar's own title bar the window is solid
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
        self.glass_stops = t["stops"]; self.glass_alpha = 0.93 if backdrop else 1.0; self.bar_color = QColor(t["text"])
        if self.btns is not None: self.btns.update()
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
    bus = Bus(); rec = Recorder(bus); icon = make_icon(); ensure_sounds(); bus.toaster = ToastManager(bus)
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
    bus.storage_full.connect(lambda: None if CFG.get("toast_on", True) else tray.showMessage("Storage full", f"Clipstar reached your {CFG['storage_limit_gb']:g} GB limit, so new clips are paused. "
                                                      "Delete some clips or raise the limit in Settings.", QSystemTrayIcon.Warning, 6000))
    bus.toast.connect(lambda t: tray.showMessage("Clipstar", t, QSystemTrayIcon.Information, 2000))
    if not register_hotkey(rec):
        tray.showMessage("Clipstar", "Couldn't register a clip hotkey. Try another key in Settings.", QSystemTrayIcon.Warning, 6000)
    rec.start(); rec.ensure_gsi()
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
