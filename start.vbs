Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
base = fso.GetParentFolderName(WScript.ScriptFullName)
python = fso.BuildPath(base, ".venv\Scripts\pythonw.exe")
script = fso.BuildPath(base, "claude_usage_tray.py")
shell.Run """" & python & """ """ & script & """", 0, False
