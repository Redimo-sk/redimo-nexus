# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
param([string]$Capture,[string]$Reason,[string]$KeyType,[string]$KeyBlob)
# Native ssh.exe can collect a public key even where older Windows keyscan.exe
# cannot negotiate the server KEX. Return no trusted keys; SSH must reject it.
if ($Capture) {
    if ($Reason -ceq 'HOSTNAME' -and $KeyType -cmatch '^(ssh-ed25519|ecdsa-sha2-nistp(?:256|384|521)|ssh-rsa)$' -and
        $KeyBlob -cmatch '^[A-Za-z0-9+/]{20,8192}={0,2}$') {
        [IO.File]::WriteAllText($Capture,('candidate '+$KeyType+' '+$KeyBlob),[Text.Encoding]::ASCII)
    }
    return
}
function Get-OwnerSshProfile([string]$Destination) {
    if ($Destination -cnotmatch '^(?:[A-Za-z0-9_][A-Za-z0-9_.-]*@)?(?<alias>[A-Za-z0-9][A-Za-z0-9_-]{0,62})$') { return }
    $path = Join-Path $env:LOCALAPPDATA ("REDIMO/Nexus/ssh-config/" + $Matches.alias + ".conf")
    try { $item = Get-Item -LiteralPath $path -Force -ErrorAction Stop }
    catch [System.Management.Automation.ItemNotFoundException] { return }
    if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Over miestny spravovaný SSH profil pre tento alias.'
    }
    return $item.FullName
}

function New-NexusSshPinDirectory {
    $directory=Join-Path ([IO.Path]::GetTempPath()) ('nexus-ssh-pin-'+[Guid]::NewGuid().ToString('N'))
    $acl=[Security.AccessControl.DirectorySecurity]::new()
    $acl.SetAccessRuleProtection($true,$false)
    $sid=[Security.Principal.WindowsIdentity]::GetCurrent().User
    $grant=[Security.AccessControl.FileSystemAccessRule]::new($sid,'FullControl','ContainerInherit,ObjectInherit','None','Allow')
    $acl.AddAccessRule($grant)
    if ($PSVersionTable.PSEdition -eq 'Core') {
        [IO.FileSystemAclExtensions]::Create([IO.DirectoryInfo]::new($directory),$acl)
    } else { [void][IO.Directory]::CreateDirectory($directory,$acl) }
    return $directory
}

function Get-NexusKnownHostStores([string[]]$Effective) {
    $profileDir=[Environment]::GetFolderPath('UserProfile')
    foreach ($setting in 'userknownhostsfile','globalknownhostsfile') {
        $line=@($Effective | Where-Object { $_.StartsWith($setting+' ') })
        if ($line.Count -ne 1) {throw 'SSH_PIN_STORE'}
        # OpenSSH -G expands paths but does not quote paths containing spaces.
        # Windows absolute paths and home aliases start a new list entry.
        $paths=$line[0].Substring($setting.Length+1) -split '\s+(?=(?:[a-zA-Z]:[\\/]|__PROGRAMDATA__[\\/]|~[\\/]|none(?:\s|$)))'
        foreach ($raw in $paths) {
            $name=$raw.Trim('"')
            if ($name -ieq 'none') {continue}
            if ($name.StartsWith('__PROGRAMDATA__')) {$name=$env:ProgramData+$name.Substring(15)}
            if ($name -match '^~[\\/]') {$name=Join-Path $profileDir $name.Substring(2)}
            if ($name -notmatch '^[a-zA-Z]:[\\/]' -or $name -match '[%"*?]') {throw 'SSH_PIN_STORE'}
            [IO.Path]::GetFullPath($name)
        }
    }
}

