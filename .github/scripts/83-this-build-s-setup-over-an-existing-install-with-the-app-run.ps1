$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
$sys32 = Join-Path $env:WINDIR 'System32'
$headers = @{ Authorization = "Bearer $env:GH_TOKEN"; Accept = 'application/vnd.github+json' }
$rels = Invoke-RestMethod -Headers $headers -Uri "https://api.github.com/repos/$env:GITHUB_REPOSITORY/releases?per_page=30"
$current = [version]$env:CONTINUUM_VERSION
$previous = $rels |
  Where-Object { -not $_.draft -and -not $_.prerelease -and $_.tag_name -match '^v\d+\.\d+\.\d+$' -and [version]$_.tag_name.Substring(1) -lt $current } |
  Sort-Object { [version]$_.tag_name.Substring(1) } -Descending | Select-Object -First 1
if (-not $previous) {
  Write-Host 'no earlier release exists, so there is no existing install to upgrade: nothing to prove here yet.'
  exit 0
}
$asset = $previous.assets | Where-Object { $_.name -like 'Continuum-Setup-*.exe' } | Select-Object -First 1
$prevSetup = Join-Path $env:RUNNER_TEMP $asset.name
curl.exe -sSL -o $prevSetup $asset.browser_download_url
if ($LASTEXITCODE -ne 0) { throw 'downloading the previous installer failed' }

# A clean starting point: whatever is installed now goes first, so "over an existing
# install" means the previous release and nothing else.
$uninstaller = Join-Path $dir 'unins000.exe'
if (Test-Path $uninstaller) {
  $u = Start-Process -FilePath $uninstaller -PassThru -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART')
  $null = $u.WaitForExit(300000)
  Start-Sleep -Seconds 3
}
$log = Join-Path $env:RUNNER_TEMP 'upgrade-previous.log'
$p = Start-Process -FilePath $prevSetup -PassThru -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',"/LOG=$log")
if (-not $p.WaitForExit(600000)) { throw 'installing the previous release did not finish' }
if ($p.ExitCode -ne 0) { throw "installing the previous release exited $($p.ExitCode); see $log" }
$installed = (Get-Content (Join-Path $dir 'version.txt') -Raw).Trim()
if ($installed -ne $previous.tag_name.Substring(1)) { throw "the previous installer put $installed on the machine, not $($previous.tag_name.Substring(1))" }
Write-Host "existing install: $installed at $dir"

# The person's own things, planted in the install the upgrade has to carry forward.
New-Item -ItemType Directory -Force -Path (Join-Path $dir 'data') | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $dir 'workspace') | Out-Null
Set-Content -Path (Join-Path $dir 'data\my-note.txt') -Value 'my own note' -Encoding utf8
Set-Content -Path (Join-Path $dir 'workspace\my-file.txt') -Value 'my own file' -Encoding utf8
@{ lang = 'en'; provider = 'openai'; model = 'planted-model' } | ConvertTo-Json |
  Set-Content -Path (Join-Path $dir 'data\shell-prefs.json') -Encoding utf8NoBOM
$planted = @{}
foreach ($k in @('data\my-note.txt', 'workspace\my-file.txt', 'data\shell-prefs.json')) {
  $planted[$k] = (Get-FileHash (Join-Path $dir $k) -Algorithm SHA256).Hash
}

