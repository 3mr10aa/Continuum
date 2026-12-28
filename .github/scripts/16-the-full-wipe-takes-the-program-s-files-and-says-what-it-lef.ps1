$ErrorActionPreference = 'Stop'
# He ordered this control by name: every one of the app's files, two confirmations, and
# the exact list said before the second press and after it. What it must not do is
# leave a person with one exe and no program without saying so, so the one file that
# cannot be deleted is named with its reason.
#
# Every assertion below reads a machine token the binary prints in the same form in
# either language (STORAGE ..., WIPE removed:, WIPE left:), a path, a count, an exit
# code or a hash. None reads a sentence: the sentences are translated, and a check
# that depends on the product's wording fails whenever the wording changes. The one
# assertion that did (an English "the file that is running") went red on an Arabic
# sentence while the wipe itself was correct, and it reads the exe's path now.
$built = "shell-slint/target/release/$env:CONTINUUM_SLINT_BIN.exe"
if (-not (Test-Path $built)) { throw "no shell at $built" }
$scratch = Join-Path $env:RUNNER_TEMP ("wipe-" + [guid]::NewGuid().ToString('N'))
$app = Join-Path $scratch 'app'
$data = Join-Path $app 'data'
# A scratch install that looks like one: the shell runs from inside it, so "the exe
# that is running stays" is a fact about a real running copy rather than a claim.
New-Item -ItemType Directory -Force -Path (Join-Path $app 'shell'), (Join-Path $app 'py'),
  (Join-Path $app 'models'), $data, (Join-Path $data 'secrets') | Out-Null
Copy-Item $built (Join-Path $app 'shell\continuum-ui.exe') -Force
foreach ($f in @('py\python.exe','models\metro_fp16.onnx','launcher.ps1','version.txt','update.ps1')) {
  Set-Content -Path (Join-Path $app $f) -Value "install file: $f" -Encoding utf8NoBOM
}
# The interface language is written here rather than left to the product's default,
# which is the product's to change: Arabic today, and a check must not depend on it.
Set-Content -Path (Join-Path $data 'prefs.json') -Value '{"voice_lang":"ar","ui_lang":"en"}' -Encoding utf8NoBOM
Set-Content -Path (Join-Path $data 'engine.out.log') -Value '{"voice_lang":"ar"}' -Encoding utf8NoBOM
Set-Content -Path (Join-Path $data 'secrets\provider.key') -Value 'a key store a wipe takes' -Encoding utf8NoBOM

