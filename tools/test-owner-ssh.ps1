# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Run in Windows PowerShell with a synthetic error stream and an isolated localhost target.
$ErrorActionPreference = 'Stop'
$root = Join-Path (Split-Path $PSScriptRoot) 'foundation'
$path = Join-Path $root 'Open-Nexus.ps1'
$errors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile($path,[ref]$null,[ref]$errors)
if ($errors.Count) { throw 'Launcher parse failed' }
foreach ($name in 'Get-OwnerSshIssue','Read-OwnerTicket','New-OwnerIssue') {
    $def = $ast.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name},$true)
    . ([ScriptBlock]::Create($def.Extent.Text))
}
. (Join-Path $root 'NexusSshHostPin.ps1')
. (Join-Path $root 'NexusGuiSudo.ps1')
Initialize-OwnerSshDiagnostics
function Check-Category([string]$diagnostic, [int]$expected) {
    $bytes = [Text.Encoding]::UTF8.GetBytes($diagnostic)
    $reader = [IO.StreamReader]::new([IO.MemoryStream]::new($bytes))
    try {
        $task = [NexusOwnerSshDiagnostic]::Drain($reader)
        if (!$task.Wait(3000) -or $task.Result -ne $expected) { throw "Unexpected category (expected $expected)" }
        $wanted=@{70='SSH_PIN_CONFLICT';65='SSH_PIN_UNKNOWN';60='SSH_PIN_VERIFY';55='SSH_ROUTE_UNAVAILABLE';50='SSH_ROUTE_UNAVAILABLE';30='SSH_PERSONAL_AUTH'}
        if ($wanted.ContainsKey($expected) -and (Get-NexusConnectionFailure ([pscustomobject]@{NexusDiagnostic=$task})) -cne $wanted[$expected]) {
            throw 'Graphical SSH failure incorrectly classified'
        }
        $issue = Get-OwnerSshIssue ([pscustomobject]@{NexusDiagnostic=$task})
        if (!$issue -or $issue.Contains('synthetic-sensitive-marker')) { throw 'Unsafe issue text' }
    } finally { $reader.Dispose() }
}
Check-Category 'Host key verification failed.' 60
Check-Category "@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @`nHost key verification failed." 70
Check-Category "No ED25519 host key is known for synthetic-sensitive-marker and you have requested strict checking.`nHost key verification failed." 65
Check-Category 'ssh: Could not resolve hostname synthetic-sensitive-marker: Unknown host.' 55
Check-Category 'ssh: connect to host synthetic-sensitive-marker port 2: Connection refused' 50
Check-Category 'sign_and_send_pubkey: signing failed for ED25519 "synthetic-sensitive-marker" from agent: agent refused operation' 45
Check-Category 'no such identity: synthetic-sensitive-marker: No such file or directory' 40
Check-Category 'synthetic-sensitive-marker: Permission denied (publickey).' 30
Check-Category ('a' * 32768 + 'REMOTE HOST IDENTIFICATION HAS CHANGED!') 0
Check-Category 'synthetic-sensitive-marker' 0
$offer = 'debug1: Server accepts key: synthetic-sensitive-marker'
$denied = 'fixture@localhost: Permission denied (publickey).'
$signFailure = 'sign_and_send_pubkey: signing failed for ED25519 "synthetic-sensitive-marker" from agent: agent refused operation'
Check-Category "$offer`n$denied" 42
Check-Category "$offer`n$signFailure`n$denied" 46
Check-Category ($offer + "`n" + 'Load key "synthetic-sensitive-marker": invalid format') 47
Check-Category "$offer`nsign_and_send_pubkey: signing failed: test failure" 43
Check-Category "$offer`n$signFailure`nHost key verification failed." 60
Check-Category "$offer`n$signFailure`nAuthenticated to localhost using `"publickey`"." 48
Check-Category "$offer`ndebug1: Offering public key: other`n$signFailure" 45
Check-Category "debug1: Offering public key: synthetic-sensitive-marker`n$denied" 30
# A signer can keep stderr open. The browser still receives the last safe observation.
$pipe = [IO.Pipes.AnonymousPipeServerStream]::new([IO.Pipes.PipeDirection]::Out)
$inputPipe = [IO.Pipes.AnonymousPipeClientStream]::new([IO.Pipes.PipeDirection]::In,$pipe.GetClientHandleAsString())
$reader = [IO.StreamReader]::new($inputPipe)
try {
    $sink = [NexusOwnerSshDiagnostic]::Drain($reader)
    $line = [Text.Encoding]::UTF8.GetBytes("$offer`n")
    $pipe.Write($line,0,$line.Length)
    $pipe.Flush()
    $until = [DateTime]::UtcNow.AddSeconds(3)
    while (!$sink.Result -and [DateTime]::UtcNow -lt $until) { Start-Sleep -Milliseconds 20 }
    if ($sink.Result -ne 42 -or $sink.Wait(25)) { throw 'Pending signature evidence missing' }
} finally { $pipe.Dispose(); $reader.Dispose() }
$probe = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,0)
$probe.Start()
try { $port = $probe.LocalEndpoint.Port } finally { $probe.Stop() }
try {
    Assert-NexusSelectedRoute ([Net.IPAddress]::Loopback) $port
    throw 'Closed fixture port accepted'
} catch {if ($_.Exception.Message -cne 'SSH_ROUTE_UNAVAILABLE') {throw}}
$second=[Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,$port)
$second.Start()
try {Assert-NexusSelectedRoute ([Net.IPAddress]::Loopback) $port} finally {$second.Stop()}
$ssh = [Diagnostics.ProcessStartInfo]::new()
$ssh.FileName = "$env:SystemRoot\System32\OpenSSH\ssh.exe"
$ssh.Arguments = "-F NUL -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=2 -o IdentityAgent=none -o IdentitiesOnly=yes -o IdentityFile=none -o UserKnownHostsFile=NUL -p $port fixture@127.0.0.1"
$ssh.UseShellExecute = $false
$ssh.CreateNoWindow = $true
$ssh.RedirectStandardOutput = $true
$ssh.RedirectStandardError = $true
$p = [Diagnostics.Process]::Start($ssh)
try {
    Add-Member -InputObject $p -NotePropertyName NexusDiagnostic -NotePropertyValue ([NexusOwnerSshDiagnostic]::Drain($p.StandardError))
    try { Read-OwnerTicket $p; throw 'Missing refusal' } catch {
        if ($_.Exception.Message -cne (Get-NexusRouteHelp)) { throw }
    }
    if (!$p.WaitForExit(3000) -or $p.ExitCode -ne 255) { throw 'Unexpected SSH exit' }
} finally { if (!$p.HasExited) { $p.Kill() }; $p.Dispose() }
if (!(Test-Path -LiteralPath (Join-Path $root 'KLUCE.html') -PathType Leaf)) { throw 'Offline guide missing' }
'Windows launcher checks passed: bounded classifications, live pending-signature evidence, real OpenSSH loopback failure, offline guide.'
