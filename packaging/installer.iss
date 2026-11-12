; Inno Setup installer for Fleet Manager Pro (Windows desktop).
; Build:  "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" /DAppVersion=2.1 packaging\installer.iss
; Installs per user (no administrator rights needed) into %LOCALAPPDATA%\Programs\Fleet Manager Pro.
; Data is not stored in the install folder, so upgrades and uninstalls never touch the database.

#ifndef AppVersion
  #define AppVersion "0.0"
#endif
#define AppName "Fleet Manager Pro"
#define AppExe "FleetManagerPro.exe"

[Setup]
AppId={{6F2C1E8A-3B1D-4C55-9E27-0F3A5C7D9B11}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Regards Pvt Ltd
AppCopyright=Regards Pvt Ltd. Developer: Stanley Mutocho
AppContact=Stanley Mutocho
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=FleetManagerPro-{#AppVersion}-Setup
SetupIconFile=..\fleet_manager\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
; refresh Windows' icon cache so taskbar pins and shortcuts show the new icon after an update
ChangesAssociations=yes

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\FleetManagerPro\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Start {#AppName}"; Flags: nowait postinstall skipifsilent
; automatic updates run this installer silently with /RELAUNCH=1 and expect the app to open again
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: Relaunch

[Code]
function Relaunch: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:RELAUNCH|0}') = '1');
end;
