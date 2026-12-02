# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Isolated Windows checks. No SSH connection, ticket or browser profile is used.
$ErrorActionPreference='Stop'
$root=Join-Path (Split-Path $PSScriptRoot) 'foundation'
. (Join-Path $root 'Open-NexusBrowser.ps1')
$launcher=Join-Path $root 'Open-Nexus.ps1'
$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($launcher,[ref]$null,[ref]$errors)
if ($errors.Count) { throw 'Launcher parse failed' }
$f=$ast.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Get-OwnerTunnelPort'},$true)
. ([ScriptBlock]::Create($f.Extent.Text))
$port=Get-OwnerTunnelPort 0
if ((Get-OwnerTunnelPort $port) -ne $port) { throw 'Chosen port changed' }
$listener=[Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,$port)
$listener.ExclusiveAddressUse=$true
$listener.Start()
try {
    try { Get-OwnerTunnelPort $port; throw 'Occupied port was accepted' } catch {
        if (!$_.Exception.Message.StartsWith('Lokálny port je obsadený')) { throw }
    }
    $self=[Diagnostics.Process]::GetCurrentProcess()
    if (!(Test-OwnerTunnel $port $self)) { throw 'Listener identity was not recognized' }
    if (Test-OwnerTunnel (Get-OwnerTunnelPort 0) $self) { throw 'Missing listener was accepted' }
    if (!(Test-NetConnection 127.0.0.1 -Port $port -InformationLevel Quiet -WarningAction SilentlyContinue)) { throw 'Occupied listener was disturbed' }
} finally { $listener.Stop() }

# Only the caller's own synthetic named signal may receive the fixed-port disconnect.
$alias='fixture-'+[Guid]::NewGuid().ToString('N')
$sid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
function New-Signal($scope) {
    $sha=[Security.Cryptography.SHA256]::Create()
    try { $id=[BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($scope))).Replace('-','') } finally { $sha.Dispose() }
    $prefix="Local\RedimoNexus-$id"
    return @{Mutex=[Threading.Mutex]::new($true,$prefix); Event=[Threading.EventWaitHandle]::new($false,'AutoReset',"$prefix-close")}
}
$existing=New-Signal "$sid|$alias"
$fixed=New-Signal "$sid|$alias|port=$port"
$ps=Join-Path $env:SystemRoot 'System32/WindowsPowerShell/v1.0/powershell.exe'
try {
    & $ps -NoProfile -File $launcher -Desktop -Disconnect -Server $alias -LocalPort $port
    if (!$fixed.Event.WaitOne(0) -or $existing.Event.WaitOne(0)) { throw 'Fixed-port scope mismatch' }
    & $ps -NoProfile -File $launcher -Desktop -Disconnect -Server $alias
    if (!$existing.Event.WaitOne(0) -or $fixed.Event.WaitOne(0)) { throw 'Default-port scope mismatch' }
} finally {
    foreach ($item in $existing,$fixed) { $item.Mutex.ReleaseMutex(); $item.Mutex.Dispose(); $item.Event.Dispose() }
}

# Exercise the distributed hidden VBS entrypoint with a harmless local launch recorder.
$tmp=New-TemporaryFile
Remove-Item -LiteralPath $tmp.FullName
$dir=[IO.Directory]::CreateDirectory($tmp.FullName)
try {
    Copy-Item -LiteralPath (Join-Path $root 'Open-Nexus.vbs') -Destination $dir.FullName
    $stub='param([string]$Server,[switch]$Desktop,[int]$LocalPort); [IO.File]::WriteAllText((Join-Path $PSScriptRoot "received.txt"),"$Server|$Desktop|$LocalPort")'
    [IO.File]::WriteAllText((Join-Path $dir.FullName 'Open-Nexus.ps1'),$stub)
    $vbs=Join-Path $dir.FullName 'Open-Nexus.vbs'
    $receipt=Join-Path $dir.FullName 'received.txt'
    & cscript.exe //Nologo $vbs $alias $port
    if ($LASTEXITCODE -ne 0 -or [IO.File]::ReadAllText($receipt) -ne "$alias|True|$port") { throw 'VBS omitted selected port' }
    [IO.File]::Delete($receipt)
    & cscript.exe //Nologo $vbs $alias '65536'
    if ($LASTEXITCODE -ne 2 -or [IO.File]::Exists($receipt)) { throw 'Invalid VBS port accepted' }
} finally {
    foreach ($file in 'Open-Nexus.vbs','Open-Nexus.ps1','received.txt') { [IO.File]::Delete((Join-Path $dir.FullName $file)) }
    $dir.Delete()
}
'Windows fixed-port, exclusive listener, tunnel identity, scoped reopening controls and hidden VBS checks passed.'
