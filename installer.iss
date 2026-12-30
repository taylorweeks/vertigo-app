; Inno Setup script: per-user install (no admin prompt), Start menu + optional desktop shortcut.
; Built by CI:  iscc /DAppVersion=0.1.0 installer.iss

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppName "Vertigo Strategies"
#define AppExe "Vertigo Strategies.exe"

; Your data lives in %LOCALAPPDATA%\Vertigo Strategies and is kept when the app is uninstalled or updated.

[Setup]
AppId={{6E7C2B1A-6F0D-4D5B-9E2A-3B9A7C5D1F42}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppName}
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=dist
OutputBaseFilename=Vertigo-Strategies-Setup
UsePreviousAppDir=yes
RestartApplications=no
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

; the files of the version before go first: nothing of an older app stays behind
[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\Vertigo Strategies\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Open {#AppName}"; Flags: nowait postinstall skipifsilent
; the app updating itself runs this silently with /RELAUNCH=1 ("Restart to update") or /RELAUNCH=0 (on close)
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: RelaunchWanted

[Code]
function RelaunchWanted: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:RELAUNCH|0}') = '1');
end;

