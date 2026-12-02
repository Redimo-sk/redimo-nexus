# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
[CmdletBinding(DefaultParameterSetName='Start')]
param(
    [Parameter(Mandatory,ParameterSetName='Child')][string]$RequestDir,
    [Parameter(ParameterSetName='Start')][string]$Archive,
    [Parameter(ParameterSetName='Start')][string]$Sha256,
    [Parameter(ParameterSetName='Start')][string]$Server,
    [Parameter(ParameterSetName='Start')][string]$Admin,
    [Parameter(ParameterSetName='Start')][string]$Owner,
    [Parameter(ParameterSetName='Start')][string]$HostFingerprint,
    [Parameter(ParameterSetName='Start')][string]$ApproveCard,
    [Parameter(ParameterSetName='Start')][switch]$Reopen,
    [Parameter(ParameterSetName='Start')][switch]$IssueCode,
    [Parameter(ParameterSetName='Start')][switch]$NoBrowser
)
$ErrorActionPreference='Stop'
if ($PSCmdlet.ParameterSetName -eq 'Child') {
    try {
        $request=Get-Content -LiteralPath (Join-Path $RequestDir 'request.json') -Raw -Encoding UTF8 | ConvertFrom-Json
        $parameters=@{}
        foreach ($name in 'Server','Admin','Owner','HostFingerprint') {$parameters[$name]=$request.$name}
        if ($request.Reopen) {
            $parameters.Reopen=$true
            if ($request.IssueCode) {$parameters.IssueCode=$true}
        } else {
            $parameters.Archive=$request.Archive
            $parameters.Sha256=$request.Sha256
        }
        if ($request.PSObject.Properties['ApproveCard']) {$parameters.ApproveCard=$request.ApproveCard}
        $profile=@(& (Join-Path $PSScriptRoot 'Install-NexusSsh.ps1') @parameters -Personal -NoBrowser)
        if ($profile.Count -ne 1) {throw 'SSH_PERSONAL_RECEIPT'}
        if ($parameters.IssueCode) {
            if ($profile[0] -cne 'personal-code-on-terminal') {throw 'SSH_REOPEN_CODE'}
            Add-Type -AssemblyName System.Windows.Forms
            [void][Windows.Forms.MessageBox]::Show('Kód je zobrazený iba v termináli OpenSSH. Zadaj ho do svojho otvoreného prehliadača. Potom toto okno potvrď.','Redimo Nexus')
        } elseif ($parameters.ContainsKey('ApproveCard')) {
            if ($profile[0] -cne 'exact-card-approved') {throw 'SSH_PERSONAL_CARD'}
        } elseif ($profile[0] -cnotmatch '^https://[a-z0-9.-]+:8443/(#sha256=[0-9a-f]{64})?$') {throw 'SSH_PERSONAL_RECEIPT'}
        [IO.File]::WriteAllText((Join-Path $RequestDir 'result'),$profile[0])
        exit 0
    } catch {
        # Only known local diagnostic names cross back into the graphical window.
        $message=$_.Exception.Message
        $kind=if ($message -cmatch '^SSH_(?:PERSONAL|CPU|PIN|REOPEN)_[A-Z_]+$') {$message}
              elseif ($message -match 'checksum mismatch') {'SSH_PERSONAL_CHECKSUM'}
              else {'SSH_PERSONAL_FAILED'}
        [IO.File]::WriteAllText((Join-Path $RequestDir 'result'),$kind)
        exit 1
    }
}
. (Join-Path $PSScriptRoot 'NexusSshHostPin.ps1')
$dir=New-NexusSshPinDirectory
try {
    $request=@{Archive=$Archive;Sha256=$Sha256;Server=$Server;Admin=$Admin;Owner=$Owner;HostFingerprint=$HostFingerprint}
    if ($Reopen) {$request.Reopen=$true;$request.IssueCode=[bool]$IssueCode}
    if ($PSBoundParameters.ContainsKey('ApproveCard')) {$request.ApproveCard=$ApproveCard}
    [IO.File]::WriteAllText((Join-Path $dir 'request.json'),($request | ConvertTo-Json -Compress))
    $exe=Join-Path $env:SystemRoot 'System32/WindowsPowerShell/v1.0/powershell.exe'
    $proc=Start-Process $exe -ArgumentList ('-NoProfile -File "'+$PSCommandPath+'" -RequestDir "'+$dir+'"') -WindowStyle Normal -PassThru
    try {$proc.WaitForExit();$rc=$proc.ExitCode} finally {$proc.Dispose()}
    $resultFile=Join-Path $dir 'result'
    if (![IO.File]::Exists($resultFile)) {throw 'SSH_PERSONAL_CLOSED'}
    $result=[IO.File]::ReadAllText($resultFile)
    if ($rc -ne 0) {throw $result}
    return $result
} finally {
    foreach ($name in 'request.json','result') {[IO.File]::Delete((Join-Path $dir $name))}
    [IO.Directory]::Delete($dir)
}
