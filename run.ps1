# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
$ErrorActionPreference = 'Stop'
# The local player resolves relative paths against the caller's folder.
$previousCwd = $env:LUXACRIS_LAUNCH_CWD
$env:LUXACRIS_LAUNCH_CWD = (Get-Location).Path
Push-Location $PSScriptRoot
try {
    if (-not (Test-Path '.venv\Scripts\python.exe')) { throw 'Run .\setup.ps1 first.' }
    & '.\.venv\Scripts\python.exe' -m luxacris @args
    $code = $LASTEXITCODE
} finally {
    Pop-Location
    $env:LUXACRIS_LAUNCH_CWD = $previousCwd
}
exit $code
