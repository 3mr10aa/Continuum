$ErrorActionPreference = 'Stop'
$exe = "shell-slint/target/release/$env:CONTINUUM_SLINT_BIN.exe"
if (-not (Test-Path $exe)) { throw "no exe at $exe" }
$text = [System.Text.Encoding]::ASCII.GetString([System.IO.File]::ReadAllBytes((Resolve-Path $exe)))
$hasFeature = Select-String -Path 'shell-slint/Cargo.toml' -Pattern '(?m)^frames\s*=' -Quiet
$found = @()
# All six, not four: PROTO_CORE_TAB and PROTO_CORE_DETAILS were missing from this
# list, so a photographing build that lacked exactly those two passed the gate and
# went on to photograph the ordinary app - the failure this step exists to prevent.
foreach ($name in 'PROTO_CORE_DEMO','PROTO_CORE_VIEW','PROTO_CORE_TAB','PROTO_CORE_DETAILS','PROTO_CHAT_FIXTURE','PROTO_SCREEN','PROTO_VOICE_TEST') {
  if ($text.Contains($name)) { $found += $name }
}
if ($hasFeature) {
  if ($found.Count -eq 0) { throw "this tree has a frames feature and this build asked for it, but neither PROTO_CHAT_FIXTURE nor PROTO_SCREEN is in the binary: the photograph would show the ordinary app" }
  Write-Host ("frame hooks in the binary: {0}" -f ($found -join ', '))
} else {
  Write-Host ("no frames feature in this tree; hooks present in the binary: {0}" -f ($found -join ', '))
}
