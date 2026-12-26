"""How much memory a read may use, said as a share of what the machine has.

A fixed cap is a guess about someone else's machine. This reads the machine at run time and sets
the budget as a fraction of what is available, so the same code runs on 8 GB and on 32 GB without a
number being invented for either. The fraction is configuration, not a constant in the code.

Nothing here refuses a drawing: it says what the budget is and, when a read goes past it, the
failure carries the three numbers - what the read needed, what the machine had, and what the budget
was - so a user can tell "this drawing is too big for this machine" from "the reader is wasting
memory".
"""
import os

#: The share of available memory a read may use. Configuration, because the right share depends on
#: what else runs beside it: CONTINUUM_MEMORY_FRACTION=0.45 gives 45%.
DEFAULT_FRACTION = 0.45


class MemoryBudgetExceeded(MemoryError):
    """A read that needs more than the machine's share, with the three numbers that say so."""

    def __init__(self, needed_mb, available_mb, budget_mb, where=""):
        self.needed_mb = needed_mb
        self.available_mb = available_mb
        self.budget_mb = budget_mb
        self.where = where
        super().__init__(
            f"this read needs about {needed_mb:,.0f} MB, the machine has {available_mb:,.0f} MB "
            f"available, and the budget is {budget_mb:,.0f} MB"
            + (f" (while reading {where})" if where else ""))


def available_mb():
    """Memory the machine can hand out now, in MB, or None when it cannot be read.

    None is not zero: a machine whose memory cannot be read is a machine with an unknown budget,
    and an unknown budget is reported rather than turned into a number.
    """
    try:
        with open("/proc/meminfo", encoding="ascii") as handle:
            for line in handle:
                if line.startswith("MemAvailable:"):
                    return float(line.split()[1]) / 1024.0
    except OSError:
        return None
    return None


def fraction():
    """The configured share, read once per call so a test can set it."""
    raw = os.environ.get("CONTINUUM_MEMORY_FRACTION")
    if raw is None:
        return DEFAULT_FRACTION
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_FRACTION
    if not 0.0 < value <= 1.0:
        return DEFAULT_FRACTION
    return value


def budget_mb(available=None, share=None):
    """The budget in MB, or None when the machine's memory cannot be read."""
    available = available_mb() if available is None else available
    if available is None:
        return None
    return available * (fraction() if share is None else share)


def check(needed_mb, where="", available=None, share=None):
    """Raise the named failure when a read would need more than the budget.

    A read that fits returns the budget, so a caller can report what it was allowed as well as what
    it used.
    """
    budget = budget_mb(available, share)
    if budget is None:
        return None
    if needed_mb > budget:
        raise MemoryBudgetExceeded(needed_mb, available_mb() if available is None else available,
                                   budget, where)
    return budget
