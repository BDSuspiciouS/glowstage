; Glowstage setup (Inno Setup 7). tools\build.ps1 compiles it:
;   ISCC.exe /DAppVersion=x.y.z /DDistDir=<dist\Glowstage> /DOutputDir=<dist> /DIconFile=<build\icon.ico> tools\glowstage.iss
; It installs the app for all users into Program Files and registers Glowstage Service (it starts
; OpenRGB with administrator rights, installs the app's updates and starts it again if it stops).

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef DistDir
  #define DistDir "..\dist\Glowstage"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist"
#endif
#ifndef IconFile
  #define IconFile "..\build\icon.ico"
#endif

#define AppName "Glowstage"
#define AppExe "Glowstage.exe"
#define AppUserModelId "Glowstage.App"
#define ServiceName "GlowstageService"

[Setup]
; Fixed for good: it is how Windows (and the next setup) knows this is the same program.
AppId={{174EE261-6506-4EB0-871C-2CE0CA6EB685}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Glowstage
AppPublisherURL=https://github.com/BDSuspiciouS/glowstage
AppSupportURL=https://github.com/BDSuspiciouS/glowstage/issues
AppUpdatesURL=https://github.com/BDSuspiciouS/glowstage/releases
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\{#AppExe}
OutputDir={#OutputDir}
OutputBaseFilename=GlowstageSetup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
SetupMutex=GlowstageSetupMutex
; Close a running Glowstage (and anything else holding its files) before the files are replaced.
; Glowstage is started again by the last page, as the person who runs setup, not as administrator.
CloseApplications=yes
RestartApplications=no
; Autostart below goes into the HKCU of whoever runs setup (the app writes the same value itself),
; so Inno's warning about HKCU in an administrator install doesn't apply.
UsedUserAreasWarning=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"; Flags: unchecked
Name: "autostart"; Description: "Start Glowstage when I sign in"; GroupDescription: "Startup:"

[Files]
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; The libraries of an older version: files a new version no longer has shouldn't pile up.
Type: filesandordirs; Name: "{app}\_internal"

[UninstallDelete]
; Updates that Glowstage Service installs add files the setup never wrote down (new libraries), and an
; update cut off halfway leaves _old: without these the folder would stay behind after an uninstall.
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\_old"

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "{#AppUserModelId}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "{#AppUserModelId}"; Tasks: desktopicon

[Registry]
; Exactly what the app writes itself (winutil.autostart_command). Removed on uninstall in [Code].
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "{#AppName}"; ValueData: """{app}\{#AppExe}"" --minimized --autostart"; Tasks: autostart

[Run]
Filename: "{app}\{#AppExe}"; Description: "Start Glowstage now"; Flags: nowait postinstall skipifsilent runasoriginaluser

[CustomMessages]
english.KeepOrRemove=Also remove your lights, presets and settings?%nChoose No to keep them for when you install Glowstage again.

[Code]
const
  ServiceName = '{#ServiceName}';
  ServiceDescription = 'Starts OpenRGB with administrator rights for Glowstage, installs its updates and starts it again if it stops unexpectedly.';
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';

function RunHidden(const Exe, Params: String): Integer;
var
  Code: Integer;
begin
  if Exec(Exe, Params, '', SW_HIDE, ewWaitUntilTerminated, Code) then
    Result := Code
  else
    Result := -1;
  Log(Format('%s %s -> %d', [Exe, Params, Result]));
end;

function Sc(const Params: String): Integer;
begin
  Result := RunHidden(ExpandConstant('{sys}\sc.exe'), Params);
end;

function ServiceExists: Boolean;
begin
  Result := Sc('query ' + ServiceName) = 0;
end;

function ServiceBusy: Boolean;
begin
  // findstr finds RUNNING, START_PENDING or STOP_PENDING in the state line: not stopped yet.
  Result := RunHidden(ExpandConstant('{sys}\cmd.exe'), '/C sc query ' + ServiceName + ' | findstr "RUNNING PENDING"') = 0;
end;

procedure StopServiceAndWait;
var
  I: Integer;
begin
  if not ServiceExists then
    Exit;
  Sc('stop ' + ServiceName);
  for I := 1 to 60 do   // up to half a minute
  begin
    if not ServiceBusy then
      Break;
    Sleep(500);
  end;
end;

procedure DeleteOldSchedule(const TaskName: String);
begin
  // The scheduled tasks that used to start OpenRGB; the service replaces them. "Not found" is fine.
  RunHidden(ExpandConstant('{sys}\schtasks.exe'), '/Delete /TN "' + TaskName + '" /F');
end;

procedure RegisterService;
var
  BinPath: String;
begin
  BinPath := '"\"' + ExpandConstant('{app}\{#AppExe}') + '\" --service"';
  if ServiceExists then
    Sc('config ' + ServiceName + ' binPath= ' + BinPath + ' start= auto obj= LocalSystem DisplayName= "Glowstage Service"')
  else
    Sc('create ' + ServiceName + ' binPath= ' + BinPath + ' start= auto obj= LocalSystem DisplayName= "Glowstage Service"');
  Sc('description ' + ServiceName + ' "' + ServiceDescription + '"');
  // After a crash of the service itself (not of the app): start it again after a minute, every time;
  // the count starts over after a day without one.
  Sc('failure ' + ServiceName + ' reset= 86400 actions= restart/60000/restart/60000/restart/60000');
  Sc('start ' + ServiceName);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    DeleteOldSchedule('Glowstage\OpenRGB');
    DeleteOldSchedule('RGB Control\OpenRGB');
    RegisterService;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  // The service holds Glowstage.exe and _internal open: stop it before any file is replaced.
  StopServiceAndWait;
  Result := '';
end;

procedure StopOwnOpenRGB(const Folder: String);
begin
  // Only an OpenRGB that runs from Glowstage's own folder; one from anywhere else is not ours.
  RunHidden(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    '-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "Get-Process OpenRGB -ErrorAction SilentlyContinue | ' +
    'Where-Object { $_.Path -like ''' + Folder + '\*'' } | Stop-Process -Force"');
end;

procedure RemoveAutostartIfOurs;
var
  Value: String;
begin
  if RegQueryStringValue(HKCU, RunKey, '{#AppName}', Value) then
    if Pos(Lowercase(ExpandConstant('{app}')), Lowercase(Value)) > 0 then
      RegDeleteValue(HKCU, RunKey, '{#AppName}');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  OpenRgbDir: String;
begin
  if CurUninstallStep = usUninstall then
  begin
    StopServiceAndWait;
    if ServiceExists then
      Sc('delete ' + ServiceName);
    OpenRgbDir := ExpandConstant('{autopf}\Glowstage OpenRGB');
    StopOwnOpenRGB(OpenRgbDir);
    Sleep(500);
    DelTree(OpenRgbDir, True, True, True);
    DelTree(ExpandConstant('{commonappdata}\{#AppName}'), True, True, True);
    DeleteOldSchedule('Glowstage\OpenRGB');
    DeleteOldSchedule('RGB Control\OpenRGB');
    RemoveAutostartIfOurs;
    // The shortcut the app makes for itself in the Start menu of the person using it.
    DeleteFile(ExpandConstant('{userprograms}\{#AppName}.lnk'));
  end
  else if CurUninstallStep = usPostUninstall then
  begin
    // Default No; a silent uninstall keeps them too.
    if SuppressibleMsgBox(ExpandConstant('{cm:KeepOrRemove}'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES then
    begin
      DelTree(ExpandConstant('{userappdata}\{#AppName}'), True, True, True);
      DelTree(ExpandConstant('{localappdata}\{#AppName}'), True, True, True);
    end;
  end;
end;
