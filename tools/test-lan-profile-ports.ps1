# SPDX-License-Identifier: AGPL-3.0-only
# Exercise real loopback listeners and Windows events. No browser or user VM is used.
param([switch]$Child,[int]$Preferred,[string]$PublicProfile,[string]$Record,[switch]$Fixed)
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot '../foundation/Open-NexusLan.ps1')
if ($Child) {
    function Open-NexusPage([string]$Url) { [IO.File]::AppendAllText($Record,$Url+[Environment]::NewLine) }
    Open-NexusRelay $Preferred $PublicProfile (!$Fixed) $false
    exit 0
}
function Available-Port {
    $tcp=[Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,0)
    $tcp.Start()
    try { return $tcp.LocalEndpoint.Port } finally { $tcp.Stop() }
}
function Start-RelayProcess([string]$Which,[bool]$FixedPort) {
    $argv='-NoProfile -File "'+$PSCommandPath+'" -Child -Preferred '+$Preferred+' -Record "'+$Record+'" -PublicProfile "'+$Which+'"'
    if ($FixedPort) { $argv+=' -Fixed' }
    return Start-Process (Join-Path $PSHOME 'powershell.exe') -WindowStyle Hidden -ArgumentList $argv -PassThru
}
function Last-Open([int]$Count) {
    $watch=[Diagnostics.Stopwatch]::StartNew()
    do {
        if ([IO.File]::Exists($Record)) {
            $lines=@([IO.File]::ReadAllLines($Record))
            if ($lines.Count -ge $Count) { return [Uri]$lines[$Count-1] }
        }
        Start-Sleep -Milliseconds 80
    } while ($watch.Elapsed.TotalSeconds -lt 15)
    throw 'The test relay did not open the expected local URL'
}
function Verify-Endpoint([uri]$Uri) {
    $request=[Net.HttpWebRequest]::Create($Uri)
    $request.Proxy=$null
    $response=$request.GetResponse()
    try {
        if ([int]$response.StatusCode -ne 200 -or $Uri.Host -cne '127.0.0.1' -or $Uri.AbsolutePath -cne '/_nexus/installed') {
            throw 'Unexpected endpoint'
        }
    } finally { $response.Dispose() }
}
$Preferred=Available-Port
$Record=Join-Path ([IO.Path]::GetTempPath()) ('nexus-relay-ports-'+[Guid]::NewGuid().ToString('N')+'.txt')
$profiles=@(1,2 | ForEach-Object {'https://'+([IPAddress]::Parse('10.0.0.'+$_)).ToString()+':8443/#sha256='+([Guid]::NewGuid().ToString('N')+[Guid]::NewGuid().ToString('N'))})
$jobs=@()
$active=@()
try {
    $jobs+=Start-RelayProcess $profiles[0] $false
    $first=Last-Open 1
    Verify-Endpoint $first
    $active+=$first.Port
    if ($first.Port -ne $Preferred) { throw 'The clean default port was not used' }
    $jobs+=Start-RelayProcess $profiles[1] $true
    if (!$jobs[-1].WaitForExit(15000) -or $jobs[-1].ExitCode -eq 0) { throw 'Explicit port accepted another installation' }
    $jobs+=Start-RelayProcess $profiles[1] $false
    $second=Last-Open 2
    Verify-Endpoint $second
    $active+=$second.Port
    if ($second.Port -eq $first.Port) { throw 'Conflicting installations shared a relay' }
    Open-NexusRelay $first.Port '' $false $true
    if (!$jobs[0].WaitForExit(10000)) { throw 'Original relay did not stop' }
    $active=@($second.Port)
    $jobs+=Start-RelayProcess $profiles[1] $false
    $reopened=Last-Open 3
    if ($reopened -ne $second -or !$jobs[-1].WaitForExit(10000) -or $jobs[-1].ExitCode -ne 0) {
        throw 'Same installation opened a duplicate relay when the default became free'
    }
    $busy=[Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,$Preferred)
    $busy.ExclusiveAddressUse=$true
    $busy.Start()
    try {
        $jobs+=Start-RelayProcess $profiles[0] $false
        $fallback=Last-Open 4
        if ($fallback.Port -eq $Preferred) { throw 'Took over an unrelated listener' }
        $active+=$fallback.Port
        Verify-Endpoint $fallback
        if ($busy.Pending()) { throw 'The launcher contacted an unrelated listener' }
    } finally { $busy.Stop() }
    'PASS two distinct verified profiles, explicit-port refusal, preserved original, same profile reused after original port released'
} finally {
    foreach ($port in $active) { Open-NexusRelay $port '' $false $true }
    foreach ($job in $jobs) {
        if (!$job.WaitForExit(3000)) { $job.Kill(); $job.WaitForExit() }
        $job.Dispose()
    }
    if ([IO.File]::Exists($Record)) { [IO.File]::Delete($Record) }
}
