; Inno Setup 6 installer script for Flowdow Offline Desktop & LAN Edition
; Non-admin per-user install by default (PrivilegesRequired=lowest); never wipes FLOWDOW_DATA_DIR.

#ifndef MyAppVersion
  #define MyAppVersion "0.2.0"
#endif

#ifndef BundleDir
  #define BundleDir "..\..\build\bundle"
#endif

#ifndef RepoRoot
  #define RepoRoot "..\.."
#endif

#ifndef OutputDir
  #define OutputDir "..\..\dist"
#endif

#define MyAppName "Flowdow"
#define MyAppPublisher "Flowdow Contributors"
#define MyAppURL "https://github.com/alexeysav9-stack/Flowdow"
#define MyAppMutex "FlowdowLauncherMutex"

[Setup]
AppId={{B4A8D9E2-6C7F-4D5A-9B3E-1F2A8C4D9E01}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
LicenseFile={#RepoRoot}\LICENSE
OutputDir={#OutputDir}
OutputBaseFilename=Flowdow-Setup
SetupIconFile={#BundleDir}\assets\flowdow.ico
UninstallDisplayIcon={app}\assets\flowdow.ico
UninstallDisplayName={#MyAppName}
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
AppMutex={#MyAppMutex}
CloseApplications=yes
CloseApplicationsFilter=*.exe,*.dll,*.pyd
RestartApplications=no
UsePreviousAppDir=yes

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; Remove stale bytecode caches during upgrade without touching user FLOWDOW_DATA_DIR
Type: filesandordirs; Name: "{app}\app\__pycache__"
Type: filesandordirs; Name: "{app}\python\__pycache__"

[Files]
Source: "{#BundleDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m launcher.gui"; WorkingDir: "{app}\app"; IconFilename: "{app}\assets\flowdow.ico"; Comment: "Flowdow Control Center"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m launcher.gui"; WorkingDir: "{app}\app"; IconFilename: "{app}\assets\flowdow.ico"; Tasks: desktopicon; Comment: "Flowdow Control Center"
Name: "{autoprograms}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"

[Run]
; Restart background Windows service automatically after upgrade if it was configured with Automatic start
Filename: "{app}\python\pythonw.exe"; Parameters: "-m launcher.packaging_hooks post-update --project-root ""{app}\app"""; WorkingDir: "{app}\app"; Flags: runhidden waituntilterminated skipifdoesntexist
Filename: "{app}\python\pythonw.exe"; Parameters: "-m launcher.gui"; WorkingDir: "{app}\app"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\python\pythonw.exe"; Parameters: "-m launcher.packaging_hooks stop-before-update --project-root ""{app}\app"""; WorkingDir: "{app}\app"; Flags: runhidden waituntilterminated skipifdoesntexist; RunOnceId: "FlowdowStopBeforeUninstall"

[UninstallDelete]
; Only remove application runtime caches inside {app}; preserve %LOCALAPPDATA%\Flowdow and %PROGRAMDATA%\Flowdow
Type: filesandordirs; Name: "{app}\app\__pycache__"
Type: filesandordirs; Name: "{app}\python\__pycache__"
Type: filesandordirs; Name: "{app}\app\launcher\__pycache__"
Type: filesandordirs; Name: "{app}\app\config\__pycache__"
Type: filesandordirs; Name: "{app}\app\apps\__pycache__"

[Code]
procedure StopInstalledFlowdowIfPresent();
var
  PyExe: String;
  AppDir: String;
  ResultCode: Integer;
begin
  PyExe := ExpandConstant('{app}\python\pythonw.exe');
  AppDir := ExpandConstant('{app}\app');
  if FileExists(PyExe) and DirExists(AppDir) then
  begin
    Exec(
      PyExe,
      '-m launcher.packaging_hooks stop-before-update --project-root "' + AppDir + '"',
      AppDir,
      SW_HIDE,
      ewWaitUntilTerminated,
      ResultCode
    );
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopInstalledFlowdowIfPresent();
  Result := '';
end;

