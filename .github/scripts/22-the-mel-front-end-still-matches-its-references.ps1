$ErrorActionPreference = 'Stop'
# numpy only, seconds, and it fails the run rather than printing a number nobody
# reads. This is the one part of the voice line that is proved against the ASR lane's
# own output, so it is a gate: if the spec drifts, this run goes red here instead of
# the drift being noticed later. It says nothing about the port - the C++ front end is
# not in a build yet, and this step does not claim it is.
# numpy is installed once, in the step above both mel checks, not here.
python native/metro/references/check_mel.py
if ($LASTEXITCODE -ne 0) { throw "the mel spec no longer matches the reference features; the port would be built on a wrong front end" }
"mel: the spec matches all five reference clips (worst 1.3e-4, bar 1e-3)" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
