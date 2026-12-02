# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
param([string]$Server, [switch]$Desktop, [switch]$Disconnect)
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'Open-NexusBrowser.ps1')

function Start-OwnerSsh([int]$ForwardPort) {
    $ssh = [Diagnostics.ProcessStartInfo]::new()
    $ssh.FileName = (Get-Command ssh.exe -CommandType Application | Select-Object -First 1).Source
    $flags = '-T -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=20 -o ServerAliveCountMax=3 -o ConnectTimeout=10'
    if ($Desktop) { $flags += ' -o BatchMode=yes' }
    if ($ForwardPort) { $flags += " -L 127.0.0.1:${ForwardPort}:127.0.0.1:18745" }
    $ssh.Arguments = "$flags $Server /usr/local/bin/redimo-nexus-connect"
    $ssh.UseShellExecute = $false
    $ssh.CreateNoWindow = $Desktop.IsPresent
    $ssh.RedirectStandardInput = $true
    $ssh.RedirectStandardOutput = $true
    $ssh.RedirectStandardError = $Desktop.IsPresent
    $proc = [Diagnostics.Process]::Start($ssh)
    $proc.StandardInput.NewLine = [string][char]10
    if ($Desktop) { $proc.BeginErrorReadLine() }
    return $proc
}

function Close-OwnerSsh($Process) {
    if (!$Process) { return }
    try {
        if (!$Process.HasExited) { try { $Process.StandardInput.Close() } catch [IO.IOException] {} }
        if (!$Process.WaitForExit(1500)) { $Process.Kill(); [void]$Process.WaitForExit(2500) }
    } finally { $Process.Dispose() }
}

function Read-OwnerTicket($Process) {
    $read = $Process.StandardOutput.ReadLineAsync()
    if ($Desktop -and !$read.Wait(12000)) { throw [TimeoutException]::new('SSH včas nepotvrdilo tvoje oprávnenie. Odomkni schválený kľúč tohto počítača a klikni na Skúsiť znova.') }
    $ticket = $read.GetAwaiter().GetResult()
    if ($ticket -eq 'UNAVAILABLE') { throw 'Služba Nexus ešte nie je pripravená. Klikni na Skúsiť znova.' }
    if ($ticket -cnotmatch '^[A-Za-z0-9_-]{43}$') { throw 'SSH nepotvrdilo prístup. Odomkni svoj schválený kľúč a klikni na Skúsiť znova.' }
    return $ticket
}

function Connect-Owner([int]$Port) {
    $proc = Start-OwnerSsh $Port
    try {
        $ticket = Read-OwnerTicket $proc
        return @{Process=$proc; Ticket=$ticket}
    } catch { Close-OwnerSsh $proc; throw }
}

function Confirm-Retry([string]$Issue) {
    return [Windows.Forms.MessageBox]::Show($Issue,'Pripojiť REDIMO Nexus','RetryCancel','Warning') -eq 'Retry'
}
function Show-Failure([string]$Message) {
    [void][Windows.Forms.MessageBox]::Show($Message,'REDIMO Nexus','OK','Error')
}

