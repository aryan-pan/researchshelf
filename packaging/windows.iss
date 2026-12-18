; Inno Setup script for the Windows installer. Built by the Desktop
; workflow: iscc /DAppVersion=<version> packaging\windows.iss

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{8B1F4D0A-6C1E-4B7B-9C55-7A3E5D2B9A10}
AppName=ResearchShelf
AppVersion={#AppVersion}
AppPublisher=ResearchShelf
AppPublisherURL=https://github.com/aryan-pan/researchshelf
DefaultDirName={autopf}\ResearchShelf
DefaultGroupName=ResearchShelf
DisableProgramGroupPage=yes
; Installs for the current user: no administrator prompt.
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=ResearchShelf-{#AppVersion}-windows-setup
SetupIconFile=build\researchshelf.ico
UninstallDisplayIcon={app}\ResearchShelf.exe
Compression=lzma2
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "..\dist\ResearchShelf\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\ResearchShelf"; Filename: "{app}\ResearchShelf.exe"
Name: "{autodesktop}\ResearchShelf"; Filename: "{app}\ResearchShelf.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\ResearchShelf.exe"; Description: "Open ResearchShelf"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\ResearchShelf.exe"; Parameters: "--quit"; Flags: runhidden; RunOnceId: "StopResearchShelf"
