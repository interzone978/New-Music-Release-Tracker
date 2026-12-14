; Music Release Tracker - installer script for Inno Setup (free: https://jrsoftware.org/isdl.php)
; Build it by double-clicking build_installer.bat, or open this file in Inno Setup and press Compile.
; Needs dist\MusicReleaseTracker.exe, which build_exe.bat makes.

#define AppName "Music Release Tracker"
#define AppVersion "1.0"
#define AppExe "MusicReleaseTracker.exe"

[Setup]
AppId={{6F1D2B4A-3C5E-4B7A-9E21-7A4C0D8F5B13}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Music Release Tracker
; Installs for the current user only: no administrator prompt, and the folder is
; writable, so your collection database can live right next to the program.
PrivilegesRequired=lowest
DefaultDirName={userpf}\MusicReleaseTracker
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\{#AppExe}
OutputDir=installer
OutputBaseFilename=MusicReleaseTrackerSetup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "dist\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Open {#AppName} now"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; Switch off the automatic daily check. Your collection (musictracker.db) is NOT deleted.
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -Command ""Unregister-ScheduledTask -TaskName 'MusicReleaseChecker' -Confirm:$false -ErrorAction SilentlyContinue"""; Flags: runhidden; RunOnceId: "RemoveDailyCheck"

[Code]
// Offer to bring an existing collection along: if the installer finds a
// musictracker.db next to itself, it is copied beside the program.
procedure CurStepChanged(CurStep: TSetupStep);
var
  Source: String;
begin
  if CurStep = ssPostInstall then
  begin
    Source := ExpandConstant('{src}\musictracker.db');
    if FileExists(Source) and (not FileExists(ExpandConstant('{app}\musictracker.db'))) then
      FileCopy(Source, ExpandConstant('{app}\musictracker.db'), True);
  end;
end;
