# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
param([string]$Fixture, [ValidateSet('waiting','failed','opened')][string]$Phase)
$ErrorActionPreference = 'Stop'
if (!$Fixture -or !(Test-Path -LiteralPath $Fixture -PathType Container)) { throw 'Create a private temporary fixture directory first.' }
$foundation = Join-Path (Split-Path $PSScriptRoot) 'foundation'
$scriptPath = Join-Path $foundation 'Open-Nexus.ps1'
$errors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile($scriptPath,[ref]$null,[ref]$errors)
if ($errors.Count) { throw 'Invalid launcher syntax' }
. (Join-Path $foundation 'NexusSshHostPin.ps1')
foreach ($name in 'Set-OwnerProgress','New-OwnerIssue') {
    $def = $ast.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name}, $true)
    . ([ScriptBlock]::Create($def.Extent.Text))
}
$progressTemplate = Join-Path $foundation 'PRIPOJENIE.html'
$env:LOCALAPPDATA = $Fixture
$profileDir = Join-Path $Fixture 'REDIMO/Nexus/ssh-config'
[void][IO.Directory]::CreateDirectory($profileDir)
$profile = Join-Path $profileDir 'qa.conf'
[IO.File]::WriteAllText($profile, "Host qa`n HostName example.invalid`n IdentityFile C:/public/qa.pub`n IdentitiesOnly yes`n ForwardAgent no`n")
if ((Get-OwnerSshProfile 'user@qa') -ne $profile -or (Get-OwnerSshProfile 'other')) { throw 'Unexpected profile selection' }
$config = & ssh.exe -T -F $profile -G qa 2>$null
if ($LASTEXITCODE -ne 0 -or $config -notcontains 'identityfile C:/public/qa.pub' -or $config -notcontains 'identitiesonly yes') { throw 'Isolated SSH configuration not effective' }
$Desktop = $true
$progressFile = Join-Path $Fixture 'status.html'
Set-OwnerProgress $Phase 'Fixture & example'
$content = [IO.File]::ReadAllText($progressFile)
if ($content -match '#ticket=|example.invalid|C:/public/qa.pub' -or ($Phase -eq 'failed' -and !$content.Contains('Fixture &amp; example'))) { throw 'Polling page contains sensitive or unescaped data' }
