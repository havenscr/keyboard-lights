; The setup file. It installs for one user, needs no administrator rights, and keeps no service running.
; Built by installer/build.py.
#define Name "Keyboard Lights"

[Setup]
AppId={{7C1E3E0B-6B1D-4B0E-9C55-2F7D5C0A8E41}
AppName={#Name}
AppVersion={#Version}
AppVerName={#Name} {#Version}
AppPublisher=Reid Havens
AppPublisherURL=https://github.com/havenscr/keyboard-lights
AppSupportURL=https://github.com/havenscr/keyboard-lights/issues
VersionInfoVersion={#Version}
DefaultDirName={localappdata}\Programs\{#Name}
DisableProgramGroupPage=yes
; No choice of folder: [InstallDelete] and [UninstallDelete] may only ever empty folders that this setup made.
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
LicenseFile=..\LICENSE
SetupIconFile=keyboard-lights.ico
UninstallDisplayIcon={app}\keyboard-lights.ico
WizardStyle=modern
Compression=lzma2
SolidCompression=yes
CloseApplications=no
OutputDir=..\build
OutputBaseFilename=KeyboardLights_{#Version}_x64-setup

[Tasks]
Name: autostart; Description: "Start it when I sign in to Windows"

[InstallDelete]
; Files of an older version that no longer exist must not stay. Your settings are in another folder.
Type: filesandordirs; Name: "{app}\program"
Type: filesandordirs; Name: "{app}\libraries"
Type: filesandordirs; Name: "{app}\python"

[Files]
Source: "..\build\app\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{userprograms}\{#Name}"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\program\lights.py"" open"; WorkingDir: "{app}\program"; IconFilename: "{app}\keyboard-lights.ico"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "{#Name}"; ValueData: """{app}\python\pythonw.exe"" ""{app}\program\lights.py"""; Flags: uninsdeletevalue; Tasks: autostart
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "{#Name}"; Flags: deletevalue; Tasks: not autostart

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\program\lights.py"" open"; WorkingDir: "{app}\program"; Description: "Start Keyboard Lights"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\program"
Type: filesandordirs; Name: "{app}\libraries"
Type: filesandordirs; Name: "{app}\python"

[Code]
const
  StillRuns = 'Keyboard Lights is still running and does not stop. Restart the PC, then try again. Nothing was changed.';

// The running program gives the keyboard its own colors back before it ends.
// False: it still runs, so its files must not be touched.
function Quit: Boolean;
var
  Code: Integer;
begin
  Result := True;
  if FileExists(ExpandConstant('{app}\program\lights.py')) then
    if Exec(ExpandConstant('{app}\python\pythonw.exe'), '"' + ExpandConstant('{app}\program\lights.py') + '" quit', '', SW_HIDE, ewWaitUntilTerminated, Code) then
      Result := Code <> 3;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if not Quit then
    Result := StillRuns;
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
begin
  if Step = usUninstall then
    if not Quit then
    begin
      SuppressibleMsgBox(StillRuns, mbError, MB_OK, IDOK);
      Abort;
    end;
end;
