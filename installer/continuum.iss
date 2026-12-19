; Continuum installer - one file, one click, no admin.
;
; Build:  "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" /DAppVersion=<version> continuum.iss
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
SetupIconFile=..\shell-slint\icon-c.ico
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\shell\continuum-ui.exe
Uninstallable=yes
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; What the installer shows. The program is conveyed under the GPL, so that is the licence
; page; the credits are shown before anything is written, because the speech model and the
; whisper.cpp runner now travel inside this package and their licences travel with them.
LicenseFile=..\LICENSE
InfoBeforeFile=..\CREDITS.md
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
;   {app}\models     the speech models. The models ship inside this installer and are named
;                    after their own sha256, so onlyifdoesntexist leaves an unchanged one alone
;                    on an update and a changed one arrives under a new name. ONE exception is
;                    listed in [InstallDelete] below: a model this build no longer ships at all
;                    is removed on upgrade, because it is dead weight the app will never load
;                    again and it is 574 MB of it. Anything the owner put there himself is not
;                    touched.
;   {app}\updates    the downloaded setup and its log
; The sentinel that says "this install finished" goes first, so that a setup interrupted at any
; point after this leaves a folder whose stamp is not believed and whose update is offered again.
Type: files; Name: "{app}\install-complete.txt"
Type: filesandordirs; Name: "{app}\shell"
Type: filesandordirs; Name: "{app}\py"
Type: filesandordirs; Name: "{app}\continuum_mcp"
Type: filesandordirs; Name: "{app}\continuum_tokens"
Type: filesandordirs; Name: "{app}\autodesk_mcp"
; The local model's runtime. Cleared like the program's own folders because it IS the
; program's: a build that ships a different llama.cpp must not leave the previous
; build's kernels beside the new server, and the server loads whichever it finds.
Type: filesandordirs; Name: "{app}\llama"
Type: files; Name: "{app}\*.ps1"
Type: files; Name: "{app}\*.vbs"
Type: files; Name: "{app}\*.bat"
Type: files; Name: "{app}\*.py"
Type: files; Name: "{app}\version.txt"
; A model the shipped registry no longer names. 0.4.1 installed the 574 MB turbo model here;
; 0.4.2 ships Metro for Arabic and tiny.en for English and nothing reads the turbo any more, so
; an upgraded machine would carry it for the life of the install. Named exactly, never by
; pattern: a pattern in this list would delete a model the owner put there himself.
Type: files; Name: "{app}\models\ggml-large-v3-turbo-q5_0-394221709cd5.bin"

[Files]
; Carried inside the setup, not installed: the setup extracts it at the moment it needs to
; close a running copy of the app, and runs it from there.
Source: "close-app.ps1"; Flags: dontcopy
; Every subtree of the payload is named here, and nothing is excluded by a pattern.
;
; This section used to carry one recursive line for ..\package\* with Excludes for models\,
; data\ and workspace\. Inno matches an Excludes pattern against the whole relative path with
; * crossing backslashes, so "data\*" did not mean "the top-level data folder": it also dropped
; continuum_mcp\data\providers.json, and the installed engine then died at startup with
; FileNotFoundError on a file that had been in the payload all along. A pattern that can reach
; into another folder is not an exclusion, it is a trap. One line per subtree cannot do that.
Source: "..\package\*.vbs"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\package\*.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\package\*.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\package\*.py"; DestDir: "{app}"; Flags: ignoreversion
; The publication date, written by the same build step that writes version.txt. The About
; page labels it "تاريخ النشر" and shows no row at all when it is missing, so a stale or
; absent date can never be presented as this build's publication.
Source: "..\package\build.txt"; DestDir: "{app}"; Flags: ignoreversion
; The geometry kernel behind «اعمل سوليد»: upstream's own artifact, its licence text and the
; note naming the version, commit and digest. See native/sculta/SOURCE.md.
Source: "..\package\sculta\*"; DestDir: "{app}\sculta"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\package\shell\*"; DestDir: "{app}\shell"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\package\py\*"; DestDir: "{app}\py"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\package\continuum_mcp\*"; DestDir: "{app}\continuum_mcp"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\package\continuum_tokens\*"; DestDir: "{app}\continuum_tokens"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\package\autodesk_mcp\*"; DestDir: "{app}\autodesk_mcp"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\package\voice\*"; DestDir: "{app}\voice"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\package\dwg\*"; DestDir: "{app}\dwg"; Flags: recursesubdirs createallsubdirs ignoreversion
; The local model's runtime: llama.cpp's llama-server and the DLLs it needs. It ships
; because the app promises an answer on a machine with no key AND no network - the
; engine would otherwise try to download this build and fail where there is nothing to
; download from. See package\llama\b13269\PROVENANCE.txt for every file and its hash.
Source: "..\package\llama\*"; DestDir: "{app}\llama"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\package\data\*"; DestDir: "{app}\data"; Flags: recursesubdirs createallsubdirs skipifsourcedoesntexist
Source: "..\package\workspace\*"; DestDir: "{app}\workspace"; Flags: recursesubdirs createallsubdirs skipifsourcedoesntexist
; The speech model. It is already quantised, and quantised weights do not compress: running
; lzma2/max over 574 MB of them costs minutes of build time to save a few megabytes. Its own
; stream also means Setup can reach it without decompressing everything before it, and
; onlyifdoesntexist means an update never rewrites a model that has not changed.
Source: "..\package\models\*"; DestDir: "{app}\models"; Flags: recursesubdirs createallsubdirs skipifsourcedoesntexist solidbreak nocompression onlyifdoesntexist
; The licence and the record of what is inside travel with the program, so a person who keeps
; the folder keeps the terms with it.
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\NOTICE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\CREDITS.md"; DestDir: "{app}"; Flags: ignoreversion