# A rule that selects a process by its command line is what catches the wscript and
# powershell hosts the app is started through. A rule that wide can take a process with
# nothing to do with the app, so three are started here and must survive the upgrade:
#   * a plain PowerShell, unrelated to anything;
#   * a script host running somebody else's .vbs;
#   * a PowerShell whose command line names a folder beside the install folder that
#     begins with the same name (Continuum-2 next to Continuum) - which a rule matching
#     the path without its trailing separator would have taken.
$bystanderDir = Join-Path $env:RUNNER_TEMP 'bystanders'
New-Item -ItemType Directory -Force -Path $bystanderDir | Out-Null
$someonesVbs = Join-Path $bystanderDir 'someone-elses.vbs'
Set-Content -Path $someonesVbs -Encoding ascii -Value @('Set sh = CreateObject("WScript.Shell")', 'WScript.Sleep 1800000')
$lookalike = "$($dir)-2\shell\continuum-ui.exe"
$bystanders = @()
$p1 = Start-Process -FilePath (Join-Path $sys32 'WindowsPowerShell\v1.0\powershell.exe') -ArgumentList @('-NoProfile','-NonInteractive','-WindowStyle','Hidden','-Command','Start-Sleep -Seconds 1800') -PassThru
$bystanders += [pscustomobject]@{ what = 'a plain PowerShell, unrelated to the app'; id = $p1.Id; started = $p1.StartTime }
$p2 = Start-Process -FilePath (Join-Path $sys32 'wscript.exe') -ArgumentList "`"$someonesVbs`"" -PassThru
$bystanders += [pscustomobject]@{ what = "a script host running $someonesVbs"; id = $p2.Id; started = $p2.StartTime }
$p3 = Start-Process -FilePath (Join-Path $sys32 'WindowsPowerShell\v1.0\powershell.exe') -ArgumentList @('-NoProfile','-NonInteractive','-WindowStyle','Hidden','-Command',"Write-Output '$lookalike'; Start-Sleep -Seconds 1800") -PassThru
$bystanders += [pscustomobject]@{ what = "a PowerShell naming $lookalike"; id = $p3.Id; started = $p3.StartTime }
foreach ($b in $bystanders) { Write-Host ("started beside the app: {0} (pid {1})" -f $b.what, $b.id) }

# And the app open, because that is how the person installs: they are looking at the
# window when the package finishes downloading.
$vbs = Join-Path $dir 'Continuum.vbs'
if (-not (Test-Path $vbs)) { throw "the previous release carries no $vbs, so the app cannot be opened the way a person opens it" }
$null = Start-Process -FilePath (Join-Path $sys32 'wscript.exe') -ArgumentList "`"$vbs`"" -WorkingDirectory $dir -PassThru
$deadline = (Get-Date).AddSeconds(120)
$open = $false
while ((Get-Date) -lt $deadline) {
  if (@(Get-Process -Name 'continuum-ui' -ErrorAction SilentlyContinue).Count -gt 0) { $open = $true; break }
  Start-Sleep -Seconds 2
}
if (-not $open) { throw 'the app did not come up before the upgrade, so this step would prove nothing about an upgrade over a running app' }
Start-Sleep -Seconds 10   # let the engine start its own processes and take its files
Write-Host ("before the upgrade: {0} process(es) of the app are running" -f @(Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($dir) }).Count)

# Whether the setup asks anything is something to look at, not something to infer from
# a timeout. A question from Inno is a message box: a top-level window of class #32770.
# This watches the desktop for as long as the setup runs and records every one that was
# not there before, then fails on any of them. /SILENT keeps the wizard's pages out of
# the way but not the questions, which is exactly the case Amr hit.
Add-Type @"
using System;
using System.Text;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public class DialogProbe {
  delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
  [DllImport("user32.dll")] static extern bool EnumWindows(EnumWindowsProc cb, IntPtr l);
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll", CharSet = CharSet.Auto)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet = CharSet.Auto)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  public static List<string> Dialogs() {
    var found = new List<string>();
    EnumWindows((h, l) => {
      var cls = new StringBuilder(256); GetClassName(h, cls, 256);
      if (cls.ToString() != "#32770") return true;
      uint pid; GetWindowThreadProcessId(h, out pid);
      var t = new StringBuilder(512); GetWindowText(h, t, 512);
      found.Add(pid.ToString() + " :: " + t.ToString());
      return true;
    }, IntPtr.Zero);
    return found;
  }
}
"@
$beforeDialogs = @([DialogProbe]::Dialogs())
Write-Host ("question windows on this desktop before the upgrade: {0}" -f $beforeDialogs.Count)

