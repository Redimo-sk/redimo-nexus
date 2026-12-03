# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
# A private Windows desktop exercises the actual dialog without taking focus.
param([switch]$IsolatedChild)
$ErrorActionPreference='Stop'
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class InstallerTestDesktop {
  [DllImport("user32.dll",CharSet=CharSet.Unicode,SetLastError=true)]
  public static extern IntPtr CreateDesktop(string n,IntPtr d,IntPtr m,int f,uint a,IntPtr s);
  [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
  public struct Startup { public int cb; public string reserved,desktop,title; public int x,y,sx,sy,xc,yc,fill,flags; public short show,cb2; public IntPtr p2,inH,outH,errH; }
  [StructLayout(LayoutKind.Sequential)] public struct Pi {public IntPtr process,thread; public int pid,tid;}
  [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool CreateProcess(string app,System.Text.StringBuilder cmd,IntPtr pa,IntPtr ta,bool inherit,uint flags,IntPtr env,string cwd,ref Startup si,out Pi pi);
  [DllImport("kernel32.dll")] static extern uint WaitForSingleObject(IntPtr h,uint ms);
  [DllImport("kernel32.dll")] static extern bool GetExitCodeProcess(IntPtr h,out uint code);
  [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
  [DllImport("user32.dll")] public static extern bool CloseDesktop(IntPtr h);
  public static int Run(string name,string exe,string script) {
    Startup si=new Startup();si.cb=Marshal.SizeOf(si);si.desktop=name;Pi pi;
    var cmd=new System.Text.StringBuilder("\""+exe+"\" -NoProfile -STA -File \""+script+"\" -IsolatedChild");
    if(!CreateProcess(exe,cmd,IntPtr.Zero,IntPtr.Zero,false,0x08000000,IntPtr.Zero,null,ref si,out pi))throw new System.ComponentModel.Win32Exception();
    try {if(WaitForSingleObject(pi.process,40000)!=0)throw new TimeoutException(); uint code;GetExitCodeProcess(pi.process,out code);return (int)code;}
    finally {CloseHandle(pi.thread);CloseHandle(pi.process);}
  }
}
"@
$id=[guid]::NewGuid().ToString('N')
if (!$IsolatedChild) {
    $desktopName="nexus-test-$id"
    $desktop=[InstallerTestDesktop]::CreateDesktop($desktopName,0,0,0,0x1ff,0)
    if ($desktop -eq [IntPtr]::Zero) {throw 'Private desktop required'}
    try {$rc=[InstallerTestDesktop]::Run($desktopName,(Join-Path $PSHOME 'powershell.exe'),$PSCommandPath)}
    finally {[void][InstallerTestDesktop]::CloseDesktop($desktop)}
    if ($rc -ne 0) {throw "Isolated Windows Forms test failed ($rc)"}
    'PASS private desktop: SHA consent, sudo failure/retry, responsive UI, double-click and browser handoff'
    return
}
$base=Join-Path ([IO.Path]::GetTempPath()) "nexus-install-gui-$id"
[void][IO.Directory]::CreateDirectory($base)
try {
    Copy-Item (Join-Path $PSScriptRoot '../foundation/Install-NexusGui.ps1') $base
    foreach ($helper in 'Start-NexusPersonalConsole.ps1','NexusSshHostPin.ps1','Confirm-NexusCard.ps1','RedimoStudioWindow.ps1','RedimoStudio.ico') {
        Copy-Item (Join-Path $PSScriptRoot ('../foundation/'+$helper)) $base
    }
    Set-Content (Join-Path $base 'Install-NexusSsh.ps1') @"
param([string]`$Archive,[string]`$Sha256,[string]`$Server,[string]`$Admin,[string]`$Owner,[string]`$HostFingerprint,[switch]`$NoBrowser,[switch]`$WithoutClaude,[switch]`$WithTerminal,[switch]`$CheckRoute,[switch]`$Personal,[switch]`$Graphical,[string]`$ApproveCard,[switch]`$Reopen,[switch]`$IssueCode)
if (`$Reopen) {
    if (!`$Graphical -or !`$Personal -or `$IssueCode -or `$Archive -or `$Sha256 -or `$Admin -ne 'owner' -or `$Owner -ne 'owner' -or `$HostFingerprint -ne ('SHA256:'+('A'*43))) {throw 'Expected existing installation only'}
    if (!(Test-Path (Join-Path `$PSScriptRoot 'route-try'))) {
        Set-Content (Join-Path `$PSScriptRoot 'route-try') 'once'
        throw 'SSH_ROUTE_UNAVAILABLE'
    }
    Add-Content (Join-Path `$PSScriptRoot 'reopens') 'once'
    'https://nexus.example:8443/'
    return
}
if ([bool]`$Graphical -ne [bool]`$Personal) {throw 'Incorrect graphical route'}
if (`$ApproveCard) {
    if (`$HostFingerprint -ne ('SHA256:'+('A'*43))) {throw 'Expected existing host pin'}
    if ((`$Admin -eq 'owner') -ne [bool]`$Personal) {throw 'Incorrect approval route'}
    if (`$ApproveCard -ne ('NEXUS-CARD/1 456789ab-1000-4000-8000-000000000001 '+('a'*64))) {throw 'foreign fixture'}
    Add-Content (Join-Path `$PSScriptRoot 'card-calls') 'once'
    'exact-card-approved'
    return
}
if ([bool]`$WithoutClaude -ne [bool]`$Personal -or [bool]`$WithTerminal -ne [bool]`$Personal) {throw 'Component selection not propagated'}
if (!`$NoBrowser -or `$Owner -ne 'owner' -or `$HostFingerprint -ne ('SHA256:'+('A'*43))) {throw 'invalid handoff'}
if (`$Admin -eq 'owner' -and (!`$Personal -or !`$Graphical)) {throw 'Expected graphical personal route'}
Add-Content -LiteralPath (Join-Path `$PSScriptRoot 'calls') 'started'
Start-Sleep -Milliseconds 500
if (`$Admin -eq 'denied') {throw 'The delegated account requires preauthorized sudo -n for this installer.'}
'https://nexus.example:8443/'
"@
    Set-Content (Join-Path $base 'Open-NexusBrowser.ps1') @"
function Open-NexusPage([string]`$Url) {
    if (`$Url -ne 'https://nexus.example:8443/') {throw 'Invalid receipt'}
    Set-Content (Join-Path `$PSScriptRoot 'opened') 'default'
}
"@
    $zip=Join-Path $base 'release.zip'
    [IO.File]::WriteAllBytes($zip,[byte[]]@(1,2))
    . (Join-Path $base 'Install-NexusGui.ps1')
    Add-Type -AssemblyName System.Windows.Forms
    $heartbeat=[Windows.Forms.Timer]::new()
    $heartbeat.Interval=50
    $test=@{Phase=0; Error=$null; Ticks=0; Mid=0}
    $heartbeat.Add_Tick({
        $window=[Windows.Forms.Application]::OpenForms | Select-Object -First 1
        if (!$window) {return}
        try {
            $test.Ticks++
            if ($test.Ticks -gt 250) {throw 'Dialog timeout'}
            $table=$window.Controls.Find('RedimoStudioContent',$true)[0]
            $action=$table.Controls['InstallAction']
            $status=$table.Controls['InstallStatus']
            if ($test.Phase -eq 0) {
                if ($table.Controls['InstallUbuntuTerminal'].Checked) {throw 'Expected optional terminal off'}
                if (!$table.Controls['InstallClaudeCode'].Checked) {throw 'Expected Claude Code selected by default'}
                if (!$table.Controls['PersonalMode'].Checked) {throw 'Expected personal installation by default'}
                $table.Controls['PersonalMode'].Checked=$false
                $values=@($zip,('a'*64),'fixture',('SHA256:'+('A'*43)),'denied','owner')
                $fieldNames=@('Archive','Sha256','Server','HostFingerprint','Admin','Owner')
                for ($i=0;$i -lt $fieldNames.Count;$i++) {$table.Controls[$fieldNames[$i]].Text=$values[$i]}
                $action.PerformClick()
                if ($status.Text -notmatch 'SHA-256' -or (Test-Path (Join-Path $base 'calls'))) {throw 'Hash confirmation missing'}
                $table.Controls['VerifyArchive'].Checked=$true
                $action.PerformClick(); $action.PerformClick()
                $test.Phase=1
            } elseif (!$action.Enabled) {$test.Mid++}
            elseif ($test.Phase -eq 1) {
                if ($status.Text -notmatch 'sudo' -or (Test-Path (Join-Path $base 'opened'))) {throw 'Failure handling'}
                $table.Controls['InstallUbuntuTerminal'].Checked=$true
                $table.Controls['InstallClaudeCode'].Checked=$false
                $table.Controls['PersonalMode'].Checked=$true
                $table.Controls['Admin'].Text='owner'
                if ($table.Controls['Owner'].Text -ne 'owner' -or $table.Controls['Owner'].Enabled) {throw 'Personal owner binding'}
                $action.PerformClick();$test.Phase=2
            } elseif ($test.Phase -eq 2) {
                if (!(Test-Path (Join-Path $base 'opened')) -or @(Get-Content (Join-Path $base 'calls')).Count -ne 2 -or $test.Mid -lt 2) {throw 'Handoff, duplicate or unresponsive UI'}
                if (!$table.Controls['ApproveCard'].Visible) {throw 'Missing personal card button'}
                $test.Phase=3;$window.Close()
            }
        } catch { $test.Error=$_.Exception.Message; $window.Close() }
    })
    $heartbeat.Start()
    try {Show-NexusInstaller} finally {$heartbeat.Dispose()}
    if ($test.Error -or $test.Phase -ne 3) {throw "UI test failed: $($test.Error)"}
    $returnTest=@{Phase=0;Error=$null}
    $timer=[Windows.Forms.Timer]::new();$timer.Interval=50
    $timer.Add_Tick({
        $window=[Windows.Forms.Application]::OpenForms | Select-Object -First 1
        if (!$window) {return}
        try {
            $table=$window.Controls.Find('RedimoStudioContent',$true)[0]
            if ($returnTest.Phase -eq 0) {
                if ($table.Controls['InstallUbuntuTerminal'].Visible -or $table.Controls['InstallClaudeCode'].Visible -or $table.Controls['InstallAction'].Visible -or $table.Controls['Archive'].Visible) {throw 'Unexpected installer controls'}
                $table.Controls['Server'].Text='fixture';$table.Controls['Admin'].Text='owner'
                $table.Controls['HostFingerprint'].Text='SHA256:'+('A'*43)
                $returnTest.Phase=1;$table.Controls['ReopenExisting'].PerformClick()
            } elseif ($returnTest.Phase -eq 1 -and $table.Controls['ReopenExisting'].Enabled) {
                if ($table.Controls['InstallStatus'].Text -notlike '*rovnakej LAN*' -or
                    $table.Controls['Server'].Text -ne 'fixture' -or $table.Controls['Admin'].Text -ne 'owner' -or
                    $table.Controls['HostFingerprint'].Text -ne ('SHA256:'+('A'*43))) {throw 'Network retry lost context'}
                $returnTest.Phase=2;$table.Controls['ReopenExisting'].PerformClick()
            } elseif ($returnTest.Phase -eq 2 -and $table.Controls['ReopenExisting'].Enabled) {
                if (!$table.Controls['PersonalPairingCode'].Visible -or !(Test-Path (Join-Path $base 'reopens')) -or
                    @(Get-Content (Join-Path $base 'calls')).Count -ne 2) {throw 'Return retriggered installation or failed'}
                $returnTest.Phase=3;$window.Close()
            }
        } catch {$returnTest.Error=$_.Exception.Message;$window.Close()}
    })
    $timer.Start()
    try {Show-NexusInstaller -ExistingMode} finally {$timer.Dispose()}
    if ($returnTest.Error -or $returnTest.Phase -ne 3) {throw 'Existing installation GUI flow failed'}
    . (Join-Path $base 'Confirm-NexusCard.ps1')
    foreach ($isPersonal in @($false,$true)) {
    $cardTest=@{Phase=0;Error=$null;Count=1+[int]$isPersonal}
    $cardTimer=[Windows.Forms.Timer]::new();$cardTimer.Interval=40
    $cardTimer.Add_Tick({
        $dialog=[Windows.Forms.Application]::OpenForms | Select-Object -First 1
        if (!$dialog) {return}
        try {
            $controls=$dialog.Controls.Find('RedimoStudioContent',$true)[0].Controls
            $inputField=$controls[1];$sendButton=$controls[3]
            if ($cardTest.Phase -eq 0) {
                if ($inputField.Text -or $sendButton.Enabled) {throw 'automatic selection'}
                $inputField.Text='invalid';if ($sendButton.Enabled) {throw 'invalid input'}
                $inputField.Text='NEXUS-CARD/1 456789ab-1000-4000-8000-000000000001 '+('a'*64)
                if (!$sendButton.Enabled -or $controls[2].Text -notmatch '456789ab / aaaaaaaaaaaa') {throw 'visible comparison missing'}
                $cardTest.Phase=1;$sendButton.PerformClick();$sendButton.PerformClick()
            } elseif ($controls[4].Text -like 'Server potvrdil*') {
                if (@(Get-Content (Join-Path $base 'card-calls')).Count -ne $cardTest.Count) {throw 'wrong approval count'}
                $cardTest.Phase=2;$dialog.Close()
            } elseif ($sendButton.Enabled) {throw 'explicit approval failed'}
        } catch {$cardTest.Error=$_.Exception.Message;$dialog.Close()}
    })
    $cardTimer.Start()
    $admin=if ($isPersonal) {'owner'} else {'admin'}
    try {Show-NexusCardApproval $null @{Server='fixture';Owner='owner';Admin=$admin;Personal=$isPersonal;HostFingerprint=('SHA256:'+('A'*43));Archive=$zip;Sha256=('a'*64)}} finally {$cardTimer.Dispose()}
    if ($cardTest.Error -or $cardTest.Phase -ne 2) {throw 'Card dialog test failed'}
    }
    'PASS Windows Forms: unchecked SHA rejected, asynchronous SSH handoff, double click, sudo failure, success and default browser invocation'
} finally {
    $expected=Join-Path ([IO.Path]::GetTempPath()) "nexus-install-gui-$id"
    if ([IO.Path]::GetFullPath($base) -ceq [IO.Path]::GetFullPath($expected)) {Remove-Item -LiteralPath $base -Recurse -Force}
}
