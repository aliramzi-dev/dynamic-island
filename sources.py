"""Event sources for dynamic. Everything here runs off the UI thread and reports
through emit(kind, data); Qt queues the signal onto the UI thread."""
import asyncio, ctypes, datetime, glob, http.server, json, logging, os, re, socket, subprocess, tempfile, threading, time, uuid, winreg
from ctypes import wintypes

import psutil

log = logging.getLogger('dynamic')


# ---------------------------------------------------------------- Claude Code hooks + /notify + /show
def start_server(emit, port):
    """Raises OSError if the port is taken, which doubles as the single-instance check."""
    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
            self.send_response(204); self.end_headers()
            try:
                data = json.loads(body.decode('utf-8', 'replace') or '{}')
            except ValueError:
                return log.warning('bad json on %s', self.path)
            if self.path == '/claude':
                if data.get('hook_event_name') == 'Stop' and not data.get('last_assistant_message'):
                    data['last_assistant_message'] = _last_text(data.get('transcript_path'))
                emit('claude', data)
            elif self.path == '/notify':
                emit('notify', {'app': data.get('app', 'dynamic'), 'title': data.get('title', ''),
                                'body': data.get('body', ''), 'icon': b''})
            elif self.path == '/show':
                emit('show', None)

        def log_message(self, *a):
            pass

    class S(http.server.ThreadingHTTPServer):
        # SO_REUSEADDR on Windows lets a 2nd process bind the same port, so the single-instance check never fired
        # and several islands stacked up; SO_EXCLUSIVEADDRUSE makes the second bind fail as intended
        allow_reuse_address = False

        def server_bind(self):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()

    srv = S(('127.0.0.1', port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _last_text(path):
    """Last assistant text block from a Claude Code transcript (reads only the tail)."""
    try:
        with open(path, 'rb') as f:
            f.seek(max(0, os.path.getsize(path) - 300_000))
            lines = f.read().decode('utf-8', 'replace').splitlines()
        for line in reversed(lines):
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get('type') == 'assistant':
                for c in reversed(d.get('message', {}).get('content', [])):
                    if isinstance(c, dict) and c.get('type') == 'text' and c.get('text', '').strip():
                        return c['text']
    except (OSError, TypeError):
        pass
    return ''


# ---------------------------------------------------------------- WinRT loop
def start_all(emit, cfg):
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    media, radios = Media(emit, loop), Radios(emit, loop)
    for coro in (_notifications(emit, cfg), media.run(), radios.run()):
        asyncio.run_coroutine_threadsafe(coro, loop)
    for fn in (_recorders, _battery, _watch, _claude_transcripts, _telegram, _internet):
        threading.Thread(target=fn, args=(emit, cfg), daemon=True).start()
    return media, radios


_last_telegram_toast = 0.0


async def _notifications(emit, cfg):
    global _last_telegram_toast
    from winrt.windows.ui.notifications.management import UserNotificationListener
    from winrt.windows.ui.notifications import NotificationKinds, KnownNotificationBindings
    from winrt.windows.foundation import Size
    lst = UserNotificationListener.current
    access = await lst.request_access_async()
    log.info('notification access: %s', access)
    if access != 1:  # 1 = Allowed
        emit('notify', {'app': 'dynamic', 'title': 'Notifications are blocked', 'icon': b'',
                        'body': 'Turn on Settings > Privacy & security > Notifications > "Let apps access your notifications".'})
        return
    seen, icons = None, {}
    while True:
        try:
            ids = set()
            for n in await lst.get_notifications_async(NotificationKinds.TOAST):
                ids.add(n.id)
                if seen is None or n.id in seen:
                    continue
                try:
                    info = n.app_info.display_info
                    app = info.display_name
                    if app not in icons:
                        try:
                            icons[app] = await _read(info.get_logo(Size(64, 64)))
                        except Exception:
                            icons[app] = b''
                except Exception:
                    app = ''
                if 'telegram' in app.lower():
                    _last_telegram_toast = time.time()
                if app in cfg['notify_ignore']:
                    continue
                b = n.notification.visual.get_binding(KnownNotificationBindings.toast_generic)
                texts = [t.text for t in b.get_text_elements()] if b else []
                log.info('notification from %r', app)
                emit('notify', {'app': app, 'title': texts[0] if texts else app, 'body': '\n'.join(texts[1:]),
                                'icon': icons.get(app, b'')})
            seen = ids
        except Exception:
            log.exception('notifications')
        await asyncio.sleep(0.7)


class Media:
    def __init__(self, emit, loop):
        self.emit, self.loop, self.mgr = emit, loop, None
        self._thumb_key, self._thumb = None, b''

    def control(self, action):  # UI thread
        asyncio.run_coroutine_threadsafe(self._control(action), self.loop)

    async def _control(self, action):
        s = self.mgr and self.mgr.get_current_session()
        if s:
            await {'toggle': s.try_toggle_play_pause_async, 'next': s.try_skip_next_async,
                   'prev': s.try_skip_previous_async}[action]()

    async def run(self):
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as M
        self.mgr = await M.request_async()
        while True:
            try:
                self.emit('media', await self._state())
            except Exception:
                log.exception('media')
            await asyncio.sleep(1)

    async def _state(self):
        s = self.mgr.get_current_session()
        if not s:
            return None
        p = await s.try_get_media_properties_async()
        playing = s.get_playback_info().playback_status == 4  # PLAYING
        tl = s.get_timeline_properties()
        pos, dur = tl.position.total_seconds(), tl.end_time.total_seconds()
        if playing and dur:
            pos += (datetime.datetime.now(datetime.timezone.utc) - tl.last_updated_time).total_seconds()
        key = (p.title, p.artist)
        if key != self._thumb_key:
            self._thumb_key, self._thumb = key, await _read(p.thumbnail) if p.thumbnail else b''
        return {'app': s.source_app_user_model_id, 'title': p.title, 'artist': p.artist, 'playing': playing,
                'pos': max(0.0, min(pos, dur)), 'dur': dur, 'thumb': self._thumb}


async def _read(ref):
    from winrt.windows.storage.streams import DataReader
    st = await ref.open_read_async()
    r = DataReader(st.get_input_stream_at(0))
    n = await r.load_async(st.size)
    buf = bytearray(n)
    r.read_bytes(buf)
    return bytes(buf)


# ---------------------------------------------------------------- Bluetooth (BluetoothApis.dll)
class _SYSTEMTIME(ctypes.Structure):
    _fields_ = [(n, wintypes.WORD) for n in 'y mo dow d h mi s ms'.split()]


class _DEVINFO(ctypes.Structure):
    _fields_ = [('dwSize', wintypes.DWORD), ('Address', ctypes.c_ulonglong), ('ulClassofDevice', wintypes.ULONG),
                ('fConnected', wintypes.BOOL), ('fRemembered', wintypes.BOOL), ('fAuthenticated', wintypes.BOOL),
                ('stLastSeen', _SYSTEMTIME), ('stLastUsed', _SYSTEMTIME), ('szName', ctypes.c_wchar * 248)]


class _SEARCH(ctypes.Structure):
    _fields_ = [('dwSize', wintypes.DWORD), ('fReturnAuthenticated', wintypes.BOOL),
                ('fReturnRemembered', wintypes.BOOL), ('fReturnUnknown', wintypes.BOOL),
                ('fReturnConnected', wintypes.BOOL), ('fIssueInquiry', wintypes.BOOL),
                ('cTimeoutMultiplier', ctypes.c_ubyte), ('hRadio', wintypes.HANDLE)]


class _GUID(ctypes.Structure):
    _fields_ = [('b', ctypes.c_ubyte * 16)]


_bt = ctypes.WinDLL('BluetoothApis.dll')
_bt.BluetoothFindFirstDevice.restype = wintypes.HANDLE
_bt.BluetoothFindFirstDevice.argtypes = [ctypes.POINTER(_SEARCH), ctypes.POINTER(_DEVINFO)]
_bt.BluetoothFindNextDevice.argtypes = [wintypes.HANDLE, ctypes.POINTER(_DEVINFO)]
_bt.BluetoothFindDeviceClose.argtypes = [wintypes.HANDLE]
_bt.BluetoothSetServiceState.argtypes = [wintypes.HANDLE, ctypes.POINTER(_DEVINFO), ctypes.POINTER(_GUID), wintypes.DWORD]
_bt.BluetoothEnumerateInstalledServices.argtypes = [wintypes.HANDLE, ctypes.POINTER(_DEVINFO),
                                                    ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(_GUID)]
# A2DP sink, hands-free, headset, HID: tried when a disconnected device has no installed services left
_FALLBACK = ['0000110b', '0000111e', '00001108', '00001124']
_services = {}  # address -> service GUID bytes seen while connected


def _paired():
    """Yields a fresh _DEVINFO per paired device."""
    info = _DEVINFO(dwSize=ctypes.sizeof(_DEVINFO))
    q = _SEARCH(dwSize=ctypes.sizeof(_SEARCH), fReturnAuthenticated=1, fReturnRemembered=1, fReturnConnected=1)
    h = _bt.BluetoothFindFirstDevice(ctypes.byref(q), ctypes.byref(info))
    if not h:
        return
    try:
        while True:
            yield _DEVINFO.from_buffer_copy(info)
            if not _bt.BluetoothFindNextDevice(h, ctypes.byref(info)):
                break
    finally:
        _bt.BluetoothFindDeviceClose(h)


def bt_devices():
    """Paired devices as [{'name', 'addr', 'connected', 'audio'}], connected first."""
    out = [{'name': i.szName or hex(i.Address), 'addr': i.Address, 'connected': bool(i.fConnected),
            'audio': (i.ulClassofDevice >> 8 & 0x1f) == 4} for i in _paired()]  # major class 4 = audio/video
    return sorted(out, key=lambda d: not d['connected'])


def bt_set(addr, on):
    """Connect = cycle the device's services off/on (forces a reconnect); disconnect = turn them off.
    ponytail: same trick as ToothTray; works for audio/HID, not for every exotic profile."""
    info = next((i for i in _paired() if i.Address == addr), None)
    if info is None:
        return False
    n, arr = wintypes.DWORD(16), (_GUID * 16)()
    if _bt.BluetoothEnumerateInstalledServices(None, ctypes.byref(info), ctypes.byref(n), arr) == 0 and n.value:
        _services[addr] = [bytes(arr[i].b) for i in range(n.value)]
    guids = _services.get(addr) or [uuid.UUID(s + '-0000-1000-8000-00805f9b34fb').bytes_le for s in _FALLBACK]
    ok = False
    for g in guids:
        gg = _GUID.from_buffer_copy(g)
        _bt.BluetoothSetServiceState(None, ctypes.byref(info), ctypes.byref(gg), 0)
        if on:
            ok |= _bt.BluetoothSetServiceState(None, ctypes.byref(info), ctypes.byref(gg), 1) == 0
    return ok or not on


class Radios:
    """Bluetooth + Wi-Fi radios. Emits 'radios' {bt, wifi, ssid, signal, ...} whenever a radio changes
    (and every 2s for the SSID), 'bt_on' when Bluetooth turns on, 'bt_conn' when a paired device (dis)connects."""
    def __init__(self, emit, loop):
        self.emit, self.loop, self.r, self.kick = emit, loop, {}, None

    def set(self, kind, on):  # UI thread; kind = 'bt' | 'wifi'
        asyncio.run_coroutine_threadsafe(self._set(kind, on), self.loop)

    async def _set(self, kind, on):
        from winrt.windows.devices.radios import RadioState
        if kind in self.r:
            res = await self.r[kind].set_state_async(RadioState.ON if on else RadioState.OFF)
            log.info('radio %s -> %s: %s', kind, on, res)
            if res != 1:  # 1 = Allowed
                self.emit('radio_error', kind)
        self.kick.set()

    async def run(self):
        from winrt.windows.devices.radios import Radio, RadioKind, RadioState
        self.kick = asyncio.Event()
        await Radio.request_access_async()
        for r in await Radio.get_radios_async():
            if r.kind == RadioKind.BLUETOOTH:
                self.r['bt'] = r
            elif r.kind == RadioKind.WI_FI:
                self.r['wifi'] = r
            r.add_state_changed(lambda *_: self.loop.call_soon_threadsafe(self.kick.set))
        # netsh is a whole process (~45 ms); run it when the network changes, not every 2 s
        def addr_changes():
            while ctypes.windll.iphlpapi.NotifyAddrChange(None, None) == 0:  # blocks until an IP address changes
                self.loop.call_soon_threadsafe(self.kick.set)
        threading.Thread(target=addr_changes, daemon=True).start()
        was_on, conn, sent, net, net_due, kicked = None, None, None, {}, 0, True
        while True:
            try:
                bt = 'bt' in self.r and self.r['bt'].state == RadioState.ON
                wifi = 'wifi' in self.r and self.r['wifi'].state == RadioState.ON
                if not wifi:
                    net = {}
                elif kicked or time.time() >= net_due:
                    net, net_due = await asyncio.to_thread(wifi_status), time.time() + 60
                devs = bt_devices() if bt else []  # 0.4 ms, no process: fine to poll for connect/disconnect
                if bt and was_on is False:
                    self.emit('bt_on', devs)
                if conn is not None:
                    for d in devs:
                        if d['connected'] != conn.get(d['addr'], False):
                            self.emit('bt_conn', d)
                conn, was_on = {d['addr']: d['connected'] for d in devs}, bt
                state = {'bt': bt, 'wifi': wifi, 'has_bt': 'bt' in self.r, 'has_wifi': 'wifi' in self.r,
                         'bt_dev': next((d['name'] for d in devs if d['connected']), ''), 'ssid': '', 'signal': 0, **net}
                if state != sent:  # the UI only needs changes
                    self.emit('radios', state)
                    sent = state
            except Exception:
                log.exception('radios')
            try:
                await asyncio.wait_for(self.kick.wait(), 2)
                kicked = True
            except asyncio.TimeoutError:
                kicked = False
            self.kick.clear()


# ---------------------------------------------------------------- Wi-Fi (netsh), brightness (WMI)
def _run(*cmd):
    return subprocess.run(cmd, capture_output=True, creationflags=0x08000000).stdout.decode('oem', 'replace')


def _fields(text):
    """'  Key   : value' lines -> list of (key, value)."""
    return [(k.strip(), v.strip()) for k, _, v in (l.partition(':') for l in text.splitlines()) if _]


def wifi_status():
    f = dict(_fields(_run('netsh', 'wlan', 'show', 'interfaces')))
    if f.get('State') != 'connected':
        return {'ssid': '', 'signal': 0}
    return {'ssid': f.get('SSID', ''), 'signal': int(f.get('Signal', '0%').rstrip('%') or 0)}


def wifi_networks():
    """Visible networks [{'ssid', 'auth', 'signal', 'known'}], strongest first."""
    known = {v for k, v in _fields(_run('netsh', 'wlan', 'show', 'profiles')) if k == 'All User Profile'}
    nets, cur = {}, None
    for k, v in _fields(_run('netsh', 'wlan', 'show', 'networks', 'mode=bssid')):
        if k.startswith('SSID') and not k.startswith('SSID name'):
            cur = {'ssid': v, 'auth': '', 'signal': 0, 'known': v in known}
            if v:
                nets[v] = cur
        elif cur and k == 'Authentication':
            cur['auth'] = v
        elif cur and k == 'Signal':
            cur['signal'] = max(cur['signal'], int(v.rstrip('%') or 0))
    return sorted(nets.values(), key=lambda n: -n['signal'])


_AUTH = {'WPA3-Personal': 'WPA3SAE', 'WPA2-Personal': 'WPA2PSK', 'WPA-Personal': 'WPAPSK'}


def wifi_connect(ssid, auth='', password=None):
    """Connects to a known profile, or creates one from the password first. Returns netsh's message."""
    if password is not None:
        from xml.sax.saxutils import escape
        n = escape(ssid)
        if auth == 'Open':
            sec = '<authEncryption><authentication>open</authentication><encryption>none</encryption><useOneX>false</useOneX></authEncryption>'
        else:
            sec = (f'<authEncryption><authentication>{_AUTH.get(auth, "WPA2PSK")}</authentication><encryption>AES</encryption>'
                   f'<useOneX>false</useOneX></authEncryption><sharedKey><keyType>passPhrase</keyType>'
                   f'<protected>false</protected><keyMaterial>{escape(password)}</keyMaterial></sharedKey>')
        xml = (f'<?xml version="1.0"?><WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">'
               f'<name>{n}</name><SSIDConfig><SSID><name>{n}</name></SSID></SSIDConfig><connectionType>ESS</connectionType>'
               f'<connectionMode>auto</connectionMode><MSM><security>{sec}</security></MSM></WLANProfile>')
        fd, path = tempfile.mkstemp(suffix='.xml')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                f.write(xml)
            _run('netsh', 'wlan', 'add', 'profile', f'filename={path}', 'user=current')
        finally:
            os.remove(path)  # holds the password in clear text
    return _run('netsh', 'wlan', 'connect', f'name={ssid}', f'ssid={ssid}').strip()


def wifi_disconnect():
    _run('netsh', 'wlan', 'disconnect')


def brightness():
    out = _run('powershell', '-NoProfile', '-Command',
               '(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness').strip()
    return int(out) if out.isdigit() else None  # None = external monitor without WMI brightness


def set_brightness(v):
    _run('powershell', '-NoProfile', '-Command',
         f'(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods | '
         f'Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{{Timeout=0;Brightness={int(v)}}}) | Out-Null')


# ---------------------------------------------------------------- Windows Do Not Disturb (Focus)
QUIET_ON, QUIET_OFF = 'Microsoft.QuietHoursProfile.AlarmsOnly', 'Microsoft.QuietHoursProfile.Unrestricted'


def quiet_profile(set_to=None):
    """Windows' Do Not Disturb profile through the shell's QuietHoursSettings COM object (undocumented, verified on
    Win11 23H2: AlarmsOnly = DND on, Unrestricted = off; the old WNF write no longer changes it). Returns the profile
    before any change, or None when the object isn't there (older Windows)."""
    import comtypes
    from comtypes import IUnknown, GUID, COMMETHOD, HRESULT
    from ctypes import c_wchar_p, POINTER

    class IQuietHoursSettings(IUnknown):
        _iid_ = GUID('{6bff4732-81ec-4ffb-ae67-b6c1bc29631f}')
        _methods_ = [COMMETHOD([], HRESULT, 'get_UserSelectedProfile', (['out'], POINTER(c_wchar_p), 'id')),
                     COMMETHOD([], HRESULT, 'put_UserSelectedProfile', (['in'], c_wchar_p, 'id'))]
    comtypes.CoInitialize()
    try:
        s = comtypes.CoCreateInstance(GUID('{f53321fa-34f8-4b7f-b9a3-361877cb94cf}'), IQuietHoursSettings)
        old = s.get_UserSelectedProfile()
        if set_to and set_to != old:
            s.put_UserSelectedProfile(set_to)
        return old
    except Exception:
        log.exception('quiet hours')
        return None


# ---------------------------------------------------------------- screen recorders
_user32 = ctypes.windll.user32
_ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _titles(pids):
    out = []

    def cb(hwnd, _):
        pid = wintypes.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids:
            buf = ctypes.create_unicode_buffer(256)
            _user32.GetWindowTextW(hwnd, buf, 256)
            out.append(buf.value.lower())
        return True
    _user32.EnumWindows(_ENUM(cb), 0)
    return out


_SKIP_APPS = {'applicationframehost.exe', 'textinputhost.exe', 'shellexperiencehost.exe', 'searchhost.exe',
              'startmenuexperiencehost.exe', 'systemsettings.exe', 'lockapp.exe', 'dynamic.exe'}


def running_apps():
    """Exe paths of apps showing a titled, unowned top-level window right now (the pin menu's list)."""
    pids = set()

    def cb(hwnd, _):
        if _user32.IsWindowVisible(hwnd) and _user32.GetWindowTextLengthW(hwnd) and not _user32.GetWindow(hwnd, 4):
            pid = wintypes.DWORD()  # GW_OWNER = 4: skip dialogs and tool windows owned by another window
            _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            pids.add(pid.value)
        return True
    _user32.EnumWindows(_ENUM(cb), 0)
    out = {}
    for pid in pids - {os.getpid()}:
        try:
            exe = psutil.Process(pid).exe()
        except (psutil.Error, OSError):
            continue
        if exe and os.path.basename(exe).lower() not in _SKIP_APPS and 'windowsapps' not in exe.lower().split(os.sep):
            out[exe.lower()] = exe
    return sorted(out.values(), key=lambda e: os.path.basename(e).lower())


def rec_step(busy, hot, cold, active):
    """One poll of the recording state machine -> (hot, cold, active).
    Two busy polls start a recording, three idle polls end it."""
    hot, cold = (hot + 1, 0) if busy else (0, cold + 1)
    if not active and hot >= 2:
        active = True
    elif active and cold >= 3:
        active = False
    return hot, cold, active


def _recorders(emit, cfg):
    """Recorder running + (busy CPU or a 'recording' window title) = recording.
    ponytail: heuristic; rec_cpu_percent in config.json is the calibration knob."""
    names = {k.lower(): v for k, v in cfg['recorders'].items()}
    words = [w.lower() for w in cfg['rec_title_words']]
    procs, state, ncpu, groups, n = {}, {}, psutil.cpu_count() or 1, {}, 0
    while True:
        try:
            if n % 5 == 0:  # the full process walk costs ~50 ms CPU: every 10 s; known recorders are sampled every 2 s
                groups = {}
                for p in psutil.process_iter(['name']):
                    label = names.get((p.info['name'] or '').lower())
                    if label:
                        groups.setdefault(label, []).append(procs.setdefault(p.pid, p))
            else:
                groups = {k: [p for p in ps if p.is_running()] for k, ps in groups.items()}
            n += 1
            for label in set(groups) | set(state):
                ps = groups.get(label, [])
                cpu = 0.0
                for p in ps:
                    try:
                        cpu += p.cpu_percent() / ncpu
                    except psutil.Error:
                        pass
                busy = bool(ps) and (cpu >= cfg['rec_cpu_percent'] or
                                     any(w in t for t in _titles({p.pid for p in ps}) for w in words))
                hot, cold, was = state.get(label, (0, 0, False))
                hot, cold, active = rec_step(busy, hot, cold, was)
                if not ps:
                    active = False
                if active != was:
                    log.info('recording %s: %s (cpu %.1f)', label, active, cpu)
                    emit('rec', {'label': label, 'on': active})
                state[label] = (hot, cold, active)
            procs = {pid: p for pid, p in procs.items() if p.is_running()}
        except Exception:
            log.exception('recorders')
        time.sleep(2)


# ---------------------------------------------------------------- mic/camera in use, keyboard layout, caps lock
_CONSENT = r'Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore'


def in_use(cap):
    """Apps currently using 'microphone' or 'webcam', from the privacy consent store."""
    apps = set()

    def scan(path, nonpackaged):
        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path)
        except OSError:
            return
        with k:
            i = 0
            while True:
                try:
                    name = winreg.EnumKey(k, i)
                except OSError:
                    break
                i += 1
                if name == 'NonPackaged':
                    scan(path + '\\NonPackaged', True)
                    continue
                try:
                    with winreg.OpenKey(k, name) as sk:
                        start = winreg.QueryValueEx(sk, 'LastUsedTimeStart')[0]
                        stop = winreg.QueryValueEx(sk, 'LastUsedTimeStop')[0]
                except OSError:
                    continue
                if start and not stop:
                    apps.add(os.path.splitext(name.split('#')[-1])[0] if nonpackaged else name.split('_')[0].split('.')[-1])
    scan(f'{_CONSENT}\\{cap}', False)
    return sorted(apps)


_user32.GetKeyboardLayout.restype = ctypes.c_void_p
_user32.GetForegroundWindow.restype = wintypes.HWND


def keyboard_lang():
    tid = _user32.GetWindowThreadProcessId(_user32.GetForegroundWindow(), None)
    hkl = _user32.GetKeyboardLayout(tid) or 0
    buf = ctypes.create_unicode_buffer(9)
    ctypes.windll.kernel32.GetLocaleInfoW(hkl & 0xFFFF, 0x59, buf, 9)  # LOCALE_SISO639LANGNAME
    return buf.value


def _watch(emit, cfg):
    """Fast poll (250 ms) for keyboard layout + caps lock; mic/cam every second."""
    lang, caps, priv, n = None, None, None, 0
    while True:
        try:
            l = keyboard_lang()
            if l and l != lang:
                if lang is not None:
                    emit('kbd', l)
                lang = l
            c = bool(_user32.GetKeyState(0x14) & 1)
            if caps is not None and c != caps:
                emit('caps', c)
            caps = c
            if n % 4 == 0:
                p = {'mic': in_use('microphone'), 'cam': in_use('webcam')}
                if p != priv:
                    emit('privacy', p)
                    priv = p
        except Exception:
            log.exception('watch')
        n += 1
        time.sleep(0.25)


# ---------------------------------------------------------------- Claude Code without hooks: tail the transcripts
def transcript_events(d):
    """One transcript line -> hook-shaped events (same shape the /claude endpoint gets)."""
    if d.get('isSidechain') or d.get('isMeta'):
        return []
    m, base = d.get('message') or {}, {'session_id': d.get('sessionId'), 'cwd': d.get('cwd')}
    content = m.get('content')
    if d.get('type') == 'user':
        if isinstance(content, list):
            if any(c.get('type') == 'tool_result' for c in content if isinstance(c, dict)):
                return []
            content = ' '.join(c.get('text', '') for c in content if isinstance(c, dict) and c.get('type') == 'text')
        if isinstance(content, str) and content.startswith('[Request interrupted'):  # Esc in Claude Code
            return [{**base, 'hook_event_name': 'Stop', 'interrupted': True, 'last_assistant_message': ''}]
        if isinstance(content, str) and content.strip() and not content.lstrip().startswith('<'):
            return [{**base, 'hook_event_name': 'UserPromptSubmit', 'prompt': content}]
        return []
    if d.get('type') != 'assistant' or not isinstance(content, list):
        return []
    out = [{**base, 'hook_event_name': 'PreToolUse', 'tool_name': c.get('name', ''), 'tool_input': c.get('input') or {}}
           for c in content if isinstance(c, dict) and c.get('type') == 'tool_use']
    if m.get('stop_reason') == 'end_turn':
        text = '\n'.join(c.get('text', '') for c in content if isinstance(c, dict) and c.get('type') == 'text')
        out.append({**base, 'hook_event_name': 'Stop', 'last_assistant_message': text})
    return out


class _Tail:
    """Follows a set of append-only .jsonl files. Files that exist at startup are read from their end; files
    created later from the start. listing() runs every 5 s; between, only files active in the last 10 min."""
    def __init__(self, listing, on_line):
        self.listing, self.on_line, self.offs, self.first, self.grew, self.n = listing, on_line, {}, True, {}, 0

    def step(self):
        now = time.time()
        paths = self.listing() if self.n % 5 == 0 else [p for p, t in self.grew.items() if now - t < 600]
        self.n += 1
        for path in paths:
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            if not self.first and size != self.offs.get(path):
                self.grew[path] = now
            if path not in self.offs:
                self.offs[path] = size if self.first else 0
            if size <= self.offs[path]:
                self.offs[path] = min(self.offs[path], size)
                continue
            with open(path, 'rb') as f:
                f.seek(self.offs[path])
                chunk = f.read(size - self.offs[path])
            end = chunk.rfind(b'\n') + 1  # only complete lines; the rest is read next time
            self.offs[path] += end
            for line in chunk[:end].decode('utf-8', 'replace').splitlines():
                try:
                    self.on_line(path, json.loads(line))
                except (ValueError, AttributeError, TypeError):
                    pass
        self.first = False


def _claude_transcripts(emit, cfg):
    """Claude Code (~/.claude/projects/*/*.jsonl) and Codex (~/.codex/sessions/Y/M/D/*.jsonl) sessions show up
    without any hooks. Both feed the same 'claude' event; Codex events carry agent='codex'."""
    root = os.path.join(os.path.expanduser('~'), '.claude', 'projects')
    claude = _Tail(lambda: glob.glob(os.path.join(root, '*', '*.jsonl')),
                   lambda path, d: [emit('claude', ev) for ev in transcript_events(d)])
    codex_root = os.path.join(os.environ.get('CODEX_HOME') or os.path.join(os.path.expanduser('~'), '.codex'), 'sessions')
    metas = {}

    def codex_listing():
        # ponytail: only today's and yesterday's folders; a session resumed days later is missed until restarted
        days = {time.strftime('%Y/%m/%d', time.localtime(time.time() - s)) for s in (0, 86400)}
        return [p for day in days for p in glob.glob(os.path.join(codex_root, *day.split('/'), '*.jsonl'))]

    def codex_line(path, d):
        if path not in metas:
            metas[path] = codex_meta(path)
        if metas[path] is not None:  # None = a sub-agent's rollout, not a session the user drives
            for ev in codex_events(d, metas[path]):
                emit('claude', ev)
    codex = _Tail(codex_listing, codex_line)
    n = 0
    while True:
        for name, tail in (('claude', claude), ('codex', codex)):
            try:
                first = tail.first
                tail.step()
                if first:
                    log.info('%s transcript watcher following %d files', name, len(tail.offs))
            except Exception:
                log.exception('%s transcripts', name)
        try:
            live = live_sessions()
            if live is not None:
                emit('claude_live', live)
            if n % 10 == 0:  # Codex has no pid files: when no codex process is left, its pills can go
                emit('codex_live', any('codex' in (p.info['name'] or '').lower() for p in psutil.process_iter(['name'])))
        except Exception:
            log.exception('live sessions')
        n += 1
        time.sleep(1)


def codex_meta(path):
    """{'session_id', 'cwd', 'agent'} from a Codex rollout's first line (session_meta); None for sub-agent rollouts."""
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            p = json.loads(f.readline()).get('payload') or {}
    except (OSError, ValueError):
        p = {}
    src = p.get('source')
    if isinstance(src, dict) and 'subagent' in src:
        return None
    sid = p.get('id') or p.get('session_id') or os.path.basename(path)[-41:-5]  # rollout-<time>-<uuid>.jsonl
    return {'session_id': 'codex-' + sid, 'cwd': p.get('cwd', ''), 'agent': 'codex'}


_CODEX_TOOLS = {'exec': 'Bash', 'exec_command': 'Bash', 'shell': 'Bash', 'local_shell': 'Bash', 'js': 'Run',
                'apply_patch': 'Edit', 'web_search': 'WebSearch', 'view_image': 'Read', 'update_plan': 'Plan'}


def codex_events(d, base):
    """One Codex rollout line -> hook-shaped events. Handles the CLI (user_message/exec_approval_request/turn_aborted)
    and the newer app format (item_completed UserMessage, custom_tool_call 'exec')."""
    p, t = d.get('payload') or {}, d.get('type')
    pt = p.get('type')
    if t == 'event_msg':
        if pt == 'user_message' or (pt == 'item_completed' and (p.get('item') or {}).get('type') == 'UserMessage'):
            text = p.get('message') if pt == 'user_message' else ' '.join(
                c.get('text', '') for c in p['item'].get('content') or [] if isinstance(c, dict))
            if text and text.strip() and not text.lstrip().startswith('<'):
                return [{**base, 'hook_event_name': 'UserPromptSubmit', 'prompt': text}]
        elif pt == 'task_complete':
            return [{**base, 'hook_event_name': 'Stop', 'last_assistant_message': p.get('last_agent_message') or ''}]
        elif pt == 'turn_aborted':
            return [{**base, 'hook_event_name': 'Stop', 'interrupted': True, 'last_assistant_message': ''}]
        elif pt in ('exec_approval_request', 'apply_patch_approval_request', 'request_user_input', 'elicitation_request'):
            return [{**base, 'hook_event_name': 'Notification', 'message': 'Codex needs your approval'}]
    elif t == 'response_item' and pt in ('function_call', 'custom_tool_call', 'local_shell_call'):
        name = p.get('name') or 'shell'
        if name.startswith('request_user_input'):
            return [{**base, 'hook_event_name': 'Notification', 'message': 'Codex is asking you something'}]
        raw = p.get('arguments') if 'arguments' in p else p.get('input') or ''
        try:
            args = json.loads(raw) if isinstance(raw, str) else raw or {}
        except ValueError:
            args = {}
        if not isinstance(args, dict):
            args = {}
        cmd = args.get('cmd') or args.get('command') or (p.get('action') or {}).get('command')
        if isinstance(cmd, list):  # ['powershell', '-Command', 'ls'] -> 'ls'
            cmd = cmd[-1] if len(cmd) > 2 and cmd[1] in ('-lc', '-c', '-Command', '/c') else ' '.join(cmd)
        if not cmd and isinstance(raw, str):  # the app's 'exec' tool takes JS that calls tools.exec_command({cmd: "..."})
            m = re.search(r'''\bcmd\s*:\s*(["'`])(.+?)(?<!\\)\1''', raw)
            cmd = m.group(2).replace('\\n', '\n').replace('\\\\', '\\').replace('\\"', '"') if m else ''
        inp = {'command': cmd} if cmd else {}
        if name == 'apply_patch' or '*** Begin Patch' in str(raw):
            m = re.search(r'\*\*\* (?:Update|Add|Delete) File: ([^\n"\'`]+?)(?:\\n|\n|["\'`]|$)', str(raw))
            name, inp = 'apply_patch', ({'file_path': m.group(1).strip()} if m else {})
        return [{**base, 'hook_event_name': 'PreToolUse', 'tool_name': _CODEX_TOOLS.get(name, name), 'tool_input': inp}]
    return []


# ---------------------------------------------------------------- internet / VPN
_VPN_WORDS = ('tun', 'tap', 'wintun', 'wireguard', 'vpn', 'v2ray', 'xray', 'sing', 'clash', 'nekoray', 'hiddify',
              'outline', 'openvpn', 'warp', 'proton', 'mullvad', 'nord', 'tailscale', 'zerotier')


def tunnel():
    """Name of an active VPN tunnel or local proxy (v2rayN/Nekoray-style 127.0.0.1 system proxy), else ''.
    A TUN adapter (wintun, WireGuard, sing-box, xray) has no MAC; TAP-Windows adapters use the 00-FF OUI."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Internet Settings') as k:
            if winreg.QueryValueEx(k, 'ProxyEnable')[0]:
                srv = str(winreg.QueryValueEx(k, 'ProxyServer')[0])
                if re.search(r'(^|[=;/])(127\.\d+\.\d+\.\d+|localhost|\[?::1\]?)(:|$)', srv):
                    return 'Proxy'
    except OSError:
        pass
    stats, addrs = psutil.net_if_stats(), psutil.net_if_addrs()
    for name, a in addrs.items():
        st = stats.get(name)
        if not st or not st.isup or name.lower().startswith(('loopback', 'vethernet')):
            continue
        macs = [x.address for x in a if x.family == psutil.AF_LINK]
        ipv4 = [x.address for x in a if x.family == socket.AF_INET and not x.address.startswith('169.254.')]
        if ipv4 and (not macs or macs[0].upper().startswith('00-FF-') or any(w in name.lower() for w in _VPN_WORDS)):
            return name
    return ''


def _probe(url, want=None):
    """True if url answers (status < 500, and the body starts with `want` when given)."""
    import urllib.request, urllib.error
    try:
        req = urllib.request.Request(url, method='GET' if want else 'HEAD', headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=6) as r:  # urllib follows the Windows system proxy, like browsers
            return not want or r.read(64).decode('ascii', 'replace').startswith(want)
    except urllib.error.HTTPError as e:
        return e.code < 500
    except Exception:
        return False


def net_state(global_ok, open_ok, domestic_ok, tun):
    """-> 'vpn' | 'vpn_blocked' | 'online' | 'intranet' | 'offline'.
    vpn_blocked = a tunnel is up and the internet works, but filtered sites still fail (VPN not passing)."""
    if global_ok or open_ok:
        if tun:
            return 'vpn' if open_ok else 'vpn_blocked'
        return 'online'
    return 'intranet' if domestic_ok else 'offline'


def _internet(emit, cfg):
    """Every 30 s (8 s while not fully online, at once when an address or the tunnel changes) probes in parallel:
    neutral connectivity checks, filtered sites (Telegram, YouTube) and, only when both fail, domestic sites.
    ponytail: URL lists in config.json (net_global / net_filtered / net_domestic) are the calibration knob."""
    from concurrent.futures import ThreadPoolExecutor
    kick = threading.Event()

    def addr_changes():
        while ctypes.windll.iphlpapi.NotifyAddrChange(None, None) == 0:
            kick.set()
    threading.Thread(target=addr_changes, daemon=True).start()
    pool = ThreadPoolExecutor(8)
    ok = lambda fs: any(f.result() for f in fs)
    sent, tun, due = None, None, 0
    while True:
        try:
            t = tunnel()
            if t != tun or kick.is_set() or time.time() >= due:
                if kick.is_set():
                    time.sleep(1.5)  # let DHCP/DNS settle after a change
                kick.clear()
                tun, t0 = tunnel(), time.time()
                g = [pool.submit(_probe, u, w) for u, w in cfg['net_global']]
                o = [pool.submit(_probe, u) for u in cfg['net_filtered']]
                g_ok, o_ok = ok(g), ok(o)
                d_ok = not (g_ok or o_ok) and ok([pool.submit(_probe, u) for u in cfg['net_domestic']])
                state = {'state': net_state(g_ok, o_ok, d_ok, tun), 'tunnel': tun}
                if state != sent:
                    log.info('internet: %s (%d ms)', state, (time.time() - t0) * 1000)
                    emit('net', state)
                    sent = state
                due = time.time() + (30 if state['state'] in ('online', 'vpn') else 8)
        except Exception:
            log.exception('internet')
            due = time.time() + 30
        kick.wait(3)  # the tunnel check is cheap (registry + adapter list): every 3 s


def live_sessions():
    """Session ids of Claude Code processes still running, from ~/.claude/sessions/<pid>.json.
    None when that folder is missing (older Claude Code), so callers fall back to the idle timeout."""
    d = os.path.join(os.path.expanduser('~'), '.claude', 'sessions')
    if not os.path.isdir(d):
        return None
    live = set()
    for path in glob.glob(os.path.join(d, '*.json')):
        try:
            with open(path, encoding='utf-8') as f:
                s = json.load(f)
            if psutil.pid_exists(int(s['pid'])):  # ponytail: pid reuse can keep a dead one alive; idle timeout still ends it
                live.add(s['sessionId'])
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return live


# ---------------------------------------------------------------- Telegram Desktop (own popups, no Windows toasts)
_TG_FLAGS = {'Pinned', 'Seen', 'Not seen', 'Muted', 'Premium', 'Verified', 'Scam', 'Fake', 'Mentioned', 'Received'}


def telegram_row(row):
    """Accessible name of a Telegram chat-list row -> (chat, last message, muted).
    e.g. 'Group, Family, 2 unread messages, Hi there, at 1:05 PM'."""
    parts = [p.strip() for p in row.split(', ')]
    if row.startswith('Folder'):  # the 'Archived chats' row
        return '', '', True
    if parts and parts[0] in ('Channel', 'Group', 'Bot'):
        parts = parts[1:]
    if not parts:
        return '', '', False
    rest = [p for p in parts[1:] if p not in _TG_FLAGS and not re.match(r'^\d+ (unread|new) ', p)
            and not p.startswith('Reactions:') and not re.match(r'^(\d+/\d+/\d+ )?at \d', p)]
    return parts[0], ' '.join(', '.join(rest).split()), 'Muted' in parts


def _telegram(emit, cfg):
    """Telegram Desktop with Windows notifications off only draws its own popups. Its window title carries the
    unread total; when that grows, the chat list (exposed through UI Automation for screen readers) is
    re-read and the rows that changed become island notifications."""
    try:
        import comtypes, comtypes.client
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError:
            pass  # importing comtypes in this thread already initialized COM here
        try:  # bundled with the build; generating it at runtime in the frozen app blocks the import lock
            from comtypes.gen import UIAutomationClient as U
        except ImportError:
            comtypes.client.GetModule('UIAutomationCore.dll')
            from comtypes.gen import UIAutomationClient as U
        ua = comtypes.client.CreateObject(U.CUIAutomation, interface=U.IUIAutomation)
        chats_cond = ua.CreatePropertyCondition(U.UIA_ClassNamePropertyId, 'class Dialogs::InnerWidget')
    except Exception:
        return log.exception('telegram: UI Automation unavailable')

    def rows(hwnd):
        box = ua.ElementFromHandle(hwnd).FindFirst(U.TreeScope_Descendants, chats_cond)
        if not box:
            return []
        arr = box.FindAll(U.TreeScope_Children, ua.CreateTrueCondition())
        return [arr.GetElement(i).CurrentName or '' for i in range(min(arr.Length, 40))]

    pids, last, prev, n = set(), None, None, 0
    while True:
        try:
            if n % 10 == 0:
                pids = {p.pid for p in psutil.process_iter(['name']) if (p.info['name'] or '').lower() == 'telegram.exe'}
            n += 1
            found = []

            def cb(hwnd, _):
                pid = wintypes.DWORD()
                _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value in pids:
                    buf = ctypes.create_unicode_buffer(256)
                    _user32.GetWindowTextW(hwnd, buf, 256)
                    m = re.search(r'\((\d+)\)\s*$', buf.value)
                    if m or '–' in buf.value or buf.value == 'Telegram':
                        found.append((hwnd, int(m.group(1)) if m else 0))
                return True
            if pids:
                _user32.EnumWindows(_ENUM(cb), 0)
            if not found:
                last = prev = None
            else:
                hwnd, count = found[0]
                if count != last or prev is None:
                    if last is not None and count > last:
                        time.sleep(0.4)  # let the list reorder
                    cur = rows(hwnd)
                    if prev is not None and last is not None and count > last                             and time.time() - _last_telegram_toast > 5:  # native toasts already cover it
                        old = {telegram_row(r)[0]: r for r in prev}
                        for r in cur[:25]:  # pinned chats stay on top, so look past them
                            chat, text, muted = telegram_row(r)
                            if chat and r != old.get(chat) and not muted:
                                log.info('telegram message from %r', chat)
                                emit('notify', {'app': 'Telegram', 'title': chat, 'body': text, 'icon': b''})
                    prev, last = cur, count
        except Exception:
            log.exception('telegram')
            prev = None
        time.sleep(1)


# ---------------------------------------------------------------- battery
class _POWER(ctypes.Structure):
    _fields_ = [('ac', ctypes.c_ubyte), ('flag', ctypes.c_ubyte), ('pct', ctypes.c_ubyte), ('saver', ctypes.c_ubyte),
                ('life', wintypes.DWORD), ('full', wintypes.DWORD)]


def _battery(emit, cfg):
    last, warned = None, 101
    while True:
        s = _POWER()
        ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s))
        if s.flag != 128 and s.pct <= 100:  # 128 = no battery
            now = (s.pct, s.ac == 1)
            if now != last:
                emit('power', {'pct': s.pct, 'charging': s.ac == 1})
                if last is not None and now[1] != last[1]:
                    emit('battery', {'pct': s.pct, 'charging': now[1]})
            if s.ac == 1:
                warned = 101
            elif s.pct <= cfg['low_battery'] and s.pct <= warned - 5:
                warned = s.pct
                emit('battery', {'pct': s.pct, 'charging': False, 'low': True})
            last = now
        time.sleep(5)


if __name__ == '__main__':  # self-check
    s = (0, 0, False)
    for busy, want in [(1, False), (1, True), (0, True), (1, True), (0, True), (0, True), (0, False)]:
        s = rec_step(busy, *s)
        assert s[2] == want, (busy, s)
    assert keyboard_lang(), 'keyboard layout'
    b = {'sessionId': 's', 'cwd': 'D:/p'}
    assert transcript_events({**b, 'type': 'user', 'message': {'content': 'fix the bug'}})[0]['prompt'] == 'fix the bug'
    assert transcript_events({**b, 'type': 'user', 'message': {'content': '<command-name>/model'}}) == []
    assert transcript_events({**b, 'type': 'user', 'message': {'content': [{'type': 'tool_result'}]}}) == []
    ev = transcript_events({**b, 'type': 'assistant', 'message': {'stop_reason': 'tool_use', 'content': [
        {'type': 'tool_use', 'name': 'Edit', 'input': {'file_path': 'a.py'}}]}})
    assert ev[0]['hook_event_name'] == 'PreToolUse' and ev[0]['tool_name'] == 'Edit'
    ev = transcript_events({**b, 'type': 'assistant', 'message': {'stop_reason': 'end_turn', 'content': [
        {'type': 'text', 'text': 'Done.'}]}})
    assert ev == [{**{'session_id': 's', 'cwd': 'D:/p'}, 'hook_event_name': 'Stop', 'last_assistant_message': 'Done.'}]
    assert transcript_events({**b, 'type': 'user', 'message': {'content': [
        {'type': 'text', 'text': '[Request interrupted by user]'}]}})[0].get('interrupted')
    assert telegram_row('M Pourhossein, Seen, guide.pdf, at 10:44 AM') == ('M Pourhossein', 'guide.pdf', False)
    assert telegram_row('Group, خانواده, 2 unread messages, سلام، خوبی؟, at 1:05 PM') == ('خانواده', 'سلام، خوبی؟', False)
    assert telegram_row('Channel, مهندس نویس, Muted')[2]
    assert telegram_row('Folder Archived chats')[2] and telegram_row('Folder, Archived chats')[2]
    assert telegram_row('Group, 100 toomani, Pinned, Mentioned, امیر: Video, Received, at 9:53 AM') == ('100 toomani', 'امیر: Video', False)
    assert telegram_row('Channel, پروکسی, Muted, Pinned, 11 new messages, سلام') == ('پروکسی', 'سلام', True)
    assert telegram_row('بابا, Seen, Photo, 10/12/2026 at 4:33 PM') == ('بابا', 'Photo', False)
    cb = {'session_id': 'codex-x', 'cwd': 'D:/p', 'agent': 'codex'}
    ev = codex_events({'type': 'event_msg', 'payload': {'type': 'user_message', 'message': 'hi'}}, cb)
    assert ev[0]['hook_event_name'] == 'UserPromptSubmit' and ev[0]['prompt'] == 'hi' and ev[0]['agent'] == 'codex'
    ev = codex_events({'type': 'event_msg', 'payload': {'type': 'item_completed', 'item': {
        'type': 'UserMessage', 'content': [{'type': 'text', 'text': 'fix it'}]}}}, cb)
    assert ev[0]['prompt'] == 'fix it'
    ev = codex_events({'type': 'response_item', 'payload': {'type': 'custom_tool_call', 'name': 'exec',
                       'input': 'await tools.exec_command({cmd:"git status", timeout: 5})'}}, cb)
    assert ev[0]['tool_name'] == 'Bash' and ev[0]['tool_input'] == {'command': 'git status'}, ev
    ev = codex_events({'type': 'response_item', 'payload': {'type': 'function_call', 'name': 'shell',
                       'arguments': '{"command": ["powershell", "-Command", "ls"]}'}}, cb)
    assert ev[0]['tool_input'] == {'command': 'ls'}, ev
    ev = codex_events({'type': 'response_item', 'payload': {'type': 'custom_tool_call', 'name': 'apply_patch',
                       'input': '*** Begin Patch\n*** Update File: D:/a/b.py\n@@'}}, cb)
    assert ev[0]['tool_name'] == 'Edit' and ev[0]['tool_input'] == {'file_path': 'D:/a/b.py'}, ev
    assert codex_events({'type': 'event_msg', 'payload': {'type': 'task_complete', 'last_agent_message': 'ok'}}, cb)[0][
        'last_assistant_message'] == 'ok'
    assert codex_events({'type': 'event_msg', 'payload': {'type': 'turn_aborted'}}, cb)[0]['interrupted']
    assert codex_events({'type': 'event_msg', 'payload': {'type': 'exec_approval_request'}}, cb)[0][
        'hook_event_name'] == 'Notification'
    assert codex_events({'type': 'event_msg', 'payload': {'type': 'token_count'}}, cb) == []
    assert net_state(True, True, False, 'WireGuard') == 'vpn' and net_state(True, False, False, 'Proxy') == 'vpn_blocked'
    assert net_state(True, False, False, '') == 'online' and net_state(False, True, False, '') == 'online'
    assert net_state(False, False, True, '') == 'intranet' and net_state(False, False, False, 'x') == 'offline'
    print('tunnel:', repr(tunnel()))
    print('ok; paired bt:', len(bt_devices()), '| mic in use:', in_use('microphone'), '| cam:', in_use('webcam'),
          '| kbd:', keyboard_lang())
