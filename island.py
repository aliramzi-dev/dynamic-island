"""dynamic - a Dynamic Island for Windows.
Top pill: clock + status + quick settings (always on). Everything else stacks below it, newest last."""
import ctypes, datetime, json, logging, logging.handlers, math, os, subprocess, sys, threading, time, winreg, zlib

from PySide6.QtCore import Qt, QTimer, Signal, QVariantAnimation, QEasingCurve, QSize, QSizeF, QRectF, QPointF, QFileInfo
from PySide6.QtGui import (QCursor, QPainter, QColor, QPixmap, QPainterPath, QFont, QFontDatabase, QIcon, QAction, QActionGroup, QPen,
                           QLinearGradient)
from string import Template

from PySide6.QtWidgets import (QApplication, QWidget, QLabel, QHBoxLayout, QVBoxLayout, QGridLayout, QPushButton, QLayout,
                               QLineEdit, QSystemTrayIcon, QMenu, QGraphicsOpacityEffect,
                               QFileIconProvider, QFileDialog)

import sources

VERSION = '2.6.0'
APP_DIR = os.path.join(os.environ['APPDATA'], 'dynamic')
CFG_PATH = os.path.join(APP_DIR, 'config.json')
LOG_PATH = os.path.join(APP_DIR, 'dynamic.log')
HERE = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
DEFAULTS = {
    'port': 47890, 'theme': 'auto', 'notify_seconds': 6, 'notify_max': 3, 'notify_ignore': [],
    # Focus: every notification is held back (here and Windows' own banners via Do Not Disturb) until it ends.
    # focus_until = epoch seconds, 0 = until turned off; focus_prev = Windows' DND profile to put back afterwards
    'focus': False, 'focus_until': 0, 'focus_prev': '', 'focus_held': 0,
    'autostart': True, 'autostart_done': False,
    'scale': 1.0,  # notch size only (0.7-1.6): its fonts, icons and tiles grow with it; pills below don't
    'pins': [],  # apps pinned to the top of the panel (exe / lnk / any file)
    'transparent': False, 'opacity': 70,  # see-through pill backgrounds; opacity = % of the background kept (20-95)
    'edge': False,  # right-click the notch: it folds into a thin strip on the top edge so what's under it is clickable
    'recorders': {'Recordly.exe': 'Recordly', 'ScnRec.exe': 'ZD Soft', 'obs64.exe': 'OBS', 'bdcam.exe': 'Bandicam',
                  'ShareX.exe': 'ShareX', 'CamtasiaRecorder.exe': 'Camtasia', 'ScreenToGif.exe': 'ScreenToGif'},
    'rec_cpu_percent': 2.5, 'rec_title_words': ['recording', 'rec ', 'ضبط'], 'low_battery': 20,
    # internet probes: neutral checks [url, expected body start], sites filtered in Iran, domestic sites
    'net_global': [['http://www.msftconnecttest.com/connecttest.txt', 'Microsoft Connect Test'],
                   ['http://cp.cloudflare.com/generate_204', ''], ['http://connectivitycheck.gstatic.com/generate_204', '']],
    'net_filtered': ['https://www.youtube.com/generate_204', 'https://telegram.org/', 'https://api.telegram.org/'],
    'net_domestic': ['https://www.aparat.com/', 'https://www.digikala.com/', 'https://www.shaparak.ir/'],
}
log = logging.getLogger('dynamic')

# ---------------------------------------------------------------- design tokens
# frosted-glass look: a tinted frame (bg, lighter at the top = bg2) holding raised cards (well); hi = rim light
DARK = dict(bg='#16171b', bg2='#24262c', line='#2effffff', hi='#1fffffff', text='#f5f5f7', sub='#a1a1a6',
            faint='#6e6e73', well='#2a2c32', well2='#3a3c43', fill='#e8e8ed', onfill='#1d1d1f', blue='#0a84ff', green='#30d158', red='#ff453a',
            orange='#ff9f0a', purple='#bf5af2', claude='#d97757', codex='#8e8cf8')
LIGHT = dict(bg='#e9ecf2', bg2='#f7f8fb', line='#1a000000', hi='#ccffffff', text='#1d1d1f', sub='#6e6e73',
             faint='#aeaeb2', well='#ffffff', well2='#e6e8ee', fill='#55575e', onfill='#ffffff', blue='#007aff', green='#34c759', red='#ff3b30',
             orange='#ff9500', purple='#af52de', claude='#c96442', codex='#5e5ce6')
C = dict(DARK)  # live palette; Island.apply_theme swaps its values in place
# Windows 10 has neither Segoe UI Variable nor Segoe Fluent Icons; Segoe UI / MDL2 Assets share the same code points
TEXT, DISPLAY = ['Segoe UI Variable Text', 'Segoe UI', 'Vazirmatn'], ['Segoe UI Variable Display', 'Segoe UI', 'Vazirmatn']
ICONS = ['Segoe Fluent Icons', 'Segoe MDL2 Assets']


def icon_font():
    f = QFont()
    f.setFamilies(ICONS)
    return f
G = dict(bt='\ue702', wifi='\ue701', wifi1='\ue872', wifi2='\ue873', wifi3='\ue874', vol='\ue767', vol1='\ue993',
         mute='\ue74f', sun='\ue706', gear='\ue713', play='\ue768', pause='\ue769', prev='\ue892', next='\ue893',
         chev='\ue76c', lock='\ue72e', check='\ue73e', mic='\ue720', micoff='\uec54', moon='\ue708', kbd='\ue765',
         caps='\ue84a', head='\ue7f6', bolt='\ue945', batt='\ue850', add='\ue710', warn='\ue7ba', bell='\uea8f',
         close='\ue711', shield='\uea18', glass='\ue771', minus='\ue738', eth='\ue839', globe='\ue774')


