$ErrorActionPreference = 'Stop'
# This step is the reason the release was published as a prerelease: the update path
# above has now been proved against its own feed, on a real install of the previous
# release. Only here does it become the release people are offered.
$tag = "v$env:CONTINUUM_VERSION"
$headers = @{ Authorization = "Bearer $env:GH_TOKEN"; Accept = 'application/vnd.github+json' }
$rel = $null
try { $rel = Invoke-RestMethod -Headers $headers -Uri "https://api.github.com/repos/$env:GITHUB_REPOSITORY/releases/tags/$tag" } catch { }
if (-not $rel) { throw "there is no release $tag to promote; nothing was published by this run and none existed before it" }
if (-not $rel.prerelease) { throw "release $tag is already promoted" }
# The release being promoted must be this tree's: a prerelease left over from another
# build would otherwise be promoted on the strength of this run's proof.
$relSha = [string]$rel.target_commitish
if ($relSha -ne $env:GITHUB_SHA -and -not $env:GITHUB_SHA.StartsWith($relSha)) {
  throw "release $tag was built from $relSha, and this run is $env:GITHUB_SHA; refusing to promote another tree's release"
}
# make_latest is part of the patch, not a detail: a release created as a prerelease is
# not the repository's "latest" by default, and flipping the flag alone can leave the
# latest pointer on the previous stable - which is the URL a person and the fallback
# path both read.
$body = @{ prerelease = $false; make_latest = 'true' } | ConvertTo-Json
Invoke-RestMethod -Method Patch -Headers $headers -Uri "https://api.github.com/repos/$env:GITHUB_REPOSITORY/releases/$($rel.id)" -Body $body -ContentType 'application/json' | Out-Null
$after = Invoke-RestMethod -Headers $headers -Uri "https://api.github.com/repos/$env:GITHUB_REPOSITORY/releases/tags/$tag"
if ($after.prerelease) { throw "release $tag is still a prerelease after the patch" }

# The flag is a smaller claim than the one this step makes. What it has to prove is
# that a stable install will now be offered this build: the repository's latest release
# is this tag, and the feed a stable copy polls declares this version, this size and
# this hash. Everything below is that, checked rather than assumed.
$latestTag = ''
for ($i = 0; $i -lt 30; $i++) {
  try {
    $latest = Invoke-RestMethod -Headers $headers -Uri "https://api.github.com/repos/$env:GITHUB_REPOSITORY/releases/latest"
    $latestTag = $latest.tag_name
  } catch { $latestTag = '' }
  if ($latestTag -eq $tag) { break }
  Start-Sleep -Seconds 4
}
if ($latestTag -ne $tag) { throw "the repository's latest release is $latestTag, not $tag, after the promotion" }

# The installer this release actually carries, not the one this run built: an installer
# is not byte-reproducible, and a release published from another run's artifact is still
# the release people will download. The claim is about the published file, so the
# published file is what is compared.
$relAssets = Invoke-RestMethod -Headers $headers -Uri "https://api.github.com/repos/$env:GITHUB_REPOSITORY/releases/tags/$tag"
$asset = @($relAssets.assets) | Where-Object { $_.name -like 'Continuum-Setup-*.exe' } | Select-Object -First 1
if (-not $asset) { throw "release $tag carries no installer asset to compare the feed against" }
$wantSha = ([string]$asset.digest) -replace '^sha256:', ''
if ($wantSha -notmatch '^[0-9a-f]{64}$') { throw "the release's installer asset carries no sha256 digest, so the feed cannot be checked against it" }
$wantSize = [int64]$asset.size
$feedUrl = "https://github.com/$env:GITHUB_REPOSITORY/releases/latest/download/latest.json"
$feed = $null
for ($i = 0; $i -lt 30; $i++) {
  try {
    $feed = Invoke-RestMethod -Uri $feedUrl -TimeoutSec 30 -Headers @{ 'User-Agent' = 'continuum-promote' }
  } catch { $feed = $null }
  if ($feed -and $feed.version -eq $env:CONTINUUM_VERSION) { break }
  Start-Sleep -Seconds 4
}
if (-not $feed) { throw "the stable feed at $feedUrl did not answer after the promotion" }
$win = $feed.platforms.'windows-x86_64'
if ($feed.version -ne $env:CONTINUUM_VERSION) { throw "the stable feed declares $($feed.version), not $env:CONTINUUM_VERSION" }
if (-not $win) { throw "the stable feed carries no windows-x86_64 entry" }
if ($win.sha256 -ne $wantSha) { throw "the stable feed's sha256 is $($win.sha256), and the built installer's is $wantSha" }
if ([int64]$win.size -ne $wantSize) { throw "the stable feed's size is $($win.size), and the built installer's is $wantSize" }
$line = "promoted: $tag is the repository's latest release, and the stable feed declares $($feed.version) with the published installer's own sha256 ($wantSha) and size ($wantSize bytes)"
Write-Host $line
$line | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
