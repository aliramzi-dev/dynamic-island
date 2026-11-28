"""End-to-end UI test: drives the real Island widgets with fake system back-ends and clicks.
    python test_ui.py            -> every UI flow, screenshots into ./shots
    python test_ui.py --live-bt  -> also toggles the real Bluetooth radio on and back off
"""
import os, sys, time

from PySide6.QtCore import Qt, QPoint, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton

import island as I
import sources

SHOTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'shots')
os.makedirs(SHOTS, exist_ok=True)
results = []


def check(name, cond):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name)


def wait(ms):
    QTest.qWait(ms)


def shot(isl, name):
    isl.grab().save(os.path.join(SHOTS, name + '.png'))


class FakeVol:
    def __init__(self, level=.5):
        self.level, self.muted = level, False

    def GetMute(self): return self.muted
    def SetMute(self, m, _): self.muted = bool(m)
    def GetMasterVolumeLevelScalar(self): return self.level
    def SetMasterVolumeLevelScalar(self, v, _): self.level = v


class FakeRadios:
    """Behaves like Windows: the radio changes ~0.4 s after the request, then a state event arrives."""
    def __init__(self, isl):
        self.isl, self.s = isl, {'bt': False, 'wifi': True}

    def set(self, kind, on):
        def apply():
            self.s[kind] = on
            self.push()
        QTimer.singleShot(400, apply)

    def push(self):
        self.isl.emit('radios', {'bt': self.s['bt'], 'wifi': self.s['wifi'], 'has_bt': True, 'has_wifi': True,
                                 'bt_dev': 'AirPods Pro' if self.s['bt'] else '',
                                 'ssid': 'Home 5G' if self.s['wifi'] else '', 'signal': 90})


class FakeMedia:
    def __init__(self):
        self.calls = []

    def control(self, a):
        self.calls.append(a)


def items_of(m):
    return [b for b in m.listbox.findChildren(QPushButton) if b.size().width() == 336]


