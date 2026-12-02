# SPDX-License-Identifier: AGPL-3.0-only
# Shared Windows Forms shell for locally installed Redimo applications.
function Enable-RedimoStudioFieldWrap($Viewport, $Table) {
    $fontSize = $Table.Font.SizeInPoints
    $normalWidth = $Table.PreferredSize.Width
    $cells = foreach ($control in $Table.Controls) {
        $position = $Table.GetCellPosition($control)
        [pscustomobject]@{Control=$control; Position=$position; Span=$Table.GetColumnSpan($control);
            MaxWidth=$control.MaximumSize.Width; Width=$control.Width}
    }
    $cells = @($cells | Sort-Object {$_.Position.Row}, {$_.Position.Column})
    $state = @{Compact=$false; Width=-1; Scale=0; Updating=$false}
    $reflow = {
        $width = $Viewport.ClientSize.Width
        $scale = $Table.Font.SizeInPoints / $fontSize
        if ($state.Updating -or $width -lt 1 -or ($state.Width -eq $width -and $state.Scale -eq $scale)) { return }
        $compact = $width -lt [Math]::Round($normalWidth * $scale)
        if (!$compact -and !$state.Compact) { return }
        $state.Updating = $true
        $Table.SuspendLayout()
        try {
            $row = 0
            foreach ($cell in $cells) {
                $c = $cell.Control
                $limit = [Math]::Max(1, $width - $Table.Padding.Horizontal - $c.Margin.Horizontal)
                $maxWidth = [int]($cell.MaxWidth * $scale)
                $fieldWidth = [int]($cell.Width * $scale)
                if ($compact) {
                    $Table.SetCellPosition($c, [Windows.Forms.TableLayoutPanelCellPosition]::new(0, $row))
                    $Table.SetColumnSpan($c, $Table.ColumnCount)
                    $maxWidth = $limit
                    $fieldWidth = [Math]::Min($fieldWidth, $limit)
                } else {
                    $Table.SetCellPosition($c, $cell.Position)
                    $Table.SetColumnSpan($c, $cell.Span)
                }
                if ($c -is [Windows.Forms.TextBoxBase]) {
                    $c.Width = $fieldWidth
                } else {
                    $c.MaximumSize = [Drawing.Size]::new($maxWidth, 0)
                }
                $row++
            }
            $state.Compact = $compact
            $state.Width = $width
            $state.Scale = $scale
        } finally {
            $Table.ResumeLayout($true)
            $state.Updating = $false
        }
    }.GetNewClosure()
    $Viewport.Add_ClientSizeChanged($reflow)
    $Table.Add_FontChanged($reflow)
    & $reflow
}

