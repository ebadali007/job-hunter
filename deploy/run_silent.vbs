Set fso = CreateObject("Scripting.FileSystemObject")
Set WshShell = CreateObject("WScript.Shell")
repoDir = fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName))
WshShell.CurrentDirectory = repoDir

venvPython = repoDir & "\.venv\Scripts\pythonw.exe"
If fso.FileExists(venvPython) Then
    pyCmd = """" & venvPython & """"
Else
    pyCmd = "pythonw"
End If

WshShell.Run pyCmd & " -u run.py --port 8050 --no-browser", 0, False
Set WshShell = Nothing
Set fso = Nothing
