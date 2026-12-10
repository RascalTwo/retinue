' mediapause auto-start (hidden). Put a SHORTCUT to this in the Startup folder
' (shell:startup) - not a copy. It resolves mediapause.ps1 relative to ITSELF, so a
' copy sitting alone in Startup would look beside itself and find nothing.
' The Startup folder runs this in the interactive session (session 1), which is
' required: the Windows media API refuses to work from session 0.
'
' Locates mediapause.ps1 relative to ITSELF rather than a hardcoded path, so the
' member can live anywhere - the same reason the Mac binary walks up looking for
' config.json instead of assuming a home directory.
Option Explicit
Dim sh, fso, here
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
here = fso.GetParentFolderName(WScript.ScriptFullName)
sh.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -File """ & here & "\mediapause.ps1""", 0, False
