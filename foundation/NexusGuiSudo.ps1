# SPDX-License-Identifier: AGPL-3.0-only
# Used by the personal installer only after strict SSH host verification.
function Start-NexusGraphicalSsh([string[]]$RemoteArguments) {
    $start=New-NexusNativeProcessInfo $ssh (@($options)+$RemoteArguments)
    $start.RedirectStandardInput=$true
    $start.RedirectStandardOutput=$true
    $start.RedirectStandardError=$true
    $start.CreateNoWindow=$true
    $lease=Set-NexusSshPasswordPrompt -Start $start -Account $Owner -Address $address -Port $guiPort
    $proc=$null
    try {
        $proc=[Diagnostics.Process]::Start($start)
        $drain=$proc.StandardError.BaseStream.CopyToAsync([IO.Stream]::Null)
        return [pscustomobject]@{Process=$proc;Lease=$lease;Drain=$drain}
    } catch {
        if ($proc) {$proc.Dispose()}
        $lease.Dispose()
        throw
    }
}
function Close-NexusGraphicalSsh($Channel) {
    try {
        try {$Channel.Process.StandardInput.Close()} catch [IO.IOException] {} catch [ObjectDisposedException] {}
        if (!$Channel.Process.WaitForExit(2000)) {$Channel.Process.Kill();$Channel.Process.WaitForExit()}
    } finally {
        $Channel.Process.Dispose()
        $Channel.Lease.Dispose()
    }
}
function Read-NexusSudoEvent($Process,[int]$TimeoutMs) {
    $line=$Process.StandardOutput.ReadLineAsync()
    if (!$line.Wait($TimeoutMs)) {throw 'SSH_PERSONAL_UNCERTAIN'}
    $text=$line.Result
    if ($null -eq $text) {
        if ($Process.WaitForExit(1500)) {
            if ($Process.ExitCode -eq 1223) {throw 'SSH_PERSONAL_CANCELLED'}
            # After this channel started, lack of a receipt has an uncertain outcome.
            # Never repeat a possibly started installation automatically.
        }
        throw 'SSH_PERSONAL_UNCERTAIN'
    }
    return $text
}
function Invoke-NexusGraphicalSudo([ValidateSet('install','approve')][string]$Operation,[string[]]$PublicArguments) {
    if (!$sudoSource) {throw 'SSH_PERSONAL_RELEASE'}
    $nonce=[Guid]::NewGuid().ToString('N')
    # The caller provides normalized public fields only. Remote sudo checks the
    # grammar again and has a fixed operation for each of the two names.
    $remoteCommand=(ConvertTo-NexusPythonCommand $sudoSource)+' '+$Operation+' '+$nonce+' '+($PublicArguments -join ' ')
    if ($remoteCommand.Length -gt 29800) {throw 'SSH_PERSONAL_SIZE'}
    $channel=Start-NexusGraphicalSsh -RemoteArguments @('-T',$destination,$remoteCommand)
    try {
        $proc=$channel.Process
        $deadline=if ($Operation -eq 'install') {7260000} else {240000}
        $event=Read-NexusSudoEvent $proc $deadline
        if ($event -ceq "NEXUS-SUDO/1 PASSWORD $nonce") {
            if (!('NexusSudoDialog' -as [type])) {Add-Type -Path (Join-Path $PSScriptRoot 'NexusSudoDialog.cs')}
            if (![NexusSudoDialog]::Confirm($proc,$Owner,$address,$guiPort,$Operation)) {throw 'SSH_PERSONAL_CANCELLED'}
            $event=Read-NexusSudoEvent $proc $deadline
        }
        if ($event -ceq "NEXUS-SUDO/1 TERMINAL_REQUIRED $nonce") {throw 'SSH_PERSONAL_POLICY'}
        if ($event -ceq "NEXUS-SUDO/1 DENIED $nonce") {throw 'SSH_PERSONAL_SUDO'}
        if ($event -ceq "NEXUS-SUDO/1 ACTION_FAILED $nonce") {throw 'SSH_PERSONAL_ACTION'}
        if ($event -cne "NEXUS-SUDO/1 DONE $nonce" -or !$proc.WaitForExit(5000) -or $proc.ExitCode -ne 0) {
            throw 'SSH_PERSONAL_UNCERTAIN'
        }
    } finally {Close-NexusGraphicalSsh $channel}
}
