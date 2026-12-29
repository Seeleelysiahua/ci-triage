"""Allow executing `python -m ci_triage`."""

from __future__ import annotations

import sys

from ci_triage.cli import main

if __name__ == "__main__":
    sys.exit(main())
