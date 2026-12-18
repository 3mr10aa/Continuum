' Starts Continuum with no console window at all.
'
' The Start Menu entry, the desktop shortcut and the post-install launch all point at this file
' through wscript.exe, which has no console of its own. It runs Continuum.bat with window style 0,
' so nothing flashes on launch and no window stays on screen afterwards. A shortcut set to run
' minimised is not the same thing: it still shows for a moment, and it comes back on every launch.
'
' Everything the launcher and the engine print belongs in the log the app's Logs tab reads, not in
' a console window nobody asked for.
Option Explicit
Dim fso, shell, here, bat
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
here = fso.GetParentFolderName(WScript.ScriptFullName)
bat = fso.BuildPath(here, "Continuum.bat")
If Not fso.FileExists(bat) Then
  MsgBox "Continuum.bat is missing next to this launcher:" & vbCrLf & bat, 16, "Continuum"
  WScript.Quit 1
End If
shell.CurrentDirectory = here
shell.Run """" & bat & """", 0, False
