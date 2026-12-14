# SPDX-License-Identifier: GPL-3.0-or-later
"""``python -m pardus_gp``: the same as the ``pardus-gp`` command."""

import sys

from pardus_gp.cli import main

if __name__ == "__main__":
    sys.exit(main())