; The version stamp, and then the sentinel that says the install finished - in that order, as
; the last two lines of this section. Inno writes the entries in the order they appear, so a
; cut before version.txt leaves the previous version's stamp in place and the updater offers the
; update again, and a cut after it leaves a stamp with no sentinel, which the launcher and the
; updater both refuse to believe (see Get-InstalledVersion in update.ps1). Without this order a
; folder could claim the new version while holding half of it, and answer "up to date" for ever.
Source: "..\package\version.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\package\install-complete.txt"; DestDir: "{app}"; Flags: ignoreversion

[Dirs]
Name: "{app}\data"
Name: "{app}\workspace"
Name: "{app}\models"
Name: "{app}\updates"

[Icons]
; Both shortcuts are created without a question: the app is installed to be opened.
Name: "{group}\{#AppName}"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\{#AppExe}"""; WorkingDir: "{app}"; IconFilename: "{app}\shell\continuum-ui.exe"; Comment: "Open {#AppName}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\{#AppExe}"""; WorkingDir: "{app}"; IconFilename: "{app}\shell\continuum-ui.exe"; Comment: "Open {#AppName}"

[Run]
; Opening the app right after a manual install is the last step of the wizard. skipifsilent
; keeps it out of a silent update, where the launcher that asked for the update starts the
; new version itself once this setup has exited.
Filename: "{sys}\wscript.exe"; Parameters: """{app}\{#AppExe}"""; WorkingDir: "{app}"; Description: "Open {#AppName} now"; Flags: postinstall nowait skipifsilent; Check: NotWantsRelaunch
; The other case: the app was open when the update arrived, so this setup closed it. It is
; opened again, silently, on the new version - the person asked for an update, not for their
; window to disappear. Silent installs are covered here too, which is exactly when it matters.
Filename: "{sys}\wscript.exe"; Parameters: """{app}\{#AppExe}"""; WorkingDir: "{app}"; Flags: nowait; Check: WantsRelaunch

[Code]
var
  ClosedApp: Boolean;
  RelaunchAsked: Boolean;

function InitializeSetup(): Boolean;
begin
  ClosedApp := False;
  RelaunchAsked := ExpandConstant('{param:RELAUNCH|0}') = '1';
  Result := True;
end;

// The app may be open while its own update arrives: the person who asked for the update is
// looking at the window, and the window is holding the very files this setup is about to
// replace. Windows' Restart Manager cannot close the engine (a console program with no
// window), so this closes them itself - from a copy of close-app.ps1 carried inside this
// setup - before anything is written. Only processes whose executable is inside {app} are
// touched, so a python.exe the person installed elsewhere is never ended.
//
// This lives in the setup and not only in update.ps1 on purpose: an older installed version
// carries an older updater that cannot be taught this, and the setup that arrives is always
// the new one. That is what lets 0.2.3 update to 0.2.4 with its window open.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  rc: Integer;
begin
  Result := '';
  ExtractTemporaryFile('close-app.ps1');
  if Exec('powershell.exe',
          '-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "' +
          ExpandConstant('{tmp}\close-app.ps1') + '" -AppDir "' + ExpandConstant('{app}') + '"',
          '', SW_HIDE, ewWaitUntilTerminated, rc) then
  begin
    if rc = 10 then
      ClosedApp := True;
  end;
end;

function WantsRelaunch(): Boolean;
begin
  Result := ClosedApp or RelaunchAsked;
end;

function NotWantsRelaunch(): Boolean;
begin
  Result := not WantsRelaunch();
end;
