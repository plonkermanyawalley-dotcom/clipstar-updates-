; Clipstar installer - compiled by make_installer.bat (Inno Setup 6)
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{6F2B8E41-3C5D-4A97-B1E0-9D4C7A2F5E18}
AppName=Clipstar
AppVersion={#AppVersion}
AppVerName=Clipstar {#AppVersion}
AppPublisher=Clipstar
DefaultDirName={autopf}\Clipstar
DefaultGroupName=Clipstar
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=installer
OutputBaseFilename=Clipstar-Setup
SetupIconFile=clipstar.ico
UninstallDisplayIcon={app}\Clipstar.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
#if FileExists("wizard_big.bmp")
WizardImageFile=wizard_big.bmp
#endif
#if FileExists("wizard_small.bmp")
WizardSmallImageFile=wizard_small.bmp
#endif

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "autostart"; Description: "Start Clipstar with &Windows (it runs quietly in the tray)"; GroupDescription: "Options:"

[Files]
Source: "dist\Clipstar\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Clipstar"; Filename: "{app}\Clipstar.exe"
Name: "{autodesktop}\Clipstar"; Filename: "{app}\Clipstar.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Clipstar"; ValueData: """{app}\Clipstar.exe"" --minimized"; Tasks: autostart; Flags: uninsdeletevalue

[Run]
Filename: "{app}\Clipstar.exe"; Description: "Open Clipstar now"; Flags: nowait postinstall skipifsilent

[Code]
procedure StopClipstar;
var rc: Integer;
begin
  // /t also stops the recorder (ffmpeg) that Clipstar started, so no files stay locked
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/f /t /im Clipstar.exe', '', SW_HIDE, ewWaitUntilTerminated, rc);
  Sleep(600);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopClipstar;
  Result := '';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then StopClipstar;
  if CurUninstallStep = usPostUninstall then
  begin
    // downloaded updates live outside the install folder; remove them with the app
    DelTree(ExpandConstant('{userappdata}\Clipstar\app'), True, True, True);
    if MsgBox('Also delete your Clipstar settings and thumbnails?' + #13#10 + 'Your saved clips are never deleted.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DelTree(ExpandConstant('{userappdata}\Clipstar'), True, True, True);
  end;
end;
