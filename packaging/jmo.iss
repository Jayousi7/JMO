; Windows installer. Needs dist\JMO from tools/build_app.py:
;   iscc /DVersion=0.1.0 packaging\jmo.iss
#ifndef Version
  #error Give the version: iscc /DVersion=0.1.0 packaging\jmo.iss
#endif

[Setup]
AppId={{6E0B4B0B-3C1D-4E57-9C36-5B1C6B0E7A4D}
AppName=JMO
AppVersion={#Version}
AppPublisher=JMO
AppPublisherURL=https://github.com/Jayousi7/JMO
DefaultDirName={localappdata}\Programs\JMO
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
DisableProgramGroupPage=yes
DisableDirPage=auto
CloseApplications=yes
RestartApplications=no
UninstallDisplayIcon={app}\JMO.exe
SetupIconFile=..\build\jmo.ico
OutputDir=..\dist
OutputBaseFilename=JMO-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: desktop; Description: "Put JMO on the desktop"; Flags: unchecked

[InstallDelete]
; Files of an older version that the new one no longer has
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\JMO\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
; The comment is JMO's own mark (platform/shortcut.py), so it may redraw them in the user's colors.
Name: "{userprograms}\JMO"; Filename: "{app}\JMO.exe"; WorkingDir: "{app}"; Comment: "JMO, your desktop robot"; AppUserModelID: "JMO.Desktop"
Name: "{userdesktop}\JMO"; Filename: "{app}\JMO.exe"; WorkingDir: "{app}"; Comment: "JMO, your desktop robot"; AppUserModelID: "JMO.Desktop"; Tasks: desktop

[Registry]
; "Start JMO when I log in" is set by JMO itself; an uninstall should end it. Notes are kept.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "JMO"; Flags: dontcreatekey uninsdeletevalue

[Run]
Filename: "{app}\JMO.exe"; Description: "Start JMO"; Flags: nowait postinstall skipifsilent
