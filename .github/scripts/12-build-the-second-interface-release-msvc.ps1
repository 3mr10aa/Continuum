# An array, not a string: PowerShell does not split a variable into words, so a string
# here reaches cargo as one argument, "--features frames", and cargo refuses it. That is
# what the first gated run did.
$features = @()
if (Select-String -Path 'Cargo.toml' -Pattern '(?m)^frames\s*=' -Quiet) {
  # Always, not only when photographing. The hooks are not just for pictures: CHECK 6
  # drives the voice path through PROTO_VOICE_TEST, and a build with the hooks compiled
  # out opens a window and waits for a person instead - which is a 300-second hang, not
  # a failure, and it is exactly what a frame=false run did. A check that needs a hook
  # cannot depend on whether this run is taking photographs.
  $features = @('--features','frames')
  Write-Host 'this tree declares a frames feature: building with it, so every hook the checks use exists'
} else {
  Write-Host 'this tree has no frames feature: the hooks are unconditional here'
}
Write-Host ("cargo build --release --locked {0}" -f ($features -join ' '))
cargo build --release --locked @features
if ($LASTEXITCODE -ne 0) { throw "the second interface did not build (exit $LASTEXITCODE)" }
