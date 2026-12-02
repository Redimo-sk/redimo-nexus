# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
. (Join-Path $PSScriptRoot 'RedimoStudioWindow.ps1')
[Windows.Forms.Application]::EnableVisualStyles()

$form = [Windows.Forms.Form]::new()
$form.Text = 'Overenie obrazu Ubuntu Server'
$body = [Windows.Forms.TableLayoutPanel]::new()
$body.ColumnCount = 1
$body.Padding = [Windows.Forms.Padding]::new(16, 8, 16, 16)
$hint = [Windows.Forms.Label]::new()
$hint.AutoSize = $true
$hint.MaximumSize = [Drawing.Size]::new(430,0)
$hint.Text = 'Vyber stiahnutý obraz Ubuntu Server 24.04 LTS pre procesor Intel alebo AMD. Kontrola prebehne na tomto počítači.'
$body.Controls.Add($hint,0,0)
$pick = [Windows.Forms.Button]::new()
$pick.Name = 'ChooseIso'
$pick.Text = '&Vybrať súbor ISO…'
$pick.AutoSize = $true
$body.Controls.Add($pick,0,1)
$file = [Windows.Forms.Label]::new()
$file.AutoSize = $true
$file.UseMnemonic = $false
$file.MaximumSize = [Drawing.Size]::new(430,0)
$body.Controls.Add($file,0,2)
$progress = [Windows.Forms.ProgressBar]::new()
$progress.Dock = 'Fill'
$progress.AccessibleName = 'Priebeh overovania'
$body.Controls.Add($progress,0,3)
$status = [Windows.Forms.Label]::new()
$status.Name = 'VerificationResult'
$status.AutoSize = $true
$status.MinimumSize = [Drawing.Size]::new(0,68)
$status.MaximumSize = [Drawing.Size]::new(430,0)
$status.Text = 'Čakám na výber súboru.'
$body.Controls.Add($status,0,4)
Set-RedimoStudioWindow $form $body
$form.AcceptButton = $pick
$job = @{Worker=$null; Pending=$null; Progress=$null}
$timer = [Windows.Forms.Timer]::new()
$timer.Interval = 120
$hashFile = {
    param([string]$Path, [string]$Expected, $State)
    $ErrorActionPreference = 'Stop'
    $stream = [IO.File]::Open($Path,'Open','Read','Read')
    try {
        $size = $stream.Length
        $sha = [Security.Cryptography.SHA256]::Create()
        try {
            $buffer = [byte[]]::new(1MB)
            while (($read = $stream.Read($buffer,0,$buffer.Length)) -gt 0) {
                if ($State.Cancel) { return }
                [void]$sha.TransformBlock($buffer,0,$read,$buffer,0)
                $State.Percent = [int]([Math]::Floor(100.0*$stream.Position/$size))
            }
            [void]$sha.TransformFinalBlock([byte[]]::new(0),0,0)
            [BitConverter]::ToString($sha.Hash).Replace('-','') -ieq $Expected
        } finally { $sha.Dispose() }
    } finally { $stream.Dispose() }
}

try {
    $list = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $PSScriptRoot 'ubuntu-server-iso.json') | ConvertFrom-Json
    if ($list.signer -cne '843938DF228D22F7B3742BC0D94AA3F0EFE21092' -or
        $list.source -cne 'https://releases.ubuntu.com/24.04/SHA256SUMS' -or !$list.images) {
        throw 'catalogue'
    }
} catch {
    $pick.Enabled = $false
    $status.Text = 'Zoznam odtlačkov sa nepodarilo načítať. Rozbaľ overené vydanie Nexusu znova alebo postupuj podľa ručnej kontroly v kapitole 1 návodu START.'
}
$pick.Add_Click({
    $dialog = [Windows.Forms.OpenFileDialog]::new()
    $dialog.Title = 'Vyber obraz Ubuntu Server'
    $dialog.Filter = 'Obraz ISO (*.iso)|*.iso'
    $dialog.RestoreDirectory = $true
    try {
        if ($dialog.ShowDialog($form) -ne 'OK') { return }
        $path = $dialog.FileName
    } finally { $dialog.Dispose() }
    $name = [IO.Path]::GetFileName($path)
    $file.Text = $name
    $progress.Value = 0
    $match = @($list.images.PSObject.Properties | Where-Object { $_.Name -ceq $name })
    if ($name -cnotmatch '^ubuntu-24[.]04(?:[.][0-9]+)*-live-server-amd64[.]iso$' -or
        $match.Count -ne 1 -or $match[0].Value -cnotmatch '^[a-f0-9]{64}$') {
        $status.Text = 'Súbor sa pod týmto názvom v zozname vydania nenachádza. Pri novšom obraze použi ručnú kontrolu v kapitole 1 návodu START.'
        return
    }
    try {
        $job.Progress = [hashtable]::Synchronized(@{Cancel=$false; Percent=0})
        $job.Worker = [PowerShell]::Create()
        [void]$job.Worker.AddScript($hashFile.ToString()).AddArgument($path).AddArgument($match[0].Value).AddArgument($job.Progress)
        $job.Pending = $job.Worker.BeginInvoke()
        $pick.Enabled = $false
        $status.Text = 'Overujem obsah súboru…'
        $timer.Start()
    } catch {
        if ($job.Worker) { $job.Worker.Dispose(); $job.Worker=$null }
        $pick.Enabled = $true
        $status.Text = 'Overenie sa nepodarilo spustiť. Skús súbor vybrať znova.'
    }
})
$timer.Add_Tick({
    $progress.Value = $job.Progress.Percent
    if (!$job.Pending.IsCompleted) { return }
    $timer.Stop()
    try {
        $result = @($job.Worker.EndInvoke($job.Pending))
        if ($job.Worker.HadErrors -or $result.Count -ne 1 -or $result[0] -isnot [bool]) { throw 'read' }
        $progress.Value = 100
        if ($result[0]) { $status.Text = 'Obraz je overený. Môžeš ho pripojiť k virtuálnemu stroju alebo použiť na vytvorenie inštalačného USB.' }
        else { $status.Text = 'Obsah súboru nesúhlasí s odtlačkom Ubuntu. Tento obraz nepouži. Stiahni ho znova z oficiálnej stránky.' }
    } catch {
        $status.Text = 'Súbor sa nepodarilo prečítať. Skontroluj, či sa sťahovanie dokončilo, a skús to znova.'
    } finally {
        $job.Worker.Dispose()
        $job.Worker = $null
        $pick.Enabled = $true
        [void]$pick.Focus()
    }
})
try { [void]$form.ShowDialog() }
finally {
    $timer.Dispose()
    if ($job.Worker) { $job.Progress.Cancel = $true; $job.Worker.Dispose() }
    $form.Dispose()
}
