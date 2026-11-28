# Changelog

## 2.6.0
- Real Acrylic blur: every pill gets its own DWM backdrop window, inset so the system's fixed corners sit inside the pill's rounding. Windows 10 (no DWM rounded corners) gets no blur instead of square corners.
- Glass cards and see-through pill backgrounds.
- Focus tile: holds notifications back (and turns on Windows Do Not Disturb) until a timer ends or you turn it off.
- Removed the date from the panel header.

## 2.5.0
- Glass look with a real blur behind it; see-through is switched on once for existing installs.

## 2.4.0
- Edge mode: right-click the notch to fold it into a thin strip on the top edge.
- Transparency slider (20-95 %) and tray toggle.
- Pinned apps in the notch and panel dock, drag-and-drop pinning.
- Notch size 70-160 %.
- Charging animation.
- Internet / VPN state icon with configurable probe URLs.
- Setup built with Inno Setup (dynamic only, or with the file type icon pack).

## 2.0 - 2.3
- Rewrite as a PySide6 app with a notch and quick settings (Bluetooth, Wi-Fi, microphone mute, volume, brightness).
- Notification pills: Windows toasts, Telegram unread (UI Automation), Claude Code and Codex sessions, music, screen recording, keyboard layout, Caps Lock.
- Microphone / camera in-use dots, battery pill, light and dark themes following Windows.
- Local HTTP endpoint on 127.0.0.1:47890 and optional Claude Code hooks.
