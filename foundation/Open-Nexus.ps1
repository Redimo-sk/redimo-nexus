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
public sealed class NexusOwnerSshDiagnostic {
    volatile int category;
    Task completion;
    bool acceptedOffer;
    bool authenticated;
    public int Result { get { return category; } }
    public bool Wait(int milliseconds) { return completion.Wait(milliseconds); }

    void Record(string line) {
        if (line.StartsWith("debug1: Offering public key: ")) acceptedOffer = false;
        if (line.StartsWith("debug1: Server accepts key: ")) {
            acceptedOffer = true;
            if (!authenticated) category = Math.Max(category, 42);
        }
        if (acceptedOffer && !authenticated) {
            if (line.StartsWith("sign_and_send_pubkey: signing failed"))
                category = Math.Max(category, line.Contains("agent refused operation") ? 46 : 43);
            if (line.StartsWith("Load key ") && (line.EndsWith(": invalid format") ||
                                                  line.EndsWith(": error in libcrypto")))
                category = Math.Max(category, 47);
        }
        if (line.StartsWith("Authenticated to ") && line.Contains(" using ")) {
            authenticated = true;
            category = Math.Max(category, 48);
        }
        category = Math.Max(category, Classify(line));
    }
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
    public static NexusOwnerSshDiagnostic Drain(StreamReader reader) {
        var observation = new NexusOwnerSshDiagnostic();
        observation.completion = Task.Run(() => {
            int count;
            char[] chunk = new char[512];
            var line = new StringBuilder(256);
            bool overflow = false;
            try {
                while ((count = reader.Read(chunk, 0, chunk.Length)) > 0) {
                    for (int i = 0; i < count; ++i) {
                        char c = chunk[i];
                        if (c == '\n') {
                            if (!overflow) observation.Record(line.ToString().TrimEnd('\r'));
                            line.Clear(); overflow = false;
                        } else if (line.Length < 4096) line.Append(c);
                        else overflow = true;
                    }
                }
            } catch (IOException) {} catch (ObjectDisposedException) {}
            if (!overflow) observation.Record(line.ToString().TrimEnd('\r'));
        });
        return observation;
    }
}
"@
}

function Get-OwnerSshIssue($Process) {
    $category = 0
    if ($Process.NexusDiagnostic) { [void]$Process.NexusDiagnostic.Wait(350); $category = $Process.NexusDiagnostic.Result }
    switch ($category) {
        70 { return 'Identita servera sa zmenila alebo bol jeho kľúč odvolaný. Zastav pripojenie a porovnaj odtlačok s vlastníkom cez dôveryhodnú konzolu servera.' }
        65 { return 'Pre túto adresu chýba overený odtlačok servera. Porovnaj ho s odtlačkom na dôveryhodnej konzole a podľa návodu ho pridaj do známych serverov.' }
        60 { return 'SSH nedokázalo overiť kľúč servera. Over adresu a odtlačok podľa návodu.' }
        55 { return 'SSH nevie nájsť názov servera. Over zadaný alias, adresu a pripojenie k schválenej sieti.' }
        50 { return 'SSH spojenie so serverom sa nepodarilo nadviazať. Over schválenú sieť, adresu, port a dostupnosť služby SSH na serveri.' }
        48 { return 'OpenSSH potvrdilo prihlásenie. Potvrdenie vstupu do Nexusu zatiaľ neprišlo. Over službu a právo vlastníka na serveri.' }
        47 { return 'Server prijal ponúknutý verejný kľúč. OpenSSH následne nedokázalo načítať lokálnu identitu na podpis. Ak súkromnú časť drží trezor, over jeho podpisovacieho agenta podľa návodu na párovanie.' }
        46 { return 'Server prijal ponúknutý verejný kľúč a osobný podpisovací agent následne odmietol podpis. Over výzvu v trezore alebo na podpisovacom zariadení.' }
        43 { return 'Server prijal ponúknutý verejný kľúč. OpenSSH potom hlásilo zlyhanie podpisu. Vyskúšaj podpis týmto kľúčom podľa návodu na párovanie.' }
        42 { return 'Server prijal ponúknutý verejný kľúč. OpenSSH zatiaľ nepotvrdilo dokončenie prihlásenia. Over, či osobný podpisovač čaká na tvoje potvrdenie, a podľa návodu vyskúšaj podpis.' }
        45 { return 'Podpisovací agent odmietol podpis. V osobnom trezore alebo na podpisovacom zariadení povoľ podpis schváleným kľúčom pre tento účet.' }
        40 { return 'SSH hlási chýbajúci súbor identity. Over nastavenie IdentityFile pre zvolený alias a dostupnosť podpisovača podľa návodu.' }
        30 { return 'SSH nepotvrdilo prihlásenie povolenými spôsobmi. Over meno vlastníka, priradenie jeho verejného kľúča k účtu a dostupnosť jeho osobného podpisovača.' }
        default { return 'SSH spojenie neprinieslo potvrdenie Nexusu. Over SSH adresu, prístup svojho účtu a stav služby redimo-nexus na serveri.' }
    }
}

