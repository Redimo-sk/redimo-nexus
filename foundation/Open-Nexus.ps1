# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
param([string]$Server, [switch]$Desktop, [switch]$Disconnect, [ValidateRange(1024,65535)][int]$LocalPort)
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'Open-NexusBrowser.ps1')

# Drain SSH diagnostics independently of the ticket channel. Retain only a category.
function Initialize-OwnerSshDiagnostics {
    if ('NexusOwnerSshDiagnostic' -as [type]) { return }
    Add-Type -TypeDefinition @"
using System;
using System.IO;
using System.Text;
using System.Threading.Tasks;
public static class NexusOwnerSshDiagnostic {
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
    public static Task<int> Drain(StreamReader reader) {
        return Task.Run(() => {
            int best = 0, count;
            char[] chunk = new char[512];
            var line = new StringBuilder(256);
            bool overflow = false;
            try {
                while ((count = reader.Read(chunk, 0, chunk.Length)) > 0) {
                    for (int i = 0; i < count; ++i) {
                        char c = chunk[i];
                        if (c == '\n') {
                            if (!overflow) best = Math.Max(best, Classify(line.ToString().TrimEnd('\r')));
                            line.Clear(); overflow = false;
                        } else if (line.Length < 4096) line.Append(c);
                        else overflow = true;
                    }
                }
            } catch (IOException) {} catch (ObjectDisposedException) {}
            return overflow ? best : Math.Max(best, Classify(line.ToString().TrimEnd('\r')));
        });
    }
}
"@
}

function Get-OwnerSshIssue($Process) {
    $category = 0
    if ($Process.NexusDiagnostic -and $Process.NexusDiagnostic.Wait(350)) { $category = $Process.NexusDiagnostic.Result }
    switch ($category) {
        70 { return 'Identita servera sa zmenila alebo bol jeho kľúč odvolaný. Zastav pripojenie a porovnaj odtlačok s vlastníkom cez dôveryhodnú konzolu servera.' }
        65 { return 'Pre túto adresu chýba overený odtlačok servera. Porovnaj ho s odtlačkom na dôveryhodnej konzole a podľa návodu ho pridaj do známych serverov.' }
        60 { return 'SSH nedokázalo overiť kľúč servera. Over adresu a odtlačok podľa návodu.' }
        55 { return 'SSH nevie nájsť názov servera. Over zadaný alias, adresu a pripojenie k schválenej sieti.' }
        50 { return 'SSH spojenie so serverom sa nepodarilo nadviazať. Over schválenú sieť, adresu, port a dostupnosť služby SSH na serveri.' }
        45 { return 'Podpisovací agent odmietol podpis. V osobnom trezore alebo na podpisovacom zariadení povoľ podpis schváleným kľúčom pre tento účet.' }
        40 { return 'SSH hlási chýbajúci súbor identity. Over nastavenie IdentityFile pre zvolený alias a dostupnosť podpisovača podľa návodu.' }
        30 { return 'Server odmietol prihlásenie. Over meno vlastníka, priradenie jeho verejného kľúča k účtu a dostupnosť jeho osobného podpisovača.' }
        default { return 'SSH spojenie neprinieslo potvrdenie Nexusu. Over SSH adresu, prístup svojho účtu a stav služby redimo-nexus na serveri.' }
    }
}

function Start-OwnerSsh([int]$ForwardPort) {
    $ssh = [Diagnostics.ProcessStartInfo]::new()
    $client = Get-Command ssh.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (!$client) { throw 'Windows nenašiel klienta OpenSSH. V nastaveniach Windows pridaj voliteľnú súčasť Klient OpenSSH a otvor Nexus znova.' }
    $ssh.FileName = $client.Source
    $flags = '-T -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=20 -o ServerAliveCountMax=3 -o ConnectTimeout=10'
    if ($Desktop) { $flags += ' -o BatchMode=yes' }
    if ($ForwardPort) { $flags += " -L 127.0.0.1:${ForwardPort}:127.0.0.1:18745" }
    $ssh.Arguments = "$flags $Server /usr/local/bin/redimo-nexus-connect"
    $ssh.UseShellExecute = $false
    $ssh.CreateNoWindow = $Desktop.IsPresent
    $ssh.RedirectStandardInput = $true
    $ssh.RedirectStandardOutput = $true
    $ssh.RedirectStandardError = $true
    Initialize-OwnerSshDiagnostics
    $proc = [Diagnostics.Process]::Start($ssh)
    $proc.StandardInput.NewLine = [string][char]10
    Add-Member -InputObject $proc -NotePropertyName NexusDiagnostic -NotePropertyValue ([NexusOwnerSshDiagnostic]::Drain($proc.StandardError))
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
    if ($Desktop -and !$read.Wait(12000)) { throw [TimeoutException]::new('Včas neprišlo potvrdenie zo servera. Over sieť, dostupnosť SSH a či podpisovacie zariadenie čaká na tvoje potvrdenie.') }
    $ticket = $read.GetAwaiter().GetResult()
    if ($ticket -eq 'UNAVAILABLE') { throw 'Služba Nexus ešte nie je pripravená. Klikni na Skúsiť znova.' }
    if ($ticket -cnotmatch '^[A-Za-z0-9_-]{43}$') { throw (Get-OwnerSshIssue $Process) }
    return $ticket
}

function Get-OwnerTunnelPort([int]$RequestedPort) {
    $probe = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,$RequestedPort)
    try {
        $probe.ExclusiveAddressUse = $true
        $probe.Start()
        return $probe.LocalEndpoint.Port
    } catch [Net.Sockets.SocketException] {
        throw 'Lokálny port je obsadený alebo neprístupný. Over číslo portu pre túto inštaláciu a jej už otvorený spúšťač.'
    } finally { $probe.Stop() }
}

function Connect-Owner([int]$Port) {
    $proc = Start-OwnerSsh $Port
    try {
        $ticket = Read-OwnerTicket $proc
        return @{Process=$proc; Ticket=$ticket}
    } catch { Close-OwnerSsh $proc; throw }
}

function Confirm-Retry([string]$Issue) {
    $guide = Join-Path $PSScriptRoot 'KLUCE.html'
    if (!(Test-Path -LiteralPath $guide -PathType Leaf)) {
        return [Windows.Forms.MessageBox]::Show("$Issue`n`nRozbaľ celý balík Nexus, aby bol dostupný návod KLUCE.html.",'Pripojiť REDIMO Nexus','RetryCancel','Warning') -eq 'Retry'
    }
    $choice = [Windows.Forms.MessageBox]::Show("$Issue`n`nÁno – skúsiť znova. Nie – otvoriť miestny návod ku kľúčom. Zrušiť – zavrieť.",'Pripojiť REDIMO Nexus','YesNoCancel','Warning','Button3')
    if ($choice -eq 'No') { Start-Process -FilePath $guide }
    return $choice -eq 'Yes'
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
            $scope = "$sid|$Server"
            if ($LocalPort) { $scope += "|port=$LocalPort" }
            $id = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($scope))).Replace('-','')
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

    $port = Get-OwnerTunnelPort $LocalPort
    do {
        try {
            $active = Connect-Owner $port
            $connection = $active.Process
            Open-OwnerBrowser $active.Ticket $port $active.Process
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
                        Open-OwnerBrowser $replacement.Ticket $port $replacement.Process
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
                Open-OwnerBrowser $ticket $port $active.Process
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
