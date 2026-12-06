Option Explicit
Dim sh, fso, base, runtime, app, q
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
base = fso.GetParentFolderName(WScript.ScriptFullName)
runtime = base & "\.venv\Scripts\pythonw.exe"
app = base & "\app.py"
q = Chr(34)
sh.CurrentDirectory = base
If Not fso.FileExists(runtime) Or Not fso.FileExists(base & "\.venv\.release-ready") Then
  sh.Run q & base & "\Start.cmd" & q, 1, False
Else
  sh.Run q & runtime & q & " -E -s -B " & q & app & q, 0, False
End If