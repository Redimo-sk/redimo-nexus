# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
param([string]$Destination, [string]$HostFingerprint)
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'NexusSshHostPin.ps1')
. (Join-Path $PSScriptRoot 'NexusPersonalSsh.ps1')

function Start-NexusClaudeTerminal([string]$Target, [string]$Pin) {
    if ($Target -cnotmatch '^(?<user>[a-z_][a-z0-9_-]{0,30})@(?<server>[A-Za-z0-9][A-Za-z0-9._-]{0,252})$' -or
        $Target.StartsWith('root@')) {throw 'Použi svoj osobný účet v tvare meno@server.'}
    $hostname=$Matches.server
    if ($Pin -and $Pin -cnotmatch '^SHA256:[A-Za-z0-9+/]{43}$') {throw 'Skontroluj verejný odtlačok SSH.'}
    $bin=Join-Path $env:SystemRoot 'System32/OpenSSH'
    $ssh=Join-Path $bin 'ssh.exe'
    if (![IO.File]::Exists($ssh)) {throw 'Nainštaluj vo Windowse súčasť OpenSSH Client.'}
    $options=@('-4','-e','none','-o','StrictHostKeyChecking=yes','-o','UpdateHostKeys=no',
        '-o','VerifyHostKeyDNS=no','-o','KnownHostsCommand=none','-o','ForwardAgent=no','-o','ForwardX11=no',
        '-o','ClearAllForwardings=yes','-o','PermitLocalCommand=no','-o','ControlMaster=no','-o','ControlPath=none',
        '-o','ProxyCommand=none','-o','ProxyJump=none','-o','Tunnel=no','-o','StdinNull=no','-o','ConnectTimeout=12')
    $config=Get-OwnerSshProfile $Target
    if ($config) {$options+=@('-F',$config)}
    # -G only prints the local OpenSSH configuration. The interactive process below inherits the terminal.
    $effective=@(& $ssh @options -T -G $Target)
    if ($LASTEXITCODE -ne 0) {throw 'Windows nedokázal načítať zvolený SSH profil.'}
    $hosts=@($effective | Where-Object { $_ -clike 'hostname *' })
    $ports=@($effective | Where-Object { $_ -cmatch '^port [0-9]{1,5}$' })
    if ($hosts.Count -ne 1 -or $ports.Count -ne 1 -or @($effective | Where-Object {$_ -cmatch '^remotecommand (?!none$)'}).Count) {
        throw 'Over cieľ, port a príkaz v SSH profile.'
    }
    $address=$hosts[0].Substring(9)
    $ip=$null
    if (![Net.IPAddress]::TryParse($address,[ref]$ip) -or $ip.AddressFamily -ne 'InterNetwork' -or $ip.ToString() -cne $address) {
        throw 'Zadaj súkromnú adresu IPv4 alebo vlastný SSH alias s pevnou súkromnou IPv4.'
    }
    $n=$ip.GetAddressBytes()
    if (!($n[0] -eq 10 -or ($n[0] -eq 172 -and $n[1] -ge 16 -and $n[1] -le 31) -or
        ($n[0] -eq 192 -and $n[1] -eq 168))) {throw 'Cieľ musí byť v schválenej súkromnej sieti.'}
    $port=[int]$ports[0].Substring(5)
    if ($port -lt 1 -or $port -gt 65535) {throw 'Skontroluj port SSH.'}
    Assert-NexusSelectedRoute $ip $port
    $dir=$null
    try {
        $options+=@('-o',('Hostname='+$address))
        if ($Pin) {
            $dir=New-NexusSshPinDirectory
            $options=@(Set-NexusSshPin $dir $address $hostname $effective $Pin $bin)+$options
        }
        Write-Host "Otvára sa osobný terminál $Target. Prihlásenie do Claude aj výber účtu vybaví Claude Code."
        Write-Host 'Pre prístup z webu v tejto relácii môžeš zadať /remote-control a postupovať podľa Anthropic. Terminál ponechaj otvorený.'
        Invoke-NexusNativeTerminal $ssh ($options+@('-tt',$Target,'/usr/bin/bash /opt/redimo-nexus/current/claude-personal.sh'))
        if ($script:NexusPersonalExit -ne 0) {
            throw 'Spojenie alebo aplikácia sa ukončili s chybou. Pozri oznam terminálu. Over svoj účet, dostupnosť SSH a odtlačok z konzoly Ubuntu.'
        }
    } finally {
        if ($dir) {
            foreach ($name in 'candidate','known_hosts') {[IO.File]::Delete((Join-Path $dir $name))}
            [IO.Directory]::Delete($dir)
        }
    }
}

if ($MyInvocation.InvocationName -ne '.') {
    try {
        if (!$Destination) {
            Add-Type -AssemblyName System.Windows.Forms,System.Drawing
            . (Join-Path $PSScriptRoot 'RedimoStudioWindow.ps1')
            $value=Show-RedimoStudioTextPrompt -Title 'Osobný terminál Claude Code' -FieldName 'Účet a server SSH' -Prompt 'Zadaj svoj účet a adresu alebo alias, napríklad jana@nexus. Ak server ešte nemáš overený v SSH, pridaj za medzeru jeho verejný odtlačok SHA256:… z dôveryhodnej konzoly Ubuntu.' -AcceptText 'Otvoriť terminál' -CancelText 'Zrušiť'
            if (!$value) {return}
            $parts=@($value.Trim() -split '\s+')
            if ($parts.Count -gt 2) {throw 'Zadaj účet@server a voliteľný verejný odtlačok SSH.'}
            $Destination=$parts[0]
            if ($parts.Count -eq 2) {$HostFingerprint=$parts[1]}
        }
        Start-NexusClaudeTerminal $Destination $HostFingerprint
    } catch {
        Add-Type -AssemblyName System.Windows.Forms
        [void][Windows.Forms.MessageBox]::Show($_.Exception.Message,'Osobný terminál Claude Code')
        exit 1
    }
}
