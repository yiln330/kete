#ifndef MyAppVersion
  #define MyAppVersion "1.0.0"
#endif

[Setup]
AppId={{8F6E8B2B-9B4C-4D31-9B18-4D2E8F5B1C09}
AppName=Kete
AppVersion={#MyAppVersion}
AppPublisher=Kete
DefaultDirName={localappdata}\Programs\Kete
DefaultGroupName=Kete
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=Kete-{#MyAppVersion}-Windows-Setup
SetupIconFile=Kete.ico
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\Kete\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Kete"; Filename: "{app}\Kete.exe"; IconFilename: "{app}\Kete.exe"
Name: "{autodesktop}\Kete"; Filename: "{app}\Kete.exe"; IconFilename: "{app}\Kete.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Kete.exe"; Description: "Launch Kete"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{localappdata}\Kete"