def system_light():
    """Windows 'mode' (taskbar/Start), which is what system chrome like a notch should match."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as k:
            return bool(winreg.QueryValueEx(k, 'SystemUsesLightTheme')[0])
    except OSError:
        return False


def load_cfg():
    os.makedirs(APP_DIR, exist_ok=True)
    cfg = dict(DEFAULTS)
    try:
        with open(CFG_PATH, encoding='utf-8') as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    if cfg.pop('silent', False):  # v2.4 "Silent" became Focus
        cfg['focus'] = True
    if not cfg.get('glass_v25'):  # v2.5 is glass with a real blur behind it: switch see-through on once
        cfg['transparent'], cfg['opacity'], cfg['glass_v25'] = True, 72, True
    return cfg


def save_cfg(cfg):
    with open(CFG_PATH, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def focus_left(until, now=None):
    """Focus time left for the notch chip: '' (until turned off), '25m', '1h30'."""
    if not until:
        return ''
    m = max(1, math.ceil((until - (time.time() if now is None else now)) / 60))
    return f'{m // 60}h{m % 60:02}' if m >= 60 else f'{m}m'


def mmss(s):
    s = int(s)
    return f'{s // 3600}:{s // 60 % 60:02}:{s % 60:02}' if s >= 3600 else f'{s // 60}:{s % 60:02}'


# ---------------------------------------------------------------- widget helpers
def font(px, weight=400, display=False):
    f = QFont()
    f.setFamilies(DISPLAY if display else TEXT)
    f.setPixelSize(px)
    f.setWeight(QFont.Weight(weight))
    return f


def _tok(color):
    """Token name or a current palette value -> '$token' so the style follows theme changes."""
    if color in C:
        return '$' + color
    return next(('$' + k for k, v in C.items() if v == color), color)


def qss(w, template):
    """Stylesheet with $tokens; kept on the widget so apply_theme can re-render it."""
    w.setProperty('qss', template)
    w.setStyleSheet(Template(template).safe_substitute(C))


def lbl(text='', px=13, color='text', weight=400, display=False):
    l = QLabel(text)
    l.setFont(font(px, weight, display))
    recolor(l, color)
    return l


def glyph(code, px=14, color='text'):
    l = QLabel(code)
    f = icon_font()
    f.setPixelSize(px)
    l.setFont(f)
    recolor(l, color)
    return l


def recolor(w, color):
    qss(w, f'color:{_tok(color)};background:transparent')


def btn(code, cb, px=16, color='text', tip=''):
    b = QPushButton(code)
    f = icon_font()
    f.setPixelSize(px)
    b.setFont(f)
    b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    b.setFixedSize(px + 16, px + 16)
    qss(b, f'QPushButton{{color:{_tok(color)};background:transparent;border:none;border-radius:{(px + 16) // 2}px}}'
           'QPushButton:hover{background:$well2}')
    b.clicked.connect(cb)
    return b


def elide(l, text, w):
    l.setText(l.fontMetrics().elidedText(text or '', Qt.ElideRight, w))


def wrap(l, text, w):
    l.setWordWrap(True)
    l.setFixedWidth(w)
    l.setText(text)
    l.setFixedHeight(l.heightForWidth(w))


def row(*items, spacing=8):
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(spacing)
    for it in items:
        if it is None:
            h.addStretch(1)
        else:
            h.addWidget(it)
    return w


def col(*items, spacing=1):
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(spacing)
    for it in items:
        v.addWidget(it)
    return w


def rounded(pix, size, radius):
    out = QPixmap(size * 2, size * 2)  # 2x for crisp HiDPI
    out.setDevicePixelRatio(2)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, size, size), radius, radius)
    p.setClipPath(path)
    p.drawPixmap(QRectF(0, 0, size, size), pix, QRectF(pix.rect()))
    p.end()
    return out


def avatar(text, size=34):
    pix = QPixmap(size * 2, size * 2)
    pix.setDevicePixelRatio(2)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor.fromHsv(zlib.crc32(text.encode()) % 360, 140, 200))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(QRectF(0, 0, size, size), size * .28, size * .28)
    p.setPen(QColor('#fff'))
    p.setFont(font(int(size * .44), 600))
    p.drawText(QRectF(0, 0, size, size), Qt.AlignCenter, (text.strip() or '?')[0].upper())
    p.end()
    return pix


def spring(zeta):
    """Damped-spring step response on t in [0, 1], the Smart Animate spring the Figma Community Dynamic Island
    prototypes use. zeta = damping ratio; the frequency is picked so the spring has settled when the animation ends."""
    w = 7.0 / zeta
    if zeta >= 1:
        return lambda t: 1.0 if t >= 1 else 1 - math.exp(-w * t) * (1 + w * t)
    wd = w * math.sqrt(1 - zeta * zeta)
    return lambda t: 1.0 if t >= 1 else 1 - math.exp(-zeta * w * t) * (math.cos(wd * t) + zeta * w / wd * math.sin(wd * t))


_GROW, _SHRINK = spring(.8), spring(1.0)  # module refs keep the callables alive for Qt
SPRING_GROW, SPRING_SHRINK = QEasingCurve(), QEasingCurve()
SPRING_GROW.setCustomType(_GROW)      # opening: ~1.5% overshoot, a quick "bloom"
SPRING_SHRINK.setCustomType(_SHRINK)  # closing: critically damped, no bounce, quicker


def reveal(w, ms=200, hold=.2):
    """Fade content in after the shape has started to morph (shape leads, content follows)."""
    old = getattr(w, '_reveal', None)
    if old:
        old.stop()
    fx = QGraphicsOpacityEffect(w)
    fx.setOpacity(0)
    w.setGraphicsEffect(fx)
    a = QVariantAnimation(w, duration=ms, startValue=0.0, endValue=1.0)
    a.setKeyValueAt(hold, 0.0)
    a.setEasingCurve(QEasingCurve.OutCubic)
    a.valueChanged.connect(fx.setOpacity)
    a.finished.connect(lambda: w.setGraphicsEffect(None))  # no effect left behind: cheaper repaints
    w._reveal = a
    a.start()


# ---------------------------------------------------------------- real blur behind each pill
class _ACCENT(ctypes.Structure):
    _fields_ = [('state', ctypes.c_int), ('flags', ctypes.c_int), ('color', ctypes.c_uint), ('anim', ctypes.c_int)]


class _WCAD(ctypes.Structure):
    _fields_ = [('attr', ctypes.c_int), ('data', ctypes.c_void_p), ('size', ctypes.c_size_t)]


class Backdrop(QWidget):
    """The blur behind one pill. Windows blurs whole windows only, and the island is one big translucent window with
    shadows and gaps, so each pill gets its own native window right under the island carrying the DWM Acrylic accent.
    Clipping it to the pill outline is the hard part (all verified on this Win11 23H2 over a test pattern):
    SetWindowRgn / Qt setMask do NOT clip the accent; DWMWA_WINDOW_CORNER_PREFERENCE=ROUND does, but only with the
    system's fixed ~8 px corners. So the window is inset inside the pill (blur_rect) just enough for those small corners
    to sit within the pill's big rounding; the thin rim left over is covered by the pill's own tint and border.
    Windows without that attribute (Win10) get no blur rather than square corners. No input, no focus."""
    supported = None  # decided by the first window

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint | Qt.WindowTransparentForInput
                         | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.key = None
        self.hwnd = int(self.winId())
        corner = ctypes.c_int(2)  # DWMWCP_ROUND
        ok = ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(self.hwnd), 33, ctypes.byref(corner), 4) == 0
        if Backdrop.supported is None:
            Backdrop.supported = ok
            log.info('real blur %s', 'on' if ok else 'unavailable (no DWM rounded corners)')
        a = _ACCENT(4, 0, 0x01000000, 0)  # ACCENT_ENABLE_ACRYLICBLURBEHIND, ~no tint: the island paints the tint
        d = _WCAD(19, ctypes.cast(ctypes.pointer(a), ctypes.c_void_p), ctypes.sizeof(a))  # WCA_ACCENT_POLICY
        ctypes.windll.user32.SetWindowCompositionAttribute(ctypes.c_void_p(self.hwnd), ctypes.byref(d))

    def place(self, rect):
        """rect: global logical geometry of the blur (already inset)."""
        key = rect.getRect()
        if key == self.key and self.isVisible():
            return
        self.key = key
        self.setGeometry(rect)
        if not self.isVisible():
            self.show()

    def off(self):
        self.key = None
        self.hide()


def blur_inset(radius, corner=8., dy=4.):
    """(dx, dy) to inset a window with `corner` px rounded corners so they stay inside a rounded rect of `radius`:
    the small corner's centre must lie within radius - corner of the big corner's centre."""
    k = radius - corner
    if k <= 0:
        return corner - radius, corner - radius
    dy = min(dy, k)
    return math.ceil(k - math.sqrt(k * k - (k - dy) ** 2)), math.ceil(dy)


# ---------------------------------------------------------------- pill base
class Pill(QWidget):
    """A black capsule that springs to the size of its visible content."""
    min_w = 140
    edge = False  # only the notch folds into an edge strip

    def __init__(self, island, ttl=None):
        super().__init__()
        self.island, self.border, self.hovered = island, None, False
        self.back, self.leaving = None, False  # Backdrop (real blur) window; leaving = fading out
        self.expires = time.time() + ttl if ttl else None
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(14, 8, 14, 8)
        self.lay.setSpacing(8)
        self.anim = QVariantAnimation(self)
        self.anim.valueChanged.connect(self._resize)
        self.setFixedSize(110, 36)
        self.fx = QGraphicsOpacityEffect(self)
        self.fx.setOpacity(0)
        self.setGraphicsEffect(self.fx)
        self.fade = QVariantAnimation(self, duration=200, startValue=0.0, endValue=1.0)
        self.fade.valueChanged.connect(lambda v: (self.fx.setOpacity(v), island.update(), island.sync_backdrops()))

    def appear(self):
        self.fade.start()
        self.morph()

    def _resize(self, v):
        self.setFixedSize(v)
        self.island.relayout()

    def target(self):
        # nested layouts only recompute on their own LayoutRequest event; force it so the size is current now
        for l in self.findChildren(QLayout):
            l.invalidate()
        self.lay.invalidate()
        self.lay.activate()
        return self.lay.sizeHint().expandedTo(QSize(self.min_w, 36))

    def morph(self):
        target = self.target()
        if target != self.size() or self.anim.state() == QVariantAnimation.Running:
            self._go(target)
        QTimer.singleShot(0, self._settle)

    def _go(self, target):
        self.anim.stop()
        grow = target.width() * target.height() >= self.width() * self.height()
        self.anim.setEasingCurve(SPRING_GROW if grow else SPRING_SHRINK)
        self.anim.setDuration(380 if grow else 260)  # was 640/420: felt late
        self.anim.setStartValue(self.size())
        self.anim.setEndValue(target)
        self.anim.start()

    def _settle(self):
        """Re-measure after Qt has processed pending layout events; retarget if anything grew late."""
        target = self.target()
        end = self.anim.endValue() if self.anim.state() == QVariantAnimation.Running else self.size()
        if target != end:
            self._go(target)

    def radius(self):
        return min(self.height() / 2, 26)

    def shape(self, r):
        """Outline in local coordinates; the notch overrides this."""
        path = QPainterPath()
        path.addRoundedRect(r, self.radius(), self.radius())
        return path

    def body(self):
        """Rect the drop shadow follows (window coordinates)."""
        return QRectF(self.geometry())

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        a = max(self.island.bg_alpha(), .6) if self.edge else self.island.bg_alpha()  # strip stays findable
        r = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        path = self.shape(r)
        g = QLinearGradient(0, 0, 0, max(1., r.height()))  # frosted glass: lit from the top
        for at, tok in ((0, 'bg2'), (min(1., 60 / max(1., r.height())), 'bg'), (1, 'bg')):
            c = QColor(C[tok])
            c.setAlphaF(a)
            g.setColorAt(at, c)
        p.setBrush(g)
        p.setPen(QPen(QColor(self.border), 1.5) if self.border else QPen(QColor(C['line']), 1))
        p.drawPath(path)
        if not self.border and r.height() > 30 and not isinstance(self, MainPill):  # inner rim light (the notch hangs off the edge)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(C['hi']), 1))
            p.drawPath(self.shape(r.adjusted(1, 1, -1, -1)))

    def enterEvent(self, e):
        self.hovered = True
        self.on_hover()

    def leaveEvent(self, e):
        self.hovered = False
        self.on_hover()

    def on_hover(self):
        pass

    def dismiss(self):
        """Close now instead of waiting for the next tick."""
        self.hovered = False
        key = next((k for k, p in self.island.pills.items() if p is self), None)
        if key:
            self.island.remove(key)

    def tick(self):
        """Called every second; False removes the pill."""
        return self.hovered or self.expires is None or time.time() < self.expires


# ---------------------------------------------------------------- notch-only scale
# The notch (top pill) is scaled by cfg['scale']; the pills below it keep their size. Everything between here and
# "stacked pills" sizes itself through S()/n*() so one number resizes fonts, icons, tiles and the outline together.
NS = 1.0  # set from cfg['scale'] before the Island is built


def S(px):
    return round(px * NS)


def nlbl(text='', px=13, *a, **k):
    return lbl(text, S(px), *a, **k)


def nglyph(code, px=14, color='text'):
    return glyph(code, S(px), color)


def nbtn(code, cb, px=16, *a, **k):
    return btn(code, cb, S(px), *a, **k)


def nfont(px, *a, **k):
    return font(S(px), *a, **k)


def nrow(*items, spacing=8):
    return row(*items, spacing=S(spacing))


def ncol(*items, spacing=1):
    return col(*items, spacing=S(spacing))


# ---------------------------------------------------------------- painted controls
class Battery(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(S(25), S(12))
        self.pct, self.charging = 100, False

    def set(self, pct, charging):
        self.pct, self.charging = pct, charging
        self.setToolTip(f'{pct}%' + (', charging' if charging else ''))
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(NS, NS)
        p.setPen(QPen(QColor(C['sub']), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(.5, .5, 21, 11), 3.5, 3.5)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C['sub']))
        p.drawRoundedRect(QRectF(22.5, 4, 2, 4), 1, 1)
        color = C['green'] if self.charging else C['red'] if self.pct <= 20 else C['text']
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(2, 2, 18 * max(self.pct, 6) / 100, 8), 2, 2)
        if self.charging:  # lightning bolt, outlined so it reads on both the fill and the empty part
            p.setPen(QPen(QColor(C['bg']), 1))
            p.setBrush(QColor(C['text']))
            p.drawPolygon([QPointF(12.5, 0.5), QPointF(7, 6.8), QPointF(10.5, 6.8), QPointF(9.5, 11.5),
                           QPointF(15, 5.2), QPointF(11.5, 5.2)])


class Dots(QWidget):
    """Privacy indicators: orange = microphone in use, green = camera in use."""
    def __init__(self):
        super().__init__()
        self.colors = []
        self.setFixedHeight(S(8))
        self.hide()

    def set(self, mic, cam):
        self.colors = (['green'] if cam else []) + (['orange'] if mic else [])
        self.setFixedWidth(max(1, S(len(self.colors) * 12 - 4)))
        self.setVisible(bool(self.colors))
        tips = (['Camera: ' + ', '.join(cam)] if cam else []) + (['Microphone: ' + ', '.join(mic)] if mic else [])
        self.setToolTip('\n'.join(tips))
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(NS, NS)
        p.setPen(Qt.NoPen)
        for i, c in enumerate(self.colors):
            p.setBrush(QColor(C[c]))
            p.drawEllipse(QRectF(i * 12, 0, 8, 8))


class Shield(QWidget):
    """VPN badge for the top pill: a shield outline with 'VPN' inside. Colour is a palette token."""
    def __init__(self):
        super().__init__()
        self.setFixedSize(S(15), S(17))
        self.color = 'text'

    def set_color(self, token):
        self.color = token
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(NS, NS)
        c = QColor(C[self.color])
        path = QPainterPath(QPointF(7.5, .8))
        path.cubicTo(9.6, 2.2, 11.8, 2.8, 14.2, 2.8)
        path.lineTo(14.2, 8.2)
        path.cubicTo(14.2, 12, 11.4, 14.6, 7.5, 16.2)
        path.cubicTo(3.6, 14.6, .8, 12, .8, 8.2)
        path.lineTo(.8, 2.8)
        path.cubicTo(3.2, 2.8, 5.4, 2.2, 7.5, .8)
        p.setPen(QPen(c, 1.3))
        p.drawPath(path)
        f = font(6, 800, True)
        f.setLetterSpacing(QFont.AbsoluteSpacing, -0.2)
        t = QPainterPath()  # a path, not drawText: ClearType would fringe 6 px text with colour
        t.addText(0, 0, f, 'VPN')
        b = t.boundingRect()
        t.translate(7.5 - b.center().x(), 8.3 - b.center().y())
        p.fillPath(t, c)


class FatSlider(QWidget):
    """iOS-style thick slider with the icon inside the track."""
    changed, released = Signal(int), Signal(int)

    def __init__(self, icon, show_value=False):
        super().__init__()
        self.setFixedHeight(S(30))
        self.setCursor(Qt.PointingHandCursor)
        self.v, self.icon, self.drag, self.show_value = 50, icon, False, show_value

    def set_value(self, v):
        if not self.drag and v != self.v:
            self.v = v
            self.update()

    def set_icon(self, icon):
        if icon != self.icon:
            self.icon = icon
            self.update()

    def _at(self, x):
        v = round(max(0, min(1, x / self.width())) * 100)
        if v != self.v:
            self.v = v
            self.update()
            self.changed.emit(v)

    def mousePressEvent(self, e):
        self.drag = True
        self._at(e.position().x())

    def mouseMoveEvent(self, e):
        if self.drag:
            self._at(e.position().x())

    def mouseReleaseEvent(self, e):
        self.drag = False
        self.released.emit(self.v)

    def wheelEvent(self, e):
        self._at((self.v + (5 if e.angleDelta().y() > 0 else -5)) / 100 * self.width())
        self.released.emit(self.v)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        path = QPainterPath()
        path.addRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setClipPath(path)
        p.fillRect(r, QColor(C['well2']))
        fill = r.width() * self.v / 100
        p.fillRect(QRectF(0, 0, fill, r.height()), QColor(C['fill']))  # neutral: blue is kept for "on" states
        f = icon_font()
        f.setPixelSize(S(14))
        p.setFont(f)
        p.setPen(QColor(C['onfill'] if fill > S(30) else C['text']))
        p.drawText(QRectF(S(11), 0, S(20), r.height()), Qt.AlignVCenter | Qt.AlignLeft, self.icon)
        if self.show_value:
            p.setFont(nfont(11, 600))
            p.setPen(QColor(C['onfill'] if fill > r.width() - S(14) else C['sub']))
            p.drawText(r.adjusted(0, 0, -S(12), 0), Qt.AlignVCenter | Qt.AlignRight, f'{self.v}')


def well_color():
    """Raised-card fill: frosted (a little more opaque than the frame) when the island is see-through."""
    c = QColor(C['well'])
    isl = next((w for w in QApplication.topLevelWidgets() if isinstance(w, Island)), None)
    if isl:
        c.setAlphaF(min(1., isl.bg_alpha() + .18))
    return c


class Card(QWidget):
    """A raised section of the open panel (the white cards of the frosted panel)."""
    def __init__(self, *items, spacing=8, pad=10):
        super().__init__()
        v = QVBoxLayout(self)
        v.setContentsMargins(S(pad), S(pad), S(pad), S(pad))
        v.setSpacing(S(spacing))
        for it in items:
            v.addWidget(it)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(C['line']), 1))
        p.setBrush(well_color())
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), S(16), S(16))


class AppBadge(QWidget):
    """Coloured rounded square with a white glyph: the header icon of each panel card."""
    def __init__(self, code, accent, size=36):
        super().__init__()
        self.code, self.accent = code, accent
        self.setFixedSize(S(size), S(size))

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C[self.accent]))
        r = QRectF(self.rect())
        p.drawRoundedRect(r, r.width() * .26, r.width() * .26)
        f = icon_font()
        f.setPixelSize(round(r.width() * .48))
        p.setFont(f)
        p.setPen(QColor('#fff'))
        p.drawText(r, Qt.AlignCenter, self.code)


class Tile(QWidget):
    """Quick-settings toggle. Click = toggle (shown instantly, confirmed by the system), chevron = its list."""
    def __init__(self, code, title, accent, on_toggle, on_more=None):
        super().__init__()
        self.on, self.want, self.pending, self.accent = False, False, 0.0, accent
        self.on_toggle = on_toggle
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(S(164), S(58))
        self.icon, self.title, self.sub = nglyph(code, 17), nlbl(title, 13, C['text'], 600), nlbl('', 11, C['sub'])
        h = QHBoxLayout(self)
        h.setContentsMargins(S(14), S(8), S(6), S(8))
        h.setSpacing(10)
        h.addWidget(self.icon)
        h.addWidget(ncol(self.title, self.sub), 1)
        self.more = nbtn(G['chev'], on_more, 11, C['text'], 'Show list') if on_more else None
        if self.more:
            h.addWidget(self.more)
        self.sub_text = ''

    def set(self, on, sub):
        """System state arrives here. While a click is pending, keep the optimistic state until it matches."""
        if self.pending:
            if on != self.want and time.time() < self.pending:
                return
            self.pending = 0.0
        self.on, self.sub_text = on, sub
        self._paint_state()

    def _paint_state(self):
        sub = ('Turning on…' if self.want else 'Turning off…') if self.pending else self.sub_text
        elide(self.sub, sub, S(100))
        fg = '#fff' if self.on else C['text']
        recolor(self.icon, fg)
        recolor(self.title, fg)
        recolor(self.sub, 'rgba(255,255,255,0.8)' if self.on else C['sub'])
        self.update()

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        self.want = not self.on
        self.on, self.pending = self.want, time.time() + 6
        self._paint_state()
        self.on_toggle(self.want)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen if self.on else QPen(QColor(C['line']), 1))
        p.setBrush(QColor(C[self.accent]) if self.on else well_color())
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), S(16), S(16))


# ---------------------------------------------------------------- top pill: clock + status + quick settings
class MainPill(Pill):
    """The notch: flush with the top edge, concave ears into the screen edge, rounded bottom corners."""

    def radius(self):
        return min(S(28) if self.open else S(16), self.height() / 2)

    def shape(self, r):
        x0, x1, h, rad = r.left(), r.right(), r.bottom(), self.radius()
        e = min(self.EAR, max(0., h - rad))  # the edge strip is shorter than the ears
        k = rad * .45  # cubic handles: a softer, continuous corner than a plain arc
        path = QPainterPath(QPointF(x0, 0))
        path.lineTo(x1, 0)
        path.quadTo(x1 - e, 0, x1 - e, e)
        path.lineTo(x1 - e, h - rad)
        path.cubicTo(x1 - e, h - k, x1 - e - k, h, x1 - e - rad, h)
        path.lineTo(x0 + e + rad, h)
        path.cubicTo(x0 + e + k, h, x0 + e, h - k, x0 + e, h - rad)
        path.lineTo(x0 + e, e)
        path.quadTo(x0 + e, 0, x0, 0)
        path.closeSubpath()
        return path

    def body(self):
        return QRectF(self.geometry()).adjusted(self.EAR, -40, -self.EAR, 0)  # top hides above the screen

    def target(self):
        if self.edge:  # a thin strip on the very top edge: the cursor still finds it by hitting the screen top
            return QSize(S(150), max(4, S(5)))
        return super().target()

    def __init__(self, island):
        super().__init__(island)
        self.EAR = S(10)  # concave ear width
        self.min_w = S(230) + 2 * self.EAR
        self.state = {'bt': False, 'wifi': False, 'ssid': '', 'signal': 0, 'has_bt': True, 'has_wifi': True}
        self.net = {}  # {'state': 'vpn'|'vpn_blocked'|'online'|'intranet'|'offline', 'tunnel': name}
        self.mode, self.open = None, False
        self.power = self.priv = None  # last events, replayed when the notch is rebuilt at a new size
        self.outside = QTimer(self, interval=50, timeout=self._click_outside)
        self.was_down = True
        self.closer = QTimer(self, singleShot=True, timeout=self.close_panel)
        self.lay.setContentsMargins(S(16) + self.EAR, S(5), S(16) + self.EAR, S(9))

        # compact: clock left, status cluster right
        self.clock = nlbl('', 14, C['text'], 600, True)
        self.dots = Dots()
        self.s_focus_t = nlbl('', 12, C['purple'], 600)
        self.s_focus = nrow(nglyph(G['moon'], 12, C['purple']), self.s_focus_t, spacing=3)
        self.s_bt, self.s_wifi, self.s_vol = nglyph(G['bt'], 12), nglyph(G['wifi'], 12), nglyph(G['mute'], 12, C['sub'])
        self.pct, self.batt, self.s_vpn = nlbl('', 12, C['text'], 500), Battery(), Shield()
        for w in (self.s_focus, self.s_bt, self.s_vol, self.pct, self.batt, self.s_vpn):
            w.hide()
        # pinned apps live in the notch itself, between the clock and the status cluster: one click opens them
        self.cpins = QWidget()
        self.cpinlay = QHBoxLayout(self.cpins)
        self.cpinlay.setContentsMargins(S(6), 0, S(6), 0)
        self.cpinlay.setSpacing(S(2))
        self.compact = nrow(self.clock, None, self.cpins, None, self.dots, self.s_focus, self.s_bt, self.s_wifi, self.s_vpn, self.s_vol,
                           self.pct, self.batt, spacing=9)
        self.compact.setFixedHeight(S(20))
        self.lay.addWidget(self.compact)

        # panel
        # header card, one topic at a time like the reference cards: badge + clock/status line left, ONE big number right
        # (Focus time left while Focus is on, otherwise the battery). The clock stays here because the open panel
        # replaces the compact row that shows it.
        self.hbadge = AppBadge(G['batt'], 'green', 38)
        self.big = nlbl('', 20, C['text'], 600, True)
        self.hsub = nlbl('', 12, C['sub'])
        self.bpct, self.bsub = nlbl('', 26, C['text'], 600, True), nlbl('Battery', 11, C['sub'])
        self.bpct.setAlignment(Qt.AlignRight)
        self.bsub.setAlignment(Qt.AlignRight)
        self.t_bt = Tile(G['bt'], 'Bluetooth', 'blue', lambda on: island.radios.set('bt', on), lambda: self.show_list('bt'))
        self.t_wifi = Tile(G['wifi'], 'Wi-Fi', 'blue', lambda on: island.radios.set('wifi', on), lambda: self.show_list('wifi'))
        self.t_mic = Tile(G['micoff'], 'Microphone', 'red', self.set_mic_mute)
        self.t_focus = Tile(G['moon'], 'Focus', 'purple', lambda on: self.set_focus(on), lambda: self.show_list('focus'))
        grid = QWidget()
        g = QGridLayout(grid)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(S(8))
        for i, t in enumerate((self.t_bt, self.t_wifi, self.t_mic, self.t_focus)):
            g.addWidget(t, i // 2, i % 2)
        self.listbox = QWidget()
        self.listlay = QVBoxLayout(self.listbox)
        self.listlay.setContentsMargins(0, 0, 0, 0)
        self.listlay.setSpacing(S(4))
        self.listbox.hide()
        self.vol = FatSlider(G['vol'], True)
        self.vol.changed.connect(self.set_volume)
        self.bri = FatSlider(G['sun'], True)
        self.bri.released.connect(lambda v: threading.Thread(target=sources.set_brightness, args=(v,), daemon=True).start())
        self.glass = FatSlider(G['glass'])
        self.glass.setToolTip('Transparency: drag left to see through the island, all the way right = solid')
        self.glass.set_value(round(island.bg_alpha() * 100))
        self.glass.changed.connect(island.set_glass)
        self.glass.released.connect(lambda v: (island.set_glass(v), save_cfg(island.cfg)))
        self.footer = QPushButton('Open Settings')
        self.footer.setFont(nfont(12))
        self.footer.setCursor(Qt.PointingHandCursor)
        qss(self.footer, f'QPushButton{{color:$sub;background:transparent;border:none;border-radius:{S(10)}px;'
                         f'padding:{S(4)}px {S(8)}px}}QPushButton:hover{{background:$well2;color:$text}}')
        self.footer.clicked.connect(lambda: os.startfile('ms-settings:'))
        # pinned apps: one row of icons at the top of the panel; click opens, right-click unpins, + adds
        self.dock = QWidget()
        self.docklay = QGridLayout(self.dock)
        self.docklay.setContentsMargins(0, 0, 0, 0)
        self.docklay.setSpacing(S(6))
        self.dockcard = Card(self.dock, pad=8)  # hidden while nothing is pinned; the footer pin button adds the first
        self.pinedit = QWidget()  # settings: one icon per pin, click removes it
        self.pineditlay = QHBoxLayout(self.pinedit)
        self.pineditlay.setContentsMargins(0, 0, 0, 0)
        self.pineditlay.setSpacing(S(4))
        self.pinrow = nrow(nlbl('Unpin', 12, C['sub']), None, self.pinedit, spacing=0)
        self.build_dock()
        # notch size (NS): applied live by Island.rescale (rebuilds the notch, springs from the old size)
        self.size_lbl = nlbl(f"{round(island.cfg['scale'] * 100)}%", 12, C['sub'], 500)
        self.size_lbl.setToolTip('Notch size')
        self.resizer = QTimer(self, singleShot=True, interval=250, timeout=island.rescale)
        header = Card(nrow(self.hbadge, ncol(self.big, self.hsub, spacing=0), None,
                           ncol(self.bpct, self.bsub, spacing=0), spacing=10), pad=12)
        # set-once things (see-through level, notch size) live behind the gear, not in the daily panel
        self.settings = Card(nrow(nlbl('Glass', 12, C['sub']), None, spacing=0), self.glass,
                             nrow(nlbl('Notch size', 12, C['sub']), None,
                                  nbtn(G['minus'], lambda: self.resize_notch(-.05), 11, C['sub'], 'Smaller'),
                                  self.size_lbl, nbtn(G['add'], lambda: self.resize_notch(.05), 11, C['sub'], 'Bigger'),
                                  spacing=2),
                             self.pinrow, pad=10, spacing=6)
        self.settings.hide()
        self.gear = nbtn(G['gear'], lambda: self.toggle_settings(), 14, C['sub'], 'Glass and notch size')
        self.full = ncol(header, self.dockcard, grid, self.listbox, Card(self.vol, self.bri, pad=8), self.settings,
                         nrow(self.footer, None, nbtn(G['add'], self.pin_menu, 13, C['sub'], 'Pin an app (or drop one on the island)'),
                              self.gear, spacing=2), spacing=10)
        self.full.hide()
        self.lay.addWidget(self.full)
        self.refresh_focus()
        if island.cfg.get('edge'):
            self.edge = True
            self.compact.hide()
            self.setToolTip('Click to bring the notch back')
        self.tick()

    # --- open / close
    def mousePressEvent(self, e):
        if self.edge:  # any click on the strip brings the notch back
            self.set_edge(False)
        elif e.button() == Qt.RightButton:
            w = self.childAt(e.position().toPoint())
            if not (w and w.property('pin')):  # a pin's right-press bubbles up here; its Unpin menu follows
                self.set_edge(True)
        elif e.button() == Qt.LeftButton:
            self.close_panel() if self.open else self.open_panel()

    def set_edge(self, on):
        """Right-click: fold the notch into a thin strip on the top edge (what was under it becomes clickable);
        a click on the strip unfolds it. Remembered across restarts."""
        if on == self.edge:
            return
        if on and self.open:
            self.close_panel(force=True)
        self.edge = on
        self.island.cfg['edge'] = on
        save_cfg(self.island.cfg)
        self.compact.setVisible(not on)
        if not on:
            reveal(self.compact, 160, .3)
        self.setToolTip('Click to bring the notch back' if on else '')
        self.morph()
        self.island.update()  # the shadow follows (none under the strip)

    def open_panel(self, mode=None, hold=None):
        if self.edge:  # tray / second launch / drag asked for the panel: unfold first
            self.set_edge(False)
        if not self.open:
            self.open = True
            self.compact.hide()
            self.full.show()
            reveal(self.full, 180, .15)
            self.was_down = True  # the click that opened it is still held
            self.outside.start()
            self.lay.setContentsMargins(S(18) + self.EAR, S(10), S(18) + self.EAR, S(16))
            self.refresh_mic()
            threading.Thread(target=lambda: self.island.emit('brightness', sources.brightness()), daemon=True).start()
        if mode:
            self.show_list(mode, refresh=True)
        else:
            self.morph()
        self.closer.stop()
        if hold:
            self.closer.start(hold)

    def close_panel(self, force=False):
        # a pin menu or file picker is open: the pointer left the notch for it, so don't close under it
        if not self.open or (not force and (self.island.hold or QApplication.activePopupWidget())):
            return
        self.open, self.mode = False, None
        self.settings.hide()
        self.outside.stop()
        self.fill_list(None, animate=False)
        self.full.hide()
        self.compact.show()
        reveal(self.compact, 160, .3)
        self.lay.setContentsMargins(S(16) + self.EAR, S(5), S(16) + self.EAR, S(9))
        self.morph()

    def _click_outside(self):
        """While open, poll the mouse buttons (50 ms, only while open; cheaper and safer than a global mouse hook):
        a fresh press anywhere outside the notch closes it. Menus/pickers of our own don't count."""
        gks = ctypes.windll.user32.GetAsyncKeyState
        down = bool((gks(1) | gks(2) | gks(4)) & 0x8000)  # left, right, middle
        fresh, self.was_down = down and not self.was_down, down
        if fresh and not self.island.hold and not QApplication.activePopupWidget()                 and not QRectF(self.mapToGlobal(QPointF(0, 0)), QSizeF(self.size())).contains(QCursor.pos()):
            self.close_panel()

    # --- notch size
    def resize_notch(self, step):
        cfg = self.island.cfg
        cfg['scale'] = round(max(.7, min(1.6, cfg['scale'] + step)), 2)
        save_cfg(cfg)
        self.size_lbl.setText(f"{round(cfg['scale'] * 100)}%")
        self.resizer.start()  # clicks in a row become one live resize

    # --- pinned apps
    def build_dock(self):
        while self.docklay.count():
            w = self.docklay.takeAt(0).widget()
            w.setParent(None)
            w.deleteLater()
        pins = self.island.cfg['pins']
        items = [self._pin_btn(p) for p in pins]
        self.dockcard.setVisible(bool(pins))
        for i, b in enumerate(items):
            self.docklay.addWidget(b, i // 7, i % 7, Qt.AlignLeft)
        self.docklay.setColumnStretch(7, 1)
        while self.cpinlay.count():
            w = self.cpinlay.takeAt(0).widget()
            w.setParent(None)
            w.deleteLater()
        for p in pins[:self.MINI_PINS]:  # the rest stay one click away in the panel
            self.cpinlay.addWidget(self._pin_btn(p, mini=True))
        self.cpins.setVisible(bool(pins))
        while self.pineditlay.count():
            w = self.pineditlay.takeAt(0).widget()
            w.setParent(None)
            w.deleteLater()
        for p in pins:
            b = self._dock_btn(G['minus'], 'Unpin ' + os.path.splitext(os.path.basename(p.rstrip('\\/')))[0],
                               lambda _=False, p=p: self.island.unpin(p))
            b.setIcon(QFileIconProvider().icon(QFileInfo(p)))
            b.setIconSize(QSize(S(16), S(16)))
            b.setFixedSize(S(44), S(26))
            b.setProperty('unpin', p)
            self.pineditlay.addWidget(b)
        self.pinrow.setVisible(bool(pins))
        self.morph()

    def _dock_btn(self, code, tip, cb):
        b = QPushButton(code)
        f = icon_font()
        f.setPixelSize(S(16))
        b.setFont(f)
        b.setToolTip(tip)
        b.setCursor(Qt.PointingHandCursor)
        b.setFixedSize(S(42), S(42))
        qss(b, f'QPushButton{{color:$sub;background:$well;border:none;border-radius:{S(12)}px}}'
               'QPushButton:hover{background:$well2}')
        b.clicked.connect(cb)
        return b

    MINI_PINS = 6  # how many pins fit in the closed notch before it gets too wide

    def _pin_btn(self, path, mini=False):
        b = self._dock_btn('', os.path.splitext(os.path.basename(path.rstrip('\\/')))[0] or path, lambda: self.launch(path))
        b.setIcon(QFileIconProvider().icon(QFileInfo(path)))
        b.setIconSize(QSize(S(16), S(16)) if mini else QSize(S(26), S(26)))
        if mini:  # flat in the notch, a soft well on hover, same height as the status row
            b.setFixedSize(S(24), S(20))
            qss(b, f'QPushButton{{background:transparent;border:none;border-radius:{S(6)}px}}'
                   'QPushButton:hover{background:$well2}')
        b.setProperty('pin', path)
        b.setContextMenuPolicy(Qt.CustomContextMenu)
        b.customContextMenuRequested.connect(lambda pos: self._pin_ctx(b, path, pos))
        return b

    def modal(self, fn):
        """Run a menu or file picker. While it is up the island must not re-raise itself (its 1 s re-pin put the
        topmost notch over the menu and the picker, so they seemed to close at once) or close the panel under it."""
        self.island.hold += 1
        self.closer.stop()
        try:
            return fn()
        finally:
            self.island.hold -= 1
            if not self.hovered and self.open:
                self.closer.start(1200)

    def _pin_ctx(self, b, path, pos):
        m = QMenu(self)
        m.addAction('Unpin', lambda: self.island.unpin(path))
        m.addAction('Open file location', lambda: subprocess.Popen(['explorer', '/select,', os.path.normpath(path)]))
        self.modal(lambda: m.exec(b.mapToGlobal(pos)))

    def launch(self, path):
        try:
            os.startfile(path)
        except OSError as e:
            log.warning('launch %s: %s', path, e)
            self.island.add('pinerr', SmallPill(self.island, G['warn'], C['red'], os.path.basename(path), "Couldn't open", 4))
            return
        self.close_panel(force=True)

    def pin_menu(self):
        """+ button: the apps with a window open right now, or browse for any exe / shortcut."""
        m = QMenu(self)
        icons, pinned = QFileIconProvider(), {os.path.normcase(p) for p in self.island.cfg['pins']}
        for exe in sources.running_apps():
            if os.path.normcase(exe) not in pinned:
                m.addAction(icons.icon(QFileInfo(exe)), os.path.splitext(os.path.basename(exe))[0],
                            lambda exe=exe: self.island.pin_add(exe))
        if m.actions():
            m.addSeparator()
        m.addAction('Browse…', self.pin_browse)
        self.modal(lambda: m.exec(self.dock.mapToGlobal(self.dock.rect().bottomLeft())))

    def pin_browse(self):
        start = os.path.join(os.environ.get('APPDATA', ''), r'Microsoft\Windows\Start Menu\Programs')
        # no parent: centred on the screen instead of under the notch; native, so it is not a Qt modal widget
        path, _ = self.modal(lambda: QFileDialog.getOpenFileName(None, 'Pin an app', start,
                                                                 'Apps (*.exe *.lnk *.url *.bat *.cmd);;All files (*)'))
        if path:
            self.island.pin_add(path)

    def on_hover(self):
        typing = any(w.hasFocus() for w in self.listbox.findChildren(QLineEdit))
        if self.hovered:
            self.closer.stop()
        elif self.open and not typing:
            self.closer.start(1200)

    # --- device / network lists
    def show_list(self, mode, refresh=False):
        if not self.open:
            return self.open_panel(mode)
        self.mode = None if (self.mode == mode and not refresh) else mode
        if not self.mode:
            return self.fill_list(None)
        if mode == 'focus':  # how long; picking one closes the list
            cfg = self.island.cfg
            rows = []
            for m, text in self.FOCUS_TIMES:
                active = cfg['focus'] and m == cfg.get('focus_len', 0)
                rows.append(self._item(G['moon'], text, 'On' if active else '', active,
                                       lambda _=0, m=m: (self.set_focus(True, m), self.show_list('focus'))))
            return self.fill_list(rows)
        self.fill_list([nlbl('Searching…', 12, C['sub'])])
        fn = sources.bt_devices if mode == 'bt' else sources.wifi_networks
        threading.Thread(target=lambda: self.island.emit('list', (mode, fn())), daemon=True).start()

    def fill_list(self, items, animate=True):
        while self.listlay.count():
            w = self.listlay.takeAt(0).widget()
            w.setParent(None)
            w.deleteLater()
        if items is None:
            self.listbox.hide()
        else:
            for it in items:
                self.listlay.addWidget(it)
            self.listbox.show()
        if animate:
            self.morph()

    def on_list(self, mode, data):
        if mode != self.mode:
            return
        rows = []
        if mode == 'bt':
            if not self.state['bt']:
                rows.append(nlbl('Turn on Bluetooth to see your devices.', 12, C['sub']))
            else:
                for d in data:
                    rows.append(self._item(G['head'] if d['audio'] else G['bt'], d['name'],
                                           'Disconnect' if d['connected'] else 'Connect', d['connected'],
                                           lambda _=0, d=d: self.bt_click(d)))
                if not data:
                    rows.append(nlbl('No paired devices yet.', 12, C['sub']))
                rows.append(self._item(G['add'], 'Pair a new device', '', False,
                                       lambda: os.startfile('ms-settings:bluetooth')))
        else:
            if not self.state['wifi']:
                rows.append(nlbl('Turn on Wi-Fi to see networks.', 12, C['sub']))
            for d in data if self.state['wifi'] else []:
                here = d['ssid'] == self.state.get('ssid')
                bars = G['wifi'] if d['signal'] > 75 else G['wifi3'] if d['signal'] > 50 else G['wifi2'] if d['signal'] > 25 else G['wifi1']
                right = 'Disconnect' if here else ('' if d['known'] or d['auth'] == 'Open' else G['lock'])
                rows.append(self._item(bars, d['ssid'], right, here, lambda _=0, d=d: self.wifi_click(d)))
            if self.state['wifi'] and not data:
                rows.append(nlbl('No networks in range.', 12, C['sub']))
        self.fill_list(rows)

    def _item(self, icon, text, right, active, cb):
        b = QPushButton()
        b.setCursor(Qt.PointingHandCursor)
        b.setFixedSize(S(336), S(38))
        h = QHBoxLayout(b)
        h.setContentsMargins(S(12), 0, S(12), 0)
        h.setSpacing(10)
        name = nlbl('', 13, C['text'], 600 if active else 400)
        elide(name, text, S(200))
        r = QLabel(right)
        r.setFont(nfont(12, 500) if right != G['lock'] else icon_font())
        recolor(r, 'blue' if active or right not in ('', G['lock']) else 'faint')
        h.addWidget(nglyph(icon, 14, C['blue'] if active else C['text']))
        h.addWidget(name)
        h.addStretch(1)
        h.addWidget(r)
        qss(b, f'QPushButton{{background:$well;border:none;border-radius:{S(12)}px}}'
               'QPushButton:hover{background:$well2}')
        b.clicked.connect(cb)
        return b

    def bt_click(self, d):
        self.fill_list([nlbl(('Disconnecting ' if d['connected'] else 'Connecting ') + d['name'] + '…', 12, C['blue'])])
        threading.Thread(target=lambda: self.island.emit('bt_result', (d, sources.bt_set(d['addr'], not d['connected']))),
                         daemon=True).start()

    def wifi_click(self, d):
        if d['ssid'] == self.state.get('ssid'):
            self.fill_list([nlbl(f"Disconnecting from {d['ssid']}…", 12, C['blue'])])
            return threading.Thread(target=lambda: (sources.wifi_disconnect(), self.island.emit('wifi_result', '')),
                                    daemon=True).start()
        if d['known']:
            return self._wifi_go(d, None)
        if d['auth'] == 'Open':
            return self._wifi_go(d, '')
        pw = QLineEdit()
        pw.setEchoMode(QLineEdit.Password)
        pw.setFixedSize(S(336), S(38))
        pw.setFont(nfont(13))
        pw.setPlaceholderText(f"Password for {d['ssid']}")
        qss(pw, f'QLineEdit{{background:$well;color:$text;border:1.5px solid $blue;border-radius:{S(12)}px;padding:0 {S(12)}px}}')
        pw.returnPressed.connect(lambda: self._wifi_go(d, pw.text()))
        join = QPushButton('Join')
        join.setFont(nfont(13, 600))
        join.setCursor(Qt.PointingHandCursor)
        qss(join, f'QPushButton{{background:$blue;color:#fff;border:none;border-radius:{S(12)}px;padding:{S(8)}px {S(18)}px}}')
        join.clicked.connect(lambda: self._wifi_go(d, pw.text()))
        self.fill_list([pw, nrow(None, join)])
        self.island.activateWindow()  # typing needs keyboard focus
        pw.setFocus()

    def _wifi_go(self, d, password):
        self.fill_list([nlbl(f"Joining {d['ssid']}…", 12, C['blue'])])
        threading.Thread(target=lambda: self.island.emit(
            'wifi_result', sources.wifi_connect(d['ssid'], d['auth'], password)), daemon=True).start()

    # --- volume, mic
    def set_volume(self, v):
        if self.island.vol:
            self.island.vol.SetMasterVolumeLevelScalar(v / 100, None)
            if self.island.vol.GetMute() and v:
                self.island.vol.SetMute(False, None)
            self.island.last_vol = (False, v)

    def set_mic_mute(self, muted):
        if self.island.mic:
            self.island.mic.SetMute(muted, None)
        self.refresh_mic()

    def refresh_mic(self):
        m = self.island.mic
        try:
            muted = bool(m.GetMute()) if m else False
        except Exception:
            muted = False
        self.t_mic.icon.setText(G['micoff'] if muted else G['mic'])
        self.t_mic.set(muted, 'Muted' if muted else ('Live' if m else 'No microphone'))

    # --- focus: holds back every notification (ours + Windows' banners through Do Not Disturb)
    FOCUS_TIMES = ((25, '25 minutes'), (60, '1 hour'), (120, '2 hours'), (0, 'Until I turn it off'))

    def set_focus(self, on, minutes=0):
        isl, cfg = self.island, self.island.cfg
        was, held = cfg['focus'], cfg['focus_held']
        cfg['focus'], cfg['focus_len'] = on, minutes if on else 0
        cfg['focus_until'] = time.time() + minutes * 60 if on and minutes else 0
        if on != was:
            cfg['focus_held'] = 0
            threading.Thread(target=isl.windows_dnd, args=(on,), daemon=True).start()
        save_cfg(cfg)
        self.refresh_focus()
        if was and not on:
            isl.add('focus', SmallPill(isl, G['moon'], C['purple'], 'Focus ended',
                                       f'{held} notification{"s" * (held != 1)} held back' if held else 'Nothing missed', 4))

    def toggle_settings(self, on=None):
        self.settings.setVisible(not self.settings.isVisible() if on is None else on)
        if self.settings.isVisible():
            reveal(self.settings, 160, .2)
        self.morph()

    def refresh_header(self):
        cfg, d = self.island.cfg, self.power
        if cfg['focus']:
            left, held = focus_left(cfg['focus_until']), cfg['focus_held']
            self.hbadge.code, self.hbadge.accent = G['moon'], 'purple'
            self.hsub.setText('Focus' + (f' · {held} held back' if held else ' · notifications off'))
            self.bpct.setText(left or 'On')
            self.bsub.setText('left' if left else 'until you stop it')
        else:
            pct = d['pct'] if d else None
            self.hbadge.code = G['bolt'] if d and d['charging'] else G['batt']
            self.hbadge.accent = 'green' if d and d['charging'] else 'red' if pct is not None and pct <= 20 else 'blue'
            self.hsub.setText(('Charging' if d['charging'] else 'On battery') if d else 'Power')
            self.bpct.setText(f'{pct}%' if pct is not None else '')
            self.bsub.setText('Battery')
        self.hbadge.update()

    def refresh_focus(self):
        cfg = self.island.cfg
        on, held = cfg['focus'], cfg['focus_held']
        left = focus_left(cfg['focus_until']) if on else ''
        sub = ' · '.join(x for x in (f'{left} left' if left else 'On', f'{held} held' if held else '') if x) if on else 'Off'
        self.t_focus.set(on, sub)
        self.refresh_header()
        if (on, left) != getattr(self, '_focus_shown', None):  # the chip changes width: re-measure the notch
            self._focus_shown = (on, left)
            self.s_focus.setVisible(on)
            self.s_focus_t.setText(left)
            self.s_focus_t.setVisible(bool(left))
            self.morph()

    # --- state
    def on_radios(self, s):
        self.state = s
        self.s_bt.setVisible(s['bt'])
        self.t_bt.set(s['bt'], s['bt_dev'] or ('On' if s['bt'] else 'Off'))
        self.t_bt.setVisible(s['has_bt'])
        self.t_wifi.setVisible(s['has_wifi'])
        self.paint_net()

    NET_TEXT = {'vpn': 'VPN', 'vpn_blocked': 'VPN not passing', 'online': '', 'intranet': 'National net only',
                'offline': 'No internet'}
    NET_TIP = {'vpn': 'Internet via VPN ({})', 'vpn_blocked': "VPN {} is up but filtered sites don't open",
               'online': 'Internet connected', 'intranet': 'Only the national network (no global internet)',
               'offline': 'No internet'}

    def on_net(self, d):
        self.net = d
        self.paint_net()

    def paint_net(self):
        """Wi-Fi glyph: white = internet, red = none, orange = only the national network.
        A VPN shield replaces it while a tunnel carries traffic (orange when filtered sites still fail)."""
        s, st = self.state, self.net.get('state')
        sig = s.get('signal', 0)
        if s['ssid']:
            code = G['wifi'] if sig > 75 or not sig else G['wifi3'] if sig > 50 else G['wifi2'] if sig > 25 else G['wifi1']
        else:  # no Wi-Fi: internet must be coming over a cable
            code = G['eth'] if st in ('online', 'vpn', 'vpn_blocked', 'intranet') else G['wifi1']
        self.s_wifi.setText(code)
        recolor(self.s_wifi, C[{'offline': 'red', 'intranet': 'orange', None: 'text' if s['ssid'] else 'faint'}.get(st, 'text')])
        vpn = st in ('vpn', 'vpn_blocked')
        self.s_vpn.set_color('orange' if st == 'vpn_blocked' else 'text')
        self.s_vpn.setVisible(vpn)
        self.s_wifi.setVisible(not vpn)
        tip = self.NET_TIP.get(st, '').format(self.net.get('tunnel'))
        self.s_wifi.setToolTip(tip)
        self.s_vpn.setToolTip(tip)
        extra, sub = self.NET_TEXT.get(st, ''), s['ssid'] or ('Not connected' if s['wifi'] else 'Off')
        self.t_wifi.set(s['wifi'], f'{sub} · {extra}' if extra and s['wifi'] else sub)

    def on_power(self, d):
        self.power = d
        self.pct.setText(f"{d['pct']}%")
        self.batt.set(d['pct'], d['charging'])
        self.pct.show()
        self.batt.show()
        self.refresh_header()

    def on_volume(self, muted, level):
        self.s_vol.setVisible(muted)
        self.vol.set_value(0 if muted else level)
        self.vol.set_icon(G['mute'] if muted or not level else G['vol1'] if level < 40 else G['vol'])

    def tick(self):
        now = datetime.datetime.now()
        self.clock.setText(now.strftime('%H:%M'))
        self.big.setText(now.strftime('%H:%M'))
        cfg = self.island.cfg
        if cfg['focus'] and cfg['focus_until']:
            self.set_focus(False) if time.time() >= cfg['focus_until'] else self.refresh_focus()
        return True


# ---------------------------------------------------------------- stacked pills
class NotifyPill(Pill):
    min_w = 300

    def __init__(self, island, d, ttl):
        super().__init__(island, ttl)
        self.lay.setContentsMargins(12, 10, 18, 10)
        icon, pix = QLabel(), QPixmap()
        icon.setPixmap(rounded(pix, 36, 9) if d.get('icon') and pix.loadFromData(d['icon'])
                       else avatar(d['app'] or d['title'], 36))
        icon.setFixedSize(36, 36)
        app, when = lbl('', 11, C['sub']), lbl('now', 11, C['faint'])
        title, body = lbl('', 14, C['text'], 600), lbl('', 13, C['text'])
        elide(app, d['app'] or 'Notification', 220)
        elide(title, d['title'], 300)
        text = ' '.join(d['body'].split())
        wrap(body, text[:240] + ('…' if len(text) > 240 else ''), 300)
        body.setVisible(bool(text))
        self.x = btn(G['close'], self.dismiss, 9, 'sub', 'Close')
        self.x.setFixedSize(18, 18)
        if any('؀' <= ch <= 'ۿ' for ch in d['title'] + d['body']):  # Persian/Arabic: the whole card mirrors
            self.setLayoutDirection(Qt.RightToLeft)
            self.lay.setContentsMargins(18, 10, 12, 10)
        self.lay.addWidget(row(icon, col(row(app, None, when, self.x, spacing=6), title, body, spacing=1), spacing=12))

    def mousePressEvent(self, e):  # clicking anywhere on the card also dismisses
        self.dismiss()


class Bars(QWidget):
    """Equalizer that moves while music plays."""
    def __init__(self):
        super().__init__()
        self.setFixedSize(22, 16)
        self.color, self.h, self.playing, self.t = QColor(C['green']), [.3, .6, .4, .8], False, 0.0
        QTimer(self, interval=60, timeout=self.step).start()

    def step(self):
        import math
        if not self.isVisible() or (not self.playing and self.h[0] == .18):  # hidden or already flat: no repaint
            return
        self.t += .18
        self.h = [(.55 + .45 * math.sin(self.t * (1.3 + i * .37) + i)) if self.playing else .18 for i in range(4)]
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(self.color)
        for i, v in enumerate(self.h):
            hh = max(3, 16 * v)
            p.drawRoundedRect(QRectF(i * 6, 8 - hh / 2, 3.5, hh), 1.75, 1.75)


class Progress(QWidget):
    def __init__(self, height=5):
        super().__init__()
        self.setFixedHeight(height)
        self.v, self.color = 0.0, QColor(C['text'])

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        h = self.height()
        p.setBrush(QColor(C['well2']))
        p.drawRoundedRect(QRectF(0, 0, self.width(), h), h / 2, h / 2)
        p.setBrush(self.color)
        p.drawRoundedRect(QRectF(0, 0, max(h, self.width() * self.v), h), h / 2, h / 2)


class MediaPill(Pill):
    min_w = 240

    def __init__(self, island):
        super().__init__(island)
        self.thumb_s, self.title_s, self.bars_s = QLabel(), lbl('', 12, C['text'], 600), Bars()
        self.compact = row(self.thumb_s, self.title_s, None, self.bars_s, spacing=10)
        self.thumb, self.title, self.artist, self.bars = QLabel(), lbl('', 15, C['text'], 600), lbl('', 13, C['sub']), Bars()
        self.pos, self.dur, self.prog = lbl('', 11, C['sub'], 500, True), lbl('', 11, C['sub'], 500, True), Progress()
        self.prog.setFixedWidth(230)
        self.b_toggle = btn(G['pause'], lambda: island.media.control('toggle'), 22)
        self.full = col(row(self.thumb, col(self.title, self.artist), None, self.bars, spacing=12),
                        row(self.pos, self.prog, self.dur, spacing=10),
                        row(None, btn(G['prev'], lambda: island.media.control('prev'), 18), self.b_toggle,
                            btn(G['next'], lambda: island.media.control('next'), 18), None, spacing=26), spacing=10)
        self.full.hide()
        self.lay.addWidget(self.compact)
        self.lay.addWidget(self.full)
        self.key = None

    def on_hover(self):
        self.full.setVisible(self.hovered)
        self.compact.setVisible(not self.hovered)
        reveal(self.full if self.hovered else self.compact, 180)
        self.lay.setContentsMargins(*((16, 14, 16, 10) if self.hovered else (10, 8, 14, 8)))
        self.morph()

    def update_state(self, d):
        key = (d['title'], d['artist'])
        if key != self.key:
            self.key = key
            pix = QPixmap()
            if not (d['thumb'] and pix.loadFromData(d['thumb'])):
                pix = avatar(d['title'] or '?', 60)
            self.thumb_s.setPixmap(rounded(pix, 22, 6))
            self.thumb.setPixmap(rounded(pix, 56, 13))
            c = QColor(pix.toImage().scaled(1, 1, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).pixel(0, 0))
            h, s, v, _ = c.getHsv()
            self.bars_s.color = self.bars.color = self.prog.color = (
                QColor.fromHsv(h, max(s, 110), max(v, 210)) if s > 40 else QColor(C['text']))
            elide(self.title_s, d['title'], 190)
            elide(self.title, d['title'], 210)
            elide(self.artist, d['artist'], 210)
            self.morph()
        self.bars_s.playing = self.bars.playing = d['playing']
        self.b_toggle.setText(G['pause' if d['playing'] else 'play'])
        has_t = d['dur'] > 0
        self.prog.v = d['pos'] / d['dur'] if has_t else 0
        self.pos.setText(mmss(d['pos']) if has_t else '')
        self.dur.setText('-' + mmss(d['dur'] - d['pos']) if has_t else '')
        self.prog.setVisible(has_t)
        self.prog.update()
        if d['playing']:
            self.expires = None
        elif self.expires is None:
            self.expires = time.time() + 20  # paused music lingers, then goes


def tool_text(d):
    t, i = d.get('tool_name', ''), d.get('tool_input') or {}
    arg = (os.path.basename(i['file_path']) if i.get('file_path') else
           i.get('description') or i.get('pattern') or i.get('command') or i.get('url') or i.get('query') or '')
    return f'{t}  {str(arg).splitlines()[0] if arg else ""}'.strip()


class ClaudePill(Pill):
    SPIN = '·✢✳✶✻✽✻✶✳✢'
    min_w = 280

    def __init__(self, island):
        super().__init__(island)
        self.lay.setContentsMargins(14, 9, 18, 9)
        self.spin = lbl('✻', 20, C['claude'], 600)
        self.spin.setFixedWidth(24)
        self.spin.setAlignment(Qt.AlignCenter)
        self.project, self.status = lbl('', 13, C['text'], 600), lbl('', 12, C['sub'])
        self.chip = lbl('Claude Code', 11, C['faint'])
        self.msg = lbl('', 13, C['text'])
        self.msg.hide()
        self.lay.addWidget(row(self.spin, col(row(self.project, None, self.chip), self.status, spacing=1), spacing=10))
        self.lay.addWidget(self.msg)
        self.state, self.i, self.last, self.show_msg_until = 'working', 0, time.time(), 0
        self.color, self.name = 'claude', 'Claude'
        QTimer(self, interval=120, timeout=self.animate).start()

    def animate(self):
        if self.state == 'working':
            self.i += 1
            self.spin.setText(self.SPIN[self.i % len(self.SPIN)])

    def update_state(self, d):
        ev = d.get('hook_event_name')
        self.last = time.time()
        if d.get('agent') == 'codex' and self.name != 'Codex':
            self.color, self.name = 'codex', 'Codex'
            self.chip.setText('Codex')
            recolor(self.spin, C['codex'])
        elide(self.project, os.path.basename((d.get('cwd') or '').rstrip('\\/')) or self.name, 200)
        msg = ''
        if ev in ('UserPromptSubmit', 'PreToolUse'):
            self.state, self.border, self.expires = 'working', None, None
            recolor(self.spin, C[self.color])
            text = tool_text(d) if ev == 'PreToolUse' else 'Thinking about: ' + (d.get('prompt') or '').strip()
            elide(self.status, ' '.join(text.split()), 300)
        elif ev == 'Notification':
            self.state, self.border, self.expires = 'attention', C['orange'], None
            self.spin.setText('!')
            recolor(self.spin, C['orange'])
            elide(self.status, 'Waiting for you', 300)
            msg = d.get('message', '')
        elif ev == 'Stop':
            stopped = d.get('interrupted')
            self.state, self.border, self.expires = 'done', None, time.time() + (6 if stopped else 14)
            self.spin.setText('■' if stopped else '✓')
            recolor(self.spin, 'sub' if stopped else 'green')
            elide(self.status, 'Stopped by you' if stopped else 'Finished', 300)
            msg = (d.get('last_assistant_message') or '').strip()
        elif ev == 'SessionEnd':
            self.expires = 0
        if msg:
            msg = ' '.join(msg.split())
            wrap(self.msg, msg[:420] + ('…' if len(msg) > 420 else ''), 360)
            self.show_msg_until = time.time() + 14
        self.msg.setVisible(bool(msg))
        self.update()
        self.morph()

    def on_hover(self):
        if self.msg.text():
            self.msg.setVisible(self.hovered or time.time() < self.show_msg_until)
            self.morph()

    def tick(self):
        if self.msg.isVisible() and not self.hovered and time.time() > self.show_msg_until:
            self.msg.hide()
            self.morph()
        quiet = time.time() - self.last
        if self.state == 'working' and quiet > 120:
            # nothing for 2 min: a closed terminal or a long command; stop spinning rather than fake progress
            self.state = 'idle'
            self.spin.setText('✻')
            recolor(self.spin, 'faint')
            elide(self.status, 'Idle', 300)
        if self.state == 'idle' and quiet > 1200:
            return False
        return super().tick()


class RecPill(Pill):
    def __init__(self, island, label):
        super().__init__(island)
        self.start = time.time()
        self.dot, self.time = lbl('●', 12, C['red']), lbl('0:00', 14, C['red'], 600, True)
        self.lay.addWidget(row(self.dot, lbl(label, 13, C['text'], 600), None, self.time, spacing=10))

    def tick(self):
        t = time.time() - self.start
        self.time.setText(mmss(t))
        recolor(self.dot, C['red'] if int(t) % 2 == 0 else '#5a1a17')
        return super().tick()


class SmallPill(Pill):
    """Icon, label, value: for short confirmations (device connected, battery, layout...)."""
    def __init__(self, island, code, color, title, right, ttl=3.0):
        super().__init__(island, ttl)
        icon = glyph(code, 14, color) if code > '\ue000' else lbl(code, 13, color)
        self.right = lbl(right, 13, color, 600)
        self.lay.addWidget(row(icon, lbl(title, 13, C['text'], 600), None, self.right, spacing=10))


class ChargeBar(QWidget):
    """Big battery that fills up to the charge level with a green sweep and a pulsing bolt (charger plugged in)."""
    def __init__(self, pct):
        super().__init__()
        self.setFixedSize(46, 22)
        self.pct, self.v, self.glow = pct, 0.0, 0.0
        self.fill = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=900, easingCurve=QEasingCurve.OutCubic)
        self.fill.valueChanged.connect(lambda v: (setattr(self, 'v', v), self.update()))
        self.pulse = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=1200, loopCount=2)
        self.pulse.valueChanged.connect(lambda v: (setattr(self, 'glow', math.sin(v * math.pi)), self.update()))
        QTimer.singleShot(150, self.fill.start)
        self.fill.finished.connect(self.pulse.start)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        green = QColor(C['green'])
        p.setPen(QPen(QColor(C['sub']), 1.4))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(.7, .7, 41, 20.6), 6, 6)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C['sub']))
        p.drawRoundedRect(QRectF(43, 7, 3, 8), 1.5, 1.5)
        p.setBrush(green)
        p.drawRoundedRect(QRectF(3, 3, 36 * max(self.pct, 6) / 100 * self.v, 16), 4, 4)
        bolt = QColor(C['text'])
        bolt.setAlphaF(.75 + .25 * self.glow)
        p.setPen(QPen(QColor(C['bg']), 1.2))
        p.setBrush(bolt)
        s = 1 + .12 * self.glow  # bolt "breathes" once the level is reached
        p.translate(21, 11)
        p.scale(s, s)
        p.drawPolygon([QPointF(1.5, -9), QPointF(-5, 1.2), QPointF(-.6, 1.2), QPointF(-1.8, 9),
                       QPointF(5, -1.6), QPointF(.6, -1.6)])


