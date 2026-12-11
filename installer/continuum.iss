; Continuum installer - one file, one click, no admin.
; Build: "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" continuum.iss
; Expects the assembled app folder at ..\package\ (Continuum.bat, launcher.ps1, shell\, py\,
; continuum_mcp\, data\, workspace\, models\). See BUILD.md for how it is assembled.
#define AppName "Continuum"
#define AppVersion "0.1.0"
#define AppExe "Continuum.bat"
; The console-free entry point: wscript.exe runs this, and it starts the .bat hidden.
#define AppLauncher "Continuum.vbs"

[Setup]
AppId={{7F2C41B6-3B9E-4E6A-9E4C-1C0A7E5B2D31}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Continuum
DefaultDirName={localappdata}\Continuum
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; Single-user app: never ask for admin, and never ask how to install.
; PrivilegesRequiredOverridesAllowed=dialog is what produced the "Select install mode" page
; (install for me only / for all users). With the override gone, setup goes straight to the
; install: no mode dialog, no elevation prompt.
PrivilegesRequired=lowest
UsePreviousPrivileges=no
; The default folder (%LOCALAPPDATA%\Continuum) is the right one for a per-user app, so the
; directory page would only offer a way to get it wrong.
DisableDirPage=yes
OutputDir=..\out
OutputBaseFilename=Continuum-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\shell\continuum-shell.exe
UsePreviousAppDir=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"; Flags: unchecked

[Files]
Source: "..\package\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\package\data\*"; DestDir: "{app}\data"; Flags: recursesubdirs createallsubdirs skipifsourcedoesntexist
Source: "..\package\workspace\*"; DestDir: "{app}\workspace"; Flags: recursesubdirs createallsubdirs skipifsourcedoesntexist
Source: "..\package\models\*"; DestDir: "{app}\models"; Flags: recursesubdirs createallsubdirs skipifsourcedoesntexist

[Dirs]
Name: "{app}\data"; Permissions: users-full
Name: "{app}\workspace"; Permissions: users-full
Name: "{app}\models"; Permissions: users-full

[Icons]
Name: "{group}\{#AppName}"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\{#AppLauncher}"""; WorkingDir: "{app}"; IconFilename: "{app}\shell\continuum-shell.exe"; Comment: "Open Continuum"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\{#AppLauncher}"""; WorkingDir: "{app}"; IconFilename: "{app}\shell\continuum-shell.exe"; Tasks: desktopicon

[Run]
Filename: "{sys}\wscript.exe"; Parameters: """{app}\{#AppLauncher}"""; WorkingDir: "{app}"; Description: "Open {#AppName} now"; Flags: postinstall nowait skipifsilent
