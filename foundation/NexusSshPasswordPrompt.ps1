# SPDX-License-Identifier: AGPL-3.0-only
# Caller keeps this lease until the SSH process has exited, including cancellation.
class NexusSshPromptLease : System.IDisposable {
    hidden [System.Collections.Generic.List[System.IO.FileStream]] $Files

    NexusSshPromptLease() {
        $this.Files = [System.Collections.Generic.List[System.IO.FileStream]]::new()
    }

    [void] LockFile([string] $Path, [string] $Digest) {
        $entry = [System.IO.FileInfo]::new($Path)
        if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'SSH_PROMPT_FILE_PATH' }
        for ($dir = $entry.Directory; $null -ne $dir; $dir = $dir.Parent) {
            if ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'SSH_PROMPT_FILE_PATH' }
        }
        $file = [System.IO.File]::Open($Path, 'Open', 'Read', 'Read')
        $this.Files.Add($file)
        $sha = [System.Security.Cryptography.SHA256]::Create()
        try {
            $actual = [BitConverter]::ToString($sha.ComputeHash($file)).Replace('-', '')
            if ($actual -ine $Digest) { throw 'SSH_PROMPT_BINARY_PIN' }
        } finally { $sha.Dispose() }
    }

    [void] Dispose() {
        foreach ($file in $this.Files) { $file.Dispose() }
        $this.Files.Clear()
    }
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
        $lease.LockFile($client, '98d447730047f5df91373e852d057928a921c3d1e89938700ab656ba84b19dc8')
        $lease.LockFile($helper, 'fa4be92fc92943dd4563eeea1859c165ce9bbf7135612e80b650426accec4ac2')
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
