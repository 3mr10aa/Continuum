; Horizun Civil 3D plug-in - one file, one click, per user.
;
; The plug-in is a Civil 3D application bundle: a folder ending in .bundle holding a
; PackageContents.xml and the assemblies it names. It installs for the current user at
; %APPDATA%\Autodesk\ApplicationPlugins\Horizun.Civil3D.bundle, where Civil 3D's own autoloader
; looks. No .addin: that is the Revit/Inventor format and Civil 3D would not read it.
;
; This installer compiles nothing and picks no .NET runtime. The bundle was built per year and
; per runtime by the line that owns it, and its PackageContents.xml names exactly one component
; per series. The installer's only decision is which years this machine actually has, and it
; refuses in words when the answer is none.
;
; Payload, compiled in at build time:
;   payload\Horizun.Civil3D.bundle\PackageContents.xml, bundle.json, README.md,
;   Contents\<year>\<runtime>\Horizun.Civil3D.dll

#define AppName "Horizun Civil 3D"
#define AppVersion "0.9.5"
#define BundleName "Horizun.Civil3D.bundle"
#define BundleDir AddBackslash(SourcePath) + "payload\" + BundleName

; Which years this package actually carries. Read from the payload at compile time, so a year
; with no build is never offered, never silently installed empty, and named in the refusal.
#define Has2024 FileExists(AddBackslash(BundleDir) + "Contents\2024")
#define Has2025 FileExists(AddBackslash(BundleDir) + "Contents\2025")
#define Has2026 FileExists(AddBackslash(BundleDir) + "Contents\2026")
#define Has2027 FileExists(AddBackslash(BundleDir) + "Contents\2027")

[Setup]
AppId={{6B1C2E4A-7D3F-4A8B-9E21-C3D0A5F1B7E2}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Horizun Group
DefaultDirName={userappdata}\Autodesk\ApplicationPlugins\{#BundleName}
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
UsePreviousPrivileges=no
OutputDir=..\out
OutputBaseFilename=Horizun-Civil3D-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayName={#AppName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "{#BundleDir}\PackageContents.xml"; DestDir: "{app}"; Flags: ignoreversion; Check: AnyYearMatched
Source: "{#BundleDir}\bundle.json"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist; Check: AnyYearMatched
Source: "{#BundleDir}\README.md"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist; Check: AnyYearMatched

; One block per year the package carries, copied only when that year is installed here. The whole
; year folder goes, both runtimes included if the package carries both: PackageContents.xml
; already names exactly one component per series, and the other runtime folder beside it is inert.
; Choosing between them in the installer would duplicate a decision the bundle already made.
#if Has2024
Source: "{#BundleDir}\Contents\2024\*"; DestDir: "{app}\Contents\2024"; Flags: recursesubdirs createallsubdirs ignoreversion; Check: Year2024
#endif
#if Has2025
Source: "{#BundleDir}\Contents\2025\*"; DestDir: "{app}\Contents\2025"; Flags: recursesubdirs createallsubdirs ignoreversion; Check: Year2025
#endif
#if Has2026
Source: "{#BundleDir}\Contents\2026\*"; DestDir: "{app}\Contents\2026"; Flags: recursesubdirs createallsubdirs ignoreversion; Check: Year2026
#endif
#if Has2027
Source: "{#BundleDir}\Contents\2027\*"; DestDir: "{app}\Contents\2027"; Flags: recursesubdirs createallsubdirs ignoreversion; Check: Year2027
#endif

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Code]
var
  MatchedYears, UnmatchedYears: String;

{ The four series the plug-in knows, from bundle.json. Each is a registry key under AutoCAD. }
function SeriesInstalled(const Series: String): Boolean;
begin
  Result := RegKeyExists(HKLM64, 'SOFTWARE\Autodesk\AutoCAD\' + Series)
         or RegKeyExists(HKLM,   'SOFTWARE\Autodesk\AutoCAD\' + Series);
end;

{ Every series the machine reports, so a refusal can name what it found instead of only saying
  "not supported". }
function AllSeries: String;
var
  Names: TArrayOfString;
  I: Integer;
begin
  Result := '';
  if RegGetSubkeyNames(HKLM64, 'SOFTWARE\Autodesk\AutoCAD', Names) then
    for I := 0 to GetArrayLength(Names) - 1 do
      if Pos(Names[I], Result) = 0 then
      begin
        if Result <> '' then Result := Result + ', ';
        Result := Result + Names[I];
      end;
end;

function NoteYear(const Year, Series: String; const InPackage: Boolean): Boolean;
begin
  Result := False;
  if not SeriesInstalled(Series) then Exit;
  if not InPackage then
  begin
    if UnmatchedYears <> '' then UnmatchedYears := UnmatchedYears + ', ';
    UnmatchedYears := UnmatchedYears + Year + ' (series ' + Series + ', no build in this package)';
    Exit;
  end;
  Result := True;
  if MatchedYears <> '' then MatchedYears := MatchedYears + ', ';
  MatchedYears := MatchedYears + Year + ' (series ' + Series + ')';
end;

var
  M2024, M2025, M2026, M2027: Boolean;

function Year2024: Boolean; begin Result := M2024; end;
function Year2025: Boolean; begin Result := M2025; end;
function Year2026: Boolean; begin Result := M2026; end;
function Year2027: Boolean; begin Result := M2027; end;

function AnyYearMatched: Boolean;
begin
  Result := M2024 or M2025 or M2026 or M2027;
end;

function InitializeSetup: Boolean;
var
  Found: String;
begin
  MatchedYears := '';
  UnmatchedYears := '';

  M2024 := NoteYear('2024', 'R24.3', {#Has2024});
  M2025 := NoteYear('2025', 'R25.0', {#Has2025});
  M2026 := NoteYear('2026', 'R25.1', {#Has2026});
  M2027 := NoteYear('2027', 'R26.0', {#Has2027});

  if not AnyYearMatched then
  begin
    { The refusal is the feature: it names what is on the machine and what this package can
      serve, rather than installing a bundle no Civil 3D here would load. }
    Found := AllSeries;
    if Found = '' then
      Found := 'none (no HKLM\SOFTWARE\Autodesk\AutoCAD key)';
    if UnmatchedYears = '' then
      UnmatchedYears := 'none';
    MsgBox('No Civil 3D version this package can serve was found.' + #13#10#13#10 +
           'AutoCAD series on this machine: ' + Found + #13#10 +
           'Series this package supports: R24.3 (2024), R25.0 (2025), R25.1 (2026), R26.0 (2027).' +
           #13#10#13#10 +
           'Installed years this package has no build for: ' + UnmatchedYears,
           mbCriticalError, MB_OK);
    Result := False;
    Exit;
  end;

  if UnmatchedYears <> '' then
    MsgBox('Installing for: ' + MatchedYears + '.' + #13#10#13#10 +
           'Skipped, because this package has no build for them: ' + UnmatchedYears + '.',
           mbInformation, MB_OK);

  Result := True;
end;
