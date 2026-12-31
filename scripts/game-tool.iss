#ifndef AppVersion
  #error Pass AppVersion from package.json when compiling the installer
#endif

[Setup]
AppId=GameTool.ArtifactAdventure
AppName=GameTool
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\GameTool
DefaultGroupName=GameTool
PrivilegesRequired=lowest
RestartApplications=no
OutputDir=..\dist
#ifdef UpdateOnly
OutputBaseFilename=GameToolUpdate
#else
OutputBaseFilename=GameToolSetup
#endif
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\GameTool.exe
SetupIconFile=..\assets\logo.ico

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal\assets\cozy_farm"
Type: files; Name: "{app}\_internal\config\cozy_farm.yaml"
Type: files; Name: "{app}\_internal\assets\common\btn_like*.png"

[Files]
Source: "..\dist\GameTool\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"

[Icons]
Name: "{autoprograms}\GameTool"; Filename: "{app}\GameTool.exe"
Name: "{autodesktop}\GameTool"; Filename: "{app}\GameTool.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\GameTool.exe"; Description: "Mở GameTool"; Flags: nowait postinstall skipifsilent
Filename: "{app}\GameTool.exe"; Parameters: "--after-update"; Flags: nowait; Check: IsUpdaterInstall

[Code]
function InitializeSetup: Boolean;
var
  InstallLocation: String;
begin
  Result := True;
#ifdef UpdateOnly
  Result := WizardSilent and (ExpandConstant('{param:UPDATE|}') = '1')
    and RegQueryStringValue(
      HKCU,
      'Software\Microsoft\Windows\CurrentVersion\Uninstall\GameTool.ArtifactAdventure_is1',
      'InstallLocation', InstallLocation)
    and FileExists(AddBackslash(InstallLocation) + 'GameTool.exe');
#endif
end;

function IsUpdaterInstall: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:UPDATE|}') = '1');
end;
