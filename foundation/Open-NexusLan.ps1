# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
param([ValidateRange(1024,65535)][int]$LocalPort=49678, [switch]$Disconnect, [string]$Profile)
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'Open-NexusBrowser.ps1')
function Send-NexusRelayEvent([string]$Name) {
    try { $event=[Threading.EventWaitHandle]::OpenExisting($Name) }
    catch [Threading.WaitHandleCannotBeOpenedException] { return $false }
    try { return $event.Set() } finally { $event.Dispose() }
}

function Get-NexusRelayPorts([int]$Preferred,[string]$ProfileTag,[bool]$Automatic) {
    $Preferred
    if ($Automatic) {
        # The same public profile can find its own running relay after a second launch.
        $offset=[Convert]::ToInt32($ProfileTag.Substring(0,4),16)
        foreach ($index in 0..7) {
            $candidate=49152+(($offset+7919*$index)%16384)
            if ($candidate -ne $Preferred) { $candidate }
        }
    }
}

function Open-NexusRelay([int]$Preferred,[string]$PublicProfile,[bool]$Automatic,[bool]$StopRelay) {
    Add-Type -Path (Join-Path $PSScriptRoot 'LanBrowserRelay.cs')
    $tag=''
    if ($PublicProfile) {
        if ($StopRelay -or ![NexusLanRelay]::ValidPublicProfile($PublicProfile)) {
            throw 'Spojovací údaj musí obsahovať HTTPS adresu súkromnej siete a odtlačok servera.'
        }
        $hasher=[Security.Cryptography.SHA256]::Create()
        try { $tag=[BitConverter]::ToString($hasher.ComputeHash([Text.Encoding]::ASCII.GetBytes($PublicProfile.ToLowerInvariant()))).Replace('-','') }
        finally { $hasher.Dispose() }
    }
    $sid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $prefix="Local\RedimoNexusLan-$sid"
    $ports=@(Get-NexusRelayPorts $Preferred $tag ($Automatic -and [bool]$tag))
    $selection=[Threading.Mutex]::new($false,"$prefix-select")
    $locked=$false
    $mutex=$null
    $relay=$null
    $signals=@()
    try {
        try { $locked=$selection.WaitOne(12000) } catch [Threading.AbandonedMutexException] { $locked=$true }
        if (!$locked) { throw 'Iné okno práve otvára Nexus. O chvíľu skús pripojenie znova.' }
        if ($StopRelay) { [void](Send-NexusRelayEvent "$prefix-$Preferred-close"); return }
        $action=if ($tag) {"profile-$tag"} else {'open'}
        foreach ($port in $ports) {
            if (Send-NexusRelayEvent "$prefix-$port-$action") { return }
        }
        foreach ($port in $ports) {
            $scope="$prefix-$port"
            $slot=[Threading.Mutex]::new($false,$scope)
            $reserved=$false
            try {
                try { $reserved=$slot.WaitOne(0) } catch [Threading.AbandonedMutexException] { $reserved=$true }
                if (!$reserved) { continue }
                try { $relay=[NexusLanRelay]::new($PSScriptRoot,$port,$PublicProfile) }
                catch {
                    $issue=$_.Exception.GetBaseException()
                    if ($Automatic -and $issue -is [Net.HttpListenerException] -and $issue.NativeErrorCode -in 32,183,10048) { continue }
                    throw
                }
                $mutex=$slot
                break
            } finally {
                if ($null -eq $mutex) {
                    if ($reserved) { $slot.ReleaseMutex() }
                    $slot.Dispose()
                }
            }
        }
        if (!$relay) { throw 'Tento lokálny port už patrí inému spojeniu. Pri ručnom spustení zvoľ pre nový Nexus iný port.' }
        $signals+= [Threading.EventWaitHandle]::new($false,'AutoReset',"$scope-open")
        $signals+= [Threading.EventWaitHandle]::new($false,'AutoReset',"$scope-close")
        if ($tag) { $signals+= [Threading.EventWaitHandle]::new($false,'AutoReset',"$scope-profile-$tag") }
        $relay.Start()
        $selection.ReleaseMutex()
        $locked=$false
        $target=if ($tag) { $relay.Origin+'/_nexus/installed' } else { $relay.Origin+'/' }
        Open-NexusPage $target
        while ($relay.Running) {
            $event=[Threading.WaitHandle]::WaitAny($signals,1000)
            if ($event -eq 1) { break }
            if ($event -eq 0) { Open-NexusPage ($relay.Origin+'/') }
            if ($event -eq 2) { Open-NexusPage $target }
        }
    } finally {
        if ($relay) { $relay.Dispose() }
        foreach ($signal in $signals) { $signal.Dispose() }
        if ($mutex) { $mutex.ReleaseMutex(); $mutex.Dispose() }
        if ($locked) { $selection.ReleaseMutex() }
        $selection.Dispose()
    }
}
if ($MyInvocation.InvocationName -ne '.') {
    Open-NexusRelay $LocalPort $Profile (!$PSBoundParameters.ContainsKey('LocalPort')) $Disconnect.IsPresent
}
