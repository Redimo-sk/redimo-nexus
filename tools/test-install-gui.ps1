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
    Set-Content (Join-Path $base 'Install-NexusSsh.ps1') @"
param([string]`$Archive,[string]`$Sha256,[string]`$Server,[string]`$Admin,[string]`$Owner,[string]`$HostFingerprint,[switch]`$NoBrowser)
if (!`$NoBrowser -or `$Owner -ne 'owner' -or `$HostFingerprint -ne ('SHA256:'+('A'*43))) {throw 'invalid handoff'}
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
            $table=$window.Controls[0]
            $action=$table.GetControlFromPosition(0,8)
            $status=$table.GetControlFromPosition(0,7)
            if ($test.Phase -eq 0) {
                $values=@($zip,('a'*64),'fixture',('SHA256:'+('A'*43)),'denied','owner')
                for ($i=0;$i -lt 6;$i++) {$table.GetControlFromPosition(1,$i).Text=$values[$i]}
                $action.PerformClick()
                if ($status.Text -notmatch 'SHA-256' -or (Test-Path (Join-Path $base 'calls'))) {throw 'Hash confirmation missing'}
                $table.GetControlFromPosition(0,6).Checked=$true
                $action.PerformClick(); $action.PerformClick()
                $test.Phase=1
            } elseif (!$action.Enabled) {$test.Mid++}
            elseif ($test.Phase -eq 1) {
                if ($status.Text -notmatch 'sudo' -or (Test-Path (Join-Path $base 'opened'))) {throw 'Failure handling'}
                $table.GetControlFromPosition(1,4).Text='admin'
                $action.PerformClick();$test.Phase=2
            } elseif ($test.Phase -eq 2) {
                if (!(Test-Path (Join-Path $base 'opened')) -or @(Get-Content (Join-Path $base 'calls')).Count -ne 2 -or $test.Mid -lt 2) {throw 'Handoff, duplicate or unresponsive UI'}
                $test.Phase=3;$window.Close()
            }
        } catch { $test.Error=$_.Exception.Message; $window.Close() }
    })
    $heartbeat.Start()
    try {Show-NexusInstaller} finally {$heartbeat.Dispose()}
    if ($test.Error -or $test.Phase -ne 3) {throw "UI test failed: $($test.Error)"}
    'PASS Windows Forms: unchecked SHA rejected, asynchronous SSH handoff, double click, sudo failure, success and default browser invocation'
} finally {
    $expected=Join-Path ([IO.Path]::GetTempPath()) "nexus-install-gui-$id"
    if ([IO.Path]::GetFullPath($base) -ceq [IO.Path]::GetFullPath($expected)) {Remove-Item -LiteralPath $base -Recurse -Force}
}