function Get-OwnerSshProfile([string]$Destination) {
    if ($Destination -cnotmatch '^(?:[A-Za-z0-9_][A-Za-z0-9_.-]*@)?(?<alias>[A-Za-z0-9][A-Za-z0-9_-]{0,62})$') { return }
    $path = Join-Path $env:LOCALAPPDATA ("REDIMO/Nexus/ssh-config/" + $Matches.alias + ".conf")
    try { $item = Get-Item -LiteralPath $path -Force -ErrorAction Stop }
    catch [System.Management.Automation.ItemNotFoundException] { return }
    if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Over miestny spravovaný SSH profil pre tento alias.'
    }
    return $item.FullName
}

function Set-OwnerProgress([string]$Phase, [string]$SafeDetail) {
    if (!$Desktop -or !$progressFile) { return }
    $template = [IO.File]::ReadAllText($progressTemplate)
    $base = ([Uri]::new($progressTemplate)).AbsoluteUri
    $head = '<base href="' + [Net.WebUtility]::HtmlEncode($base) + '">'
    switch ($Phase) {
        waiting {
            $expires = [DateTimeOffset]::UtcNow.AddMinutes(2).ToUnixTimeMilliseconds()
            $head += "<script>if(Date.now() < $expires){setTimeout(()=>location.reload(),3500)}else{addEventListener('DOMContentLoaded',()=>{document.querySelector('[data-connect-heading]').textContent='Stav pripojenia už nie je aktuálny';document.querySelector('[data-connect-detail]').textContent='Znova otvor Open-Nexus.vbs a over stav spojenia.'})}</script>"

            $title = 'Prebieha súkromné pripojenie'
            $detail = 'Spúšťač overuje spojenie. Ak osobný podpisovací agent zobrazí výzvu, skontroluj účet a kľúč a rozhodni o podpise.'
        }
        failed {
            $title = 'Pripojenie sa nepodarilo'
            $detail = "$SafeDetail Po oprave vyber opakovanie v okne spúšťača alebo znova otvor Open-Nexus.vbs."
        }
        opened {
            $title = 'Konzola sa otvorila'
            $detail = 'Pokračuj v samostatnej karte overeného pripojenia. Túto stavovú kartu môžeš zavrieť.'
        }
    }
    $page = $template.Replace('<head>', "<head>$head").Replace('>Spustenie pripojenia</h2>', ('>'+ $title +'</h2>')).Replace('>Otvor Open-Nexus.vbs v rozbalenom priečinku.</p>', ('>'+ [Net.WebUtility]::HtmlEncode($detail) +'</p>'))
    $stage = $progressFile + '.new'
    [IO.File]::WriteAllText($stage, $page, [Text.UTF8Encoding]::new($false))
    if ([IO.File]::Exists($progressFile)) { [IO.File]::Replace($stage,$progressFile,($progressFile+'.previous')); [IO.File]::Delete($progressFile+'.previous') }
    else { [IO.File]::Move($stage,$progressFile) }
}

function New-OwnerIssue([string]$ReviewedText) {
    $errorRecord = [InvalidOperationException]::new($ReviewedText)
    $errorRecord.Data['NexusPublicMessage'] = $ReviewedText
    return $errorRecord
}

