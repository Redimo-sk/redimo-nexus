# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
$ErrorActionPreference='Stop'
function Start-NexusInstallation($Values) {
    if (!$Values.Confirmed -or $Values.Sha256 -notmatch '^[a-fA-F0-9]{64}$') {
        throw 'Potvrď odtlačok SHA-256 z dôveryhodného oznámenia vydania.'
    }
    if ($Values.Server -notmatch '^[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}$' -or
        $Values.Admin -cnotmatch '^[a-z_][a-z0-9_-]{0,30}$' -or
        $Values.Owner -cnotmatch '^[a-z_][a-z0-9_-]{0,30}$' -or $Values.Owner -eq 'root') {
        throw 'Skontroluj adresu servera a názvy účtov Ubuntu. Vlastníkom musí byť osobný účet.'
    }
    if ([IO.Path]::GetExtension($Values.Archive) -ine '.zip' -or ![IO.File]::Exists($Values.Archive)) {
        throw 'Vyber súbor ZIP s vydaním Redimo Nexus.'
    }
    if ($Values.HostFingerprint -and $Values.HostFingerprint -cnotmatch '^SHA256:[A-Za-z0-9+/]{43}$') {
        throw 'Skopíruj celý odtlačok SSH zo serverovej konzoly vrátane predpony SHA256:.'
    }
    $worker=[PowerShell]::Create()
    try {
        $entry=if ($Values.Personal) {'Start-NexusPersonalConsole.ps1'} else {'Install-NexusSsh.ps1'}
        [void]$worker.AddCommand((Join-Path $PSScriptRoot $entry))
        foreach ($key in 'Archive','Sha256','Server','Admin','Owner') { [void]$worker.AddParameter($key,$Values[$key]) }
        if ($Values.HostFingerprint) {[void]$worker.AddParameter('HostFingerprint',$Values.HostFingerprint)}
        [void]$worker.AddParameter('NoBrowser',$true)
        return @{ Worker=$worker; Pending=$worker.BeginInvoke() }
    } catch { $worker.Dispose(); throw }
}
function Complete-NexusInstallation($Job) {
    try {
        $answers=@($Job.Worker.EndInvoke($Job.Pending))
        if ($answers.Count -ne 1 -or $answers[0] -cnotmatch '^https://[a-z0-9][a-z0-9.-]{0,252}:8443/(#sha256=[0-9a-f]{64})?$') {
            throw 'Invalid installer receipt'
        }
        return [string]$answers[0]
    } catch {
        $failure=$_.Exception.ToString()+[string]$Job.Worker.InvocationStateInfo.Reason+($Job.Worker.Streams.Error | Out-String)
        switch -Regex ($failure) {
            'SSH_PERSONAL_AUTH' {throw 'SSH nepotvrdilo osobný účet. Over meno, povolené prihlasovanie heslom a odtlačok servera.'}
            'SSH_PERSONAL_CONSOLE|SSH_PERSONAL_CLOSED' {throw 'Osobný terminál sa zatvoril. Pred opakovaním over stav inštalácie na Ubuntu.'}
            'SSH_PERSONAL_OWNER' {throw 'Pri osobnej inštalácii sa prihlás vlastným používateľským účtom Ubuntu s právom sudo.'}
            'SSH_PERSONAL_UPLOAD' {throw 'Prenos balíka cez SFTP zlyhal. Over prihlásenie a službu SFTP na Ubuntu.'}
            'SSH_PERSONAL_INSTALL|SSH_PERSONAL_SUDO' {throw 'Ubuntu nepotvrdilo úspech kroku sudo. Over oprávnenie svojho účtu a stav inštalácie na serveri.'}
            'SSH_PERSONAL_RECEIPT' {throw 'Potvrdenie adresy Nexusu sa nepodarilo prevziať. Pred opakovaním over stav inštalácie na Ubuntu.'}
            'SSH_PERSONAL_CHECKSUM' {throw 'Odtlačok balíka ZIP nesúhlasí s vydaním.'}
            'SSH_CPU_UNSUPPORTED' {throw 'Server potrebuje CPU x86-64-v2. Vo vypnutej VM nastav podporovaný typ procesora s touto úrovňou alebo použi vhodný fyzický server a kontrolu zopakuj.'}
            'SSH_CPU_UNKNOWN' {throw 'Na Ubuntu sa cez SSH nepodarilo overiť procesor. Skontroluj dostupnosť Pythonu 3 a spojenie so serverom.'}
            'SSH_PIN_FORMAT' {throw 'Skopíruj celý odtlačok SSH zo serverovej konzoly vrátane predpony SHA256:.'}
            'SSH_PIN_CONFLICT' {throw 'Uložený kľúč tohto servera je odlišný. Over zmenu so správcom servera.'}
            'SSH_PIN_MISMATCH' {throw 'Odtlačok SSH servera nesúhlasí. Over cieľ, port a odtlačok na dôveryhodnej konzole Ubuntu.'}
            'SSH_PIN_NO_RESPONSE' {throw 'Server neposkytol verejný SSH kľúč. Skontroluj adresu, port a dostupnosť služby SSH.'}
            'SSH_PIN_STORE|SSH_PIN_PROFILE' {throw 'Známe kľúče alebo nastavenia profilu SSH sa nepodarilo bezpečne skontrolovať.'}
            'RFC 1918' {throw 'Zadaj súkromnú IPv4 adresu alebo SSH alias smerujúci na takú adresu.'}
            'checksum mismatch' {throw 'Odtlačok súboru ZIP nesúhlasí s vydaním. Skontroluj súbor a jeho odtlačok.'}
            'Permission denied\s*\(publickey|No supported authentication methods available' {throw 'Ubuntu neprijalo SSH kľúč tohto správcu. Pri osobnej inštalácii môžeš použiť vlastné meno a heslo, ak ich server povoľuje. Pri správcovskej inštalácii over pridelený kľúč.'}
            'authentication or host verification|approved SSH profile' {throw 'SSH nepotvrdilo server alebo správcu. Over odtlačok hostiteľa a prístup vlastným schváleným SSH kľúčom.'}
            'sudo -n' {throw 'Správca potrebuje v Ubuntu oprávnenie na inštaláciu cez sudo bez hesla.'}
            'OpenSSH Client' {throw 'Na notebooku treba nainštalovať súčasť Windows Klient OpenSSH.'}
            default {throw 'Inštaláciu sa nepodarilo overiť. Pred opakovaním skontroluj stav na konzole Ubuntu.'}
        }
    } finally { $Job.Worker.Dispose() }
}
function Open-NexusInstalled([string]$PublicProfile) {
    if ($PublicProfile -cmatch '^https://[0-9.]+:8443/#sha256=[0-9a-f]{64}$') {
        $exe=Join-Path $env:SystemRoot 'System32/WindowsPowerShell/v1.0/powershell.exe'
        $relay=Join-Path $PSScriptRoot 'Open-NexusLan.ps1'
        $process=Start-Process $exe -WindowStyle Hidden -ArgumentList ('-NoProfile -STA -File "'+$relay+'" -Profile "'+$PublicProfile+'"') -PassThru
        return $process
    }
    if ($PublicProfile -cnotmatch '^https://[a-z0-9][a-z0-9.-]{0,252}:8443/$') { throw 'Invalid profile' }
    . (Join-Path $PSScriptRoot 'Open-NexusBrowser.ps1')
    Open-NexusPage $PublicProfile
}
function Show-NexusInstaller {
    Add-Type -AssemblyName System.Windows.Forms,System.Drawing
    . (Join-Path $PSScriptRoot 'RedimoStudioWindow.ps1')
    [Windows.Forms.Application]::EnableVisualStyles()
    $form=[Windows.Forms.Form]::new()
    $form.Text='Inštalácia Redimo Nexus'
    $form.AutoScaleMode='Font'
    $form.AutoSize=$true
    $form.AutoSizeMode='GrowAndShrink'
    $form.MaximizeBox=$false
    $form.StartPosition='CenterScreen'
    $layout=[Windows.Forms.TableLayoutPanel]::new()
    $layout.AutoSize=$true
    $layout.Padding=16
    $layout.ColumnCount=3
    $state=@{Job=$null; Profile=$null; Browser=$null}
    $fields=@{}
    $labels=[ordered]@{Archive='Súbor vydania ZIP';Sha256='SHA-256 z oznámenia vydania';Server='Súkromná IPv4 alebo alias SSH';HostFingerprint='Odtlačok SSH z konzoly Ubuntu (voliteľný)';Admin='Správca SSH v Ubuntu';Owner='Osobný vlastník v Ubuntu'}
    $row=0
    foreach ($key in $labels.Keys) {
        $label=[Windows.Forms.Label]::new()
        $label.Text=$labels[$key]; $label.AutoSize=$true; $label.Anchor='Left'
        $layout.Controls.Add($label,0,$row)
        $field=[Windows.Forms.TextBox]::new()
        $field.Name=$key; $field.Width=330; $field.AccessibleName=$label.Text
        $layout.Controls.Add($field,1,$row)
        $fields[$key]=$field
        $row++
    }
    $browse=[Windows.Forms.Button]::new(); $browse.Text='Vybrať…'; $browse.AutoSize=$true
    $layout.Controls.Add($browse,2,0)
    $browse.Add_Click({
        $dialog=[Windows.Forms.OpenFileDialog]::new()
        $dialog.Filter='Vydanie Nexus (*.zip)|*.zip'
        try { if ($dialog.ShowDialog($form) -eq 'OK') { $fields.Archive.Text=$dialog.FileName } }
        finally { $dialog.Dispose() }
    })
    $help=[Windows.Forms.LinkLabel]::new()
    $help.Text='Kde nájdem údaje Ubuntu?';$help.AutoSize=$true;$help.Anchor='Left'
    $layout.Controls.Add($help,2,3)
    $help.Add_LinkClicked({
        try {
            $guide=[Uri]::new((Get-Item -LiteralPath (Join-Path $PSScriptRoot 'START.html')).FullName)
            . (Join-Path $PSScriptRoot 'Open-NexusBrowser.ps1')
            Open-NexusPage ($guide.AbsoluteUri+'#kde-v-ubuntu-najdem-meno-adresu-a-odtlacok')
        } catch { $status.Text='V rozbalenom priečinku otvor START.html a vyhľadaj časť Kde v Ubuntu nájdem meno, adresu a odtlačok.' }
    })
    $confirm=[Windows.Forms.CheckBox]::new()
    $confirm.Name='VerifyArchive'; $confirm.Text='Potvrdzujem SHA-256 získaný z dôveryhodného zdroja vydania.'
    $confirm.AutoSize=$true; $layout.Controls.Add($confirm,0,($row+1)); $layout.SetColumnSpan($confirm,3)
    $personal=[Windows.Forms.CheckBox]::new()
    $personal.Name='PersonalMode'; $personal.Text='Osobná inštalácia cez SSH heslo a sudo v samostatnom termináli'
    $personal.AutoSize=$true
    $layout.Controls.Add($personal,0,$row); $layout.SetColumnSpan($personal,3)
    $personal.Add_CheckedChanged({
        $fields.Owner.Enabled=!$personal.Checked
        if ($personal.Checked) {
            $state.PreviousOwner=$fields.Owner.Text
            $fields.Owner.Text=$fields.Admin.Text
            $status.Text='Bežný priebeh má štyri prihlásenia cez OpenSSH a jedno potvrdenie sudo. Heslo zadávaj v termináli až pri výzve.'
        } else {
            $fields.Owner.Text=[string]$state.PreviousOwner
            $status.Text='Použi svoj schválený prístup SSH. Osobné párovanie po inštalácii potvrdí vlastník.'
        }
    })
    $fields.Admin.Add_TextChanged({if ($personal.Checked) {$fields.Owner.Text=$fields.Admin.Text}})
    $status=[Windows.Forms.Label]::new()
    $status.Name='InstallStatus'; $status.AutoSize=$true; $status.MaximumSize=[Drawing.Size]::new(560,0)
    $status.Text='Použi svoj schválený prístup SSH. Osobné párovanie po inštalácii potvrdí vlastník.'
    $personal.Checked=$true
    $layout.Controls.Add($status,0,($row+2)); $layout.SetColumnSpan($status,3)
    $action=[Windows.Forms.Button]::new(); $action.Name='InstallAction'; $action.AutoSize=$true; $action.Text='Nainštalovať'
    $layout.Controls.Add($action,0,($row+3)); $layout.SetColumnSpan($action,3)
    $card=[Windows.Forms.Button]::new();$card.Name='ApproveCard'; $card.AutoSize=$true;$card.Text='Schváliť prvú kartu…';$card.Visible=$false
    $layout.Controls.Add($card,0,($row+4));$layout.SetColumnSpan($card,3)
    $card.Add_Click({
        if (!$state.Profile -or !$state.Installed) { return }
        . (Join-Path $PSScriptRoot 'Confirm-NexusCard.ps1')
        Show-NexusCardApproval $form $state.Installed
    })
    Set-RedimoStudioWindow $form $layout
    $timer=[Windows.Forms.Timer]::new(); $timer.Interval=200
    $openBrowser={
        try {
            if ($state.Browser) {$state.Browser.Dispose(); $state.Browser=$null}
            $state.Browser=Open-NexusInstalled $state.Profile
            $status.Text='Nexus je nainštalovaný. Otvára sa pripojenie pre vlastníka.'
        } catch { $status.Text='Nexus je nainštalovaný. Otvorenie prehliadača sa nepodarilo. Skontroluj spúšťač spojenia.' }
    }
    $action.Add_Click({
        if ($state.Job) {return}
        if ($state.Profile) { & $openBrowser; return }
        $values=@{Confirmed=$confirm.Checked;Personal=$personal.Checked}
        foreach ($key in $fields.Keys) { $values[$key]=$fields[$key].Text.Trim() }
        if ($personal.Checked) {$values.Owner=$values.Admin}
        try {
            $state.Job=Start-NexusInstallation $values
            $state.Installed=$values.Clone()
            foreach ($control in @($fields.Values)+@($confirm,$personal,$action,$browse)) {$control.Enabled=$false}
            $status.Text='Prebieha overenie a inštalácia cez SSH. Môže to trvať niekoľko minút.'
        } catch { $status.Text=$_.Exception.Message }
    })
    $timer.Add_Tick({
        if ($state.Job -and $state.Job.Pending.IsCompleted) {
            try {
                $state.Profile=Complete-NexusInstallation $state.Job
                $action.Text='Otvoriť Nexus';$card.Visible=$true
                & $openBrowser
            } catch {
                $status.Text=$_.Exception.Message
                foreach ($control in @($fields.Values)+@($confirm,$personal,$browse)) {$control.Enabled=$true}
                $fields.Owner.Enabled=!$personal.Checked
            } finally { $state.Job=$null; $action.Enabled=$true }
        }
        if ($state.Browser -and $state.Browser.HasExited) {
            if ($state.Browser.ExitCode -ne 0) { $status.Text='Nexus je nainštalovaný. Spúšťač spojenia hlási chybu. Skontroluj, či lokálny port používa iná inštalácia.' }
            $state.Browser.Dispose(); $state.Browser=$null
        }
    })
    $form.Add_FormClosing({param($source,$eventArgs) if ($state.Job) {$eventArgs.Cancel=$true}})
    $timer.Start()
    try { [void]$form.ShowDialog() }
    finally { $timer.Dispose(); $form.Dispose(); if ($state.Browser) {$state.Browser.Dispose()} }
}
if ($MyInvocation.InvocationName -ne '.') {
    $sid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $mutex=[Threading.Mutex]::new($false,"Local\RedimoNexusInstall-$sid")
    $owned=$false
    try {
        try {$owned=$mutex.WaitOne(0)} catch [Threading.AbandonedMutexException] {$owned=$true}
        if ($owned) {Show-NexusInstaller}
    } finally {if ($owned) {$mutex.ReleaseMutex()}; $mutex.Dispose()}
}
