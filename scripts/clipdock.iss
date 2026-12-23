; Packages dist\ClipDock into dist\ClipDock-Setup.exe.
; Run scripts\build_installer.ps1 rather than this file, so the build is fresh.

#define ProductName "ClipDock"
#define ProductVersion "0.6.0"
#define ProductPublisher "ClipDock"
#define ProductExeName "ClipDock.exe"
; Never change this: Windows recognises an existing installation by it.
#define ProductAppId "{{00AB9811-ADF8-4A3C-AC93-3CDACB060EF1}"

[Setup]
AppId={#ProductAppId}
AppName={#ProductName}
AppVersion={#ProductVersion}
AppVerName={#ProductName} {#ProductVersion}
AppPublisher={#ProductPublisher}
VersionInfoVersion={#ProductVersion}
VersionInfoProductVersion={#ProductVersion}
VersionInfoCompany={#ProductPublisher}
VersionInfoDescription={#ProductName} Setup
VersionInfoProductName={#ProductName} Setup
; For this user only, so Windows never asks for an administrator.
DefaultDirName={localappdata}\Programs\{#ProductName}
DefaultGroupName={#ProductName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
OutputDir=..\dist
OutputBaseFilename={#ProductName}-Setup
Compression=lzma2
SolidCompression=no
SetupIconFile=..\assets\app.ico
UninstallDisplayIcon={app}\{#ProductExeName}
WizardStyle=modern
InfoBeforeFile=installer\info-before.txt
CloseApplications=yes
RestartApplications=no
SetupLogging=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
; Named differently from 0.5, where it was ticked for everyone.  Setup would
; otherwise remember that as a choice people had made.
Name: "openatsignin"; Description: "Open ClipDock when I sign in to Windows"; GroupDescription: "Starting:"; Flags: unchecked

[InstallDelete]
; Parts of an older version must not mix with the new one.
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\vendor"

[Files]
Source: "..\dist\{#ProductName}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#ProductName}"; Filename: "{app}\{#ProductExeName}"
Name: "{group}\Uninstall {#ProductName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#ProductName}"; Filename: "{app}\{#ProductExeName}"; Tasks: desktopicon

[Registry]
; clipdock:// links, which the browser button opens.
Root: HKCU; Subkey: "Software\Classes\clipdock"; ValueType: string; ValueName: ""; ValueData: "URL:{#ProductName}"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\clipdock"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\clipdock\shell\open"; ValueType: string; ValueName: "FriendlyAppName"; ValueData: "{#ProductName}"
Root: HKCU; Subkey: "Software\Classes\clipdock\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#ProductExeName}"" ""%1"""
; The second line takes the entry away again when the box is not ticked.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "{#ProductName}"; ValueData: """{app}\{#ProductExeName}"""; Flags: uninsdeletevalue; Tasks: openatsignin
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "{#ProductName}"; Flags: deletevalue; Tasks: not openatsignin

[Run]
Filename: "{app}\{#ProductExeName}"; Description: "Start {#ProductName}"; Flags: nowait postinstall skipifsilent
; An update from inside ClipDock runs silently, and should end where it began.
Filename: "{app}\{#ProductExeName}"; Flags: nowait; Check: WizardSilent
