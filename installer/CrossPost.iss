; Inno Setup script. Build: iscc installer\CrossPost.iss  (after build.bat has produced dist\CrossPost)
#define AppName "CrossPost"
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{B6D1F3A4-7C52-4E0B-9A31-5F2D8C7E41A9}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Crimsyn
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=Output
OutputBaseFilename=CrossPost-Setup-{#AppVersion}
SetupIconFile=..\assets\crosspost.ico
UninstallDisplayIcon={app}\CrossPost.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked
Name: "demoicon"; Description: "Add a 'CrossPost (demo mode)' Start menu shortcut"; Flags: unchecked

[Files]
Source: "..\dist\CrossPost\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\AGENTS.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\CrossPost"; Filename: "{app}\CrossPost.exe"
Name: "{group}\CrossPost (demo mode)"; Filename: "{app}\CrossPost.exe"; Parameters: "--demo"; Tasks: demoicon
Name: "{autodesktop}\CrossPost"; Filename: "{app}\CrossPost.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\CrossPost.exe"; Description: "Start CrossPost"; Flags: nowait postinstall skipifsilent

; Settings and secrets live outside the install folder, so uninstalling keeps them.
; To wipe them: delete %APPDATA%\CrossPost, %LOCALAPPDATA%\CrossPost and the "CrossPost" entries in Credential Manager.
