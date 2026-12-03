@echo off
rem SPDX-License-Identifier: GPL-3.0-or-later
rem Copyright 2026 The Lux Acris authors
rem The source zip ships this file with LF line endings: keep it free of labels and goto.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Run setup.ps1 first.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m luxacris %*
