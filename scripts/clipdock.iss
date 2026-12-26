; Packages dist\ClipDock into dist\ClipDock-Setup.exe.
; Run scripts\build_installer.ps1 rather than this file, so the build is fresh.

#define ProductName "ClipDock"
#define ProductVersion "0.6.0"
#define ProductPublisher "ClipDock"
#define ProductSite "https://getclipdock.github.io/"
#define ProductPage "https://github.com/Abdalllah10Ahmed/ClipDock"
#define ProductExeName "ClipDock.exe"
; Never change this: Windows recognises an existing installation by it.
#define ProductAppId "{{00AB9811-ADF8-4A3C-AC93-3CDACB060EF1}"

[Setup]
AppId={#ProductAppId}
AppName={#ProductName}
AppVersion={#ProductVersion}
AppVerName={#ProductName} {#ProductVersion}
AppPublisher={#ProductPublisher}
AppPublisherURL={#ProductSite}
AppSupportURL={#ProductSite}#questions
AppUpdatesURL={#ProductPage}/releases
AppContact=abdallah10ahmed10@gmail.com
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
; Light or dark, whichever Windows is set to.
WizardStyle=modern dynamic windows11 hidebevels
WizardImageFile=installer\side.png
WizardImageFileDynamicDark=installer\side.png
WizardSmallImageFile=installer\logo.png
WizardSmallImageFileDynamicDark=installer\logo.png
; Two pages, a folder and two boxes to tick, and then it installs.
DisableReadyPage=yes
CloseApplications=yes
RestartApplications=no
SetupLogging=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
SetupWindowTitle=%1
WizardSelectDir=Where should [name] go?
SelectDirDesc=It installs for you only and does not need an administrator.
SelectDirLabel3=This folder is fine for most people.
SelectDirBrowseLabel=To put it somewhere else, click Browse.
WizardSelectTasks=Two small choices
SelectTasksDesc=You need neither. ClipDock is always in the Start menu.
SelectTasksLabel2=Tick what you would like:
WizardInstalling=Installing [name]
InstallingLabel=This takes less than a minute.
FinishedHeadingLabel=[name] is ready
FinishedLabel=Paste a link, get the file.%n%nThe first time you open it, ClipDock shows how it works and offers the one thing it still needs.
FinishedLabelNoIcons=Paste a link, get the file.
ClickFinish=To remove it one day, use Installed apps in the settings of Windows. Your downloaded files always stay.

[Tasks]
Name: "desktopicon"; Description: "Put ClipDock on the desktop"; Flags: unchecked
; Named differently from 0.5, where it was ticked for everyone.  Setup would
; otherwise remember that as a choice people had made.
Name: "openatsignin"; Description: "Open ClipDock when I sign in to Windows"; Flags: unchecked

[InstallDelete]
; Parts of an older version must not mix with the new one.
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\vendor"
Type: filesandordirs; Name: "{app}\assets"
Type: filesandordirs; Name: "{app}\browser"
Type: files; Name: "{app}\README.md"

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
Filename: "{app}\{#ProductExeName}"; Description: "Open {#ProductName} now"; Flags: nowait postinstall skipifsilent
; An update from inside ClipDock runs silently, and should end where it began.
Filename: "{app}\{#ProductExeName}"; Flags: nowait; Check: WizardSilent

[UninstallDelete]
; What arrived of FFmpeg, if it was never finished.  Everything else stays.
Type: files; Name: "{localappdata}\{#ProductName}\runtime\ffmpeg*.zip.part"

[Code]
procedure CurPageChanged(CurPageID: Integer);
begin
  { There is no page after this one that would ask again. }
  if CurPageID = wpSelectTasks then
    WizardForm.NextButton.Caption := SetupMessage(msgButtonInstall);
end;
