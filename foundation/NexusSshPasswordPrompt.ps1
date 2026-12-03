# SPDX-License-Identifier: AGPL-3.0-only
# Caller keeps this lease until the SSH process has exited, including cancellation.
class NexusSshPromptLease : System.IDisposable {
    hidden [System.Collections.Generic.List[System.IO.FileStream]] $Files

    NexusSshPromptLease() {
        $this.Files = [System.Collections.Generic.List[System.IO.FileStream]]::new()
    }

    [IO.FileStream] LockFile([string] $Path) {
        $entry = [System.IO.FileInfo]::new($Path)
        if ([IO.DriveInfo]::new($entry.Directory.Root.FullName).DriveType -ne 'Fixed') { throw 'SSH_PROMPT_FILE_PATH' }
        if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'SSH_PROMPT_FILE_PATH' }
        for ($dir = $entry.Directory; $null -ne $dir; $dir = $dir.Parent) {
            if ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'SSH_PROMPT_FILE_PATH' }
        }
        $file = [System.IO.File]::Open($Path, 'Open', 'Read', 'Read')
        $this.Files.Add($file)
        return $file
    }

    [void] Dispose() {
        foreach ($file in $this.Files) { $file.Dispose() }
        $this.Files.Clear()
    }
}

function Get-NexusPromptFileDigest([IO.FileStream] $File) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $File.Position = 0; return [BitConverter]::ToString($sha.ComputeHash($File)).Replace('-', '') }
    finally { $sha.Dispose(); $File.Position = 0 }
}

function Assert-NexusSshPromptVersion([string] $Product, [string] $ProductVersion) {
    if ($Product -cne 'OpenSSH for Windows' -or
        $ProductVersion -cnotmatch '\AOpenSSH_(\d+\.\d+)p\d+ for Windows\z' -or
        [version]$Matches[1] -lt [version]'8.6') {
        throw 'SSH_PROMPT_CLIENT_VERSION: Grafické prihlásenie vyžaduje systémový OpenSSH pre Windows verzie 8.6 alebo novšej. Aktualizujte súčasť Klient OpenSSH vo Windows.'
    }
}

function Assert-NexusWindowsSshClient([IO.FileStream] $File) {
    Import-Module (Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Security/Microsoft.PowerShell.Security.psd1') -ErrorAction Stop
    $signature = Microsoft.PowerShell.Security\Get-AuthenticodeSignature -LiteralPath $File.Name -ErrorAction Stop
    if ($signature.Status -ne 'Valid' -or !$signature.IsOSBinary) {
        throw 'SSH_PROMPT_CLIENT_TRUST: Windows nepotvrdil podpis svojho klienta OpenSSH. Skontrolujte voliteľnú súčasť Klient OpenSSH vo Windows.'
    }

    # The version resources are shared with scp and ssh-keygen. Match ssh.exe from
    # the protected Windows servicing store, using the bytes of this installation.
    $windows = [IO.Directory]::GetParent([Environment]::SystemDirectory).FullName
    $store = [IO.Path]::Combine($windows, 'WinSxS')
    $digest = Get-NexusPromptFileDigest $File
    $match = $false
    $pattern = 'amd64_*openssh*client*_31bf3856ad364e35_*'
    foreach ($component in [IO.Directory]::EnumerateDirectories($store, $pattern)) {
        $reference = [IO.Path]::Combine($component, 'ssh.exe')
        if (![IO.File]::Exists($reference)) { continue }
        $witness = [NexusSshPromptLease]::new()
        try {
            $copy = $witness.LockFile($reference)
            if ($copy.Length -eq $File.Length -and (Get-NexusPromptFileDigest $copy) -ceq $digest) {
                $match = $true
                break
            }
        } finally { $witness.Dispose() }
    }
    if (!$match) { throw 'SSH_PROMPT_CLIENT_COMPONENT: Systémový ssh.exe sa nezhoduje s klientom OpenSSH v úložisku súčastí Windows. Skontrolujte aktualizácie Windows.' }
    $info = [Diagnostics.FileVersionInfo]::GetVersionInfo($File.Name)
    Assert-NexusSshPromptVersion $info.ProductName $info.ProductVersion
}

function Set-NexusSshPasswordPrompt {
    [CmdletBinding()]
    [OutputType([NexusSshPromptLease])]
    param(
        [Parameter(Mandatory)][Diagnostics.ProcessStartInfo] $Start,
        [Parameter(Mandatory)][string] $Account,
        [Parameter(Mandatory)][string] $Address,
        [Parameter(Mandatory)][ValidateRange(1, 65535)][int] $Port
    )
    if (![Environment]::Is64BitProcess -or [Environment]::OSVersion.Platform -ne 'Win32NT') {
        throw 'SSH_PROMPT_WINDOWS_X64'
    }
    $system = [Environment]::SystemDirectory
    $client = [IO.Path]::Combine($system, 'OpenSSH', 'ssh.exe')
    if (![string]::Equals($Start.FileName.Replace('/', '\'), $client, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'SSH_PROMPT_CLIENT_PATH'
    }
    if (![IO.File]::Exists($client)) {
        throw 'SSH_PROMPT_CLIENT_MISSING: Vo voliteľných súčastiach Windows pridajte Klient OpenSSH.'
    }
    $ip = $null
    if ($Account -cnotmatch '\A[a-z_][a-z0-9_-]{0,30}\z' -or
        ![Net.IPAddress]::TryParse($Address, [ref]$ip) -or $ip.AddressFamily -ne 'InterNetwork' -or
        $ip.ToString() -cne $Address) { throw 'SSH_PROMPT_TARGET' }
    $bytes = $ip.GetAddressBytes()
    if (!($Address -ceq '127.0.0.1' -or $bytes[0] -eq 10 -or
          ($bytes[0] -eq 172 -and $bytes[1] -ge 16 -and $bytes[1] -le 31) -or
          ($bytes[0] -eq 192 -and $bytes[1] -eq 168))) { throw 'SSH_PROMPT_TARGET' }

    $helper = Join-Path $PSScriptRoot 'NexusSshAskpass.exe'
    if ($helper -notmatch '^[a-zA-Z]:[\\/]' -or $Start.UserName -or $Start.Verb) { throw 'SSH_PROMPT_CONTEXT' }
    $lease = [NexusSshPromptLease]::new()
    try {
        Assert-NexusWindowsSshClient ($lease.LockFile($client))
        if ((Get-NexusPromptFileDigest ($lease.LockFile($helper))) -ine '6c2e44a9dafa0bb0c55b1cb117f62b3586c4647b9918d819a8bcf2b3e92ffb91') {
            throw 'SSH_PROMPT_BINARY_PIN'
        }
        $Start.FileName = $client
        $Start.UseShellExecute = $false
        $Start.CreateNoWindow = $true
        $Start.WindowStyle = [Diagnostics.ProcessWindowStyle]::Hidden
        $child = $Start.EnvironmentVariables
        $child.Clear()
        $windows = [IO.Directory]::GetParent($system).FullName
        $child['SystemRoot'] = $windows
        $child['WINDIR'] = $windows
        $child['ProgramData'] = [Environment]::GetFolderPath('CommonApplicationData')
        $child['SSH_ASKPASS'] = $helper
        $child['SSH_ASKPASS_REQUIRE'] = 'force'
        $child['NEXUS_SSH_USER'] = $Account
        $child['NEXUS_SSH_ADDRESS'] = $Address
        $child['NEXUS_SSH_PORT'] = $Port.ToString([Globalization.CultureInfo]::InvariantCulture)
        return $lease
    } catch { $lease.Dispose(); throw }
}
