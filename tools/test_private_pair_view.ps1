# SPDX-License-Identifier: AGPL-3.0-only
param([switch]$IsolatedChild)
$ErrorActionPreference='Stop'
if (!$IsolatedChild) {
    $fixture=[IO.File]::ReadAllText((Join-Path $PSScriptRoot 'test-install-gui.ps1'))
    $cs=[regex]::Match($fixture,'(?s)Add-Type @"\r?\n(.*?)\r?\n"@').Groups[1].Value
    Add-Type -TypeDefinition $cs
    $desktopName='nexus-viewer-'+[guid]::NewGuid().ToString('N')
    $desktop=[InstallerTestDesktop]::CreateDesktop($desktopName,0,0,0,0x1ff,0)
    if ($desktop -eq [IntPtr]::Zero) {throw 'Private desktop required'}
    $env:NEXUS_VIEW_TEST_REPORT_PATH=Join-Path $env:TEMP ($desktopName+'.txt')
    try {$status=[InstallerTestDesktop]::Run($desktopName,(Join-Path $PSHOME 'powershell.exe'),$PSCommandPath)}
    finally {[void][InstallerTestDesktop]::CloseDesktop($desktop)}
    if (Test-Path -LiteralPath $env:NEXUS_VIEW_TEST_REPORT_PATH) {
        Get-Content -LiteralPath $env:NEXUS_VIEW_TEST_REPORT_PATH
        Remove-Item -LiteralPath $env:NEXUS_VIEW_TEST_REPORT_PATH
    }
    if ($status -ne 0) {throw "Private viewer scenario failed ($status)"}
    'PASS private desktop: exact synthetic code displayed once, invalid source/exit refused'
    return
}
Add-Type -ReferencedAssemblies System.Windows.Forms,System.Drawing -Path (Join-Path $PSScriptRoot '../foundation/NexusPrivatePairCode.cs')
. (Join-Path $PSScriptRoot '../foundation/RedimoStudioWindow.ps1')
$shell=[Action[Windows.Forms.Form,Windows.Forms.TableLayoutPanel]]{param($form,$content)
    Set-RedimoStudioWindow $form $content
}
$tmp=Join-Path $env:TEMP ('nexus-viewer-test-'+[guid]::NewGuid().ToString('N')+'.ps1')
try {
    [IO.File]::WriteAllText($tmp,@'
param([string]$Mode)
[Console]::OutputEncoding=New-Object Text.UTF8Encoding($false)
$prefix='Nexus · Do poľa Jednorazový párovací kód v prehliadači zadajte (platí 5 minút): '
if ($Mode -eq 'noise') {[Console]::WriteLine('untrusted')}
[Console]::WriteLine($prefix+('A'*26))
if ($Mode -eq 'error') {exit 1}
'@,(New-Object Text.UTF8Encoding($true)))
    foreach ($mode in @('noise','error','success')) {
        $start=New-Object Diagnostics.ProcessStartInfo
        $start.FileName=Join-Path $PSHOME 'powershell.exe'
        $start.Arguments='-NoProfile -File "'+$tmp+'" '+$mode
        $start.UseShellExecute=$false
        $start.CreateNoWindow=$true
        $start.RedirectStandardOutput=$true
        $child=[Diagnostics.Process]::Start($start)
        $script:opened=0
        $timer=New-Object Windows.Forms.Timer
        $timer.Interval=40
        $timer.Add_Tick({
            foreach ($window in @([Windows.Forms.Application]::OpenForms)) {
                if ($window.Text -ne 'Nexus · Osobné párovanie') {continue}
                $timer.Stop()
                $script:opened++
                try {
                    $viewport=$window.Controls.Find('RedimoStudioViewport',$true)[0]
                    $view=$window.Controls.Find('NexusPrivateCode',$true)[0]
                    $base=$window.Font
                    foreach ($scale in @(1.5,2.0)) {
                        $window.Font=New-Object Drawing.Font($base.FontFamily,([single]($base.SizeInPoints*$scale)))
                        $window.ClientSize=[Drawing.Size]::new(300,225)
                        $window.PerformLayout()
                        [Windows.Forms.Application]::DoEvents()
                        $cell=$view.GetType().GetProperty('Cell',[Reflection.BindingFlags]'Instance,NonPublic').GetValue($view,$null)
                        $perLine=[Math]::Max(1,[Math]::Floor($view.ClientSize.Width/$cell.Width))
                        $rows=[int][Math]::Ceiling(26/$perLine)
                        $measured="scale $scale width $($viewport.ClientSize.Width) code $($view.Width)x$($view.Height) cell $($cell.Width)x$($cell.Height) rows $rows vertical $($viewport.VerticalScroll.Visible)"
                        Add-Content -LiteralPath $env:NEXUS_VIEW_TEST_REPORT_PATH $measured
                        if ($window.Icon -eq $null -or $window.Controls.Find('RedimoStudioTitle',$true).Count -ne 1 -or
                            $view.Width -gt $viewport.ClientSize.Width -or $view.ClientSize.Height -lt $rows*$cell.Height -or
                            $viewport.HorizontalScroll.Visible -or $rows -lt 2) {throw 'Clipped'}
                    }
                    $down=$view.GetType().GetMethod('OnKeyDown',[Reflection.BindingFlags]'Instance,NonPublic')
                    $down.Invoke($view,@([Windows.Forms.KeyEventArgs]::new([Windows.Forms.Keys]::End)))
                    $last=$viewport.PointToClient($view.PointToScreen([Drawing.Point]::new(0,$rows*$cell.Height-1))).Y
                    if ($last -lt 0 -or $last -ge $viewport.ClientSize.Height) {throw "Final row y=$last viewport=$($viewport.ClientSize.Height) scroll=$($viewport.AutoScrollPosition.Y)"}
                    $method=[Windows.Forms.Form].GetMethod('ProcessDialogKey',[Reflection.BindingFlags]'Instance,NonPublic')
                    if (!$method.Invoke($window,@([Windows.Forms.Keys]::Escape))) {throw 'Escape was not handled'}
                } catch {Add-Content -LiteralPath $env:NEXUS_VIEW_TEST_REPORT_PATH ('FAIL '+$_.Exception.Message);$script:opened=-99;$window.Close()}
                break
            }
        })
        try {
            $timer.Start()
            $shown=[NexusPrivatePairCode]::Display($child,$shell)
            if ($mode -eq 'success' -and (!$shown -or $script:opened -ne 1)) {exit 7}
            if ($mode -ne 'success' -and ($shown -or $script:opened -ne 0)) {exit 8}
        } finally {$timer.Stop();$timer.Dispose();$child.Dispose()}
    }
} finally {if (Test-Path -LiteralPath $tmp) {Remove-Item -LiteralPath $tmp}}
