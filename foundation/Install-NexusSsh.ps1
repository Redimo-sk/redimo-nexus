# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
[CmdletBinding(DefaultParameterSetName='Install')]
param(
    [Parameter(Mandatory)][ValidatePattern('^[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}$')][string]$Server,
    [Parameter(Mandatory)][ValidatePattern('^[a-z_][a-z0-9_-]{0,30}$')][string]$Admin,
    [Parameter(Mandatory)][ValidatePattern('^[a-z_][a-z0-9_-]{0,30}$')][string]$Owner,
    [Parameter(Mandatory,ParameterSetName='Install')][string]$Archive,
    [Parameter(Mandatory,ParameterSetName='Install')][ValidatePattern('^[a-fA-F0-9]{64}$')][string]$Sha256,
    [string]$SshConfig,
    [string]$HostFingerprint,
    [switch]$NoBrowser,
    [Parameter(ParameterSetName='Install')][switch]$WithoutClaude,
    [Parameter(ParameterSetName='Install')][switch]$WithTerminal,
    [switch]$CheckRoute,
    [switch]$Personal,
    [switch]$Graphical,
    [Parameter(ParameterSetName='Install')][switch]$CheckOnly,
    [Parameter(Mandatory,ParameterSetName='Reopen')][switch]$Reopen,
    [Parameter(ParameterSetName='Reopen')][switch]$IssueCode,
    [Parameter(ParameterSetName='Install')][string]$ApproveCard
)
$ErrorActionPreference='Stop'
function Test-PrivateIPv4([string]$Value) {
    $ip=$null
    if (![Net.IPAddress]::TryParse($Value,[ref]$ip) -or $ip.AddressFamily -ne 'InterNetwork' -or
        $ip.ToString() -cne $Value) { return $false }
    $bytes=$ip.GetAddressBytes()
    return $bytes[0] -eq 10 -or ($bytes[0] -eq 172 -and $bytes[1] -ge 16 -and $bytes[1] -le 31) -or
           ($bytes[0] -eq 192 -and $bytes[1] -eq 168)
}
if ($Admin -cnotmatch '^[a-z_][a-z0-9_-]{0,30}$' -or $Owner -cnotmatch '^[a-z_][a-z0-9_-]{0,30}$' -or
    $Owner -eq 'root' -or $Server.StartsWith('-') -or $Server.EndsWith('.')) {throw 'Invalid SSH server, administrator or personal owner.'}
$bin=Join-Path $env:SystemRoot 'System32/OpenSSH'
$ssh=Join-Path $bin 'ssh.exe'
$scp=Join-Path $bin 'scp.exe'
if (!(Test-Path -LiteralPath $ssh -PathType Leaf) -or !(Test-Path -LiteralPath $scp -PathType Leaf)) {
    throw 'Install Windows OpenSSH Client on this notebook.'
}
$options=@('-4','-o','StrictHostKeyChecking=yes','-o','UpdateHostKeys=no',
    '-o','ForwardAgent=no','-o','ClearAllForwardings=yes',
    '-o','PermitLocalCommand=no','-o','ControlMaster=no','-o','ControlPath=none','-o','ProxyCommand=none',
    '-o','ProxyJump=none','-o','ConnectTimeout=12')
