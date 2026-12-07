#!/usr/bin/env python3
"""Build suburb,victimisations CSVs from the NZ Police Time and Place workbook.

    python scripts/build_suburb_victimisations.py --workbook VictimisationsTimeandPlace.twb
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.enrichment.police_extract import main

if __name__ == "__main__":
    main()
