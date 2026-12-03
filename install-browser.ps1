# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
param([ValidateSet('edge','chrome','firefox')][string]$Browser = 'edge', [switch]$Uninstall, [switch]$DryRun)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    if (-not (Test-Path '.venv\Scripts\python.exe')) { throw 'Run setup.ps1 first.' }
    $registrationArgs = @('scripts/register_browser.py', '--browser', $Browser)
    if ($Uninstall) { $registrationArgs += '--uninstall' }
    if ($DryRun) { $registrationArgs += '--dry-run' }
    & '.\.venv\Scripts\python.exe' @registrationArgs
    if ($LASTEXITCODE -ne 0) { throw 'Browser setup failed; the reason is above.' }
} finally { Pop-Location }