# THIS build's setup, over that install, with the app open. /SILENT: a question stops it.
# No /VERYSILENT and no /SUPPRESSMSGBOXES: those are the flags that made the old proof
# blind to this defect.
$ours = (Resolve-Path "out/Continuum-Setup-$env:CONTINUUM_VERSION.exe").Path
$upgradeLog = Join-Path $env:RUNNER_TEMP 'upgrade-ours.log'
$run = Start-Process -FilePath $ours -PassThru -ArgumentList @('/SILENT','/NORESTART',"/LOG=$upgradeLog")
$seenDialogs = @()
$deadline = (Get-Date).AddMinutes(15)
while (-not $run.HasExited -and (Get-Date) -lt $deadline) {
  foreach ($d in @([DialogProbe]::Dialogs())) {
    if ($beforeDialogs -notcontains $d -and $seenDialogs -notcontains $d) { $seenDialogs += $d }
  }
  Start-Sleep -Milliseconds 500
}
foreach ($d in $seenDialogs) {
  $who = 'a process that has since exited'
  $owner = Get-Process -Id ([int](($d -split ' :: ')[0])) -ErrorAction SilentlyContinue
  if ($owner) { $who = $owner.ProcessName }
  Write-Host ("  question window: {0} ({1})" -f $d, $who)
}
Write-Host ("question windows while it installed: {0}" -f $seenDialogs.Count)
if (-not $run.HasExited) {
  Get-Process -Name 'Continuum-Setup*' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
  throw ("the upgrade did not finish in 15 minutes: it stopped to ask something. Question windows: {0}. The log is {1}" -f (($seenDialogs -join ' | '), $upgradeLog))
}
if ($seenDialogs.Count -gt 0) {
  throw ("the upgrade put a question on screen instead of replacing the files: " + ($seenDialogs -join ' | '))
}
Write-Host "upgrade exit code: $($run.ExitCode)"
if ($run.ExitCode -ne 0) {
  Get-Content $upgradeLog -Tail 40 -ErrorAction SilentlyContinue | Write-Host
  throw "the upgrade exited $($run.ExitCode); the log is $upgradeLog"
}

# What the upgrade has to leave behind.
$after = (Get-Content (Join-Path $dir 'version.txt') -Raw).Trim()
if ($after -ne $env:CONTINUUM_VERSION) { throw "after the upgrade version.txt says $after, not $env:CONTINUUM_VERSION" }
$runtime = Join-Path $dir 'llama\b13269\llama-server.exe'
if (-not (Test-Path $runtime)) { throw "the upgrade left no $runtime, so the local model has no runtime and will offer a download that cannot happen offline" }
foreach ($k in $planted.Keys) {
  $path = Join-Path $dir $k
  if (-not (Test-Path $path)) { throw "the upgrade removed the person's $k" }
  $now = (Get-FileHash $path -Algorithm SHA256).Hash
  if ($now -ne $planted[$k]) { throw "the upgrade changed the person's $k" }
}
Write-Host "the person's files survived: $($planted.Keys -join ', ')"

