# Copyright SUSE LLC
# SPDX-License-Identifier: GPL-2.0-or-later
"""Keep the Perl side of the Python autotest on the same module paths."""

import os
from pathlib import Path


def extend_perl5lib(clone: str | Path) -> str:
    """Prepend a wheel clone's lib directory to PERL5LIB and return the path."""
    entry = str(Path(clone, "lib").resolve())
    entries = [path for path in os.environ.get("PERL5LIB", "").split(os.pathsep) if path and path != entry]
    os.environ["PERL5LIB"] = os.pathsep.join([entry, *entries])
    return entry