if ($Desktop) {
    Add-Type -AssemblyName System.Windows.Forms,System.Drawing,Microsoft.VisualBasic
    [Windows.Forms.Application]::EnableVisualStyles()
}
$mutex = $null
$reopen = $null
$closeRequest = $null
$ownsMutex = $false
$connection = $null
$tray = $null
$menu = $null
$timer = $null
$context = $null
try {
    if (!$Server -and $Desktop) {
        $Server = [Microsoft.VisualBasic.Interaction]::InputBox(
            'Zadaj SSH účet a adresu mozgu alebo jeho SSH alias. Napríklad jana@nexus.',
            'Pripojiť REDIMO Nexus')
        if (!$Server) { return }
    }
    if (!$Server) { $Server = Read-Host 'SSH účet a adresa servera (napríklad jana@nexus)' }
    if ($Server -cnotmatch '^[A-Za-z0-9_][A-Za-z0-9_@.:-]{0,252}$') { throw 'Skontroluj SSH adresu.' }
    if ($Disconnect -and !$Desktop) { throw 'Odpojenie patrí k spusteniu s voľbou -Desktop.' }
    if ($Desktop) {
        $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        $sha = [Security.Cryptography.SHA256]::Create()
        try {
            $id = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes("$sid|$Server"))).Replace('-','')
        } finally { $sha.Dispose() }
        $prefix = "Local\RedimoNexus-$id"
        $reopen = [Threading.EventWaitHandle]::new($false,'AutoReset',"$prefix-open")
        $closeRequest = [Threading.EventWaitHandle]::new($false,'AutoReset',"$prefix-close")
        $mutex = [Threading.Mutex]::new($false,$prefix)
        try { $ownsMutex = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $ownsMutex = $true }
        if (!$ownsMutex) {
            if ($Disconnect) { [void]$closeRequest.Set() } else { [void]$reopen.Set() }
            return
        }
        if ($Disconnect) { return }
    }

    $probe = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
    $probe.Start()
    try { $port = $probe.LocalEndpoint.Port } finally { $probe.Stop() }
    do {
        try {
            $active = Connect-Owner $port
            $connection = $active.Process
            Open-OwnerBrowser $active.Ticket $port
            $active.Remove('Ticket')
            break
        } catch {
            if ($connection) { Close-OwnerSsh $connection; $connection=$null }
            if (!$Desktop) { throw }
            if (!(Confirm-Retry $_.Exception.Message)) { return }
        }
    } while ($true)
    if (!$Desktop) {
        [void](Read-Host 'Nexus je otvorený v prehliadači. Enter ukončí spojenie')
        return
    }

    $context = [Windows.Forms.ApplicationContext]::new()
    $menu = [Windows.Forms.ContextMenuStrip]::new()
    $openItem = $menu.Items.Add('Otvoriť konzolu')
    $stopItem = $menu.Items.Add('Odpojiť Nexus')
    $tray = [Windows.Forms.NotifyIcon]::new()
    $tray.Icon = [Drawing.SystemIcons]::Application
    $tray.Text = 'REDIMO Nexus · súkromné spojenie'
    $tray.ContextMenuStrip = $menu
    $openItem.add_Click({ [void]$reopen.Set() })
    $tray.add_DoubleClick({ [void]$reopen.Set() })
    $stopItem.add_Click({ [void]$closeRequest.Set() })
    $tray.Visible = $true
    $tray.ShowBalloonTip(3000, 'REDIMO Nexus', 'Spojenie ukončíš cez ikonu pri hodinách.', [Windows.Forms.ToolTipIcon]::Info)
    $timer = [Windows.Forms.Timer]::new()
    $timer.Interval = 500
    $timer.add_Tick({
        if ($closeRequest.WaitOne(0)) { $context.ExitThread(); return }
        $lost = !$active.Process -or $active.Process.HasExited
        $requested = $reopen.WaitOne(0)
        if (!$lost -and !$requested) { return }
        $timer.Stop()
        try {
            if ($lost) {
                if ($active.Process) { Close-OwnerSsh $active.Process; $active.Process=$null }
                do {
                    try {
                        $replacement=Connect-Owner $port
                        $active.Process=$replacement.Process
                        Open-OwnerBrowser $replacement.Ticket $port
                        $replacement.Remove('Ticket')
                        break
                    } catch {
                        if ($active.Process) {Close-OwnerSsh $active.Process; $active.Process=$null}
                        if (!(Confirm-Retry $_.Exception.Message)) {$context.ExitThread();return}
                    }
                } while ($true)
            } else {
                # The signed SSH session itself asks the owner socket for another ticket.
                # This also works when the user's signing agent is temporarily unavailable.
                $active.Process.StandardInput.WriteLine('PAIR')
                $active.Process.StandardInput.Flush()
                $ticket=Read-OwnerTicket $active.Process
                Open-OwnerBrowser $ticket $port
            }
        } catch {
            $issue=$_.Exception
            if ($issue -is [TimeoutException] -and $active.Process) {
                Close-OwnerSsh $active.Process
                $active.Process=$null
            }
            if (Confirm-Retry $issue.Message) { [void]$reopen.Set() }
            elseif (!$active.Process) { $context.ExitThread(); return }
        } finally { $timer.Start() }
    })
    $timer.Start()
    [Windows.Forms.Application]::Run($context)
} catch {
    if ($Desktop) { Show-Failure $_.Exception.Message } else { throw }
} finally {
    if ($timer) { $timer.Stop(); $timer.Dispose() }
    if ($tray) { $tray.Visible = $false; $tray.Dispose() }
    if ($menu) { $menu.Dispose() }
    if ($context) { $context.Dispose() }
    if ($active -and $active.Process) { Close-OwnerSsh $active.Process } elseif ($connection) { Close-OwnerSsh $connection }
    if ($ownsMutex) { $mutex.ReleaseMutex() }
    if ($mutex) { $mutex.Dispose() }
    if ($closeRequest) { $closeRequest.Dispose() }
    if ($reopen) { $reopen.Dispose() }
}
