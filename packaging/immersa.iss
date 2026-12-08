; Inno Setup recipe for Immersa-Setup.exe. Build: iscc /DAppVersion=1.0.0 packaging\immersa.iss  (after PyInstaller made dist\Immersa)
#ifndef AppVersion
  #error Pass /DAppVersion=<the VERSION file> (packaging\build.ps1 does it)
#endif

[Setup]
AppId={{6F1B2C84-2D0B-4C57-9B7A-1A3E5F0C9D11}
AppName=Immersa
AppVersion={#AppVersion}
AppPublisher=Immersa
AppPublisherURL=https://github.com/Drag-GameStudio/immersa
DefaultDirName={autopf}\Immersa
DefaultGroupName=Immersa
DisableProgramGroupPage=yes
; No admin prompt to install: Immersa goes into the user's own Programs folder. Only the optional "requirements" step asks for admin rights, and only when ticked.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
WizardImageFile=wizard-large.bmp
WizardSmallImageFile=wizard-small.bmp
VersionInfoVersion={#AppVersion}.0
VersionInfoCompany=Immersa
VersionInfoDescription=Immersa installer
VersionInfoProductName=Immersa
VersionInfoCopyright=MIT License
UninstallDisplayName=Immersa
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=Immersa-Setup
SetupIconFile=..\docs\immersa.ico
LicenseFile=..\LICENSE
UninstallDisplayIcon={app}\Immersa.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "prereqs"; Description: "Install what Immersa needs next to it (Git, Node.js, Docker Desktop, SSH client, Claude Code, firewall rule). Skips what is already there"; GroupDescription: "Requirements:"

[Files]
Source: "..\dist\Immersa\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\install.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\uninstall.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Immersa"; Filename: "{app}\Immersa.exe"; WorkingDir: "{app}"; IconFilename: "{app}\Immersa.exe"
Name: "{group}\Uninstall Immersa"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Immersa"; Filename: "{app}\Immersa.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\install.ps1"" -Exe -Auto"; WorkingDir: "{app}"; StatusMsg: "Installing requirements (a few minutes)..."; Tasks: prereqs; Flags: waituntilterminated
Filename: "{app}\Immersa.exe"; Description: "Start Immersa"; Flags: postinstall nowait skipifsilent

[UninstallRun]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\uninstall.ps1"" -Exe -Yes -KeepData"; RunOnceId: "ImmersaCleanKeep"; Flags: waituntilterminated; Check: not WipeData
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\uninstall.ps1"" -Exe -Yes"; RunOnceId: "ImmersaCleanWipe"; Flags: waituntilterminated; Check: WipeData

[Code]
var Wipe: Boolean;

function WipeData: Boolean;
begin
  Result := Wipe;
end;

function InitializeUninstall: Boolean;
begin
  Result := True;
  Wipe := (not UninstallSilent) and (MsgBox('Also delete your Immersa chats, saved keys and settings?' + #13#10 + #13#10 +
    'Your projects are never deleted. Choose No to keep the data (you can reinstall later and continue).',
    mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES);
end;
