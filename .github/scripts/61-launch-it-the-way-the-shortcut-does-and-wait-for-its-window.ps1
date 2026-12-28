$ErrorActionPreference = 'Stop'
# Exactly what the Start Menu shortcut does: wscript runs Continuum.vbs, which starts
# Continuum.bat hidden, which runs the launcher, which starts the engine and the shell.
# This step only launches and records what it saw. Each assertion that follows is its
# own step, so a red one names the thing that broke instead of three of them sharing
# an exit code.
Add-Type @"
using System;
using System.Text;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public class WindowProbe {
  delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
  [DllImport("user32.dll")] static extern bool EnumWindows(EnumWindowsProc cb, IntPtr l);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll", CharSet = CharSet.Auto)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet = CharSet.Auto)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  public static List<string> Consoles() {
    var found = new List<string>();
    EnumWindows((h, l) => {
      if (!IsWindowVisible(h)) return true;
      var cls = new StringBuilder(256); GetClassName(h, cls, 256);
      var name = cls.ToString();
      if (name == "ConsoleWindowClass" || name == "CASCADIA_HOSTING_WINDOW_CLASS") {
        var t = new StringBuilder(512); GetWindowText(h, t, 512);
        found.Add(name + " :: " + t.ToString());
      }
      return true;
    }, IntPtr.Zero);
    return found;
  }
}
"@
$dir = Join-Path $env:LOCALAPPDATA 'Continuum'
$before = @([WindowProbe]::Consoles())
Write-Host ("console windows on this desktop before the launch: {0}" -f $before.Count)
$vbs = Join-Path $dir 'Continuum.vbs'
# The frame counter is read a few steps below. Its 16 ms tick is otherwise subscribed
# only while something on screen is moving, so a window that is launched and left
# alone has no frames to count and writes no line at all - which is exactly the case
# a freeze looks like. This asks for the tick by name; it travels through wscript,
# the batch file and the launcher to the shell.
$env:CONTINUUM_FPS_LOG = '1'
$w = Start-Process -FilePath (Join-Path $env:WINDIR 'System32\wscript.exe') -ArgumentList "`"$vbs`"" -PassThru
Write-Host ("launched {0} through wscript, pid {1}" -f $vbs, $w.Id)

# The product's promise is liveness, not a number: the launcher waits while the engine
# process is alive and making progress, and gives up only when it has died or produced
# nothing for three minutes. So this waits the same way. The 900 seconds below is a
# ceiling for a hung runner, not the product's promise.
$t0 = Get-Date
$openDeadline = $t0.AddSeconds(900)
$shellNames = @('continuum-ui')
$sawEngine = $false
$engineGoneSince = $null
while ((Get-Date) -lt $openDeadline -and @(Get-Process -Name $shellNames -ErrorAction SilentlyContinue).Count -eq 0) {
  $engines = @(Get-Process -Name 'python','pythonw' -ErrorAction SilentlyContinue)
  if ($engines.Count -gt 0) {
    if (-not $sawEngine) {
      $sawEngine = $true
      Write-Host ("an engine process appeared after {0:N1}s" -f ((Get-Date) - $t0).TotalSeconds)
    }
    $engineGoneSince = $null
  } elseif ($sawEngine -and -not $engineGoneSince) {
    $engineGoneSince = Get-Date
    Write-Host ("the engine process is gone after {0:N1}s and no window has appeared" -f ((Get-Date) - $t0).TotalSeconds)
  } elseif ($engineGoneSince -and ((Get-Date) - $engineGoneSince).TotalSeconds -gt 210) {
    # The launcher's own patience is three minutes of no progress, and it puts the
    # reason on screen when it gives up. Waiting less than that here means the check
    # gives up first and never sees the message it was built to read.
    Write-Host 'the engine has been gone for three and a half minutes and no window appeared'
    break
  }
  Start-Sleep -Seconds 2
}
$waited = ((Get-Date) - $t0).TotalSeconds
Start-Sleep -Seconds 3
$after = @([WindowProbe]::Consoles())
$shellProcs = @(Get-Process -Name $shellNames -ErrorAction SilentlyContinue)
Write-Host ("waited {0:N1}s; shell processes running: {1}; console windows after: {2}" -f $waited, $shellProcs.Count, $after.Count)
[ordered]@{
  before = $before; after = $after; waited = $waited
  shell = $shellProcs.Count; wscript = $w.Id
  shells = @($shellProcs | ForEach-Object { $_.ProcessName })
} | ConvertTo-Json -Depth 5 | Set-Content (Join-Path $env:RUNNER_TEMP 'launch.json') -Encoding utf8
Write-Host ("facts written to {0}" -f (Join-Path $env:RUNNER_TEMP 'launch.json'))
