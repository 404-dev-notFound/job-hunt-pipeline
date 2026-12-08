import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Tests assert the generic defaults, so they must not depend on the caller's environment.
for _var in ("JHP_CONTACT_EMAIL", "JHP_BASE_CV"):
    os.environ.pop(_var, None)
