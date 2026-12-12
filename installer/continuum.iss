; Continuum installer - one file, one click, no admin.
;
; Build:  "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" /DAppVersion=0.2.0 continuum.iss
; Input:  ..\package\ assembled by .github/workflows/build-windows.yml
;         (Continuum.vbs, Continuum.bat, launcher.ps1, update.ps1, version.txt,
;          shell\, py\, continuum_mcp\, continuum_tokens\, autodesk_mcp\, data\, workspace\, models\)
; Output: ..\out\Continuum-Setup-<version>.exe
;
; Per-user by design: everything lands under %LOCALAPPDATA%\Continuum, which needs no
; elevation and no administrator password, and uninstalls from Settings > Apps like any
; other program. The same installer is what the app's own updater runs, so an update is
; this file again, silently.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppName "Continuum"
#define AppPublisher "Continuum"
#define AppExe "Continuum.vbs"

[Setup]
; The AppId is the identity an update and an uninstall both key on. It must never change:
; a new value would install a second copy beside the first instead of replacing it.
AppId={{7F2C41B6-3B9E-4E6A-9E4C-1C0A7E5B2D31}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} setup
DefaultDirName={localappdata}\Continuum
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; Single-user app: never ask for admin, and never ask how to install. With the privilege
; override gone, setup goes straight to the install: no mode dialog, no elevation prompt.
PrivilegesRequired=lowest
UsePreviousPrivileges=no
; %LOCALAPPDATA%\Continuum is the right folder for a per-user app, so the directory page
; would only offer a way to get it wrong.
DisableDirPage=yes
UsePreviousAppDir=yes
OutputDir=..\out
OutputBaseFilename=Continuum-Setup-{#AppVersion}
SetupIconFile=..\shell\icon-c.ico
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\shell\continuum-shell.exe
Uninstallable=yes
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; An update runs while the app may still be open. Inno asks Windows' Restart Manager to
; close whatever holds these files, then writes them. RestartApplications is off because
; the launcher starts the app again itself once the setup has finished.
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[InstallDelete]
; An update REPLACES the program's files; it does not lay new ones over old ones. Inno on
; its own only overwrites the names this build ships, so a module, script or binary that the
; previous version had and this one does not would stay behind and keep being used. These
; lines clear the program's own folders and scripts before anything is written.
;
; Never listed here, and therefore never touched by an update or an uninstall:
;   {app}\data       the person's settings, keys, session, logs
;   {app}\workspace  the person's files
;   {app}\models     the speech model, downloaded once, 574 MB
;   {app}\updates    the downloaded setup and its log
Type: filesandordirs; Name: "{app}\shell"
Type: filesandordirs; Name: "{app}\py"
Type: filesandordirs; Name: "{app}\continuum_mcp"
Type: filesandordirs; Name: "{app}\continuum_tokens"
Type: filesandordirs; Name: "{app}\autodesk_mcp"
Type: files; Name: "{app}\*.ps1"
Type: files; Name: "{app}\*.vbs"
Type: files; Name: "{app}\*.bat"
Type: files; Name: "{app}\*.py"
Type: files; Name: "{app}\version.txt"

[Files]
Source: "..\package\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\package\data\*"; DestDir: "{app}\data"; Flags: recursesubdirs createallsubdirs skipifsourcedoesntexist
Source: "..\package\workspace\*"; DestDir: "{app}\workspace"; Flags: recursesubdirs createallsubdirs skipifsourcedoesntexist
Source: "..\package\models\*"; DestDir: "{app}\models"; Flags: recursesubdirs createallsubdirs skipifsourcedoesntexist

[Dirs]
Name: "{app}\data"
Name: "{app}\workspace"
Name: "{app}\models"
Name: "{app}\updates"

[Icons]
; Both shortcuts are created without a question: the app is installed to be opened.
Name: "{group}\{#AppName}"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\{#AppExe}"""; WorkingDir: "{app}"; IconFilename: "{app}\shell\continuum-shell.exe"; Comment: "Open {#AppName}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\{#AppExe}"""; WorkingDir: "{app}"; IconFilename: "{app}\shell\continuum-shell.exe"; Comment: "Open {#AppName}"

[Run]
; Opening the app right after a manual install is the last step of the wizard. skipifsilent
; keeps it out of a silent update, where the launcher that asked for the update starts the
; new version itself once this setup has exited.
Filename: "{sys}\wscript.exe"; Parameters: """{app}\{#AppExe}"""; WorkingDir: "{app}"; Description: "Open {#AppName} now"; Flags: postinstall nowait skipifsilent