$sessionPath = Join-Path $data 'session.json'
$stub = Start-Process -FilePath (Join-Path $env:WINDIR 'System32\cmd.exe') `
  -ArgumentList '/c','ping -n 120 127.0.0.1 > nul' -PassThru -WindowStyle Hidden
Start-Sleep -Seconds 1
if ($stub.HasExited) { throw "the stub process exited before the wipe could stop it" }
$session = [ordered]@{ port = 0; pid = $stub.Id; version = $env:CONTINUUM_VERSION; token = 'wipe-proof-token'; endpoint = 'http://127.0.0.1:0'; created_at = (Get-Date).ToString('yyyy-MM-ddTHH:mm:sszzz') }
($session | ConvertTo-Json) | Set-Content -Path $sessionPath -Encoding utf8NoBOM

$env:PROTO_SELFTEST = '1'
$env:PROTO_WIPE = '1'
$env:PROTO_SESSION = $sessionPath
$env:PROTO_PREFS = (Join-Path $data 'prefs.json')
$env:PROTO_INSTALL = $app
$env:PROTO_POINTER = (Join-Path $app 'data-path.txt')
$exe = Join-Path $app 'shell\continuum-ui.exe'
# The list the card offers before the press: it has to name the files that are about to
# go, or "names exactly what it deletes" is a claim about a list nobody has seen.
# The list run must not wipe: PROTO_WIPE is set for the run below it, and leaving it
# set here made the first process print the plan and then perform the wipe, so the
# second process found an empty folder and reported that it removed nothing.
Remove-Item Env:PROTO_WIPE -ErrorAction SilentlyContinue
$env:PROTO_WIPE_LIST = '1'
$plan = (& $exe 2>&1 | Out-String)
Remove-Item Env:PROTO_WIPE_LIST -ErrorAction SilentlyContinue
$planLines = @($plan -split "`n" | Where-Object { $_ -match 'WIPE plan: ' })
Write-Host "--- the list before the press: $($planLines.Count) line(s) ---"
$planLines | ForEach-Object { Write-Host $_ }
foreach ($named in @('version.txt','metro_fp16.onnx','prefs.json','shell\continuum-ui.exe')) {
  if (-not ($planLines -match [regex]::Escape($named))) {
    throw "the list offered before the press does not name ${named}: $plan"
  }
}
$env:PROTO_WIPE = '1'
$out = (& $exe 2>&1 | Out-String)
$code = $LASTEXITCODE
Write-Host "--- full wipe (exit $code) ---"
Write-Host $out
$null = $stub.WaitForExit(30000)
$stub.Refresh()
if (-not $stub.HasExited) {
  Stop-Process -Id $stub.Id -Force -ErrorAction SilentlyContinue
  throw "the wipe did not stop the engine: the stub process $($stub.Id) was still running 30s later. It printed: $out"
}
if ($code -ne 0) { throw "the wipe exited ${code}: $out" }
if ($out -notmatch 'STORAGE wipe ok:') { throw "the wipe did not report itself: $out" }
if ($out -match 'STORAGE wipe refused:') { throw "the wipe refused instead of wiping: $out" }

# What has to be gone: the program's files, and the data with them.
$gone = @('py\python.exe','models\metro_fp16.onnx','launcher.ps1','version.txt','update.ps1','data\prefs.json','data\session.json','data\secrets')
$left = @()
foreach ($n in $gone) { if (Test-Path (Join-Path $app $n)) { $left += $n } }
if ($left.Count -gt 0) { throw ("the wipe left " + ($left -join ', ') + " behind. It printed: " + $out) }

# What has to be there: the exe that is running, and the answer has to say why.
# Why it stayed is a sentence, and the sentence is translated, so the assertion is on
# the path the line carries in either language - never on the words around it.
$running = Join-Path $app 'shell\continuum-ui.exe'
if (-not (Test-Path $running)) { throw "the running exe was removed, which cannot happen - and the step would be lying about what the control does: $out" }
# The full list goes to the log as it happens, every file, so nothing is hidden behind
# the twelve-item rule on the status line.
$removedLines = @($out -split "`n" | Where-Object { $_ -match 'WIPE removed: ' })
$leftLines = @($out -split "`n" | Where-Object { $_ -match 'WIPE left: ' })
if (-not ($leftLines -match [regex]::Escape($running))) {
  throw "the wipe did not name the running exe ($running) among what it left: $out"
}
foreach ($named in @('version.txt','metro_fp16.onnx')) {
  if ($out -notmatch [regex]::Escape($named)) { throw "the wipe did not name $named among what it removed: $out" }
}
if ($removedLines.Count -lt 8) { throw "the full list is not in the log: $($removedLines.Count) WIPE removed line(s). It printed: $out" }
if ($leftLines.Count -lt 1) { throw "the log names nothing as left behind: $out" }
foreach ($named in @('version.txt','metro_fp16.onnx','prefs.json')) {
  if (-not ($removedLines -match [regex]::Escape($named))) {
    throw "the log does not name ${named} among what the wipe removed: $out"
  }
}
Write-Host ("wipe: {0} removed line(s) and {1} left-behind line(s) in the log" -f $removedLines.Count, $leftLines.Count)
Write-Host "wipe: the program's files and the data are gone, the running exe is still there and named as the reason"
"wipe: the full wipe removed the install's files and the data folder, and named the running exe as the one thing it could not take" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
exit 0
