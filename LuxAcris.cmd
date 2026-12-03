@echo off
rem SPDX-License-Identifier: GPL-3.0-or-later
rem Copyright 2026 The Lux Acris authors
rem The source zip ships this file with LF line endings: keep it free of labels and goto.
rem Lux Acris (the local-files player) from this checkout: LuxAcris.cmd [file or folder ...]
rem Relative paths refer to the folder this was started from (LUXACRIS_LAUNCH_CWD).
rem cmd limits: quote a path that contains & ^ ( ) or spaces. Explorer quotes a
rem dropped path only when it contains spaces, so drop other such files onto the
rem open player window (or use Ctrl+O) instead of onto this file.
setlocal DisableDelayedExpansion
set "LUXACRIS_LAUNCH_CWD=%CD%"
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Run setup.ps1 first.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m luxacris --local %*
