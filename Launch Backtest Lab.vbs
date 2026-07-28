' Launches the Backtest Lab dashboard as a native window with no console
' flash and no terminal. Double-click this file, or pin a shortcut to it
' (right-click -> Show more options -> Send to -> Desktop (create shortcut))
' to your desktop / taskbar.
'
' Uses pythonw.exe (the console-less Python launcher) so no window flickers
' before the dashboard's own native window opens.

Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)

pythonw = "C:\Users\ASUS\AppData\Local\Microsoft\WindowsApps\pythonw.exe"
appPy = scriptDir & "\dashboard\app.py"

Set shell = CreateObject("WScript.Shell")
shell.Run """" & pythonw & """ """ & appPy & """", 0, False