function Set-RedimoStudioWindow($Form, $Content) {
    $Form.SuspendLayout()
    $Form.AutoSize = $false
    $Form.AutoScaleMode = 'Font'
    $Form.Font = [Drawing.SystemFonts]::MessageBoxFont
    $Form.StartPosition = 'CenterScreen'
    $Form.BackColor = [Drawing.SystemColors]::Window
    $Form.ForeColor = [Drawing.SystemColors]::WindowText

    $viewport = [Windows.Forms.Panel]::new()
    $viewport.Name = 'RedimoStudioViewport'
    $viewport.AutoScroll = $true
    $viewport.Dock = 'Fill'

    $header = [Windows.Forms.FlowLayoutPanel]::new()
    $header.AutoSize = $true
    $header.AutoSizeMode = 'GrowAndShrink'
    $header.WrapContents = $false
    $header.Dock = 'Top'
    $header.Padding = [Windows.Forms.Padding]::new(16, 10, 16, 0)
    $header.Margin = 0
    $header.TabStop = $false

    $icon = [Drawing.Icon]::new((Join-Path $PSScriptRoot 'RedimoStudio.ico'), 128, 128)
    $Form.Icon = $icon
    $mark = [Windows.Forms.PictureBox]::new()
    $mark.SizeMode = 'Zoom'
    $mark.Size = [Drawing.Size]::new($Form.Font.Height * 3, $Form.Font.Height * 3)
    $mark.Margin = [Windows.Forms.Padding]::new(0, 0, 8, 0)
    $mark.TabStop = $false
    $mark.AccessibleRole = 'Graphic'
    $mark.AccessibleName = 'Redimo'
    $mark.Image = $icon.ToBitmap()
    $title = [Windows.Forms.Label]::new()
    $title.Name = 'RedimoStudioTitle'
    $title.Text = $Form.Text
    $title.UseMnemonic = $false
    $title.AutoSize = $true
    $title.Anchor = 'Left'
    $title.Font = [Drawing.Font]::new($Form.Font.FontFamily, $Form.Font.SizeInPoints * 1.4, [Drawing.FontStyle]::Bold)
    $header.Controls.Add($mark)
    $header.Controls.Add($title)
    $Content.Name = 'RedimoStudioContent'
    $Content.AutoSize = $true
    $Content.AutoSizeMode = 'GrowAndShrink'
    $Content.Margin = 0
    $viewport.Controls.Add($Content)
    $Form.Controls.Add($viewport)
    $Form.Controls.Add($header)

    # Keep every field reachable when the scaled contents exceed the working area.
    $Form.ResumeLayout($true)
    $area = [Windows.Forms.Screen]::FromControl($Form).WorkingArea
    $size = $Content.GetPreferredSize([Drawing.Size]::Empty)
    $headSize = $header.GetPreferredSize([Drawing.Size]::Empty)
    $frame = $Form.Size - $Form.ClientSize
    $Form.ClientSize = [Drawing.Size]::new(
        [Math]::Min([Math]::Max($size.Width, $headSize.Width), $area.Width - $frame.Width),
        [Math]::Min($size.Height + $headSize.Height, $area.Height - $frame.Height))
    $Form.MaximizeBox = $true
    $header.Add_ClientSizeChanged({
        $available = $header.ClientSize.Width - $header.Padding.Horizontal - $mark.Width - $mark.Margin.Horizontal - $title.Margin.Horizontal
        $title.MaximumSize = [Drawing.Size]::new([Math]::Max(1, $available), 0)
    }.GetNewClosure())
    Enable-RedimoStudioFieldWrap $viewport $Content
    $resources = @{Font=$title.Font; Image=$mark.Image; Icon=$icon}
    $Form.Add_FontChanged({
        $previous = $resources.Font
        $resources.Font = [Drawing.Font]::new($Form.Font.FontFamily, $Form.Font.SizeInPoints * 1.4, [Drawing.FontStyle]::Bold)
        $title.Font = $resources.Font
        $mark.Size = [Drawing.Size]::new($Form.Font.Height * 3, $Form.Font.Height * 3)
        $previous.Dispose()
    }.GetNewClosure())
    $Form.Add_Disposed({ foreach ($item in $resources.Values) { $item.Dispose() } }.GetNewClosure())
}

function Show-RedimoStudioTextPrompt([string]$Title, [string]$Prompt, [string]$FieldName,
                                      [string]$AcceptText, [string]$CancelText) {
    $form = [Windows.Forms.Form]::new()
    try {
        $form.Text = $Title
        $body = [Windows.Forms.TableLayoutPanel]::new()
        $body.ColumnCount = 1
        $body.Padding = 16
        $label = [Windows.Forms.Label]::new()
        $label.Text = $Prompt
        $label.UseMnemonic = $false
        $label.AutoSize = $true
        $label.MaximumSize = [Drawing.Size]::new(390, 0)
        $field = [Windows.Forms.TextBox]::new()
        $field.AccessibleName = $FieldName
        $field.Width = 320
        $field.Dock = 'Fill'
        $buttons = [Windows.Forms.FlowLayoutPanel]::new()
        $buttons.AutoSize = $true
        $buttons.AutoSizeMode = 'GrowAndShrink'
        $ok = [Windows.Forms.Button]::new()
        $ok.AutoSize = $true
        $ok.Text = $AcceptText
        $ok.DialogResult = 'OK'
        $cancel = [Windows.Forms.Button]::new()
        $cancel.AutoSize = $true
        $cancel.Text = $CancelText
        $cancel.DialogResult = 'Cancel'
        $buttons.Controls.AddRange(@($ok, $cancel))
        $body.Controls.Add($label, 0, 0)
        $body.Controls.Add($field, 0, 1)
        $body.Controls.Add($buttons, 0, 2)
        Set-RedimoStudioWindow $form $body
        $form.AcceptButton = $ok
        $form.CancelButton = $cancel
        $form.ActiveControl = $field
        if ($form.ShowDialog() -eq 'OK') { return $field.Text }
    } finally { $form.Dispose() }
}
