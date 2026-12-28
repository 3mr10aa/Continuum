$ErrorActionPreference = 'Stop'
# This check used to assert that package/models was empty, then that it carried
# exactly one model. It now asserts the property that survives the count changing:
# every file in the payload's models folder is named by the registry, every entry in
# the registry is on disk at the size and hash it states, and the runner the whisper
# entries need is there. A fourth engine would be a fourth entry, not an edit here.
$reg = Get-Content 'package/data/voice_models.json' -Raw | ConvertFrom-Json
$entries = @(@($reg.models) | Where-Object { $_.id })
if ($entries.Count -lt 1) { throw 'the registry names no model' }
$named = @{}
foreach ($e in $entries) {
  if (-not $e.file -or -not $e.backend) { throw "registry entry $($e.id) has no file or no backend" }
  $target = [System.IO.Path]::GetFullPath((Join-Path (Resolve-Path 'package/data').Path $e.file))
  if (-not (Test-Path $target)) { throw "registry entry $($e.id) points at $target, which is not in the payload" }
  $f = Get-Item $target
  if ($e.bytes -and ($f.Length -ne [int64]$e.bytes)) { throw "$($e.id): the registry says $($e.bytes) bytes, the file is $($f.Length)" }
  if ($e.sha256) {
    $h = (Get-FileHash $f.FullName -Algorithm SHA256).Hash.ToLower()
    if ($h -ne $e.sha256) { throw "$($e.id): sha256 $h does not match the registry's $($e.sha256)" }
  }
  $named[$f.FullName] = $true
  Write-Host ("model {0}: {1} ({2}), {3} MB" -f $e.id, $f.Name, $e.backend, [math]::Round($f.Length / 1MB, 1))
}
# Nothing rides in models\ that the registry does not name: an unnamed file is either a
# forgotten engine or a stale one, and both are the kind of thing that ships silently.
$stray = @(Get-ChildItem 'package/models' -Recurse -File -ErrorAction SilentlyContinue | Where-Object { -not $named.ContainsKey($_.FullName) })
if ($stray.Count -gt 0) {
  $list = ($stray | ForEach-Object { "  $($_.Name)  $([math]::Round($_.Length / 1MB, 1)) MB" }) -join "`n"
  throw "package/models carries $($stray.Count) file(s) the registry does not name:`n$list"
}
foreach ($rel in @('voice/whisper-cli.exe','voice/whisper.dll','voice/ggml.dll','voice/ggml-base.dll',
                   'voice/metro/metro.exe','voice/metro/onnxruntime.dll','voice/metro/vocab_id_to_piece.tsv',
                   'voice/metro/bpe.vocab','data/voice_models.json')) {
  if (-not (Test-Path (Join-Path 'package' $rel))) { throw "the payload is missing $rel" }
}
$size = [math]::Round((Get-ChildItem 'package' -Recurse -File | Measure-Object Length -Sum).Sum / 1MB, 1)
$line = "check 5: $($entries.Count) engines ship and every one is named by data/voice_models.json at its own size and hash; payload $size MB"
Write-Host $line
$line | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
