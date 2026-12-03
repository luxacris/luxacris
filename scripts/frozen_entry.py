# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
"""One frozen runtime, launched without a console by the two GUI entry points."""
import sys

if __name__ == '__main__':
    mode = sys.argv[1] if len(sys.argv) > 1 else ''
    if mode == '--native-host':
        del sys.argv[1]
        from luxacris.native_host import main
    elif mode == '--local':
        # LuxAcris.exe: the local-files player, sharing this frozen core.
        del sys.argv[1]
        if sys.argv[1:2] == ['--self-check']:
            # Installed-copy QA (check_installer): LuxAcris.exe reaches this
            # core's local player. Writes a report; opens no window.
            from luxacris.package_check import local_self_check as main
        else:
            from luxacris.local_app import main
    elif mode == '--extension-setup':
        from luxacris.extension_setup import main
    elif mode == '--package-check':
        from luxacris.package_check import main
    elif mode == '--test-pack':
        # The test pack for another PC (COMPATIBILITY.md): luxacris-core.exe --test-pack [file.zip]
        del sys.argv[1]
        from luxacris.test_pack import main
    elif mode == '--diagnostics':
        # python -m luxacris.diagnostics in an installed build: luxacris-core.exe --diagnostics [--text]
        del sys.argv[1]
        from luxacris.diagnostics import main
    elif mode == '--probe-matrix-cores':
        # The player's Vulkan device probe (luxacris.matrix_cores.probe_command), in a child
        # process so that a crashing Vulkan layer cannot take the player down.
        from luxacris.matrix_cores import probe_main as main
    else:
        from luxacris.app import main
    sys.exit(main())