function Start-OwnerSsh([int]$ForwardPort) {
    $ssh = [Diagnostics.ProcessStartInfo]::new()
    $client = Get-Command ssh.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (!$client) { throw 'Windows nenašiel klienta OpenSSH. V nastaveniach Windows pridaj voliteľnú súčasť Klient OpenSSH a otvor Nexus znova.' }
    $ssh.FileName = $client.Source
    $flags = '-v -T -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=20 -o ServerAliveCountMax=3 -o ConnectTimeout=10'
    if ($Desktop) { $flags += ' -o BatchMode=yes' }
    if ($ForwardPort) { $flags += " -L 127.0.0.1:${ForwardPort}:127.0.0.1:18745" }
    if ($sshProfile) { $flags = '-F "' + $sshProfile + '" ' + $flags }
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
    if ($Desktop -and !$read.Wait(12000)) {
        $reason = Get-OwnerSshIssue $Process
        $failure = [TimeoutException]::new($reason)
        $failure.Data['NexusPublicMessage'] = $reason
        throw $failure
    }
    $ticket = $read.GetAwaiter().GetResult()
    if ($ticket -eq 'UNAVAILABLE') { throw (New-OwnerIssue 'Služba Nexus ešte nie je pripravená.') }
    if ($ticket -cnotmatch '^[A-Za-z0-9_-]{43}$') { throw (New-OwnerIssue (Get-OwnerSshIssue $Process)) }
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

function Open-OwnerConnection([int]$RequestedPort, [switch]$ReopenProgress) {
    do {
        $attempt = $null
        if ($ReopenProgress) {
            Set-OwnerProgress waiting
            Open-NexusPage (([uri]::new($progressFile)).AbsoluteUri)
        }
        try {
            if (!$sshProfile) { $script:sshProfile = Get-OwnerSshProfile $Server }
            $chosen = Get-OwnerTunnelPort $RequestedPort
            $attempt = Connect-Owner $chosen
            Open-OwnerBrowser $attempt.Ticket $chosen $attempt.Process
            $attempt.Remove('Ticket')
            $attempt.Port = $chosen
            Set-OwnerProgress opened
            return $attempt
        } catch {
            if ($attempt) { Close-OwnerSsh $attempt.Process }
            if (!$Desktop) { throw }
            $detail = $_.Exception.Data['NexusPublicMessage']
            if (!$detail) { $detail = 'Skontroluj SSH prístup, osobný podpisovač a hlásenie spúšťača.' }
            Set-OwnerProgress failed $detail
            if (!(Confirm-Retry $_.Exception.Message)) { return }
            $ReopenProgress = $true
        }
    } while ($true)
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
    Add-Type -AssemblyName System.Windows.Forms,System.Drawing
    . (Join-Path $PSScriptRoot 'RedimoStudioWindow.ps1')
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
        $Server = Show-RedimoStudioTextPrompt -Title 'Pripojiť REDIMO Nexus' -FieldName 'Účet a adresa SSH' `
            -Prompt 'Zadaj SSH účet a adresu mozgu alebo jeho SSH alias. Napríklad jana@nexus.' `
            -AcceptText 'Pripojiť' -CancelText 'Zrušiť'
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

    if ($Desktop) {
        $progressTemplate = Join-Path $PSScriptRoot 'PRIPOJENIE.html'
        $progressDir = Join-Path $env:LOCALAPPDATA 'REDIMO/Nexus/connection-status'
        [void][IO.Directory]::CreateDirectory($progressDir)
        $progressFile = Join-Path $progressDir ($id + '.html')
    }
    $sshProfile = $null
    if ($Desktop) {
        Set-OwnerProgress waiting
        Open-NexusPage (([uri]::new($progressFile)).AbsoluteUri)
    }
    try { $sshProfile = Get-OwnerSshProfile $Server }
    catch {
        Set-OwnerProgress failed 'Spravovaný profil SSH sa nepodarilo otvoriť.'
        throw
    }
    $active = Open-OwnerConnection $LocalPort
    if (!$active) { return }
    $port = $active.Port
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
                $replacement = Open-OwnerConnection $port -ReopenProgress
                if (!$replacement) { $context.ExitThread(); return }
                $active.Process = $replacement.Process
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