# And the engine finds both pieces by itself after the upgrade. This is the check that
# would have caught "the local engine asked to download again".
#
# What the probe is, exactly: it imports the engine from the install folder and builds
# its own LocalRuntime with downloads off and no binary named, so nothing in this job's
# environment can help it. The weights go where a person's own download lands,
# {app}\data\models, because that is the state the question is about.
#
# The network is not cut in this step. What is asserted is the thing that would matter
# on a machine with no network: nothing is fetched, because downloads are off and the
# runtime folder is checked empty in the step after this one. The word for that is
# "with nothing handed to it and downloads off", not "offline".
#
# The state a settled machine reports is 'stopped' with an empty error and a note that
# says the model is on this machine: prepare() puts the pieces in place and does not
# start the server, so 'ready' is not something this probe can report. 'ready' is the server
# answering, and that is the next step's assertion.
$cache0 = 'C:\qwen0\Qwen3-0.6B-Q4_K_M.gguf'
$bytes0 = 396705472
$sha0 = 'ac2d97712095a558e31573f62f466a3f9d93990898b0ec79d7c974c1780d524a'
if (-not (Test-Path $cache0) -or (Get-Item $cache0).Length -ne $bytes0) {
  # A cold cache is not a reason to answer nothing: the weights are fetched once, and
  # the run after this one reads them from the cache.
  New-Item -ItemType Directory -Force -Path 'C:\qwen0' | Out-Null
  curl.exe -sSL -o $cache0 'https://huggingface.co/unsloth/Qwen3-0.6B-GGUF/resolve/main/Qwen3-0.6B-Q4_K_M.gguf'
  if ($LASTEXITCODE -ne 0) { throw 'the 0.6B weights could not be fetched, so the engine cannot be asked this question' }
}
$got0 = (Get-FileHash $cache0 -Algorithm SHA256).Hash.ToLower()
if ($got0 -ne $sha0) { throw "the 0.6B weights hash to $got0, and the manifest pins $sha0" }
$modelDir = Join-Path $dir 'data\models'
New-Item -ItemType Directory -Force -Path $modelDir | Out-Null
Copy-Item $cache0 (Join-Path $modelDir 'Qwen3-0.6B-Q4_K_M.gguf') -Force
$py = Join-Path $dir 'py\python.exe'
$out = & $py .github/scripts/runtime_probe.py --app $dir 2>&1
$out | ForEach-Object { Write-Host "  runtime: $_" }
if ($LASTEXITCODE -ne 0) { throw 'the runtime probe did not run' }
$text = ($out -join "`n")
if ($text -match 'التركيب ناقص') { throw 'the engine says the install is incomplete after a clean upgrade: the runtime is not where it looks' }
if ($text -notmatch "state='stopped'") { throw "after the upgrade the engine is not settled on a model that is on the machine: $text" }
if ($text -notmatch "error=''") { throw "after the upgrade the engine reports an error for a model that is on disk: $text" }
if ($text -notmatch 'the model is on this machine') { throw "the engine does not report the model as present after the upgrade: $text" }
$binaryLine = (($text -split "`n") | Where-Object { $_ -match "binary_path=" } | Select-Object -First 1)
if (-not $binaryLine) { throw "the engine found no llama-server after the upgrade: $text" }
# The probe prints Python's repr, so a Windows path arrives with every backslash doubled.
$binary = (($binaryLine -replace '^.*binary_path=', '').Trim("'")).Replace('\\', '\')
Write-Host ("  the engine's runtime, unescaped: " + $binary)
$expectedRuntime = Join-Path $dir 'llama\b13269\llama-server.exe'
if ($binary -ne $expectedRuntime) { throw "the engine's runtime is '$binary', not the install's own '$expectedRuntime'" }
if ($text -notmatch 'payload_dir=.* exists=True') { throw "the install's llama folder is not where the engine looks: $text" }
if ($text -notmatch 'weights qwen3-0\.6b-q4_k_m downloaded=True') { throw "the engine does not see the model that is on disk: $text" }

# The files on disk have to be THIS build's, and the runtime has to run. A file that
# exists and is the previous release's is the failure a hash catches and Test-Path
# cannot.
$built = (Resolve-Path 'package').Path
foreach ($f in @('Continuum.vbs','Continuum.bat','launcher.ps1','update.ps1','shell\continuum-ui.exe','llama\b13269\llama-server.exe')) {
  $installedFile = Join-Path $dir $f
  $builtFile = Join-Path $built $f
  if (-not (Test-Path $installedFile)) { throw "the upgrade left no $f in $dir" }
  if (-not (Test-Path $builtFile)) { throw "this build's payload carries no $f to compare the install against" }
  $a = (Get-FileHash $installedFile -Algorithm SHA256).Hash
  $b = (Get-FileHash $builtFile -Algorithm SHA256).Hash
  Write-Host ("replaced: {0} {1}" -f $f, $a)
  if ($a -ne $b) { throw "after the upgrade $f is not this build's file: installed $a, built $b" }
}
$verOut = & (Join-Path $dir 'llama\b13269\llama-server.exe') --version 2>&1 | Out-String
Write-Host ("the installed runtime's own version line, exit {0}:" -f $LASTEXITCODE)
($verOut.Trim() -split "`n") | ForEach-Object { Write-Host "  $_" }
if ($LASTEXITCODE -ne 0) { throw "the runtime the upgrade left behind does not run: exit $LASTEXITCODE" }
if ($verOut -notmatch 'version:\s*[0-9]') { throw "the runtime ran but printed no version line, so it is not the server this build ships: $verOut" }

# And the processes that have nothing to do with the app are still there. A rule that
# selects by command line is strong enough to take someone else's shell, so the strength
# is checked rather than assumed.
$lost = @()
foreach ($b in $bystanders) {
  $live = Get-Process -Id $b.id -ErrorAction SilentlyContinue
  if (-not $live) { $lost += ("{0} (pid {1}) is gone" -f $b.what, $b.id); continue }
  if ($live.StartTime -ne $b.started) { $lost += ("{0} (pid {1}) was replaced by another process" -f $b.what, $b.id); continue }
  Write-Host ("still running after the upgrade: {0} (pid {1})" -f $b.what, $b.id)
}
if ($lost.Count -gt 0) { throw ("the upgrade closed a process that has nothing to do with the app: " + ($lost -join '; ')) }

"upgrade over an existing install: the setup asked nothing, this build's files replaced the previous release's, the runtime on disk runs, the engine found its own runtime and the model with nothing handed to it and downloads off, the person's files survived, and the processes beside the app were left alone" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
foreach ($b in $bystanders) { Stop-Process -Id $b.id -Force -ErrorAction SilentlyContinue }
