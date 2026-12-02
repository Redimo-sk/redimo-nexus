' SPDX-License-Identifier: AGPL-3.0-only
' Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
Option Explicit
Dim fs, shell, folder, executable, command, pattern, server, status, localPort
Set fs = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
folder = fs.GetParentFolderName(WScript.ScriptFullName)
executable = shell.ExpandEnvironmentStrings("%SystemRoot%") & "\System32\WindowsPowerShell\v1.0\powershell.exe"
command = Quote(executable) & " -NoProfile -STA -WindowStyle Hidden -File " & Quote(fs.BuildPath(folder, "Open-Nexus.ps1")) & " -Desktop"
If WScript.Arguments.Count = 0 Then
    command = Quote(executable) & " -NoProfile -STA -WindowStyle Hidden -File " & Quote(fs.BuildPath(folder, "Open-NexusLan.ps1"))
End If
If WScript.Arguments.Count > 2 Then WScript.Quit 2
If WScript.Arguments.Count >= 1 Then
    server = WScript.Arguments(0)
    Set pattern = New RegExp
    pattern.Pattern = "^[a-zA-Z0-9_][a-zA-Z0-9_@.:-]{0,252}$"
    If Not pattern.Test(server) Then
        MsgBox "Skontroluj SSH adresu servera.", vbExclamation, "REDIMO Nexus"
        WScript.Quit 2
    End If
    command = command & " -Server " & Quote(server)
End If
If WScript.Arguments.Count = 2 Then
    localPort = WScript.Arguments(1)
    pattern.Pattern = "^[1-9][0-9]{0,4}$"
    If Not pattern.Test(localPort) Then WScript.Quit 2
    If CLng(localPort) < 1024 Or CLng(localPort) > 65535 Then WScript.Quit 2
    command = command & " -LocalPort " & CStr(CLng(localPort))
End If
On Error Resume Next
status = shell.Run(command, 0, True)
If Err.Number <> 0 Or status <> 0 Then
    MsgBox "Windows nespustil Nexus. Over, ci je balik rozbaleny a ci firemna politika povoluje spustenie skriptu. Podrobnosti najdes v START.html.", vbExclamation, "REDIMO Nexus"
End If
Function Quote(value)
    Quote = Chr(34) & value & Chr(34)
End Function
