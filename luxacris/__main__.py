# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 The Lux Acris authors
import sys

if len(sys.argv) > 1 and sys.argv[1] == '--local':
    # python -m luxacris --local [paths]: the local-files player (LuxAcris.cmd).
    del sys.argv[1]
    from .local_app import main as local_main

    sys.exit(local_main())

from .app import main

main()
