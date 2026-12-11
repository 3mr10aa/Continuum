; Continuum installer - one file, one click, no admin.
; Build with:  "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" continuum.iss
; Expects the assembled app folder next to this script at ..\package\ (the folder that
; contains Continuum.bat, launcher.ps1, shell\, py\, continuum_mcp\, data\, workspace\, models\).
; See BUILD.md for how that folder is assembled by the Windows workflow.

#define AppName "Continuum"
#define AppVersion "0.1.0"
#define AppExe "Continuum.bat"

[Setup]
AppId={{7F2C41B6-3B9E-4E6A-9E4C-1C0A7E5B2D31}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Continuum
DefaultDirName={localappdata}\Continuum
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; No admin: everything installs under the user's own LocalAppData.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\out
OutputBaseFilename=Continuum-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\shell\continuum-shell.exe
; The app writes into its own folder (data\, workspace\, models\), so do not put it in
; Program Files even when the user has admin: it would fail to write there.
UsePreviousAppDir=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"; Flags: unchecked

[Files]
; The assembled app folder, verbatim. Includes py\ (embeddable Python), shell\ (the exe and
; its two runtime DLLs), continuum_mcp\ (the engine) and the empty data\, workspace\, models\.
Source: "..\package\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\package\data\*"; DestDir: "{app}\data"; Flags: recursesubdirs createallsubdirs skipifsourcedoesntexist
Source: "..\package\workspace\*"; DestDir: "{app}\workspace"; Flags: recursesubdirs createallsubdirs skipifsourcedoesntexist
Source: "..\package\models\*"; DestDir: "{app}\models"; Flags: recursesubdirs createallsubdirs skipifsourcedoesntexist

[Dirs]
Name: "{app}\data"; Permissions: users-full
Name: "{app}\workspace"; Permissions: users-full
Name: "{app}\models"; Permissions: users-full

[Icons]
; The Start Menu entry runs Continuum.bat in the app folder, which is what the whole
; launcher depends on: the batch starts PowerShell, which starts the engine and the app.
Name: "{group}\{#AppName}"; Filename: "{cmd}"; Parameters: "/c """"{app}\{#AppExe}"""""; WorkingDir: "{app}"; IconFilename: "{app}\shell\continuum-shell.exe"; Comment: "Open Continuum"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{cmd}"; Parameters: "/c """"{app}\{#AppExe}"""""; WorkingDir: "{app}"; IconFilename: "{app}\shell\continuum-shell.exe"; Tasks: desktopicon

[Run]
Filename: "{cmd}"; Parameters: "/c """"{app}\{#AppExe}"""""; WorkingDir: "{app}"; Description: "Open {#AppName} now"; Flags: postinstall nowait shellexec skipifsilent

[UninstallDelete]
; The uninstaller removes the program. Data the person made is theirs: workspace\ is left
; behind on purpose, and the uninstaller says so in the log.
Type: filesandordirs; Name: "{app}\data"
