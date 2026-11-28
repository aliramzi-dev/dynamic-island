; dynamic installer (Inno Setup 6). Built by build.ps1 -> Desktop\Dynamic-Setup\Dynamic-Setup-<ver>.exe
; Per-user install (no admin prompt), Windows 10 1809+ and Windows 11, x64.
#define Ver GetEnv("DYNAMIC_VERSION")
#if Ver == ""
  #define Ver "0.0.0"
#endif

[Setup]
AppId={{6C1B7E52-9D4A-4E7B-9C1F-D1A7E2D1A001}
AppName=dynamic
AppVersion={#Ver}
AppVerName=dynamic {#Ver}
AppPublisher=dynamic
VersionInfoVersion={#Ver}
DefaultDirName={localappdata}\Programs\dynamic
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
MinVersion=10.0.17763
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputBaseFilename=Dynamic-Setup-{#Ver}
SetupIconFile=assets\dynamic.ico
UninstallDisplayIcon={app}\dynamic.exe
UninstallDisplayName=dynamic (Dynamic Island for Windows)
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
RestartApplications=no

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"

[Types]
Name: "full";    Description: "dynamic + file type icon pack"
Name: "compact"; Description: "dynamic only"

[Components]
Name: "main";  Description: "dynamic (Dynamic Island)"; Types: full compact; Flags: fixed
Name: "icons"; Description: "File type icon pack (83 types: pdf, docx, py, mp4, zip...)"; Types: full

[Tasks]
Name: "desktopicon"; Description: "Desktop shortcut"
Name: "autostart";   Description: "Start with Windows"

[InstallDelete]
; an older build left its own files here; start clean so no stale DLL is loaded
Type: filesandordirs; Name: "{app}\_internal"

[Files]
; build.ps1 has already put hook.js and FileIconPack\ (apply_icons.ps1 + ico\) into dist\dynamic
Source: "dist\dynamic\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Components: main

[Icons]
Name: "{userprograms}\Dynamic"; Filename: "{app}\dynamic.exe"; WorkingDir: "{app}"
Name: "{userdesktop}\Dynamic"; Filename: "{app}\dynamic.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\FileIconPack\apply_icons.ps1"""; StatusMsg: "Applying file type icons..."; Flags: runhidden waituntilterminated; Components: icons
Filename: "{app}\dynamic.exe"; Description: "Start dynamic now"; Flags: postinstall nowait skipifsilent

[UninstallRun]
Filename: "taskkill.exe"; Parameters: "/F /IM dynamic.exe"; Flags: runhidden; RunOnceId: "kill"
Filename: "schtasks.exe"; Parameters: "/Delete /TN dynamic /F"; Flags: runhidden; RunOnceId: "task"
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\FileIconPack\apply_icons.ps1"" -Restore"; Flags: runhidden waituntilterminated; RunOnceId: "icons"

[UninstallDelete]
Type: filesandordirs; Name: "{localappdata}\FileIconPack"

[Registry]
; read by the app on its first run: create the logon task or not
Root: HKCU; Subkey: "Software\dynamic"; ValueType: dword; ValueName: "autostart"; ValueData: "1"; Tasks: autostart; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\dynamic"; ValueType: dword; ValueName: "autostart"; ValueData: "0"; Tasks: not autostart; Flags: uninsdeletekey

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var Code: Integer;
begin
  // a running island holds its DLLs open
  Exec('taskkill.exe', '/F /IM dynamic.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Sleep(500);
  Result := '';
end;
