"""Time limits for the hostile-input tests: generous, and relaxed when a tracer (coverage) slows every line down.

The quadratic bugs these tests guard against cost seconds to minutes at these sizes, so a 10x slack still catches them."""
import sys

TRACED = sys.gettrace() is not None or "coverage" in sys.modules
SCALE = 10.0 if TRACED else 1.0


def limit(seconds: float) -> float:
    return seconds * SCALE
