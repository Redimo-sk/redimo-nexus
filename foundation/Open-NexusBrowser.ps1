# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Windows opens a clean local address. The short-lived ticket stays inside the
# already-authenticated SSH and browser processes, outside shell arguments.
function Test-OwnerTunnel([int]$TunnelPort,[Diagnostics.Process]$TunnelProcess) {
    if (!$TunnelProcess -or $TunnelProcess.HasExited) { return $false }
    $listeners = @(Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort $TunnelPort -State Listen -ErrorAction SilentlyContinue)
    return $listeners.Count -eq 1 -and $listeners[0].OwningProcess -eq $TunnelProcess.Id -and !$TunnelProcess.HasExited
}

function Open-NexusPage([string]$Url, [switch]$UseChrome) {
    Import-Module (Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Security/Microsoft.PowerShell.Security.psd1') -ErrorAction Stop
    if ($UseChrome -or [Environment]::GetEnvironmentVariable('REDIMO_NEXUS_BROWSER','User') -eq 'chrome') {
        $chrome = @($env:ProgramW6432, $env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:LOCALAPPDATA) |
            Where-Object { $_ } | ForEach-Object { Join-Path $_ 'Google/Chrome/Application/chrome.exe' } |
            Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
        if (!$chrome) { throw 'Google Chrome sa nenasiel. Nainstaluj ho alebo zmen prehliadac pre Nexus.' }
        $signature = Get-AuthenticodeSignature -LiteralPath $chrome
        if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'O="?Google LLC"?(,|$)') {
            throw 'Podpis Google Chrome sa nepodarilo overit.'
        }
        Start-Process -FilePath $chrome -ArgumentList $Url
    } else {
        Start-Process $url
    }
}

function Open-OwnerBrowser([string]$Ticket,[int]$TunnelPort,[Diagnostics.Process]$TunnelProcess) {
    Import-Module (Join-Path $PSHOME "Modules/Microsoft.PowerShell.Security/Microsoft.PowerShell.Security.psd1") -ErrorAction Stop
    $landing = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,0)
    $landing.Start()
    try {
        $landingPort = $landing.LocalEndpoint.Port
        $url = "http://127.0.0.1:$landingPort/open"
        Open-NexusPage $url
        $clock = [Diagnostics.Stopwatch]::StartNew()
        while ($clock.Elapsed.TotalSeconds -lt 35) {
            if (!$landing.Pending()) { Start-Sleep -Milliseconds 40; continue }
            $client = $landing.AcceptTcpClient()
            try {
                $stream = $client.GetStream()
                $stream.ReadTimeout = 1200
                $stream.WriteTimeout = 1200
                $request = [Text.StringBuilder]::new()
                while ($request.Length -lt 8192 -and $clock.Elapsed.TotalSeconds -lt 35) {
                    $octet = $stream.ReadByte()
                    if ($octet -lt 0 -or $octet -gt 127) { break }
                    [void]$request.Append([char]$octet)
                    if ($octet -eq 10 -and $request.ToString().EndsWith("`r`n`r`n")) { break }
                }
                $head = $request.ToString()
                $valid = $head.StartsWith("GET /open HTTP/1.1`r`n") -and $head.EndsWith("`r`n`r`n") -and
                    $head -match "(?im)^Host: 127\.0\.0\.1:$landingPort\r$" -and
                    $head -match '(?im)^Sec-Fetch-Site: none\r$' -and
                    $head -match '(?im)^Sec-Fetch-Mode: navigate\r$' -and
                    $head -match '(?im)^Sec-Fetch-Dest: document\r$' -and
                    $head -notmatch '(?im)^(?:Purpose|Sec-Purpose|Origin|Referer):'
                if ($valid) {
                    $peerPort = $client.Client.RemoteEndPoint.Port
                    $edge = @(Get-NetTCPConnection -LocalAddress 127.0.0.1 -RemoteAddress 127.0.0.1 -LocalPort $peerPort -RemotePort $landingPort -State Established -ErrorAction SilentlyContinue)
                    $valid = $false
                    if ($edge.Count -eq 1) {
                        $browserProc = Get-CimInstance Win32_Process -Filter "ProcessId=$($edge[0].OwningProcess)"
                        $supported = @('chrome.exe','msedge.exe','firefox.exe','brave.exe','opera.exe','vivaldi.exe')
                        if ($browserProc -and $supported -contains $browserProc.Name) {
                            $identity = Invoke-CimMethod -InputObject $browserProc -MethodName GetOwnerSid
                            $signature = Get-AuthenticodeSignature -LiteralPath $browserProc.ExecutablePath
                            $publishers = 'O=(Google LLC|Microsoft Corporation|Mozilla Corporation|Brave Software, Inc\.|Opera Norway AS|Vivaldi Technologies AS)(,|$)'
                            $valid = $identity.ReturnValue -eq 0 -and $identity.Sid -eq [Security.Principal.WindowsIdentity]::GetCurrent().User.Value -and
                                $signature.Status -eq 'Valid' -and $signature.SignerCertificate.Subject -match $publishers
                        }
                    }
                }
                $headers = "Cache-Control: no-store`r`nReferrer-Policy: no-referrer`r`nContent-Security-Policy: default-src 'none'; frame-ancestors 'none'`r`nConnection: close`r`nContent-Length: 0`r`n"
                if ($valid -and $TunnelProcess -and !(Test-OwnerTunnel $TunnelPort $TunnelProcess)) {
                    throw 'Súkromný SSH tunel už nepočúva na zvolenom porte. Otvor Nexus znovu cez jeho spúšťač.'
                }
                if ($valid) {
                    $response = "HTTP/1.1 302 Found`r`nLocation: http://127.0.0.1:$TunnelPort/#ticket=$Ticket`r`n$headers`r`n"
                } else {
                    $response = "HTTP/1.1 403 Forbidden`r`n$headers`r`n"
                }
                $bytes = [Text.Encoding]::ASCII.GetBytes($response)
                $stream.Write($bytes,0,$bytes.Length)
                if ($valid) { return }
            } catch [IO.IOException] {
                continue
            } finally { $client.Dispose() }
        }
        throw 'Prehliadač nedokončil otvorenie konzoly. Použi predvolený aktualizovaný Edge, Chrome alebo Firefox a vyber Otvoriť konzolu.'
    } finally { $landing.Stop() }
}