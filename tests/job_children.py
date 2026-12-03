# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""A launcher that exits after its worker has written its process number."""
from pathlib import Path
import subprocess
import sys
import time


def pid_text(path):
    return path.read_text() if path.is_file() else None


def orphan_job(pid_file):
    return [sys.executable, __file__, str(pid_file)]


if __name__ == '__main__':
    pid_file = Path(sys.argv[1])
    worker = ('import os, pathlib, sys, time\n'
              'pathlib.Path(sys.argv[1]).write_text(str(os.getpid()))\n'
              'time.sleep(60)')
    subprocess.Popen([sys.executable, '-c', worker, str(pid_file)], creationflags=subprocess.CREATE_NO_WINDOW)
    deadline = time.monotonic() + 20
    while True:
        pid = pid_text(pid_file)
        if pid and pid.isdigit():
            break
        if time.monotonic() >= deadline:
            sys.exit(f'{pid_file} did not contain a worker PID: {pid!r}')
        time.sleep(0.05)
    time.sleep(1.0)
