; Optional Inno Setup script to build a traditional Windows Setup.exe installer
; Usage: iscc installer_windows.iss (after running: python build_windows.py)

[Setup]
AppName=AirPilot
AppVersion=0.2.0
AppPublisher=AirPilot
DefaultDirName={localappdata}\Programs\AirPilot
DefaultGroupName=AirPilot
OutputDir=dist
OutputBaseFilename=AirPilot-Windows-Setup
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=lowest

[Files]
Source: "dist\AirPilot\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\AirPilot"; Filename: "{app}\AirPilot.exe"
Name: "{autodesktop}\AirPilot"; Filename: "{app}\AirPilot.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a Desktop shortcut"; GroupDescription: "Additional icons:"

[Run]
Filename: "{app}\AirPilot.exe"; Description: "Launch AirPilot"; Flags: nowait postinstall skipifsilent
