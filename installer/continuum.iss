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
; force, not yes: with "yes" Windows' Restart Manager asks the person whether to close the
; application, and that question has the same shape as the per-file ones below - a dialog in the
; middle of an update the person already asked for. The setup closes what it needs itself, in
; PrepareToInstall, and a process that will not close stops the install with one message.
CloseApplications=force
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
; The local model's runtime is NOT deleted here, and that is deliberate. It lives in a folder
; named after its build ({app}\llama\b13269), so a build that ships a different llama.cpp
; writes its own folder and cannot mix kernels with the old one - the reason the delete was
; here does not apply. What the delete did do: it removed a 24 MB runtime that the setup then
; had to put back while a running engine held it open, which is one of the ways the runtime
; ended up missing after an install, and a missing runtime makes the app offer a download that
; cannot happen offline.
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
; absent date can never be presented as this build's publication. The line carries every text
; file at the package root, not just build.txt: README.txt sat in the payload, was listed in
; the manifest, and was never installed, so the setup's own payload check failed on it.
; install-complete.txt is excluded by name: the build writes one into the payload folder as its
; own marker, and it is also what this setup writes into {app} when an install finishes. Packed
; as payload it stamped installs the setup itself had refused - the tamper proof caught it.
Source: "..\package\*.txt"; DestDir: "{app}"; Flags: ignoreversion; Excludes: "install-complete.txt"
; The geometry kernel behind «اعمل سوليد»: upstream's own artifact, its licence text and the
; note naming the version, commit and digest. See native/sculta/SOURCE.md.
Source: "..\package\sculta\*"; DestDir: "{app}\sculta"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\package\shell\*"; DestDir: "{app}\shell"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\package\py\*"; DestDir: "{app}\py"; Flags: recursesubdirs createallsubdirs ignoreversion
; The engine's own scripts, copied into the payload by the build (ifc_roundtrip.py,
; voice_smoke.py, glossary_on_clip.py, voice_routes.py). They were in the payload and in
; the manifest and had no line here, so the setup never copied them and its own payload
; check failed with 21 - "a file is missing" - on every build whose voice and IFC steps
; ran. The rule this line keeps: what the manifest counts is installed, and what is
; installed is counted.
Source: "..\package\engine\*"; DestDir: "{app}\engine"; Flags: recursesubdirs createallsubdirs skipifsourcedoesntexist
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

; What the payload IS, written by the build from the same folder it packs: one sha256 per file.
; It travels twice. Into {app} so the updater and the launcher can check a folder whenever they
; like; and dontcopy, so this setup can check what it wrote before it says the install finished.
; The sentinel install-complete.txt is NOT in this section any more: a file the setup writes
; before it knows whether the folder is whole would stamp a half install as finished, and both
; the launcher and the updater believe that stamp. It is written in [Code], after the check.
Source: "payload-manifest.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "payload-manifest.txt"; Flags: dontcopy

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
function CloseAppScript(): String;
begin
  // 64-bit PowerShell on a 64-bit machine. The setup is a 32-bit program, so a bare
  // 'powershell.exe' is the SysWOW64 one, and there Process.Path throws for every 64-bit
  // process - which is every part of this app. The script reads its processes through WMI now,
  // so bitness does not decide the answer, but running it on the 64-bit host removes the whole
  // question.
  if FileExists(ExpandConstant('{sysnative}\WindowsPowerShell\v1.0\powershell.exe')) then
    Result := ExpandConstant('{sysnative}\WindowsPowerShell\v1.0\powershell.exe')
  else
    Result := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  rc: Integer;
  ran: Boolean;
  sysnative, sysdir, chosen, exists, said: String;
