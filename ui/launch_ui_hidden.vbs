' ComfyUI Batch Studio Web Console silent launcher
Set fso = CreateObject("Scripting.FileSystemObject")
uiDir = fso.GetParentFolderName(WScript.ScriptFullName)
Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = uiDir
sh.Run """" & uiDir & "\start_ui_silent.cmd""", 0, True