class ChargePill(Pill):
    """Charger plugged in: battery fills to the level, then the bolt pulses; percentage counts up alongside."""
    def __init__(self, island, pct):
        super().__init__(island, 3.5)
        self.bar, self.num = ChargeBar(pct), lbl('0%', 15, C['green'], 600, True)
        self.num.setFixedWidth(46)
        self.num.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.bar.fill.valueChanged.connect(lambda v: self.num.setText(f'{round(pct * v)}%'))
        self.lay.setContentsMargins(12, 8, 16, 8)
        self.lay.addWidget(row(self.bar, lbl('Charging', 13, C['text'], 600), None, self.num, spacing=12))


class LevelPill(Pill):
    """Volume change: icon + bar + number."""
    def __init__(self, island):
        super().__init__(island, 1.6)
        self.icon, self.bar, self.num = glyph(G['vol'], 15), Progress(6), lbl('', 13, C['text'], 600, True)
        self.bar.setFixedWidth(150)
        self.num.setFixedWidth(30)
        self.num.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lay.addWidget(row(self.icon, self.bar, self.num, spacing=12))

    def set(self, muted, v):
        self.icon.setText(G['mute'] if muted or not v else G['vol1'] if v < 40 else G['vol'])
        self.bar.v = 0 if muted else v / 100
        self.bar.update()
        self.num.setText('0' if muted else str(v))
        self.expires = time.time() + 1.6


