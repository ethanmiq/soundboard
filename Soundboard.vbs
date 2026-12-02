' Launches the soundboard with no console window. Uses python.exe (not pythonw.exe)
' so it matches the existing Windows Firewall allow rule for Python 3.12.
Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = dir
sh.Run """" & dir & "\.venv\Scripts\python.exe"" """ & dir & "\soundboard.py""", 0, False
