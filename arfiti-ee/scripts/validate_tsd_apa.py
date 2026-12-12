#!/usr/bin/env python3
"""validate_tsd_apa.py — validate a data-based TSD (APA) file against EMTA's XSDs.

Runs xmllint offline (--nonet) with the schemas in schemas/apa-tsd/: EMTA's APA
TSD restrictions on top of the XBRL GL 2015 taxonomy. This is the schema check
e-MTA applies first on import (KR_VALIDATE_XBRL_FILE_3); business rules are
checked by generate_tsd_apa.py and by e-MTA itself.

Usage:
    python3 validate_tsd_apa.py APA_TSD_<regcode>_<YYYY-MM>.xml [more files]

Exit code 0 = every file validates; 1 = at least one does not; 2 = xmllint missing.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Tuple

SCHEMA_ROOT = Path(__file__).resolve().parent / "schemas" / "apa-tsd"
ENTRY_SCHEMA = SCHEMA_ROOT / "gl" / "2015-03-25" / "plt" / "case-apatsd" / "apatsd-entry.xsd"
CATALOG = SCHEMA_ROOT / "catalog.xml"

# xmllint prints these while compiling the XBRL 2003 instance schema; they are
# about the schema itself, not the file being validated.
SCHEMA_COMPILE_NOISE = ("Schemas parser warning", "Skipping attribute use prohibition")


def xmllint_available() -> bool:
    return shutil.which("xmllint") is not None


def validate_file(path: Path) -> Tuple[bool, List[str]]:
    """Return (valid, messages) for one file."""
    # XML_CATALOG_FILES is a space-separated list, so a plain path with a space in
    # it would be read as two catalogs and the offline copies never found. A file:
    # URI percent-encodes the space.
    env = dict(os.environ, XML_CATALOG_FILES=CATALOG.as_uri())
    result = subprocess.run(
        ["xmllint", "--nonet", "--noout", "--schema", str(ENTRY_SCHEMA), str(path)],
        capture_output=True, text=True, env=env, check=False,
    )
    messages = [
        line for line in result.stderr.splitlines()
        if line.strip() and not any(noise in line for noise in SCHEMA_COMPILE_NOISE)
        and "error" in line.lower()
    ]
    return result.returncode == 0, messages


def main(argv: List[str]) -> int:
    if not argv:
        print(__doc__.strip(), file=sys.stderr)
        return 1
    if not xmllint_available():
        print("xmllint is not installed (macOS ships it; Debian/Ubuntu: apt install libxml2-utils)",
              file=sys.stderr)
        return 2
    all_valid = True
    for name in argv:
        valid, messages = validate_file(Path(name))
        all_valid &= valid
        print(f"{name}: {'valid' if valid else 'INVALID'}")
        for message in messages:
            print(f"  {message}")
    return 0 if all_valid else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