# ---------------------------------------------------------------- window
class Island(QWidget):
    bridge = Signal(str, object)
    SHADOW = 18

    def __init__(self, cfg):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.NoDropShadowWindowHint)
        self.cfg, self.pills, self.hold = cfg, {}, 0
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAcceptDrops(True)  # drop an exe / shortcut on the island to pin it
        self.v = QVBoxLayout(self)
        self.v.setContentsMargins(self.SHADOW, 0, self.SHADOW, self.SHADOW + 4)
        self.v.setSpacing(10)
        self.light = None
        self.apply_theme()
        self.v.setSizeConstraint(QVBoxLayout.SetFixedSize)
        self.vol = self.mic = None  # filled by init_audio once the notch is on screen (comtypes is slow cold)
        self.last_vol = None
        self.bridge.connect(self.handle)
        self.media = self.radios = None
        self.main = MainPill(self)
        self.add('main', self.main)
        QTimer(self, interval=1000, timeout=self.tick).start()
        QTimer(self, interval=150, timeout=self.poll_volume).start()
        # re-pin the moment any window comes forward/restores (the 1 s tick alone left visible gaps under other apps)
        self._pin_cb = ctypes.WINFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_long,
                                          ctypes.c_long, ctypes.c_uint, ctypes.c_uint)(
            lambda *a: self.pin(again=True))
        for ev in (0x0003, 0x0017):  # EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_MINIMIZEEND
            ctypes.windll.user32.SetWinEventHook(ev, ev, None, self._pin_cb, 0, 0, 0)  # OUTOFCONTEXT

    def init_audio(self):
        try:
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
            from comtypes import CLSCTX_ALL
            self.vol = AudioUtilities.GetSpeakers().EndpointVolume
            m = AudioUtilities.GetMicrophone()
            if m:
                # QueryInterface AddRefs; a ctypes.cast here would be released twice and crash on GC
                self.mic = m.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None).QueryInterface(IAudioEndpointVolume)
        except Exception:
            log.exception('audio endpoints')

    def windows_dnd(self, on):
        """Worker thread. Focus on: Windows Do Not Disturb on, remembering what it was (only the first time, so a restart
        mid-Focus doesn't record our own setting). Focus off: put that back."""
        if on:
            prev = sources.quiet_profile(sources.QUIET_ON)
            if prev and not self.cfg['focus_prev']:
                self.emit('focus_prev', prev)
        else:
            sources.quiet_profile(self.cfg['focus_prev'] or sources.QUIET_OFF)
            self.emit('focus_prev', '')

    def pin(self, again=False):
        if self.hold:  # a pin menu / file picker is open: stay below it
            return
        if again:  # the new foreground window may make itself topmost a moment after activating
            QTimer.singleShot(150, self.pin)
        # later topmost windows (Task Manager, PiP, flyouts) land above us. HWND_TOPMOST alone is a no-op for a window
        # that is already topmost (verified), so keep the flag with TOPMOST, then HWND_TOP raises us within that band
        h = int(self.winId())
        for after in (-1, 0):  # HWND_TOPMOST, HWND_TOP
            ctypes.windll.user32.SetWindowPos(h, after, 0, 0, 0, 0, 0x0213)  # NOSIZE|NOMOVE|NOACTIVATE|NOOWNERZORDER
        self.stack_backdrops()

    def bg_alpha(self):
        """Opacity of the pill backgrounds: 1 when solid, cfg['opacity'] % when transparent (text stays opaque)."""
        if not self.cfg.get('transparent'):
            return 1.0
        try:
            return max(20, min(95, float(self.cfg.get('opacity', 70)))) / 100
        except (TypeError, ValueError):
            return .7

    def set_glass(self, v=None, on=None):
        """Panel slider value v (20-100, 100 = solid) or the tray toggle (on); repaints every pill live."""
        if v is not None:
            v = max(20, int(v))
            self.cfg['transparent'] = v < 100
            if v < 100:
                self.cfg['opacity'] = min(95, v)
        if on is not None:
            self.cfg['transparent'] = on
        self.sync_backdrops()
        self.main.glass.set_value(round(self.bg_alpha() * 100))
        for p in self.pills.values():
            p.update()
        self.update()

    def emit(self, kind, data):  # any thread
        self.bridge.emit(kind, data)

    # --- pinned apps (cfg['pins'] is reassigned, never mutated: DEFAULTS shares the list)
    def pin_add(self, path):
        path = os.path.normpath(path)
        if os.path.normcase(path) not in {os.path.normcase(p) for p in self.cfg['pins']}:
            self.cfg['pins'] = self.cfg['pins'] + [path]
            save_cfg(self.cfg)
        self.main.build_dock()

    def unpin(self, path):
        self.cfg['pins'] = [p for p in self.cfg['pins'] if p != path]
        save_cfg(self.cfg)
        self.main.build_dock()

    def dragEnterEvent(self, e):
        if any(u.isLocalFile() for u in e.mimeData().urls()):
            e.acceptProposedAction()
            self.main.open_panel()  # show the dock the app will land in

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            if u.isLocalFile():
                self.pin_add(u.toLocalFile())
        e.acceptProposedAction()

    def rescale(self):
        """New notch size, live: every notch widget sizes itself at build time, so build a new notch, give it the
        state the old one showed, and let it spring from the old size to the new one."""
        global NS
        NS = max(.7, min(1.6, float(self.cfg['scale'])))
        old, new = self.main, MainPill(self)
        if 'bt_dev' in old.state:
            new.on_radios(old.state)
        if old.net:
            new.on_net(old.net)
        if old.power:
            new.on_power(old.power)
        if old.priv:
            new.dots.set(*old.priv)
        if self.last_vol:
            new.on_volume(*self.last_vol)
        new.setVisible(old.isVisible())
        new.fx.setOpacity(1)
        new.setFixedSize(old.size())
        self.main = new
        self.pills = {'main': new, **{k: p for k, p in self.pills.items() if k != 'main'}}
        self.v.insertWidget(0, new, 0, Qt.AlignHCenter)
        self.v.removeWidget(old)
        old.outside.stop()
        self.drop(old)
        if old.open:
            new.open_panel()
        else:
            new.morph()

    def relayout(self):
        # adjustSize settles the layout; pill geometry below is current for sync_backdrops
        self.adjustSize()
        g = (self.screen() or QApplication.primaryScreen()).geometry()
        self.move(g.x() + (g.width() - self.width()) // 2, g.y())  # notch sits on the very top edge
        self.update()
        self.sync_backdrops()

    def drop(self, pill):
        pill.setParent(None)
        if pill.back:  # a top-level window of its own: deleting the pill wouldn't take it along
            pill.back.deleteLater()
            pill.back = None
        pill.deleteLater()

    def sync_backdrops(self):
        """Real blur: a Backdrop under every visible, see-through pill, following its outline while it morphs.
        None when solid (nothing would show through), for the edge strip, or while a card fades in/out."""
        glass = self.isVisible() and self.bg_alpha() < .99 and Backdrop.supported is not False
        top = self.pos()
        for pill in self.pills.values():
            if not (glass and pill.isVisible() and not pill.edge and not pill.leaving and pill.fx.opacity() > .5):
                if pill.back and pill.back.isVisible():
                    pill.back.off()
                continue
            if pill.back is None:
                pill.back = Backdrop()
                if not Backdrop.supported:
                    continue
            g = pill.geometry().translated(top)
            dx, dy = blur_inset(pill.radius())
            if pill is self.main:  # body sits between the ears; the top runs off the screen so its corners never show
                dx += pill.EAR
                g = g.adjusted(dx, -S(14), -dx, -dy)
            else:
                g = g.adjusted(dx, dy, -dx, -dy)
            pill.back.place(g)
        self.stack_backdrops()

    def stack_backdrops(self):
        """Each blur window directly under the island (and so above everything else)."""
        h = int(self.winId())
        for p in self.pills.values():
            if p.back and p.back.isVisible():
                ctypes.windll.user32.SetWindowPos(p.back.hwnd, h, 0, 0, 0, 0, 0x0213)

    def apply_theme(self):
        """Follow Windows' light/dark mode (or the forced one from config); re-render every themed widget."""
        mode = self.cfg.get('theme', 'auto')
        light = system_light() if mode == 'auto' else mode == 'light'
        if light == self.light:
            return
        self.light = light
        C.update(LIGHT if light else DARK)
        app = QApplication.instance()
        app.setStyleSheet(Template('QToolTip{background:$well;color:$text;border:1px solid $well2;'
                                   'padding:4px 8px;border-radius:8px}').substitute(C))
        for w in app.allWidgets():
            t = w.property('qss')
            if t:
                w.setStyleSheet(Template(t).safe_substitute(C))
            w.update()
        self.update()

    def paintEvent(self, e):
        """Soft shadow under each pill, so black pills read on dark wallpapers and windows."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        shown = [q for q in self.pills.values() if q.isVisible() and not q.edge]  # no shadow under the strip
        for pill in shown:
            r, op = pill.body(), pill.fx.opacity()
            notch = pill is self.main  # the notch hangs off the screen edge: a light, short shadow is enough
            n, dy = (6, 2) if notch else (12, 5)
            for i in range(n, 0, -1):  # light theme: fainter and cooler, a grey halo on white reads as dirt
                p.setBrush(QColor(*((20, 30, 60) if self.light else (0, 0, 0)), int(((2 if self.light else 3) if notch else (2 if self.light else 6)) * op)))
                rr = r.adjusted(-i, -i + dy, i, i + dy)
                p.drawRoundedRect(rr, pill.radius() + i, pill.radius() + i)
        # then erase it under the cards: through see-through glass it would just dirty the blur
        # (a clip path built with QPainterPath.subtracted crashed Qt natively here; Clear is simpler and safe)
        p.setCompositionMode(QPainter.CompositionMode_Clear)
        for pill in shown:
            p.fillPath(pill.shape(QRectF(pill.geometry())), QColor(0, 0, 0))

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.main.close_panel()

    def add(self, key, pill):
        old = self.pills.pop(key, None)
        if old:
            self.drop(old)
        self.pills[key] = pill
        self.v.addWidget(pill, 0, Qt.AlignHCenter)
        pill.appear()
        return pill

    def remove(self, key):
        p = self.pills.pop(key, None)
        if p:
            p.leaving = True  # its blur goes first, so no blurred ghost outlives the fading card
            p.back and p.back.off()
            p.fade.setDirection(QVariantAnimation.Backward)
            p.fade.finished.connect(lambda: (self.drop(p), self.relayout()))
            p.fade.start()

    def tick(self):
        self.apply_theme()
        self.pin()
        for k, p in list(self.pills.items()):
            if not p.tick():
                self.remove(k)
        # hide the clock pill over fullscreen apps/games/presentations
        state = ctypes.c_int()
        ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
        full = state.value in (2, 3, 4)
        if self.main.isVisible() == full:
            self.main.setVisible(not full)
            self.relayout()
        if self.main.open:
            self.main.refresh_mic()

    def poll_volume(self):
        if not self.vol:
            return
        try:
            now = (bool(self.vol.GetMute()), round(self.vol.GetMasterVolumeLevelScalar() * 100))
        except Exception:
            return
        if now != self.last_vol:
            if self.last_vol is not None and not self.main.vol.drag:  # changed by keys or another app
                p = self.pills.get('level') or self.add('level', LevelPill(self))
                p.set(*now)
            self.last_vol = now
            self.main.on_volume(*now)

    def notify(self, d):
        if self.cfg['focus']:
            self.cfg['focus_held'] += 1
            return self.main.refresh_focus()
        notes = [k for k in self.pills if k.startswith('n:')]
        for k in notes[:max(0, len(notes) - self.cfg['notify_max'] + 1)]:
            self.remove(k)
        self.add(f'n:{time.time()}', NotifyPill(self, d, self.cfg['notify_seconds']))

    def handle(self, kind, d):
        try:
            self._handle(kind, d)
        except Exception:
            log.exception('event %s', kind)

    def _handle(self, kind, d):
        if kind == 'notify':
            self.notify(d)
        elif kind == 'focus_prev':
            self.cfg['focus_prev'] = d
            save_cfg(self.cfg)
        elif kind == 'telegram_hint':
            self.notify({'app': 'dynamic', 'icon': b'', 'title': "Telegram isn't sending Windows notifications",
                         'body': 'In Telegram open Settings > Notifications and turn on "Use Windows notifications". '
                                 'Messages will then show here.'})
        elif kind == 'show':
            self.main.open_panel()
        elif kind == 'media':
            p = self.pills.get('media')
            if d is None:
                if p:
                    self.remove('media')
            elif p or d['playing']:
                (p or self.add('media', MediaPill(self))).update_state(d)
        elif kind == 'claude':
            key = 'claude:' + str(d.get('session_id'))
            if d.get('hook_event_name') == 'SessionEnd' and key not in self.pills:
                return
            (self.pills.get(key) or self.add(key, ClaudePill(self))).update_state(d)
        elif kind == 'claude_live':  # set of session ids whose Claude Code process is still running
            for k, p in list(self.pills.items()):
                if k.startswith('claude:') and not k.startswith('claude:codex-') and k[7:] not in d \
                        and time.time() - p.last > 10:
                    self.remove(k)  # terminal closed: no SessionEnd ever arrives without hooks
        elif kind == 'codex_live':  # False = no codex process left at all
            for k, p in list(self.pills.items()):
                if k.startswith('claude:codex-') and not d and time.time() - p.last > 10:
                    self.remove(k)
        elif kind == 'net':
            old = self.main.net.get('state')
            self.main.on_net(d)
            new = d['state']
            if old and new != old:  # say so only on a change, not at startup
                pill = {'offline': (G['wifi'], 'red', 'Internet', 'Disconnected'),
                        'intranet': (G['globe'], 'orange', 'Internet', 'National network only'),
                        'vpn': (G['shield'], 'green', 'VPN', 'Connected'),
                        'vpn_blocked': (G['shield'], 'orange', 'VPN', "Filtered sites don't open"),
                        'online': (G['shield'], 'sub', 'VPN', 'Disconnected') if old in ('vpn', 'vpn_blocked')
                        else (G['wifi'], 'green', 'Internet', 'Connected')}[new]
                self.add('net', SmallPill(self, pill[0], C[pill[1]], pill[2], pill[3], 4))
        elif kind == 'radios':
            self.main.on_radios(d)
        elif kind == 'radio_error':
            self.add('raderr', SmallPill(self, G['warn'], C['red'], 'Bluetooth' if d == 'bt' else 'Wi-Fi',
                                         'Windows blocked the change', 4))
        elif kind == 'bt_on':
            self.main.open_panel('bt', hold=12000)
        elif kind == 'bt_conn':
            self.add(f'bt{d["addr"]}', SmallPill(self, G['head'] if d['audio'] else G['bt'],
                                                 C['blue'] if d['connected'] else C['sub'], d['name'],
                                                 'Connected' if d['connected'] else 'Disconnected'))
        elif kind == 'list':
            self.main.on_list(*d)
        elif kind == 'bt_result':
            dev, ok = d
            if not ok:
                self.add('bterr', SmallPill(self, G['bt'], C['red'], dev['name'], 'Not reachable. Is it on?', 5))
            self.main.show_list('bt', refresh=True)
        elif kind == 'wifi_result':
            if d:
                ok = 'success' in d.lower()
                self.add('wifires', SmallPill(self, G['wifi'], C['green'] if ok else C['red'], 'Wi-Fi',
                                              'Joining…' if ok else "Couldn't join", 4))
            self.main.show_list('wifi', refresh=True) if self.main.open else None
        elif kind == 'brightness':
            self.main.bri.setVisible(d is not None)
            if d is not None:
                self.main.bri.set_value(d)
            self.main.morph()
        elif kind == 'power':
            self.main.on_power(d)
        elif kind == 'privacy':
            self.main.priv = (d['mic'], d['cam'])
            self.main.dots.set(*self.main.priv)
            self.main.morph()
        elif kind == 'kbd':
            names = {'fa': 'Persian', 'en': 'English', 'ar': 'Arabic'}
            self.add('kbd', SmallPill(self, G['kbd'], C['text'], names.get(d, d), d.upper(), 1.2))
        elif kind == 'caps':
            self.add('caps', SmallPill(self, G['caps'], C['text'] if d else C['sub'], 'Caps Lock', 'On' if d else 'Off', 1.2))
        elif kind == 'rec':
            key = 'rec:' + d['label']
            if d['on']:
                self.add(key, RecPill(self, d['label']))
            elif key in self.pills:
                took = mmss(time.time() - self.pills[key].start)
                self.remove(key)
                self.add(key + 'done', SmallPill(self, '●', C['sub'], d['label'], f'Saved, {took}', 4))
        elif kind == 'battery':
            if d.get('low'):
                self.add('batt', SmallPill(self, G['batt'], C['red'], 'Low battery', f"{d['pct']}%", 8))
            elif d['charging']:
                self.add('batt', ChargePill(self, d['pct']))
            else:
                self.add('batt', SmallPill(self, G['bolt'] if d['charging'] else G['batt'],
                                           C['green'] if d['charging'] else C['text'],
                                           'Charging' if d['charging'] else 'On battery', f"{d['pct']}%"))


# ---------------------------------------------------------------- autostart (logon task, no startup delay)
TASK = 'dynamic'
RUN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'


def launch_cmd():
    if getattr(sys, 'frozen', False):
        return sys.executable, ''
    return sys.executable.replace('python.exe', 'pythonw.exe'), f'"{os.path.abspath(__file__)}"'


def _schtasks(*a):
    return subprocess.run(['schtasks', *a], capture_output=True, creationflags=0x08000000).returncode == 0


def autostart(on=None):
    """A logon scheduled task starts before the Run-key queue (which Windows delays ~10 s) and,
    unlike the defaults, keeps running on battery and never times out."""
    if on is True:
        exe, args = launch_cmd()
        user = f"{os.environ.get('USERDOMAIN')}\\{os.environ.get('USERNAME')}"
        from xml.sax.saxutils import escape
        xml = f'''<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
<Triggers><LogonTrigger><Enabled>true</Enabled><UserId>{escape(user)}</UserId></LogonTrigger></Triggers>
<Principals><Principal id="Author"><UserId>{escape(user)}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
<Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy><DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
<StopIfGoingOnBatteries>false</StopIfGoingOnBatteries><ExecutionTimeLimit>PT0S</ExecutionTimeLimit><Priority>4</Priority>
<RestartOnFailure><Interval>PT1M</Interval><Count>3</Count></RestartOnFailure></Settings>
<Actions Context="Author"><Exec><Command>{escape(exe)}</Command><Arguments>{escape(args)}</Arguments></Exec></Actions>
</Task>'''
        path = os.path.join(APP_DIR, 'task.xml')
        with open(path, 'w', encoding='utf-16') as f:
            f.write(xml)
        ok = _schtasks('/Create', '/TN', TASK, '/XML', path, '/F')
        os.remove(path)
        log.info('autostart task created: %s', ok)
        if not ok:  # fall back to the Run key
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.SetValueEx(k, TASK, 0, winreg.REG_SZ, f'"{exe}" {args}'.strip())
    elif on is False:
        _schtasks('/Delete', '/TN', TASK, '/F')
    if on is not None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                if on is False or _schtasks('/Query', '/TN', TASK):
                    winreg.DeleteValue(k, TASK)
        except OSError:
            pass
    if _schtasks('/Query', '/TN', TASK):
        return True
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return bool(winreg.QueryValueEx(k, TASK)[0])
    except OSError:
        return False


# ---------------------------------------------------------------- tray, demo, main
def demo(island):
    cwd = r'C:\projects\demo-app'
    steps = [
        (0, 'claude', {'session_id': 'demo', 'hook_event_name': 'UserPromptSubmit', 'cwd': cwd, 'prompt': 'redesign the island'}),
        (700, 'claude', {'session_id': 'demo', 'hook_event_name': 'PreToolUse', 'cwd': cwd, 'tool_name': 'Edit', 'tool_input': {'file_path': r'D:\x\island.py'}}),
        (1300, 'notify', {'app': 'Telegram', 'icon': b'', 'title': 'Alex Morgan', 'body': 'Lunch at 1?'}),
        (1900, 'media', {'app': 'Spotify', 'title': 'Glow', 'artist': 'Echo', 'playing': True, 'pos': 80, 'dur': 215, 'thumb': b''}),
        (2400, 'rec', {'label': 'Recordly', 'on': True}),
        (2600, 'privacy', {'mic': ['Discord'], 'cam': []}),
        (3000, 'claude', {'session_id': 'demo2', 'hook_event_name': 'Notification', 'cwd': r'C:\projects\api', 'message': 'Claude needs your permission to use Bash'}),
    ]
    for ms, kind, d in steps:
        QTimer.singleShot(ms, lambda k=kind, d=d: island.emit(k, d))


def app_icon():
    pix = QPixmap(256, 256)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor('#000'))
    p.setPen(QPen(QColor('#3a3a3c'), 6))
    p.drawRoundedRect(QRectF(14, 78, 228, 100), 50, 50)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(C['green']))
    p.drawEllipse(QPointF(186, 128), 18, 18)
    p.setBrush(QColor(C['text']))
    p.drawRoundedRect(QRectF(56, 116, 80, 24), 12, 12)
    p.end()
    return pix


def selftest():
    assert focus_left(0, 100) == '' and focus_left(100 + 25 * 60, 100) == '25m' and focus_left(100 + 90 * 60, 100) == '1h30'
    assert focus_left(100 + 30, 100) == '1m'  # the last minute still reads 1m, never 0m
    assert blur_inset(26) == (7, 4)  # measured on screen: 7x4 keeps the 8 px DWM corners inside a 26 px pill corner
    assert blur_inset(18)[0] <= 3 and blur_inset(6) == (2, 2)
    assert mmss(65) == '1:05' and mmss(3725) == '1:02:05'
    assert tool_text({'tool_name': 'Edit', 'tool_input': {'file_path': r'C:\a\b.py'}}) == 'Edit  b.py'
    print('selftest ok')


def setup_logging():
    os.makedirs(APP_DIR, exist_ok=True)
    h = logging.handlers.RotatingFileHandler(LOG_PATH, maxBytes=512_000, backupCount=1, encoding='utf-8')
    h.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    log.addHandler(h)
    log.setLevel(logging.INFO)


def main():
    if '--selftest' in sys.argv:
        return selftest()
    if '--icon' in sys.argv:  # build helper: write the .ico used by PyInstaller
        app = QApplication(sys.argv)
        return app_icon().save(sys.argv[sys.argv.index('--icon') + 1])
    # logon is the busiest moment of the day: outrank the other startup apps until the notch is up (reset after 20 s)
    ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x8000)  # ABOVE_NORMAL
    setup_logging()
    cfg = load_cfg()
    global NS
    try:  # notch size only; the pills below keep theirs
        NS = max(.7, min(1.6, float(cfg['scale'])))
    except (TypeError, ValueError):
        cfg['scale'] = 1.0
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(QIcon(app_icon()))
    for f in ('Vazirmatn-Regular.ttf', 'Vazirmatn-Bold.ttf'):
        QFontDatabase.addApplicationFont(os.path.join(HERE, 'assets', f))
    island = Island(cfg)
    try:
        sources.start_server(island.emit, cfg['port'])
    except OSError:  # already running: ask that instance to open its panel
        import urllib.request
        try:
            urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{cfg['port']}/show", b'{}'), timeout=1)
        except OSError:
            pass
        return
    island.show()  # the notch first (clock is live); the system sources fill it in a moment later
    island.relayout()
    app.processEvents()  # paint it now: everything below would otherwise run before the first frame
    try:
        import psutil
        up = time.time() - psutil.Process().create_time()
    except Exception:
        up = -1
    log.info('dynamic %s started (frozen=%s), visible %.2f s after launch', VERSION, getattr(sys, 'frozen', False), up)
    island.init_audio()
    if cfg['focus']:  # Focus survived a restart: make sure Windows' banners are still off
        threading.Thread(target=island.windows_dnd, args=(True,), daemon=True).start()
    island.media, island.radios = sources.start_all(island.emit, cfg)
    QTimer.singleShot(20000, lambda: ctypes.windll.kernel32.SetPriorityClass(  # startup boost over: back to normal
        ctypes.windll.kernel32.GetCurrentProcess(), 0x20))
    if getattr(sys, 'frozen', False) and not cfg['autostart_done']:
        try:  # the installer's "Start with Windows" checkbox
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\dynamic') as k:
                cfg['autostart'] = bool(winreg.QueryValueEx(k, 'autostart')[0])
        except OSError:
            pass
        if cfg['autostart']:
            autostart(True)
        cfg['autostart_done'] = True
        save_cfg(cfg)

    tray = QSystemTrayIcon(QIcon(app_icon()), app)
    menu = QMenu()
    a_auto = QAction('Start with Windows', menu, checkable=True, checked=autostart())

    def toggle_auto(on):
        autostart(on)
        cfg['autostart'] = on
        save_cfg(cfg)
    a_auto.toggled.connect(toggle_auto)
    menu.addAction('Open quick settings', island.main.open_panel)
    menu.addAction('Play demo', lambda: demo(island))
    menu.addSeparator()
    menu.addAction(a_auto)
    a_glass = QAction('Transparent', menu, checkable=True, checked=bool(cfg.get('transparent')))
    a_glass.triggered.connect(lambda on: (island.set_glass(on=on), save_cfg(cfg)))
    a_edge = QAction('Edge mode (right-click the notch)', menu, checkable=True, checked=bool(cfg.get('edge')))
    a_edge.triggered.connect(lambda on: island.main.set_edge(on))
    menu.aboutToShow.connect(lambda: (a_glass.setChecked(bool(cfg.get('transparent'))),
                                      a_edge.setChecked(bool(cfg.get('edge')))))
    menu.addAction(a_glass)
    menu.addAction(a_edge)
    themes = menu.addMenu('Appearance')
    group = QActionGroup(themes)
    for key, name in (('auto', 'Match Windows'), ('dark', 'Dark'), ('light', 'Light')):
        a = QAction(name, themes, checkable=True, checked=cfg.get('theme', 'auto') == key)
        a.triggered.connect(lambda _=0, key=key: (cfg.__setitem__('theme', key), save_cfg(cfg), island.apply_theme()))
        group.addAction(a)
        themes.addAction(a)
    pack = os.path.join(os.path.dirname(sys.executable if getattr(sys, 'frozen', False) else os.path.abspath(__file__)),
                        'FileIconPack', 'apply_icons.ps1')
    if os.path.exists(pack):  # the optional icon pack the installer offers; toggle it here later
        applied = lambda: os.path.exists(os.path.join(os.environ['LOCALAPPDATA'], 'FileIconPack', 'backup.json'))
        a_icons = QAction('File type icons', menu, checkable=True, checked=applied())

        def toggle_icons(on):
            def go():
                subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', pack]
                               + ([] if on else ['-Restore']), capture_output=True, creationflags=0x08000000)
                island.emit('notify', {'app': 'dynamic', 'icon': b'', 'title': 'File type icons',
                                       'body': 'Applied' if applied() else 'Restored to the Windows defaults'})
            threading.Thread(target=go, daemon=True).start()
        a_icons.toggled.connect(toggle_icons)
        menu.addAction(a_icons)
    menu.addAction('Edit config', lambda: os.startfile(CFG_PATH) if os.path.exists(CFG_PATH) or save_cfg(cfg) is None else None)
    menu.addAction('Open log', lambda: os.startfile(LOG_PATH))
    menu.addSeparator()
    menu.addAction(f'Quit dynamic {VERSION}', app.quit)
    tray.setContextMenu(menu)
    tray.setToolTip('dynamic')
    tray.activated.connect(lambda r: island.main.open_panel() if r == QSystemTrayIcon.Trigger else None)
    tray.show()

    if '--demo' in sys.argv:
        demo(island)
    if '--shot' in sys.argv:  # --shot <png> [ms] [--open]: grab the island for docs/tests, then quit
        i = sys.argv.index('--shot')
        ms = int(sys.argv[i + 2]) if len(sys.argv) > i + 2 and sys.argv[i + 2].isdigit() else 4500
        if '--open' in sys.argv:
            QTimer.singleShot(ms - 1800, lambda: island.main.open_panel('wifi'))
        QTimer.singleShot(ms, lambda: (island.grab().save(sys.argv[i + 1]), app.quit()))
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
