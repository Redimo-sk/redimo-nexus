' SPDX-License-Identifier: AGPL-3.0-only
' Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
Option Explicit
Dim fs, shell, folder, executable, args, candidate, status, finder, path, item
Set fs = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
folder = fs.GetParentFolderName(WScript.ScriptFullName)
If Not fs.FileExists(fs.BuildPath(folder,"vault-windows.py")) Or Not fs.FileExists(fs.BuildPath(folder,"vault-owner.py")) Then
    MsgBox "Najprv rozbal cely instalacny balik Nexus do jedneho priecinka.", vbExclamation, "Redimo Nexus"
    WScript.Quit 1
End If
executable = ""
For Each item In Array("py.exe","python.exe")
    Set finder = shell.Exec(Q(shell.ExpandEnvironmentStrings("%SystemRoot%") & "\System32\where.exe") & " " & item)
    Do Until finder.StdOut.AtEndOfStream
        candidate = Trim(finder.StdOut.ReadLine)
        If fs.FileExists(candidate) And InStr(1,candidate,"\Microsoft\WindowsApps\",vbTextCompare)=0 Then
            args = " -I "
            If item="py.exe" Then args = " -3 -I "
            status = shell.Run(Q(candidate) & args & "-c " & Q("import sys,tkinter;sys.exit(sys.version_info<(3,10))"),0,True)
            If status=0 Then executable=candidate: Exit Do
        End If
    Loop
    If executable<>"" Then Exit For
Next
If executable="" Then
    MsgBox "Nainstaluj Python 3.10 alebo novsi s Tcl/Tk z python.org/downloads/windows, potom otvor tento subor znova.",vbExclamation,"Redimo Nexus"
    WScript.Quit 1
End If
status=shell.Run(Q(executable) & args & Q(fs.BuildPath(folder,"vault-windows.py")),0,True)
If status<>0 Then MsgBox "Osobny sprievodca sa nepodaril spustit. Skontroluj rozbalenie balika a dostupnost pracovnej plochy.",vbExclamation,"Redimo Nexus"
Function Q(value)
    Q=Chr(34) & value & Chr(34)
End Function