begin
  Result := '';
  ExtractTemporaryFile('close-app.ps1');
  // Diagnostics only: what this setup resolved before it ran the script, written to the setup's
  // own log. A failed update leaves a log that stops at the extraction of close-app.ps1 and says
  // nothing about why, and a constant that cannot be expanded raises inside this function - which
  // is one of the ways a setup can end with the updater seeing -1. Nothing here changes a
  // decision: each expansion is guarded, because expanding a constant this setup does not have
  // would raise exactly the failure this is trying to find.
  try
    sysnative := ExpandConstant('{sysnative}');
  except
    sysnative := '<{sysnative} raised - this setup cannot expand it>';
  end;
  try
    sysdir := ExpandConstant('{sys}');
  except
    sysdir := '<{sys} raised>';
  end;
  chosen := CloseAppScript();
  if FileExists(chosen) then exists := 'yes' else exists := 'no';
  Log('close-app: {sysnative}=' + sysnative + ' {sys}=' + sysdir);
  Log('close-app: powershell=' + chosen + ' exists=' + exists);
  Log('close-app: app=' + ExpandConstant('{app}') + ' script=' + ExpandConstant('{tmp}\close-app.ps1'));
  ran := Exec(chosen,
              '-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "' +
              ExpandConstant('{tmp}\close-app.ps1') + '" -AppDir "' + ExpandConstant('{app}') + '"',
              '', SW_HIDE, ewWaitUntilTerminated, rc);
  // Exec returns two things - whether it started, and the exit code - and the updater only ever
  // saw "-1". One of those two numbers is the answer; this line says which.
  if ran then said := 'true' else said := 'false';
  Log('close-app exec returned ' + said + ' errcode=' + IntToStr(rc));
  if not ran then
  begin
    // Without this the install would go on with the app still running and ask about every file
    // it cannot replace. One sentence instead of forty dialogs.
    Result := 'المشبّك مش قادر يقفل برنامج Continuum قبل ما يستبدل ملفاته. اقفل التطبيق من الشريط ' +
              '(أو من مدير المهام: continuum-ui و python و llama-server)، وبعدين شغّل المشبّك تاني.';
    exit;
  end;
  if rc = 10 then
    ClosedApp := True;
  if rc = 2 then
    // Something of the app would not close. Replacing its files now means a prompt per file,
    // and answering "skip" leaves a mix of two versions on the disk.
    Result := 'برنامج Continuum لسه شغّال، فالمشبّك مش قادر يستبدل ملفاته. اقفل التطبيق من الشريط ' +
              '(أو من مدير المهام: continuum-ui و python و llama-server)، وبعدين شغّل المشبّك تاني.';
end;

// What the setup wrote, against what the payload says it should have written.
//
// The reason this exists: on 20 December a setup left a folder holding half its files - the
// person answered "Skip this file" to Inno's per-file question four times - and the shortcut
// then pointed at a Continuum.vbs that was not there. Nothing checked, and nothing said so.
// The payload's own manifest now decides: every file the build packed is hashed after the copy
// phase, and one that is missing or different stops the install from being believed.
//
// 21 is the exit code, and it is deliberate: 0 is success, Inno's own 2/5 mean "cancelled",
// and the updater treats anything that is not 0 as "the update did not apply". install-
// complete.txt is written only when the check passes, so a folder this setup leaves behind is
// never read as this version by the launcher or the updater - they both ask for that file.
var
  VerifyFailed: Boolean;
  VerifyReport: String;
  VerifyBad: Integer;
  VerifySeen: Integer;
  VerifyDeclared: Integer;

function GetCustomSetupExitCode: Integer;
begin
  if VerifyFailed then
    Result := 21
  else
    Result := 0;
end;

procedure VerifyPayload();
var
  lines: TArrayOfString;
  i, shown: Integer;
  rel, want, got, full: String;