function Set-NexusSshPin([string]$Directory,[string]$Address,[string]$ServerName,[string[]]$Effective,[string]$Expected,[string]$Bin) {
    if ($Expected -cnotmatch '^SHA256:[A-Za-z0-9+/]{43}$') {throw 'SSH_PIN_FORMAT'}
    $portLine=@($Effective | Where-Object {$_ -cmatch '^port [0-9]+$'})
    if ($portLine.Count -ne 1) {throw 'SSH_PIN_PROFILE'}
    $port=[int]$portLine[0].Substring(5)
    if ($port -lt 1 -or $port -gt 65535 -or @($Effective | Where-Object {$_ -cmatch '^knownhostscommand (?!none$)'}).Count) {throw 'SSH_PIN_PROFILE'}
    $alias=@($Effective | Where-Object {$_ -cmatch '^hostkeyalias '} | ForEach-Object {$_.Substring(13)})
    if ($alias.Count -gt 1 -or ($alias.Count -eq 1 -and $alias[0] -notmatch '^[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}$')) {throw 'SSH_PIN_PROFILE'}
    $lookups=@(foreach($name in @($Address,$ServerName)+$alias) {
        if ($port -eq 22) {$name} else {"[${name}]:$port"}
    })
    $lookups+=@($alias)
    $scan=Join-Path $Bin 'ssh-keyscan.exe'
    $keygen=Join-Path $Bin 'ssh-keygen.exe'
    if (!(Test-Path -LiteralPath $scan -PathType Leaf) -or !(Test-Path -LiteralPath $keygen -PathType Leaf)) {throw 'Install Windows OpenSSH Client on this notebook.'}
    $lines=@(& { $ErrorActionPreference='Continue'; & $scan -4 -T 5 -p $port -t ed25519,ecdsa,rsa $Address 2>$null })
    if (!$lines.Count) {
        $capturePath=Join-Path $Directory 'candidate'
        $hookPath=$PSCommandPath
        $exe=Join-Path $env:SystemRoot 'System32/WindowsPowerShell/v1.0/powershell.exe'
        # KnownHostsCommand token expansion uses percent escapes.
        $quoted=@($exe,$hookPath,$capturePath) | ForEach-Object {if ($_.Contains("'")) {throw 'SSH_PIN_PROFILE'}; "'"+$_.Replace('\','/').Replace('%','%%')+"'"}
        $callback='KnownHostsCommand='+$quoted[0]+' -NoProfile -NonInteractive -File '+$quoted[1]+' -Capture '+$quoted[2]+' -Reason %I -KeyType %t -KeyBlob %K'
        $client=Join-Path $Bin 'ssh.exe'
        foreach ($offered in 'ssh-ed25519','ecdsa-sha2-nistp256','rsa-sha2-512','ecdsa-sha2-nistp384','ecdsa-sha2-nistp521') {
            # No profile, DNS, authentication or resolver fallback. The probe
            # never installs a host key and runs no remote command.
            $probe=@('-F','none','-4','-T','-n','-p',"$port",'-o','BatchMode=yes','-o','ConnectTimeout=4',
                '-o','StrictHostKeyChecking=yes','-o','UserKnownHostsFile=none','-o','GlobalKnownHostsFile=none',
                '-o','VerifyHostKeyDNS=no','-o','PubkeyAuthentication=no','-o','PasswordAuthentication=no',
                '-o','KbdInteractiveAuthentication=no','-o','PreferredAuthentications=none',
                '-o',('HostKeyAlgorithms='+$offered),'-o',$callback,$Address)
            & { $ErrorActionPreference='Continue'; & $client @probe 2>$null | Out-Null }
            if ([IO.File]::Exists($capturePath)) {
                $lines+=([IO.File]::ReadAllText($capturePath))
                [IO.File]::Delete($capturePath)
            }
        }
    }
    $match=$null
    foreach($line in $lines) {
        $parts=$line -split '\s+'
        if ($parts.Count -ne 3 -or $parts[1] -cnotmatch '^(ssh-ed25519|ecdsa-sha2-nistp(?:256|384|521)|ssh-rsa)$') {continue}
        try {$raw=[Convert]::FromBase64String($parts[2])} catch {continue}
        $sha=[Security.Cryptography.SHA256]::Create()
        try {$finger='SHA256:'+([Convert]::ToBase64String($sha.ComputeHash($raw))).TrimEnd('=')} finally {$sha.Dispose()}
        if ($finger -ceq $Expected) {$match=$parts;break}
    }
    if (!$lines.Count) {throw 'SSH_PIN_NO_RESPONSE'}
    if (!$match) {throw 'SSH_PIN_MISMATCH'}
    $saved=$false; $same=$false
    foreach ($store in @(Get-NexusKnownHostStores $Effective | Select-Object -Unique)) {
        try {$null=Get-Item -ErrorAction Stop -LiteralPath $store} catch [System.Management.Automation.ItemNotFoundException] {continue}
        foreach ($name in @($lookups | Select-Object -Unique)) {
            $records=@(& $keygen -F $name -f $store 2>$null)
            if ($LASTEXITCODE -notin @(0,1)) {throw 'SSH_PIN_STORE'}
            foreach ($record in $records) {
                if ($record.StartsWith('#')) {continue}
                $saved=$true
                $parts=$record -split '\s+'
                if ($parts.Count -lt 3 -or $parts[0].StartsWith('@')) {throw 'SSH_PIN_CONFLICT'}
                if ($parts[1] -ceq $match[1]) {
                    if ($parts[2] -cne $match[2]) {throw 'SSH_PIN_CONFLICT'}
                    $same=$true
                }
            }
        }
    }
    if ($saved -and !$same) {throw 'SSH_PIN_CONFLICT'}
    if ($Directory -match "['%]") {throw 'SSH_PIN_PROFILE'}
    $pinFile=Join-Path $Directory 'known_hosts'
    [IO.File]::WriteAllText($pinFile,('nexus-install-target '+$match[1]+' '+$match[2]+[Environment]::NewLine),[Text.Encoding]::ASCII)
    $keyAlgorithms=if ($match[1] -eq 'ssh-rsa') {'rsa-sha2-512,rsa-sha2-256'} else {$match[1]}
    return @('-o','HostKeyAlias=nexus-install-target','-o',('Port='+$port),'-o',('HostKeyAlgorithms='+$keyAlgorithms),
             '-o',("UserKnownHostsFile='"+$pinFile.Replace('\','/')+"'"),'-o','GlobalKnownHostsFile=none',
             '-o','KnownHostsCommand=none','-o','VerifyHostKeyDNS=no','-o','CheckHostIP=no')
}

function Get-NexusRouteHelp {
    return 'Zo svojho notebooku sa teraz nevieš pripojiť na zadaný server. Over, že Ubuntu server je zapnutý a jeho adresa z konzoly a port SSH súhlasia so zadaným cieľom. Pripoj notebook do rovnakej LAN alebo do schválenej súkromnej siete a skús znova s rovnakým cieľom.'
}

function Assert-NexusSelectedRoute([Net.IPAddress]$Address,[int]$Port) {
    # Probe only the literal endpoint selected by the user, before a credential prompt
    # or any remote operation. A successful connection proves only TCP reachability.
    $client=[Net.Sockets.TcpClient]::new([Net.Sockets.AddressFamily]::InterNetwork)
    try {
        $connect=$client.BeginConnect($Address,$Port,$null,$null)
        try {
            if (!$connect.AsyncWaitHandle.WaitOne(4000)) {throw 'SSH_ROUTE_UNAVAILABLE'}
            $client.EndConnect($connect)
        } finally {$connect.AsyncWaitHandle.Close()}
    } catch [Net.Sockets.SocketException] {throw 'SSH_ROUTE_UNAVAILABLE'}
    finally {$client.Close()}
}

# Drain SSH diagnostics independently of the ticket channel. Retain only a category.
function Initialize-OwnerSshDiagnostics {
    if ('NexusOwnerSshDiagnostic' -as [type]) { return }
    Add-Type -TypeDefinition @"
using System;
using System.IO;
using System.Text;
using System.Threading.Tasks;
public sealed class NexusOwnerSshDiagnostic {
    volatile int category;
    Task completion;
    bool acceptedOffer;
    bool authenticated;
    public int Result { get { return category; } }
    public bool Wait(int milliseconds) { return completion.Wait(milliseconds); }

    void Record(string line) {
        if (line.StartsWith("debug1: Offering public key: ")) acceptedOffer = false;
        if (line.StartsWith("debug1: Server accepts key: ")) {
            acceptedOffer = true;
            if (!authenticated) category = Math.Max(category, 42);
        }
        if (acceptedOffer && !authenticated) {
            if (line.StartsWith("sign_and_send_pubkey: signing failed"))
                category = Math.Max(category, line.Contains("agent refused operation") ? 46 : 43);
            if (line.StartsWith("Load key ") && (line.EndsWith(": invalid format") ||
                                                  line.EndsWith(": error in libcrypto")))
                category = Math.Max(category, 47);
        }
        if (line.StartsWith("Authenticated to ") && line.Contains(" using ")) {
            authenticated = true;
            category = Math.Max(category, 48);
        }
        category = Math.Max(category, Classify(line));
    }
    static int Classify(string value) {
        string s = value.ToLowerInvariant();
        if (s.Contains("remote host identification has changed") || s.Contains("revoked host key detected")) return 70;
        if (s.StartsWith("no ") && s.Contains(" host key is known for ") && s.Contains("strict checking")) return 65;
        if (s == "host key verification failed.") return 60;
        if (s.StartsWith("ssh: could not resolve hostname ")) return 55;
        if (s.StartsWith("ssh: connect to host ") && (s.EndsWith("connection refused") ||
            s.EndsWith("connection timed out") || s.EndsWith("operation timed out") ||
            s.EndsWith("no route to host") || s.EndsWith("network is unreachable"))) return 50;
        if (s.StartsWith("sign_and_send_pubkey: signing failed") && s.Contains("agent refused operation")) return 45;
        if (s.StartsWith("no such identity:") && s.EndsWith("no such file or directory")) return 40;
        if (s.Contains(": permission denied (") && s.EndsWith(").")) return 30;
        return 0;
    }
    public static NexusOwnerSshDiagnostic Drain(StreamReader reader) {
        var observation = new NexusOwnerSshDiagnostic();
        observation.completion = Task.Run(() => {
            int count;
            char[] chunk = new char[512];
            var line = new StringBuilder(256);
            bool overflow = false;
            try {
                while ((count = reader.Read(chunk, 0, chunk.Length)) > 0) {
                    for (int i = 0; i < count; ++i) {
                        char c = chunk[i];
                        if (c == '\n') {
                            if (!overflow) observation.Record(line.ToString().TrimEnd('\r'));
                            line.Clear(); overflow = false;
                        } else if (line.Length < 4096) line.Append(c);
                        else overflow = true;
                    }
                }
            } catch (IOException) {} catch (ObjectDisposedException) {}
            if (!overflow) observation.Record(line.ToString().TrimEnd('\r'));
        });
        return observation;
    }
}
"@
}
