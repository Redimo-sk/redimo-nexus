# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
param([string]$Server, [switch]$Desktop, [switch]$Disconnect)
$ErrorActionPreference = 'Stop'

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
    return [Diagnostics.Process]::Start($ssh)
}

function Close-OwnerSsh($Process) {
    if (!$Process) { return }
    try {
        $Process.StandardInput.Close()
        if (!$Process.WaitForExit(1500)) { $Process.Kill(); $Process.WaitForExit() }
    } finally { $Process.Dispose() }
}

function Open-OwnerPage($Process, [int]$LocalPort) {
    $read = $Process.StandardOutput.ReadLineAsync()
    if ($Desktop -and !$read.Wait(15000)) { throw 'Server včas neodpovedal. Skontroluj adresu a dostupnosť súkromnej siete.' }
    $ticket = $read.GetAwaiter().GetResult()
    if ($ticket -cnotmatch '^[A-Za-z0-9_-]{43}$') {
        throw 'Spojenie zlyhalo. Over SSH adresu, schválený odtlačok servera, odomknutý SSH kľúč a stav Nexus.'
    }
    try { Start-Process "http://127.0.0.1:$LocalPort/#ticket=$ticket" } catch { throw 'Predvolený prehliadač sa nepodarilo otvoriť. Skontroluj predvolenú aplikáciu pre webové odkazy.' }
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
    $connection = Start-OwnerSsh $port
    Open-OwnerPage $connection $port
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
        if ($connection.HasExited) {
            $timer.Stop()
            Show-Failure 'Spojenie so serverom sa ukončilo. Nexus môžeš znovu otvoriť dvojklikom.'
            $context.ExitThread()
            return
        }
        if ($reopen.WaitOne(0)) {
            $issuer = $null
            try {
                $issuer = Start-OwnerSsh 0
                Open-OwnerPage $issuer $port
            } catch { Show-Failure $_.Exception.Message }
            finally { Close-OwnerSsh $issuer }
        }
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
    Close-OwnerSsh $connection
    if ($ownsMutex) { $mutex.ReleaseMutex() }
    if ($mutex) { $mutex.Dispose() }
    if ($closeRequest) { $closeRequest.Dispose() }
    if ($reopen) { $reopen.Dispose() }
}
