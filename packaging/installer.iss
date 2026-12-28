; iscc /DVersion=0.0.1 packaging\installer.iss
#ifndef Version
  #define Version "0.0.0"
#endif

[Setup]
AppId={{6F3B1C52-8C1E-4B7E-9C55-2D0B7F6E4A11}
AppName=gds4all
AppVersion={#Version}
AppPublisherURL=https://github.com/boostless/gds4all
DefaultDirName={autopf}\gds4all
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile=ui\assets\icon.ico
UninstallDisplayIcon={app}\gds4all.exe
SourceDir=..
OutputDir=dist
OutputBaseFilename=gds4all-{#Version}-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\gds4all\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\gds4all"; Filename: "{app}\gds4all.exe"
Name: "{autodesktop}\gds4all"; Filename: "{app}\gds4all.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\gds4all.exe"; Description: "{cm:LaunchProgram,gds4all}"; Flags: nowait postinstall skipifsilent
