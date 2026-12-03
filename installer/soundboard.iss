; Inno Setup script for Soundboard-<version>-setup.exe. Built by installer\build-installer.ps1
; (from build.ps1 or GitHub Actions), which passes the version and the PyInstaller output folder:
;   ISCC /DAppVersion=1.0.3 /DAppDir=..\dist\Soundboard /DOutDir=..\dist soundboard.iss
;
; It installs for the current user only (no admin prompt) into %LOCALAPPDATA%\Programs\Soundboard,
; so the app's own update button can still replace its files. Sounds and settings live in
; %APPDATA%\Soundboard and are only removed on uninstall if the person says so.

#ifndef AppVersion
  #error Pass /DAppVersion=x.y.z
#endif
#ifndef AppDir
  #define AppDir "..\dist\Soundboard"
#endif
#ifndef OutDir
  #define OutDir "..\dist"
#endif

[Setup]
AppId={{6F3E2B7A-5C1D-4E8B-9A2F-50B0A2D0C0DE}
AppName=Soundboard
AppVersion={#AppVersion}
AppVerName=Soundboard {#AppVersion}
AppPublisher=Soundboard contributors
AppPublisherURL=https://github.com/ethanmiq/soundboard
AppSupportURL=https://github.com/ethanmiq/soundboard/issues
AppUpdatesURL=https://downloads.ethmai.com/
AppCopyright=MIT License
VersionInfoVersion={#AppVersion}
VersionInfoProductName=Soundboard
VersionInfoProductVersion={#AppVersion}
VersionInfoCompany=Soundboard contributors
VersionInfoDescription=Soundboard Setup
PrivilegesRequired=lowest
DefaultDirName={autopf}\Soundboard
DisableProgramGroupPage=yes
DisableDirPage=auto
DisableReadyPage=yes
AppMutex=Local\SoundboardApp.SingleInstance
CloseApplications=yes
RestartApplications=no
SetupIconFile=..\soundboard.ico
UninstallDisplayIcon={app}\Soundboard.exe
UninstallDisplayName=Soundboard
WizardStyle=modern
WizardSizePercent=100
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
Compression=lzma2/max
SolidCompression=yes
OutputDir={#OutDir}
OutputBaseFilename=Soundboard-{#AppVersion}-setup

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Add a shortcut to my desktop"

[Files]
Source: "{#AppDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Soundboard"; Filename: "{app}\Soundboard.exe"
Name: "{autodesktop}\Soundboard"; Filename: "{app}\Soundboard.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Soundboard.exe"; Description: "Open Soundboard"; Flags: nowait postinstall skipifsilent

[InstallDelete]
; clear out the previous version's bundled libraries so nothing stale is left behind
Type: filesandordirs; Name: "{app}\_internal"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\_internal"
Type: files; Name: "{app}\.update-check"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Data: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    Data := ExpandConstant('{userappdata}\Soundboard');
    if DirExists(Data) and not UninstallSilent then
      if MsgBox('Also delete your sounds and settings?' + #13#10#13#10 +
                'Choose No to keep them, so they come back if you install Soundboard again.',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(Data, True, True, True);
  end;
end;