def run(live_bt=False):
    app = QApplication.instance() or QApplication(sys.argv)
    cfg = dict(I.DEFAULTS)
    I.save_cfg = lambda c: None  # never touch the real config from tests
    calls = {}
    sources.bt_devices = lambda: [{'name': 'AirPods Pro', 'addr': 1, 'connected': False, 'audio': True},
                                  {'name': 'MX Keys', 'addr': 2, 'connected': True, 'audio': False}]
    sources.bt_set = lambda addr, on: calls.setdefault('bt_set', (addr, on)) and True
    sources.wifi_networks = lambda: [{'ssid': 'Home 5G', 'auth': 'WPA2-Personal', 'signal': 90, 'known': True},
                                     {'ssid': 'Cafe', 'auth': 'WPA2-Personal', 'signal': 40, 'known': False}]
    sources.wifi_connect = lambda ssid, auth='', password=None: (
        calls.setdefault('wifi', (ssid, password)) and 'Connection request was completed successfully.')
    sources.brightness = lambda: 60
    sources.set_brightness = lambda v: calls.__setitem__('bri', v)

    isl = I.Island(cfg)
    isl.vol, isl.mic, isl.media = FakeVol(.5), FakeVol(1), FakeMedia()
    isl.mic.muted = False
    real_radios, isl.radios = None, FakeRadios(isl)
    isl.show()
    isl.relayout()
    m = isl.main
    isl.radios.push()
    isl.emit('power', {'pct': 64, 'charging': False})
    wait(700)

    # --- top pill
    check('clock shows HH:MM', len(m.clock.text()) == 5 and m.clock.text()[2] == ':')
    check('wifi status icon lit when connected', m.s_wifi.text() == I.G['wifi'])
    check('bluetooth icon hidden while off', m.s_bt.isHidden())
    check('battery percent shown', m.pct.text() == '64%')
    check('notch sits flush on the top edge', isl.y() == isl.screen().geometry().y() and m.y() == 0)
    shot(isl, '01_compact')

    # --- open panel by click
    QTest.mouseClick(m, Qt.LeftButton, pos=QPoint(20, 15))
    wait(600)
    check('panel opens on click', m.open and m.full.isVisible())
    check('brightness read on open', m.bri.v == 60)

    # --- bluetooth toggle: optimistic, then confirmed by the system
    QTest.mouseClick(m.t_bt, Qt.LeftButton, pos=QPoint(30, 30))
    wait(50)
    check('bt tile turns on instantly', m.t_bt.on and 'Turning on' in m.t_bt.sub.text())
    isl.radios.push()  # a stale "off" poll arriving mid-change must not flip it back
    wait(50)
    check('stale poll does not flip the tile', m.t_bt.on)
    wait(600)
    check('bt confirmed on', m.t_bt.on and not m.t_bt.pending and m.t_bt.sub.text().startswith('AirPods'))
    check('compact bt icon visible', not m.s_bt.isHidden())
    QTest.mouseClick(m.t_bt, Qt.LeftButton, pos=QPoint(30, 30))
    wait(700)
    check('bt confirmed off', not m.t_bt.on and m.t_bt.sub.text() == 'Off')
    QTest.mouseClick(m.t_bt, Qt.LeftButton, pos=QPoint(30, 30))
    wait(700)

    # --- wifi toggle
    QTest.mouseClick(m.t_wifi, Qt.LeftButton, pos=QPoint(30, 30))
    wait(700)
    check('wifi off shows Off', not m.t_wifi.on and m.t_wifi.sub.text() == 'Off')
    check('compact wifi icon dims', m.s_wifi.text() == I.G['wifi1'])
    QTest.mouseClick(m.t_wifi, Qt.LeftButton, pos=QPoint(30, 30))
    wait(700)
    check('wifi back on with ssid', m.t_wifi.on and m.t_wifi.sub.text() == 'Home 5G')

    # --- bluetooth list + connect
    QTest.mouseClick(m.t_bt.more, Qt.LeftButton)
    wait(900)  # the opening spring runs 640 ms
    items = items_of(m)
    check('bt list shows devices + pair button', len(items) == 3)
    check('panel grows to fit the list (no overlap)', m.size() == m.target() and
          m.t_mic.geometry().bottom() < m.listbox.geometry().top() + m.full.y())
    shot(isl, '02_bt_list')
    if items:
        QTest.mouseClick(items[0], Qt.LeftButton)
        wait(500)
    check('connect calls bt_set(addr, True)', calls.get('bt_set') == (1, True))

    # --- wifi list, unknown network asks for password
    QTest.mouseClick(m.t_wifi.more, Qt.LeftButton)
    wait(500)
    items = items_of(m)
    check('wifi list shows networks', len(items) == 2)
    if len(items) == 2:
        QTest.mouseClick(items[1], Qt.LeftButton)
        wait(300)
    pw = m.listbox.findChildren(QLineEdit)
    check('password field for secured network', len(pw) == 1)
    shot(isl, '03_wifi_password')
    if pw:
        QTest.keyClicks(pw[0], 's3cret!')
        QTest.keyClick(pw[0], Qt.Key_Return)
        wait(500)
    check('join sends ssid + password', calls.get('wifi') == ('Cafe', 's3cret!'))

    # --- sliders
    QTest.mouseClick(m.vol, Qt.LeftButton, pos=QPoint(int(m.vol.width() * .8), 15))
    wait(100)
    check('volume slider sets ~80%', abs(isl.vol.level - .8) < .03)
    QTest.mouseClick(m.bri, Qt.LeftButton, pos=QPoint(int(m.bri.width() * .3), 15))
    wait(200)
    check('brightness slider sets ~30%', abs(calls.get('bri', 0) - 30) <= 3)

    # --- mic + silent tiles
    QTest.mouseClick(m.t_mic, Qt.LeftButton, pos=QPoint(30, 30))
    wait(100)
    check('mic tile mutes microphone', isl.mic.muted and m.t_mic.sub.text() == 'Muted')
    QTest.mouseClick(m.t_mic, Qt.LeftButton, pos=QPoint(30, 30))
    wait(100)
    check('mic tile unmutes', not isl.mic.muted)
    dnd = []
    isl.windows_dnd = lambda on: dnd.append(on)  # never touch the real Do Not Disturb from tests
    QTest.mouseClick(m.t_focus, Qt.LeftButton, pos=QPoint(30, 30))
    wait(100)
    isl.emit('notify', {'app': 'Telegram', 'title': 'x', 'body': 'y', 'icon': b''})
    wait(100)
    check('focus holds notifications back', not any(k.startswith('n:') for k in isl.pills) and cfg['focus_held'] == 1)
    check('focus turns Windows DND on', dnd == [True] and not m.s_focus.isHidden() and m.t_focus.on)
    shot(isl, '04_panel')
    m.show_list('focus')
    wait(300)
    check('focus list offers 4 durations', len(items_of(m)) == 4)
    shot(isl, '20_focus_list')
    items_of(m)[0].click()
    wait(400)
    shot(isl, '21_focus_on')
    check('25 min focus sets a deadline', cfg['focus'] and 24 * 60 < cfg['focus_until'] - time.time() <= 25 * 60
          and m.s_focus_t.text() == '25m' and not m.listbox.isVisible())
    cfg['focus_until'] = time.time() - 1
    m.tick()
    wait(100)
    check('focus ends on time, restores DND, reports held', not cfg['focus'] and dnd == [True, False]
          and 'focus' in isl.pills)

    # --- close with Esc
    QTest.keyClick(isl, Qt.Key_Escape)
    wait(600)
    check('Esc closes panel', not m.open and m.compact.isVisible())

    # --- stacked pills: always below the top pill, newest last, max 3 notifications
    for i in range(5):
        isl.emit('notify', {'app': 'Telegram', 'title': f'Message {i}', 'body': 'Lunch at 1?', 'icon': b''})
    wait(500)
    check('notifications capped at 3', len([k for k in isl.pills if k.startswith('n:')]) == 3)
    first = next(k for k in isl.pills if k.startswith('n:'))
    isl.pills[first].x.click()
    wait(300)
    check('close button removes notification at once', first not in isl.pills)
    isl.emit('notify', {'app': 'Telegram', 'title': 'Message 5', 'body': 'refill', 'icon': b''})
    wait(500)
    check('top pill stays first', isl.v.indexOf(m) == 0)
    isl.emit('claude', {'session_id': 's1', 'hook_event_name': 'PreToolUse', 'cwd': r'D:\p\webapp',
                        'tool_name': 'Bash', 'tool_input': {'description': 'Run tests'}})
    wait(300)
    cp = isl.pills.get('claude:s1')
    check('claude pill shows tool', cp and 'Run tests' in cp.status.text())
    isl.emit('notify', {'app': 'Outlook', 'title': 'Standup', 'body': 'in 5 min', 'icon': b''})
    wait(300)
    newest = list(isl.pills)[-1]
    check('message arriving during Claude goes below it',
          newest.startswith('n:') and isl.v.indexOf(isl.pills[newest]) > isl.v.indexOf(cp))
    isl.emit('claude', {'session_id': 's1', 'hook_event_name': 'Notification', 'cwd': r'D:\p\webapp',
                        'message': 'Claude needs your permission to use Bash'})
    wait(300)
    check('claude permission request highlighted', cp.state == 'attention' and cp.msg.isVisible())
    isl.emit('claude', {'session_id': 's1', 'hook_event_name': 'Stop', 'cwd': r'D:\p\webapp',
                        'last_assistant_message': 'All 42 tests pass.'})
    wait(300)
    check('claude finished shows last message', cp.state == 'done' and 'All 42' in cp.msg.text())
    spin = cp.spin.text()
    wait(400)
    check('spinner stops once Claude finished', cp.spin.text() == spin == '✓')
    isl.emit('claude', {'session_id': 's2', 'hook_event_name': 'PreToolUse', 'cwd': r'D:\p\X', 'tool_name': 'Bash'})
    wait(200)
    c2 = isl.pills['claude:s2']
    isl.emit('claude', {'session_id': 's2', 'hook_event_name': 'Stop', 'cwd': r'D:\p\X', 'interrupted': True})
    wait(300)
    check('Esc in Claude stops the spinner', c2.state == 'done' and c2.spin.text() == '■' and 'Stopped' in c2.status.text())
    isl.emit('claude', {'session_id': 's3', 'hook_event_name': 'PreToolUse', 'cwd': r'D:\p\Y', 'tool_name': 'Bash'})
    wait(200)
    c3 = isl.pills['claude:s3']
    c3.last -= 200
    c3.tick()
    t0 = c3.spin.text()
    wait(400)
    check('silent session goes idle and stops spinning', c3.state == 'idle' and c3.spin.text() == t0)
    isl.pills['claude:s2'].last -= 60
    isl.emit('claude_live', {'s3'})  # s2's terminal closed; s3 alive; s1 too fresh to drop yet
    wait(600)
    check('closed Claude session pill leaves', 'claude:s2' not in isl.pills and 'claude:s3' in isl.pills
          and 'claude:s1' in isl.pills)

    # --- Codex session: own chip/colour, survives claude_live, leaves when no codex process is left
    isl.emit('claude', {'session_id': 'codex-a', 'agent': 'codex', 'hook_event_name': 'PreToolUse',
                        'cwd': r'D:\p\Shop', 'tool_name': 'Bash', 'tool_input': {'command': 'npm test'}})
    wait(300)
    cx = isl.pills.get('claude:codex-a')
    check('codex pill labelled Codex', cx and cx.chip.text() == 'Codex' and 'npm test' in cx.status.text())
    shot(isl, '10_codex')
    cx.last -= 60
    isl.emit('claude_live', set())
    wait(100)
    check('claude_live leaves codex pills alone', 'claude:codex-a' in isl.pills)
    isl.emit('codex_live', False)
    wait(100)
    check('codex pill leaves when codex quits', 'claude:codex-a' not in isl.pills)

    # --- internet / VPN indicator
    isl.emit('net', {'state': 'online', 'tunnel': ''})
    wait(100)
    check('online: white wifi', not m.s_wifi.isHidden() and I.C['text'] in m.s_wifi.styleSheet() and m.s_vpn.isHidden())
    isl.emit('net', {'state': 'offline', 'tunnel': ''})
    wait(300)
    check('offline: red wifi + pill', I.C['red'] in m.s_wifi.styleSheet() and 'net' in isl.pills)
    shot(isl, '11_offline')
    isl.emit('net', {'state': 'vpn', 'tunnel': 'WireGuard'})
    wait(300)
    check('vpn: shield replaces wifi', not m.s_vpn.isHidden() and m.s_wifi.isHidden() and m.s_vpn.color == 'text')
    shot(isl, '12_vpn')
    isl.emit('net', {'state': 'vpn_blocked', 'tunnel': 'Proxy'})
    wait(100)
    check('vpn not passing: orange shield', m.s_vpn.color == 'orange' and 'not passing' in m.t_wifi.sub_text)
    isl.emit('net', {'state': 'online', 'tunnel': ''})
    wait(100)

    # --- media
    isl.emit('media', {'app': 'Spotify', 'title': 'Glow', 'artist': 'Echo', 'playing': True, 'pos': 80, 'dur': 215, 'thumb': b''})
    wait(500)
    mp = isl.pills.get('media')
    check('media pill appears', mp is not None)
    if mp:
        mp.enterEvent(None)
        wait(500)
        check('hover expands player', mp.full.isVisible())
        QTest.mouseClick(mp.b_toggle, Qt.LeftButton)
        check('play/pause sends control', isl.media.calls == ['toggle'])
        shot(isl, '05_stack')
        mp.leaveEvent(None)

    # --- recording, privacy, keyboard, caps, volume OSD
    isl.emit('rec', {'label': 'Recordly', 'on': True})
    wait(300)
    check('recording pill', 'rec:Recordly' in isl.pills)
    isl.emit('rec', {'label': 'Recordly', 'on': False})
    wait(400)
    check('recording stop shows saved', 'rec:Recordlydone' in isl.pills)
    isl.emit('privacy', {'mic': ['Discord'], 'cam': ['Zoom']})
    wait(200)
    check('mic + camera dots', m.dots.colors == ['green', 'orange'] and 'Discord' in m.dots.toolTip())
    isl.emit('kbd', 'en')
    isl.emit('caps', True)
    isl.vol.level = .3
    wait(400)
    check('keyboard layout pill', 'kbd' in isl.pills)
    check('caps lock pill', 'caps' in isl.pills)
    check('volume change shows level pill', 'level' in isl.pills and isl.pills['level'].num.text() == '30')
    shot(isl, '06_indicators')

    # --- removal after expiry
    for p in isl.pills.values():
        if p is not m:
            p.expires, p.hovered = 1, False
    isl.tick()
    wait(600)
    check('expired pills leave, top pill stays', list(isl.pills) == ['main'])

    # --- spring easing: opening blooms a little past the target, closing never overshoots
    grow = [I._GROW(i / 100) for i in range(101)]
    check('spring starts at 0, ends at 1', grow[0] == 0 and grow[-1] == 1)
    check('opening spring overshoots 1-8%', 1.01 < max(grow) < 1.08)
    check('closing spring never overshoots', max(I._SHRINK(i / 100) for i in range(101)) <= 1.0)

    # --- pinned apps
    started = []
    real_startfile, I.os.startfile = I.os.startfile, started.append
    np = os.path.join(os.environ['WINDIR'], 'notepad.exe')
    isl.pin_add(np)
    isl.pin_add(np.upper())  # same file, other case: no duplicate
    wait(700)
    mini = m.cpins.findChildren(QPushButton)
    check('pinned app sits in the closed notch', len(mini) == 1 and m.cpins.isVisible() and not m.open)
    shot(isl, '13a_pins_compact')
    if mini:
        QTest.mouseClick(mini[0], Qt.LeftButton)
        wait(300)
    check('notch pin opens the app without opening the panel', started == [np] and not m.open)
    m.open_panel()
    wait(700)
    pins = [b for b in m.dock.findChildren(QPushButton) if b.property('pin')]
    check('pinned app shows in the panel dock', len(pins) == 1 and isl.cfg['pins'] == [np] and I.DEFAULTS['pins'] == [])
    check('pin has the app icon', pins and not pins[0].icon().isNull())
    shot(isl, '13_pins')
    if pins:
        QTest.mouseClick(pins[0], Qt.LeftButton)
        wait(500)
    check('clicking a pin opens it and closes the panel', started == [np, np] and not m.open)
    mini = m.cpins.findChildren(QPushButton)
    if mini:
        QTest.mousePress(mini[0], Qt.RightButton)
        QTest.mouseRelease(mini[0], Qt.RightButton)
        wait(100)
    check('right-click on a pin does not fold the notch to the edge', not m.edge)
    rm = [b for b in m.pinedit.findChildren(QPushButton) if b.property('unpin')]
    check('settings lists each pin with a remove button', len(rm) == 1 and m.pinrow.isVisibleTo(m.settings))
    if rm:
        QTest.mouseClick(rm[0], Qt.LeftButton)
        wait(100)
    check('settings remove button unpins', not isl.cfg['pins'] and not m.pinrow.isVisibleTo(m.settings))
    isl.pin_add(np)
    isl.unpin(np)
    check('unpin removes it', not [b for b in m.dock.findChildren(QPushButton) if b.property('pin')] and not isl.cfg['pins']
          and m.cpins.isHidden())
    I.os.startfile = real_startfile
    check('running apps list is exe paths', all(p.lower().endswith('.exe') for p in sources.running_apps()))

    # --- notch size: saved, clamped, applied live (no restart) by one debounced rebuild
    isl.emit('privacy', {'mic': ['Discord'], 'cam': []})
    wait(100)
    m.resize_notch(.05)
    m.resize_notch(.05)
    check('size buttons step 5%, one pending live resize', isl.cfg['scale'] == 1.1 and m.size_lbl.text() == '110%'
          and m.resizer.isActive())
    wait(700)
    nm = isl.main
    check('live resize: new notch, bigger clock, state kept', nm is not m and nm.clock.font().pixelSize() == 15
          and isl.v.indexOf(nm) == 0 and list(isl.pills)[0] == 'main' and nm.pct.text() == '64%'
          and nm.dots.colors == ['orange'] and nm.size() == nm.target())
    shot(isl, '17_live_resize')
    for _ in range(30):
        nm.resize_notch(.05)
    check('size clamped at 160%', isl.cfg['scale'] == 1.6)
    nm.resizer.stop()
    isl.cfg['scale'] = 1.0
    isl.rescale()
    wait(600)
    m = isl.main
    check('back to 100%', m.clock.font().pixelSize() == 14 and I.NS == 1.0)

    # --- open / close are quick, and a click outside the open notch closes it
    m.open_panel()
    wait(80)
    check('opening is running', m.anim.state() == I.QVariantAnimation.Running and m.anim.duration() <= 400)
    wait(500)
    m.was_down = False
    real_gks = I.ctypes.windll.user32.GetAsyncKeyState
    from PySide6.QtGui import QCursor
    QCursor.setPos(m.mapToGlobal(QPoint(m.width() // 2, m.height() // 2)))
    I.ctypes.windll.user32.GetAsyncKeyState = lambda k: 0x8000 if k == 1 else 0
    m._click_outside()
    check('click inside the notch keeps it open', m.open)
    m.was_down = False
    QCursor.setPos(m.mapToGlobal(QPoint(m.width() // 2, m.height() + 300)))
    m._click_outside()
    I.ctypes.windll.user32.GetAsyncKeyState = real_gks
    check('click outside the notch closes it', not m.open and m.anim.duration() <= 300)
    wait(500)

    # a bigger notch must not make the pills below it bigger
    I.NS = 1.3
    big = I.Island(dict(cfg, scale=1.3))
    big.vol, big.mic, big.media, big.radios = FakeVol(.5), FakeVol(1), FakeMedia(), FakeRadios(big)
    big.show()
    big.relayout()
    big.radios.push()
    big.emit('power', {'pct': 64, 'charging': False})
    big.emit('notify', {'app': 'Telegram', 'title': 'Big notch', 'body': 'This card must not grow', 'icon': b''})
    wait(900)
    note = next(p for k, p in big.pills.items() if k.startswith('n:'))
    small_note = I.NotifyPill(isl, {'app': 'Telegram', 'title': 'Big notch', 'body': 'This card must not grow',
                                    'icon': b''}, 5)
    check('130% notch: clock and tiles scale', big.main.clock.font().pixelSize() == 18 and big.main.t_bt.width() == 213
          and big.main.EAR == 13)
    check('130% notch: notifications keep their size', note.target() == small_note.target())
    shot(big, '14_big_notch')
    big.main.open_panel()
    wait(900)
    shot(big, '15_big_notch_panel')
    big.hide()
    small_note.deleteLater()
    I.NS = 1.0

    # --- pin menu: the island must not re-raise over it or close the panel while it is open
    m.open_panel()
    wait(700)
    seen = {}
    def probe():
        seen['hold'], seen['open'] = isl.hold, m.open
        m.closer.timeout.emit()  # the mouse-out timer firing while the menu is up
        seen['still_open'] = m.open
        menu = QApplication.activePopupWidget()
        seen['menu'] = bool(menu)
        menu and menu.close()
    QTimer.singleShot(400, probe)
    m.pin_menu()
    check('pin menu holds the re-pin and keeps the panel open', seen.get('hold') == 1 and seen.get('menu')
          and seen.get('still_open') and isl.hold == 0)
    m.close_panel()
    wait(500)

    # --- charger plugged in: battery fills to the level, percentage counts up
    isl.emit('battery', {'pct': 64, 'charging': True})
    wait(300)
    cp_ = isl.pills.get('batt')
    check('charging shows the animated charge pill', isinstance(cp_, I.ChargePill))
    wait(1000)
    check('charge pill fills to the level', cp_ and cp_.bar.v == 1.0 and cp_.num.text() == '64%')
    shot(isl, '16_charging')

    # --- right-click folds the notch into an edge strip; a click on the strip brings it back
    isl.remove('batt')
    wait(400)
    QTest.mouseClick(m, Qt.RightButton, pos=QPoint(m.EAR + 20, 10))
    wait(500)
    check('right-click folds the notch into a thin top strip', m.edge and isl.cfg['edge'] and m.height() <= 6
          and m.compact.isHidden() and m.y() == 0 and isl.y() == isl.screen().geometry().y())
    shot(isl, '17_edge')
    QTest.mouseClick(m, Qt.RightButton, pos=QPoint(m.width() // 2, 2))
    wait(500)
    check('right-click on the strip restores the notch', not m.edge and not isl.cfg['edge'] and m.height() > 20
          and m.compact.isVisible())
    m.set_edge(True)
    wait(400)
    QTest.mouseClick(m, Qt.LeftButton, pos=QPoint(m.width() // 2, 2))
    wait(500)
    check('left-click on the strip restores it too', not m.edge and not m.open)
    m.open_panel()
    wait(500)
    QTest.mouseClick(m, Qt.RightButton, pos=QPoint(m.EAR + 30, 12))
    wait(500)
    check('right-click on the open panel closes it into the strip', m.edge and not m.open and m.height() <= 6)
    m.open_panel()
    wait(600)
    check('opening the panel (tray) unfolds the strip', not m.edge and m.open)
    m.close_panel()
    wait(500)
    isl.cfg['edge'] = True
    nm = I.MainPill(isl)
    check('edge mode survives a restart / resize', nm.edge and nm.target().height() <= 6)
    nm.deleteLater()
    isl.cfg['edge'] = False

    # --- transparency: background only, text stays solid
    check('solid by default', isl.bg_alpha() == 1.0 and m.glass.v == 100)
    check('solid = no blur windows', not any(p.back and p.back.isVisible() for p in isl.pills.values()))
    m.open_panel()
    wait(500)
    check('glass + size live behind the gear', not m.settings.isVisible())
    m.toggle_settings()
    wait(400)
    check('gear shows them', m.settings.isVisible() and m.glass.isVisible())

    def bg_alpha_px():
        return isl.grab().toImage().pixelColor(isl.width() // 2, 3).alpha()  # widget grab paints an opaque base
    solid_px = bg_alpha_px()
    isl.set_glass(50)
    wait(100)
    check('slider sets 50% transparency', isl.cfg['transparent'] and isl.cfg['opacity'] == 50 and isl.bg_alpha() == .5)
    check('notch background is see-through', solid_px == 255 and 120 < bg_alpha_px() < 165)
    isl.emit('notify', {'app': 'Telegram', 'title': 'Glass', 'body': 'Semi-transparent background, full text', 'icon': b''})
    wait(600)
    wait(300)
    check('see-through = a real blur window under each pill, under the island',
          m.back is not None and m.back.isVisible() and 0 < m.width() - m.back.width() <= 2 * (m.EAR + 8))
    shot(isl, '18_transparent')
    m.open_panel()
    wait(700)
    shot(isl, '19_transparent_panel')
    QTest.mouseClick(m.glass, Qt.LeftButton, pos=QPoint(m.glass.width() - 1, 15))
    wait(100)
    check('slider all the way right = solid, level kept', not isl.cfg['transparent'] and isl.bg_alpha() == 1.0
          and isl.cfg['opacity'] == 50)
    QTest.mouseClick(m.glass, Qt.LeftButton, pos=QPoint(2, 15))
    wait(100)
    check('slider floor is 20%', isl.cfg['opacity'] == 20 and isl.bg_alpha() == .2)
    isl.set_glass(on=False)
    check('tray toggle off', isl.bg_alpha() == 1.0 and m.glass.v == 100)
    isl.set_glass(on=True)
    check('tray toggle on brings the last level back', isl.bg_alpha() == .2 and m.glass.v == 20)
    isl.cfg['opacity'] = 'bad'
    check('bad opacity in config falls back', isl.bg_alpha() == .7)
    isl.set_glass(on=False)
    isl.cfg['opacity'] = 70
    m.close_panel()
    wait(500)

    # --- light / dark themes, switched live
    for mode in ('light', 'dark'):
        isl.cfg['theme'] = mode
        isl.apply_theme()
        isl.emit('notify', {'app': 'Telegram', 'title': 'Alex', 'body': 'Hi! Mode: ' + mode, 'icon': b''})
        isl.emit('claude', {'session_id': 't', 'hook_event_name': 'PreToolUse', 'cwd': r'D:\p\dynamic',
                            'tool_name': 'Edit', 'tool_input': {'file_path': 'island.py'}})
        wait(600)
        bg, text = (I.LIGHT if mode == 'light' else I.DARK)['bg'], (I.LIGHT if mode == 'light' else I.DARK)['text']
        check(f'{mode} theme re-renders labels', I.C['bg'] == bg and text in m.clock.styleSheet()
              and text in isl.pills['claude:t'].project.styleSheet())
        shot(isl, f'08_{mode}_stack')
        m.open_panel()
        wait(700)
        shot(isl, f'09_{mode}_panel')
        m.close_panel()
        wait(500)

    if live_bt:
        import asyncio, threading
        loop = asyncio.new_event_loop()
        threading.Thread(target=loop.run_forever, daemon=True).start()
        live = sources.Radios(isl.emit, loop)
        asyncio.run_coroutine_threadsafe(live.run(), loop)
        isl.radios = live
        sources.bt_devices = lambda: []
        wait(2500)
        start = m.t_bt.on
        m.open_panel()
        QTest.mouseClick(m.t_bt, Qt.LeftButton, pos=QPoint(30, 30))
        wait(4000)
        check(f'LIVE bt toggled to {not start}', m.t_bt.on == (not start) and not m.t_bt.pending)
        shot(isl, '07_live_bt')
        QTest.mouseClick(m.t_bt, Qt.LeftButton, pos=QPoint(30, 30))
        wait(4000)
        check(f'LIVE bt restored to {start}', m.t_bt.on == start and not m.t_bt.pending)

    failed = [n for n, ok in results if not ok]
    print(f'\n{len(results) - len(failed)}/{len(results)} passed')
    return not failed


if __name__ == '__main__':
    sys.exit(0 if run('--live-bt' in sys.argv) else 1)
