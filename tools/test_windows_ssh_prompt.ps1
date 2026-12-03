# SPDX-License-Identifier: AGPL-3.0-only
# Offline tests. The standalone helper must reject a pipe owned by PowerShell.
$ErrorActionPreference = 'Stop'
$package = Join-Path (Split-Path $PSScriptRoot) 'foundation'
. (Join-Path $package 'NexusSshPasswordPrompt.ps1')
$client = Join-Path ([Environment]::SystemDirectory) 'OpenSSH/ssh.exe'
$start = [Diagnostics.ProcessStartInfo]::new($client, '-V')
$start.EnvironmentVariables['NEXUS_TEST_PARENT'] = 'test'
$before = [Environment]::GetEnvironmentVariable('SSH_ASKPASS_REQUIRE')
$lease = Set-NexusSshPasswordPrompt $start synthetic 127.0.0.1 22
try {
    $vars = $start.EnvironmentVariables
    if ($vars.Count -ne 8 -or $vars['NEXUS_TEST_PARENT'] -or $vars['SSH_ASKPASS_REQUIRE'] -cne 'force' -or
        $vars['NEXUS_SSH_PORT'] -cne '22' -or $vars['NEXUS_SSH_USER'] -cne 'synthetic' -or
        $vars['NEXUS_SSH_ADDRESS'] -cne '127.0.0.1' -or $start.Arguments -cne '-V' -or
        $start.UseShellExecute -or !$start.CreateNoWindow -or $start.WindowStyle -ne 'Hidden') {
        throw 'Child process settings differ'
    }
    if ([Environment]::GetEnvironmentVariable('SSH_ASKPASS_REQUIRE') -cne $before) { throw 'Parent changed' }
    $blocked = $false
    try { [IO.File]::Open($vars['SSH_ASKPASS'], 'Open', 'Write', 'ReadWrite').Dispose() }
    catch [IO.IOException] { $blocked = $true }
    if (!$blocked) { throw 'Helper was writable while leased' }
    $probe = [Diagnostics.ProcessStartInfo]::new($vars['SSH_ASKPASS'], '"synthetic@127.0.0.1''s password:"')
    $probe.UseShellExecute = $false
    $probe.CreateNoWindow = $true
    $probe.RedirectStandardOutput = $true
    $probe.RedirectStandardError = $true
    $p = [Diagnostics.Process]::Start($probe)
    try {
        if (!$p.WaitForExit(3000)) { $p.Kill(); throw 'Standalone helper timed out' }
        if ($p.ExitCode -ne 1 -or $p.StandardOutput.ReadToEnd() -or $p.StandardError.ReadToEnd()) {
            throw 'Unexpected standalone result'
        }
    } finally { $p.Dispose() }
} finally { $lease.Dispose() }
# scp shares the genuine Windows signature and the OpenSSH product resources.
# The client check must additionally identify the serviced ssh.exe payload.
$scp = [IO.File]::OpenRead((Join-Path ([Environment]::SystemDirectory) 'OpenSSH/scp.exe'))
try {
    try { Assert-NexusWindowsSshClient $scp; throw 'Unexpected acceptance of scp' }
    catch { if ($_.Exception.Message -notlike 'SSH_PROMPT_CLIENT_COMPONENT:*') { throw } }
} finally { $scp.Dispose() }
foreach ($version in @('OpenSSH_8.1p1 for Windows', '', 'OpenSSH_9.5p2 for another platform')) {
    try { Assert-NexusSshPromptVersion 'OpenSSH for Windows' $version; throw 'Unexpected version acceptance' }
    catch { if ($_.Exception.Message -notlike 'SSH_PROMPT_CLIENT_VERSION:*') { throw } }
}
foreach ($version in @('8.6p1','9.5p1','9.5p2','9.8p2')) {
    Assert-NexusSshPromptVersion 'OpenSSH for Windows' ('OpenSSH_' + $version + ' for Windows')
}
foreach ($test in @(@('ssh.exe','synthetic','127.0.0.1'), @($client,'invalid user','127.0.0.1'),
                    @($client,'synthetic','203.0.113.1'), @($client,'synthetic','127.1'))) {
    $invalid = [Diagnostics.ProcessStartInfo]::new($test[0])
    try {
        (Set-NexusSshPasswordPrompt $invalid $test[1] $test[2] 22).Dispose()
        throw 'Unexpected acceptance'
    } catch { if ($_.Exception.Message -notmatch '^SSH_PROMPT_(TARGET|CLIENT_PATH)$') { throw } }
}
'Windows SSH prompt settings and standalone rejection passed.'
