# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
param([ValidateRange(1024,65535)][int]$LocalPort=49678, [switch]$Disconnect, [string]$Profile)
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'Open-NexusBrowser.ps1')
if ($Profile) {
    Add-Type -Path (Join-Path $PSScriptRoot 'LanBrowserRelay.cs')
    if ($Disconnect -or ![NexusLanRelay]::ValidPublicProfile($Profile)) {
        throw 'Profil musí obsahovať len HTTPS adresu súkromnej siete a odtlačok SHA-256 z konzoly servera.'
    }
}
function Open-LocalConsole {
    if ($Profile) {
        $url="http://127.0.0.1:$LocalPort/_nexus/installed"
        Open-NexusPage $url -UseChrome
    } else { Open-NexusPage ("http://127.0.0.1:$LocalPort/") }
}
$sid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$scope="Local\RedimoNexusLan-$sid-$LocalPort"
$mutex=[Threading.Mutex]::new($false,$scope)
$open=[Threading.EventWaitHandle]::new($false,'AutoReset',"$scope-open")
$close=[Threading.EventWaitHandle]::new($false,'AutoReset',"$scope-close")
$profileEvent=$null
if ($Profile) {
    $hasher=[Security.Cryptography.SHA256]::Create()
    try { $profileTag=[BitConverter]::ToString($hasher.ComputeHash([Text.Encoding]::ASCII.GetBytes($Profile.ToLowerInvariant()))).Replace('-','') }
    finally { $hasher.Dispose() }
    $profileEventName="$scope-profile-$profileTag"
}
$owned=$false
$relay=$null
try {
    try { $owned=$mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $owned=$true }
    if (!$owned) {
        if ($Disconnect) { [void]$close.Set() }
        elseif ($Profile) {
            # Only a relay already configured for this exact profile owns this event.
            try { $profileEvent=[Threading.EventWaitHandle]::OpenExisting($profileEventName) }
            catch [Threading.WaitHandleCannotBeOpenedException] {
                throw 'Aktívny spúšťač na tomto porte nemá rovnaký overený profil. Ponechaj ho otvorený a pre nové pripojenie zvoľ iný lokálny port.'
            }
            [void]$profileEvent.Set()
        } else { [void]$open.Set() }
        return
    }
    if ($Disconnect) { return }
    if (!$Profile) { Add-Type -Path (Join-Path $PSScriptRoot 'LanBrowserRelay.cs') }
    $relay=[NexusLanRelay]::new($PSScriptRoot,$LocalPort,$Profile)
    $events=@($open,$close)
    if ($Profile) {
        $profileEvent=[Threading.EventWaitHandle]::new($false,'AutoReset',$profileEventName)
        $events += $profileEvent
    }
    $relay.Start()
    Open-LocalConsole
    while ($relay.Running) {
        $event=[Threading.WaitHandle]::WaitAny($events,1000)
        if ($event -eq 2) { Open-LocalConsole }
        if ($event -eq 1) { break }
        if ($event -eq 0) { Open-NexusPage ($relay.Origin+'/') }
    }
} finally {
    if ($relay) { $relay.Dispose() }
    if ($profileEvent) { $profileEvent.Dispose() }
    if ($owned) { $mutex.ReleaseMutex() }
    $close.Dispose(); $open.Dispose(); $mutex.Dispose()
}
