Dynamic 2.6.0 - a Dynamic Island for Windows 10 / 11 (64-bit)

INSTALL
  Run Dynamic-Setup-*.exe. No administrator rights needed. On the components page choose:
    - dynamic + file type icon pack  (83 file type icons)
    - dynamic only
  You can switch the icon pack on or off later from the tray menu ("File type icons").
  Uninstalling restores the original Windows icons.

PORTABLE
  Copy Portable\dynamic anywhere and run dynamic.exe.
  Icon pack: Portable\dynamic\FileIconPack\apply_icons.ps1 (run it with -Restore to undo).

WHAT IT SHOWS
  - Clock, Bluetooth, Wi-Fi, sound, brightness, battery and quick settings.
  - Internet state: white Wi-Fi icon = online, red = offline, orange = domestic network only.
    A VPN shield replaces it when a tunnel adapter or system proxy is up and filtered sites open
    (orange shield: VPN is up but filtered sites still fail).
  - Claude Code and Codex sessions (running tool, permission requests, final message).
  - Notifications, music, screen recording, keyboard layout, Caps Lock.
  - Pinned apps inside the notch (up to 6 icons next to the clock). Open the notch and press +,
    or drop an exe / shortcut on it. Right-click a pin and choose Unpin to remove it.
  - Notch size: - and + in the panel footer, 70% to 160%.
  - Edge mode: right-click the notch to fold it into a thin strip on the top edge; click the strip to restore it.
  - Transparency: the third panel slider sets background opacity from 20% to 95%.
  - Charging animation when the charger is plugged in.
  - The open notch closes on Esc, when the mouse leaves, or on a click anywhere else.

Config: %APPDATA%\dynamic\config.json    Log: %APPDATA%\dynamic\dynamic.log
