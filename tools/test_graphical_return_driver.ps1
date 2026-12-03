# SPDX-License-Identifier: AGPL-3.0-only
param([string]$Config,[string]$Expected,[switch]$Issue,[switch]$Refused,[switch]$SyntheticSudo)
$ErrorActionPreference='Stop'
$root=Join-Path $PSScriptRoot '../foundation'
. (Join-Path $root 'NexusPersonalSsh.ps1')
. (Join-Path $root 'NexusExistingSsh.ps1')
$IssueCode=$Issue
$options=@('-F',$Config)
$ssh=Join-Path $env:SystemRoot 'System32/OpenSSH/ssh.exe'
$destination='nxperson@qa'
function Start-NexusGraphicalSsh([string[]]$RemoteArguments) {
    $request=New-NexusNativeProcessInfo $ssh (@($options)+$RemoteArguments)
    $request.RedirectStandardInput=$true
    $request.RedirectStandardOutput=$true
    $request.RedirectStandardError=$true
    $request.CreateNoWindow=$true
    $process=[Diagnostics.Process]::Start($request)
    $discard=$process.StandardError.BaseStream.CopyToAsync([IO.Stream]::Null)
    return [pscustomobject]@{Process=$process;Drain=$discard}
}
function Read-NexusSudoEvent($Process,[int]$TimeoutMs) {
    $line=$Process.StandardOutput.ReadLineAsync()
    if (!$line.Wait($TimeoutMs) -or $null -eq $line.Result) {throw 'SSH_REOPEN_STATUS'}
    return $line.Result
}
function Close-NexusGraphicalSsh($Channel) {
    try {$Channel.Process.StandardInput.Close()
         if (!$Channel.Process.WaitForExit(3000)) {$Channel.Process.Kill()}}
    finally {$Channel.Process.Dispose()}
}
if ($SyntheticSudo) {
    # Test double only for the native confirmation dialog. The key authenticating
    # SSH is independent; the fresh synthetic sudo password enters via a pipe.
    Add-Type -TypeDefinition @"
using System;
using System.Diagnostics;
public static class NexusSudoDialog {
    public static bool Confirm(Process proc,string account,string address,int port,string action) {
        if (action!="profile") return false;
        proc.StandardInput.WriteLine(Console.ReadLine());proc.StandardInput.Close();
        return true;
    }
}
"@
}
try {
    $actual=Invoke-NexusGraphicalReturn
    if ($Refused -or $actual -cne $Expected) {throw 'Unexpected GUI result'}
} catch {
    if (!$Refused -or $_.Exception.Message -notin @('SSH_REOPEN_STATUS','SSH_REOPEN_CODE')) {throw}
}