begin
  VerifyFailed := False;
  VerifyReport := '';
  VerifyBad := 0;
  VerifySeen := 0;
  VerifyDeclared := -1;
  shown := 0;
  ExtractTemporaryFile('payload-manifest.txt');
  if not LoadStringsFromFile(ExpandConstant('{tmp}\payload-manifest.txt'), lines) then
  begin
    VerifyFailed := True;
    VerifyReport := 'قائمة ملفات النسخة مش موجودة جوه المشبّك، فمش ممكن نتأكد إن التسطيب كامل.';
    exit;
  end;
  // A manifest with no lines used to pass: the loop never ran, VerifyBad stayed 0, VerifyFailed
  // stayed False, and the setup wrote install-complete.txt over a folder it had never checked.
  // An empty manifest is not a folder that matches - it is a folder nothing can be said about.
  if GetArrayLength(lines) = 0 then
  begin
    VerifyFailed := True;
    VerifyReport := 'قائمة ملفات النسخة فيها 0 ملف، فمش ممكن نتأكد إن التسطيب كامل.';
    exit;
  end;
  // The declared count is the manifest's own first line. A manifest that carries one is held to
  // it, so a manifest cut off in the middle is not read as a smaller payload that happens to be
  // complete. Manifests written before this line existed carry none, and are checked as before.
  if Length(lines[0]) > 6 then
    if Copy(lines[0], 1, 6) = 'count=' then
    begin
      VerifyDeclared := StrToIntDef(Copy(lines[0], 7, Length(lines[0]) - 6), -2);
      if VerifyDeclared < 0 then
      begin
        VerifyFailed := True;
        VerifyReport := 'أول سطر في قائمة الملفات بيقول عدّ مش رقم: ' + lines[0];
        exit;
      end;
    end;
  for i := 0 to GetArrayLength(lines) - 1 do
  begin
    if (VerifyDeclared >= 0) and (i = 0) then
      continue;
    if Length(lines[i]) = 0 then
      continue;
    if Length(lines[i]) < 67 then
    begin
      // A line nobody can read used to be skipped without a word. A manifest carrying a line the
      // build did not write is not a manifest that says what was installed, and the line number
      // is what lets the next run find it.
      VerifyBad := VerifyBad + 1;
      if shown < 8 then
      begin
        VerifyReport := VerifyReport + '  السطر ' + IntToStr(i + 1) + ' مش سطر في قائمة الملفات' + #13#10;
        shown := shown + 1;
      end;
      continue;
    end;
    VerifySeen := VerifySeen + 1;
    want := Copy(lines[i], 1, 64);
    rel := Copy(lines[i], 67, Length(lines[i]) - 65);
    full := ExpandConstant('{app}\') + rel;
    if not FileExists(full) then
    begin
      VerifyBad := VerifyBad + 1;
      if shown < 8 then
      begin
        VerifyReport := VerifyReport + '  ' + rel + ' (مش موجود)' + #13#10;
        shown := shown + 1;
      end;
      continue;
    end;
    got := GetSHA256OfFile(full);
    if CompareText(got, want) <> 0 then
    begin
      VerifyBad := VerifyBad + 1;
      if shown < 8 then
      begin
        VerifyReport := VerifyReport + '  ' + rel + ' (مختلف)' + #13#10;
        shown := shown + 1;
      end;
    end;
  end;
  if (VerifyDeclared >= 0) and (VerifyDeclared <> VerifySeen) then
  begin
    VerifyBad := VerifyBad + 1;
    if shown < 8 then
      VerifyReport := VerifyReport + '  القائمة بتقول ' + IntToStr(VerifyDeclared) +
                      ' ملف والسطور اللي فيها ' + IntToStr(VerifySeen) + #13#10;
  end;
  if VerifyBad > 0 then
  begin
    VerifyFailed := True;
    // One line on purpose: a continuation that begins with #13 is read by Inno's preprocessor
    // as a directive, and the setup would not compile at all ("Unknown preprocessor directive").
    VerifyReport := 'التسطيب ما اكتملش: ' + IntToStr(VerifyBad) + ' ملف مش زي ما المفروض يكون.' + #13#10#13#10 + VerifyReport;
    if VerifyBad > 8 then
      VerifyReport := VerifyReport + '  ...';
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    VerifyPayload();
    if VerifyFailed then
    begin
      // The reason goes to a file first, because a silent run has nobody to read a box.
      // A script's own MsgBox is NOT suppressed by /SUPPRESSMSGBOXES: in a silent install it
      // waits for a click that never comes, and the process hangs instead of failing. On 20
      // December that is what happened - the tampered install sat for fifteen minutes and the
      // step was killed, so the exit code the updater reads was never produced at all.
      // The report goes to the setup's own log as well as to the folder. The exit code is
      // 21 and says only "the payload did not match"; on 21 December a run failed with
      // that number and the log printed forty lines of the copy phase, none of which
      // named the file. A failure that cannot name its file costs another full run.
      Log('payload verify: ' + VerifyReport);
      SaveStringToFile(ExpandConstant('{app}\install-incomplete.txt'), VerifyReport, False);
      if not WizardSilent then
        // One message, one button, and the folder is left unstamped. The person is told what to
        // do next in the same breath, and the update that arrives later repairs it by itself.
        MsgBox(VerifyReport + #13#10 +
               'النسخة اللي على الجهاز ناقصة، فمش هتتعامل كتسطيب ناجح. شغّل المشبّك تاني؛ ' +
               'ولو حصل نفس الكلام، نزّل النسخة المحمولة (ملف ZIP) من صفحة الإصدار وفك ضغطها ' +
               'في نفس المجلد.',
               mbError, MB_OK);
    end
    else
      SaveStringToFile(ExpandConstant('{app}\install-complete.txt'), '{#AppVersion}', False);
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
