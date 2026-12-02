' SPDX-License-Identifier: AGPL-3.0-only
' Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
Option Explicit
Dim fs, shell, folder, executable, script
Set fs = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
If WScript.Arguments.Count <> 0 Then WScript.Quit 2
folder = fs.GetParentFolderName(WScript.ScriptFullName)
executable = shell.ExpandEnvironmentStrings("%SystemRoot%") & "\System32\WindowsPowerShell\v1.0\powershell.exe"
script = fs.BuildPath(folder, "Install-NexusGui.ps1")
If Not fs.FileExists(script) Then
    MsgBox "Rozbal cely instalacny balik do jedneho priecinka.", vbExclamation, "Redimo Nexus"
    WScript.Quit 1
End If
shell.Run Chr(34) & executable & Chr(34) & " -NoProfile -STA -WindowStyle Hidden -File " & Chr(34) & script & Chr(34) & " -Existing", 0, False
