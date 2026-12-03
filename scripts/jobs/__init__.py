# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""Tools for GPU and disk jobs on a desktop someone is using (the locks: docs/dev/testing.md, "The locks").

  gpulock.py  the GPU lock for scripts that take it in-process (a context manager), with
              locked_run.py's rules: never taken from a live owner, nested under locked_run, the
              queue's classes.
  winjob.py   the kill-on-close Job object the wrappers start their command in (locked_run.py,
              io_guard.py), and the command's processes (Tree).

Player detection stays in scripts/locked_run.py (player_in_front); import it from there.
"""
