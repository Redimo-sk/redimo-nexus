# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
# Native Windows OpenSSH -G with a disposable user-selected profile; never connect to a real endpoint.
$ErrorActionPreference='Stop'
$dist=Join-Path (Split-Path $PSScriptRoot) 'foundation'
. (Join-Path $dist 'Open-ClaudeCode.ps1')
$dir=New-NexusSshPinDirectory
$before=$env:LOCALAPPDATA
try {
    $env:LOCALAPPDATA=$dir
    $location=Join-Path $dir 'REDIMO/Nexus/ssh-config'
    [void][IO.Directory]::CreateDirectory($location)
    $fixtureIp=([string[]]@(10,0,3,7)) -join '.'
    [IO.File]::WriteAllText((Join-Path $location 'fixture.conf'),"Host fixture`n HostName $fixtureIp`n Port 2222`n")
    $script:count=0
    function Assert-NexusSelectedRoute([Net.IPAddress]$Address,[int]$Port) {
        if ($Address.ToString() -ne $fixtureIp -or $Port -ne 2222) {throw 'invalid resolved endpoint'}
    }
    function Invoke-NexusNativeTerminal([string]$Executable,[string[]]$Arguments) {
        $info=New-NexusNativeProcessInfo $Executable $Arguments
        if ($info.RedirectStandardInput -or $info.RedirectStandardOutput -or $info.RedirectStandardError -or $info.UseShellExecute) {throw 'expected direct inherited console'}
        if ($Arguments[-1] -cne '/usr/bin/bash /opt/redimo-nexus/current/claude-personal.sh' -or
            $Arguments[-2] -cne 'fixtureuser@fixture' -or $Arguments[-3] -cne '-tt') {throw 'incorrect remote command or actor'}
        foreach ($option in 'StrictHostKeyChecking=yes','ForwardAgent=no','ProxyCommand=none','PermitLocalCommand=no','ControlPath=none','ClearAllForwardings=yes') {
            if ($Arguments -cnotcontains $option) {throw 'missing protected SSH setting'}
        }
        $script:count++
        $script:NexusPersonalExit=0
    }
    function Set-NexusSshPin {throw 'SSH_PIN_MISMATCH'}
    Start-NexusClaudeTerminal 'fixtureuser@fixture' ''
    foreach ($case in @(@('root@fixture',''),@('fixture',''),@('user@fixture;echo',''),
                        @('fixtureuser@fixture','not-a-pin'),@('fixtureuser@fixture',('SHA256:'+('A'*43))))) {
        $blocked=$false
        try {Start-NexusClaudeTerminal $case[0] $case[1]} catch {$blocked=$true}
        if (!$blocked) {throw 'expected rejection before interactive SSH'}
    }
    if ($script:count -ne 1) {throw 'unexpected interactive terminal count'}
    'PASS native OpenSSH profile resolution, explicit personal user, fixed PTY, inherited I/O, and rejected invalid or conflicting pin.'
} finally {
    $env:LOCALAPPDATA=$before
    [IO.File]::Delete((Join-Path $dir 'REDIMO/Nexus/ssh-config/fixture.conf'))
    foreach ($sub in 'REDIMO/Nexus/ssh-config','REDIMO/Nexus','REDIMO') {[IO.Directory]::Delete((Join-Path $dir $sub))}
    [IO.Directory]::Delete($dir)
}
