# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
function Get-NexusCardMark([string]$Card) {
    if ($Card -cnotmatch '\ANEXUS-CARD/1 ([a-f0-9]{8})-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12} [a-f0-9]{52}([a-f0-9]{12})\z') {
        return
    }
    return $Matches[1]+' / '+$Matches[2]
}
function Show-NexusCardApproval($ParentWindow,$Installed) {
    . (Join-Path $PSScriptRoot 'RedimoStudioWindow.ps1')
    $dialog=[Windows.Forms.Form]::new()
    $dialog.Text='Schváliť prvú kartu';$dialog.MinimizeBox=$false
    $layout=[Windows.Forms.TableLayoutPanel]::new()
    $layout.Padding=14;$layout.ColumnCount=1
    $info=[Windows.Forms.Label]::new();$info.AutoSize=$true;$info.MaximumSize=[Drawing.Size]::new(495,0)
    $info.Text='Na správnej karte stlač Skopírovať verejný údaj tejto karty. Sem ho vlož cez Ctrl+V a porovnaj značku s kartou.'
    $layout.Controls.Add($info,0,0)
    $entry=[Windows.Forms.TextBox]::new();$entry.Width=490;$entry.MaxLength=160
    $entry.AccessibleName='Verejný údaj vybranej karty';$layout.Controls.Add($entry,0,1)
    $mark=[Windows.Forms.Label]::new();$mark.AutoSize=$true;$layout.Controls.Add($mark,0,2)
    $send=[Windows.Forms.Button]::new();$send.Text='Značka sa zhoduje – schváliť';$send.AutoSize=$true;$send.Enabled=$false
    $layout.Controls.Add($send,0,3)
    $status=[Windows.Forms.Label]::new();$status.AutoSize=$true;$status.MaximumSize=[Drawing.Size]::new(495,0)
    $status.Text='Server: '+$Installed.Server+'   ·   Správca: '+$Installed.Admin+'   ·   Vlastník: '+$Installed.Owner
    $layout.Controls.Add($status,0,4)
    Set-RedimoStudioWindow $dialog $layout
    $dialog.StartPosition='CenterParent'
    $dialog.ActiveControl=$entry
    $state=@{Worker=$null;Pending=$null;Done=$false}
    $timer=[Windows.Forms.Timer]::new();$timer.Interval=180
    $entry.Add_TextChanged({
        $value=Get-NexusCardMark $entry.Text
        $mark.Text=if ($value) {'Značka karty: '+$value} else {'Vlož celý verejný údaj priamo z požadovanej karty.'}
        $send.Enabled=[bool]$value -and !$state.Worker -and !$state.Done
    })
    $send.Add_Click({
        if ($state.Worker -or $state.Done -or !(Get-NexusCardMark $entry.Text)) {return}
        $entry.Enabled=$false;$send.Enabled=$false
        $worker=[PowerShell]::Create()
        try {
            [void]$worker.AddCommand((Join-Path $PSScriptRoot 'Install-NexusSsh.ps1'))
            if ($Installed.Personal) {
                [void]$worker.AddParameter('Personal',$true)
                [void]$worker.AddParameter('Graphical',$true)
            }
            foreach ($key in 'Archive','Sha256','Server','Admin','Owner') { [void]$worker.AddParameter($key,$Installed[$key]) }
            if ($Installed.HostFingerprint) { [void]$worker.AddParameter('HostFingerprint',$Installed.HostFingerprint) }
            [void]$worker.AddParameter('ApproveCard',$entry.Text)
            $state.Pending=$worker.BeginInvoke();$state.Worker=$worker
            $status.Text='Server overuje žiadosť a odtlačok tejto karty.'
        } catch {
            $worker.Dispose();$entry.Enabled=$true;$send.Enabled=$true
            $status.Text='Overenie sa nepodarilo spustiť.'
        }
    })
    $timer.Add_Tick({
        if (!$state.Worker -or !$state.Pending.IsCompleted) {return}
        try {
            $result=@($state.Worker.EndInvoke($state.Pending))
            if ($result.Count -ne 1 -or $result[0] -cne 'exact-card-approved') {throw 'Approval not confirmed'}
            $state.Done=$true
            $status.Text='Server potvrdil túto kartu. Vráť sa do nej a rozhodni o osobnom súhlase.'
        } catch {
            $status.Text='Schválenie sa nepotvrdilo. Over oprávnenie správcu, správny server, platnosť a značku karty. Osobný kód zostáva dostupný.'
            $entry.Enabled=$true;$send.Enabled=$true
        } finally {
            $state.Worker.Dispose();$state.Worker=$null;$state.Pending=$null
        }
    })
    $dialog.Add_FormClosing({param($source,$eventArgs) if ($state.Worker) {$eventArgs.Cancel=$true}})
    $dialog.KeyPreview=$true
    $dialog.Add_KeyDown({param($source,$eventArgs)
        if ($eventArgs.KeyCode -eq 'Escape') {
            $eventArgs.SuppressKeyPress=$true
            $source.Close()
        }
    })
    $timer.Start()
    try {[void]$dialog.ShowDialog($ParentWindow)} finally {$timer.Dispose();$dialog.Dispose()}
}
