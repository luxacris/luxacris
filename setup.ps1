# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    # A linked .venv or .tools belongs to another checkout: installing here would change that one.
    foreach ($name in '.venv', '.tools') {
        $item = Get-Item -LiteralPath $name -Force -ErrorAction SilentlyContinue
        if ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "$name here is a link to $($item.Target). Setup would install into that folder, so it stops. Run setup there instead."
        }
    }
    if (-not (Test-Path '.venv\Scripts\python.exe')) {
        # Check first: a venv made by an older Python would fail every later run.
        if (-not (Get-Command python -ErrorAction SilentlyContinue)) { throw 'Python 3.11+ is required.' }
        python -c 'import sys; sys.exit(sys.version_info < (3, 11))'
        if ($LASTEXITCODE -ne 0) { throw 'Python 3.11+ is required.' }
        python -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Python 3.11+ is required.' }
    }
    & '.\.venv\Scripts\python.exe' -m pip install -e '.[dev]'
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
    # yt-dlp alone floats on purpose: YouTube's changes need its latest release (the players download their
    # own; scripts/ytdlp_option_table.py names the release its table is made from). The player's mpv build and
    # Deno are pinned (scripts/bootstrap.py).
    & '.\.venv\Scripts\python.exe' -m pip install --upgrade 'yt-dlp[default]'
    if ($LASTEXITCODE -ne 0) { throw 'yt-dlp update failed.' }
    & '.\.venv\Scripts\python.exe' scripts/bootstrap.py
    if ($LASTEXITCODE -ne 0) { throw 'Portable runtime installation failed.' }
    Write-Host 'Ready. Run .\run.ps1 or double-click LuxAcris-Browser.cmd.'
} finally { Pop-Location }
