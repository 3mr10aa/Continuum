# The glass proof, run on a Windows runner, twice: once asking for Vulkan and once
# letting wgpu choose (DX12 here). Each run gets its own screenshot and its own
# log, because a failure in one of them is a result, not a reason to stop.
# Nothing here fails the build: it prints what happened and keeps the files.

$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
$exe  = Join-Path $root 'target/release/proto-iced.exe'
$temp = $env:RUNNER_TEMP

# The runner's screen is 1024x768 and the window needs 1180x760 at least, so the
# resolution is raised first. EnumDisplaySettings can report no modes and the
# change is still accepted, so its result is printed and not acted on.
Write-Output "=== display ==="
try {
  Add-Type -MemberDefinition @'
[StructLayout(LayoutKind.Sequential, CharSet = CharSet.Ansi)]
public struct DEVMODE {
  [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string dmDeviceName;
  public short dmSpecVersion; public short dmDriverVersion; public short dmSize; public short dmDriverExtra;
  public int dmFields; public int dmPositionX; public int dmPositionY;
  public int dmDisplayOrientation; public int dmDisplayFixedOutput;
  public short dmColor; public short dmDuplex; public short dmYResolution; public short dmTTOption; public short dmCollate;
  [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string dmFormName;
  public short dmLogPixels; public int dmBitsPerPel; public int dmPelsWidth; public int dmPelsHeight;
  public int dmDisplayFlags; public int dmDisplayFrequency; public int dmICMMethod; public int dmICMIntent;
  public int dmMediaType; public int dmDitherType; public int dmReserved1; public int dmReserved2;
  public int dmPanningWidth; public int dmPanningHeight;
}
[DllImport("user32.dll")] public static extern int EnumDisplaySettings(string dev, int mode, ref DEVMODE dm);
[DllImport("user32.dll")] public static extern int ChangeDisplaySettings(ref DEVMODE dm, int flags);
'@ -Name Disp -Namespace Native
  $dm = New-Object Native.Disp+DEVMODE
  $dm.dmSize = [System.Runtime.InteropServices.Marshal]::SizeOf($dm)
  $enumerated = [Native.Disp]::EnumDisplaySettings($null, -1, [ref]$dm)
  Write-Output "EnumDisplaySettings returned $enumerated"
  $dm.dmPelsWidth = 1920
  $dm.dmPelsHeight = 1080
  $dm.dmFields = 0x80000 -bor 0x100000
  $changed = [Native.Disp]::ChangeDisplaySettings([ref]$dm, 0)
  Write-Output "ChangeDisplaySettings returned $changed (0 = applied)"
  Start-Sleep -Seconds 2
} catch {
  Write-Output "display change failed: $($_.Exception.Message)"
}

Write-Output "=== wallpaper ==="
try {
  Add-Type -AssemblyName System.Drawing
  $bmp = New-Object System.Drawing.Bitmap 1920,1080
  $g = [System.Drawing.Graphics]::FromImage($bmp)
  $g.Clear([System.Drawing.Color]::White)
  $red  = New-Object System.Drawing.SolidBrush ([System.Drawing.Color]::FromArgb(255,220,40,40))
  $blue = New-Object System.Drawing.SolidBrush ([System.Drawing.Color]::FromArgb(255,30,80,220))
  for ($y = 0; $y -lt 1080; $y += 80) {
    for ($x = 0; $x -lt 1920; $x += 80) {
      $brush = if ((([int]($x / 80)) + ([int]($y / 80))) % 2 -eq 0) { $red } else { $blue }
      $g.FillRectangle($brush, $x, $y, 80, 80)
    }
  }
  $png = Join-Path $temp 'checker.png'
  $bmp.Save($png, [System.Drawing.Imaging.ImageFormat]::Png)
  $sig = '[DllImport("user32.dll", CharSet = CharSet.Auto)] public static extern int SystemParametersInfo(int a, int b, string c, int d);'
  Add-Type -MemberDefinition $sig -Name Wall -Namespace Native
  [Native.Wall]::SystemParametersInfo(20, 0, $png, 3) | Out-Null
  Write-Output "wallpaper set: $png"
} catch {
  Write-Output "wallpaper failed: $($_.Exception.Message)"
}

function Invoke-Run([string]$tag, [string]$backend) {
  Write-Output "=== run $tag (backend: $backend) ==="
  $err = Join-Path $temp "shell-$tag-err.log"
  $out = Join-Path $temp "shell-$tag-out.log"
  if ($backend) { $env:WGPU_BACKEND = $backend } else { Remove-Item Env:WGPU_BACKEND -ErrorAction SilentlyContinue }
  $env:RUST_LOG = 'info'
  $p = Start-Process -FilePath $exe -PassThru -RedirectStandardError $err -RedirectStandardOutput $out
  Start-Sleep -Seconds 25

  Write-Output "=== capture $tag ==="
  try {
    Add-Type -AssemblyName System.Windows.Forms, System.Drawing
    $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
    $shot = New-Object System.Drawing.Bitmap $b.Width, $b.Height
    $g2 = [System.Drawing.Graphics]::FromImage($shot)
    $g2.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)
    $file = Join-Path $temp "glass-$tag.png"
    # Save on the bitmap, not on the Graphics: that overload does not exist.
    $shot.Save($file, [System.Drawing.Imaging.ImageFormat]::Png)
    $g2.Dispose()
    $shot.Dispose()
    Write-Output "captured $file"
  } catch {
    Write-Output "capture failed: $($_.Exception.Message)"
  }
  Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue

  Write-Output "=== surface alpha mode ($tag) ==="
  Select-String -Path $err -Pattern 'alpha mode' -SimpleMatch | ForEach-Object { $_.Line }
  Write-Output "=== glass event ($tag) ==="
  Select-String -Path $err, $out -Pattern '"glass"' -SimpleMatch | ForEach-Object { $_.Line }
  Write-Output "=== adapter ($tag) ==="
  Select-String -Path $err -Pattern 'Available adapters|AdapterInfo|name: "' | ForEach-Object { $_.Line } | Select-Object -First 6
  Write-Output "=== errors ($tag) ==="
  Select-String -Path $err -Pattern 'Error|error\[|panicked' | ForEach-Object { $_.Line } | Select-Object -First 6
}

Invoke-Run 'vulkan' 'vulkan'
Invoke-Run 'dx12' ''