if ($SshConfig) {$options+=@('-F',(Get-Item -LiteralPath $SshConfig).FullName)}
$components=@()
if ($WithoutClaude) {$components+='--without-claude'}
if ($WithTerminal) {$components+='--with-terminal'}
$componentArg=if ($components.Count) {' '+($components -join ' ')} else {''}
if ($Graphical -and (!$Personal -or $CheckOnly)) {throw 'SSH_PERSONAL_MODE'}
if ($Reopen -and !$Personal) {throw 'SSH_REOPEN_OWNER'}
if ($Personal) {
    if ($Admin -cne $Owner -or $Admin -eq 'root') {throw 'SSH_PERSONAL_OWNER'}
    $options=@('-o','BatchMode=no','-o','PreferredAuthentications=password','-o','PasswordAuthentication=yes',
               '-o','PubkeyAuthentication=no','-o','KbdInteractiveAuthentication=no','-o','NumberOfPasswordPrompts=2',
               '-o','EscapeChar=none','-o','StdinNull=no')+$options
} else {
    $options=@('-o','BatchMode=yes','-o','PreferredAuthentications=publickey')+$options
}
$destination=$Admin+'@'+$Server
$effective=@(& $ssh @options -T -G $destination)
if ($LASTEXITCODE -ne 0) {throw 'Could not read the approved SSH profile.'}
$hostname=@($effective | Where-Object {$_ -cmatch '^hostname '} | ForEach-Object {$_.Substring(9)})
if ($hostname.Count -ne 1 -or !(Test-PrivateIPv4 $hostname[0])) {
    throw 'Use an RFC 1918 IPv4 address or an approved OpenSSH alias with a private IPv4 HostName.'
}
$address=$hostname[0]
if ($Graphical -or $CheckRoute) {
    $ports=@($effective | Where-Object {$_ -cmatch '^port [0-9]{1,5}$'})
    if ($ports.Count -ne 1) {throw 'SSH_PIN_PROFILE'}
    $guiPort=[int]$ports[0].Substring(5)
    if ($guiPort -lt 1 -or $guiPort -gt 65535) {throw 'SSH_PIN_PROFILE'}
}
if ($Graphical) {
    $options=@('-o','NumberOfPasswordPrompts=1','-o','ServerAliveInterval=20','-o','ServerAliveCountMax=3')+$options
}
$options+=@('-o',('Hostname='+$address))
if (!$Reopen) {
$file=(Get-Item -LiteralPath $Archive).FullName
if (!(Test-Path -LiteralPath $file -PathType Leaf)) {throw 'Select a release ZIP file.'}
$Sha256=$Sha256.ToLowerInvariant()
Add-Type -AssemblyName System.IO.Compression.FileSystem
Add-Type -AssemblyName System.IO.Compression
$stream=[IO.File]::Open($file,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
try {
    if ($stream.Length -gt 64MB) {throw 'Archive too large.'}
    $hasher=[Security.Cryptography.SHA256]::Create()
    try {$actual=([BitConverter]::ToString($hasher.ComputeHash($stream))).Replace('-','')} finally {$hasher.Dispose()}
    if ($actual -ine $Sha256) {
        throw 'ZIP checksum mismatch or archive too large.'
    }
    $stream.Position=0
    $bundle=[IO.Compression.ZipArchive]::new($stream,[IO.Compression.ZipArchiveMode]::Read,$true)
    try {
        if ($PSBoundParameters.ContainsKey('ApproveCard')) {
            if ($CheckOnly -or $ApproveCard -cnotmatch '\ANEXUS-CARD/1 ([a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}) ([a-f0-9]{64})\z') {
                throw 'Invalid exact card approval.'
            }
            $requestId=$Matches[1]; $fingerprint=$Matches[2]
            $manifest=$bundle.GetEntry('SHA256SUMS')
            if (!$manifest -or $manifest.Length -gt 1MB) {throw 'Invalid release manifest.'}
            $sha=[Security.Cryptography.SHA256]::Create()
            $inputManifest=$manifest.Open()
            try { $revision=([BitConverter]::ToString($sha.ComputeHash($inputManifest))).Replace('-','').ToLowerInvariant() }
            finally {$inputManifest.Dispose();$sha.Dispose()}
        }
        $entry=$bundle.GetEntry('ssh_install_stage.py')
        if (!$entry -or $entry.Length -gt 32768) {throw 'This release lacks the delegated SSH installer.'}
        $reader=[IO.StreamReader]::new($entry.Open(),[Text.Encoding]::UTF8)
        try {$bootstrap=$reader.ReadToEnd()} finally {$reader.Dispose()}
        if ($Graphical) {
            $entry=$bundle.GetEntry('personal_sudo.py')
            if (!$entry -or $entry.Length -lt 1 -or $entry.Length -gt 16384) {throw 'SSH_PERSONAL_RELEASE'}
            $reader=[IO.StreamReader]::new($entry.Open(),[Text.UTF8Encoding]::new($false,$true))
            try {$sudoSource=$reader.ReadToEnd()} finally {$reader.Dispose()}
        }
        $cpuCheck=$null
        $cpuEntry=$bundle.GetEntry('ubuntu_cpu.py')
        if ($cpuEntry) {
            if ($cpuEntry.Length -lt 1 -or $cpuEntry.Length -gt 32768) {throw 'SSH_CPU_UNKNOWN'}
            $reader=[IO.StreamReader]::new($cpuEntry.Open(),[Text.Encoding]::UTF8)
            try {$cpuCheck=$reader.ReadToEnd()} finally {$reader.Dispose()}
        }
    } finally {$bundle.Dispose()}
} finally {$stream.Dispose()}
}
$pinDirectory=$null
try {
if ($CheckRoute -or $Graphical) {
    . (Join-Path $PSScriptRoot 'NexusSshHostPin.ps1')
    Assert-NexusSelectedRoute ([Net.IPAddress]::Parse($address)) $guiPort
}
if ($HostFingerprint) {
    . (Join-Path $PSScriptRoot 'NexusSshHostPin.ps1')
    $pinDirectory=New-NexusSshPinDirectory
    $options=@(Set-NexusSshPin $pinDirectory $address $Server $effective $HostFingerprint $bin)+$options
}
if ($Personal) {
    . (Join-Path $PSScriptRoot 'NexusPersonalSsh.ps1')
    if ($Graphical) {
        . (Join-Path $PSScriptRoot 'NexusSshPasswordPrompt.ps1')
        . (Join-Path $PSScriptRoot 'NexusGuiSudo.ps1')
    }
    if ($PSBoundParameters.ContainsKey('ApproveCard')) {
        if ($Graphical) {
            Invoke-NexusGraphicalSudo 'approve' @($revision,$requestId,$fingerprint)
            Write-Output 'exact-card-approved'
            return
        }
        if ([Console]::IsInputRedirected -or [Console]::IsOutputRedirected) {throw 'SSH_PERSONAL_CONSOLE'}
        $env:SSH_ASKPASS_REQUIRE='never'
        Remove-Item Env:SSH_ASKPASS -ErrorAction SilentlyContinue
        $expected='/opt/redimo-nexus/releases/'+$revision
        # The release directory may be private to root. Check the active slot and
        # exec the fixed CLI under the same personal sudo invocation.
        $approvalCheck=@'
import os, sys
from pathlib import Path
slot, rid, fingerprint = sys.argv[1:]
if Path("/opt/redimo-nexus/current").resolve(strict=True) != Path(slot):
    raise SystemExit(1)
exe="/usr/bin/python3"
os.execv(exe, [exe, "-IB", slot + "/approve-first-device.py", "--request-id", rid, "--fingerprint", fingerprint])
'@
        $command='/usr/bin/sudo -- '+(ConvertTo-NexusPythonCommand $approvalCheck)+' '+$expected+' '+$requestId+' '+$fingerprint
        Invoke-NexusNativeTerminal $ssh (@($options)+@('-tt',$destination,$command))
        if ($script:NexusPersonalExit -ne 0) {throw 'SSH_PERSONAL_CARD'}
        Write-Output 'exact-card-approved'
        return
    }
    if ($Reopen) {
        . (Join-Path $PSScriptRoot 'NexusExistingSsh.ps1')
        if ($Graphical) {$receipt=@(Invoke-NexusGraphicalReturn)}
        else {$receipt=@(Invoke-NexusPersonalReturn)}
        if ($IssueCode) {Write-Output $receipt[0];return}
    } else {$receipt=@(Invoke-NexusPersonalInstall)}
    if ($CheckOnly) {Write-Output 'Personal SSH access, host verification and sudo confirmed.';return}
} else {
$identity=@(& $ssh @options -n -T $destination '/usr/bin/id -u')
if ($LASTEXITCODE -ne 0 -or $identity.Count -ne 1 -or $identity[0] -notmatch '^[0-9]+$') {
    throw 'SSH authentication or host verification failed. Check your own authorized identity and the approved host fingerprint.'
}
if ($cpuCheck) {
    $cpuExit=& {
        $ErrorActionPreference='Continue'
        $OutputEncoding=[Text.UTF8Encoding]::new($false)
        $cpuCheck | & $ssh @options -T $destination '/usr/bin/python3 -I -' 2>$null | Out-Null
        $LASTEXITCODE
    }
    if ($cpuExit -eq 42) {throw 'SSH_CPU_UNSUPPORTED'}
    if ($cpuExit -ne 0) {throw 'SSH_CPU_UNKNOWN'}
}
$elevate=if ($identity[0] -eq '0') {''} else {'/usr/bin/sudo -n '}
if ($PSBoundParameters.ContainsKey('ApproveCard')) {
    $expected='/opt/redimo-nexus/releases/'+$revision
    $slot=@(& $ssh @options -n -T $destination '/usr/bin/readlink -e /opt/redimo-nexus/current')
    if ($LASTEXITCODE -ne 0 -or $slot.Count -ne 1 -or $slot[0] -cne $expected) {
        throw 'The verified release is not active on the selected server.'
    }
    # Bind this call to the previously verified immutable release path.
    $command=$elevate+'/usr/bin/python3 -IB '+$expected+'/approve-first-device.py --request-id '+$requestId+' --fingerprint '+$fingerprint
    $null=& $ssh @options -n -T $destination $command
    if ($LASTEXITCODE -ne 0) {throw 'Exact card approval was not confirmed. Check grant, card and expiry.'}
    Write-Output 'exact-card-approved'
    return
}
# The check exercises exactly the interpreter used for installation without modifying the server.
$test='import os,sys;sys.exit(0 if os.geteuid()==0 else 1)'
$test | & $ssh @options -T $destination ($elevate+'/usr/bin/python3 -I -')
if ($LASTEXITCODE -ne 0) {throw 'The delegated account requires preauthorized sudo -n for this installer. No password was requested.'}
if ($CheckOnly) {Write-Output 'ZIP digest, private SSH target, verified SSH access and unattended administration confirmed.';return}
$stage=@(& $ssh @options -n -T $destination 'umask 077 && /usr/bin/mktemp -d /tmp/redimo-nexus-ssh.XXXXXXXXXX')
if ($LASTEXITCODE -ne 0 -or $stage.Count -ne 1 -or $stage[0] -cnotmatch '^/tmp/redimo-nexus-ssh\.[A-Za-z0-9]{10}$') {
    throw 'Could not establish a private upload directory.'
}
$remote=$stage[0]
try {
    & $scp @options -B $file ("${destination}:$remote/bundle.zip")
    if ($LASTEXITCODE -ne 0) {throw 'Upload failed; check the authorized SSH/SFTP route.'}
    Write-Host 'Installing the verified release on Ubuntu. This may take several minutes.'
    $receipt=@($bootstrap | & $ssh @options -T $destination ($elevate+"/usr/bin/python3 -I - $remote $Sha256 $Owner$componentArg"))
    if ($LASTEXITCODE -ne 0 -or $receipt.Count -ne 1) {
        throw 'Remote installation or verification failed. Check the local Ubuntu console before continuing.'
    }
} finally {
    $cleanup=@'
import os,stat,sys
path=sys.argv[1]
fd=os.open(path,os.O_NOFOLLOW|os.O_DIRECTORY)
try:
    meta=os.fstat(fd)
    if meta.st_uid!=os.getuid() or stat.S_IMODE(meta.st_mode)!=0o700:
        raise SystemExit(1)
    try:os.unlink("bundle.zip",dir_fd=fd)
    except FileNotFoundError:pass
    if not os.path.samestat(meta,os.stat(path,follow_symlinks=False)):
        raise SystemExit(1)
    os.rmdir(path)
finally:os.close(fd)
'@
    $cleanup | & $ssh @options -T $destination ("/usr/bin/python3 -I - "+$remote)
    if ($LASTEXITCODE -ne 0) {Write-Warning ('Could not remove the single upload directory '+$remote)}
}
}
 } finally {
    if ($pinDirectory) {
        $pinFile=Join-Path $pinDirectory 'known_hosts'
        if ([IO.File]::Exists($pinFile)) {[IO.File]::Delete($pinFile)}
        [IO.Directory]::Delete($pinDirectory)
    }
}
$profile=[string]$receipt[0]
$pin=$profile -cmatch '^https://([0-9.]+):8443/#sha256=[0-9a-f]{64}$'
if ($pin) {
    if (!(Test-PrivateIPv4 $Matches[1])) {throw 'Invalid private TLS listener in the confirmation.'}
} elseif ($profile -cmatch '^https://([a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?):8443/$') {
    $certHost=$Matches[1]
    $ips=@([Net.Dns]::GetHostAddresses($certHost))
    if (!$ips.Count -or @($ips | Where-Object {!(Test-PrivateIPv4 $_.ToString())}).Count) {
        throw 'The verified private HTTPS listener must resolve to private IPv4 addresses on the notebook.'
    }
} else {throw 'The verified Ubuntu listener did not return a supported public connection profile.'}
Write-Output $profile
if ($NoBrowser) {return}
if ($pin) {
    $launcher=Join-Path $PSScriptRoot 'Open-NexusLan.ps1'
    $powershell=Join-Path $env:SystemRoot 'System32/WindowsPowerShell/v1.0/powershell.exe'
    if ((Get-Command -Name $launcher).Parameters.ContainsKey('Profile')) {
        Start-Process -FilePath $powershell -ArgumentList ('-NoProfile -STA -File "'+$launcher+'" -Profile "'+$profile+'"') -WindowStyle Hidden
    } else {
        Write-Host 'Paste the displayed public profile into the Nexus connection window.'
        Start-Process -FilePath $powershell -ArgumentList ('-NoProfile -STA -File "'+$launcher+'"') -WindowStyle Hidden
    }
} else {
    . (Join-Path $PSScriptRoot 'Open-NexusBrowser.ps1')
    Open-NexusPage $profile
}
