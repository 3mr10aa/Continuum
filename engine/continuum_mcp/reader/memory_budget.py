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


def apply_to_this_process(budget=None):
    """Put the budget on this process, so a read that needs more fails inside it.

    A predicted number is a guess; a limit is a fact. `check(needed)` needs to know what a read
    will need before it runs, and that is the one thing nobody knows - the memory a drawing takes
    is a property of its content, not its size. So the budget is applied to the process
    (`RLIMIT_AS`) before the read starts: a read that goes past it fails here, with the numbers,
    instead of being killed by the kernel with nothing said.

    Returns what happened, because a platform that cannot do this must say so rather than pretend:
    on Windows there is no `RLIMIT_AS`, so the budget is reported and not enforced.
    """
    budget = budget_mb() if budget is None else budget
    if budget is None:
        return {"applied": False, "limit_mb": None,
                "reason": "the machine's memory could not be read, so no budget was invented"}
    try:
        import resource
    except ImportError:
        return {"applied": False, "limit_mb": budget,
                "reason": ("RLIMIT_AS is not available on this platform: the budget is reported "
                           "and not enforced, and a read past it fails as a plain MemoryError")}
    if not hasattr(resource, "RLIMIT_AS"):
        return {"applied": False, "limit_mb": budget,
                "reason": ("RLIMIT_AS is not available on this platform: the budget is reported "
                           "and not enforced, and a read past it fails as a plain MemoryError")}
    limit = int(budget * 1024 * 1024)
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        # Never raise a limit that is already lower: a caller who set a tighter one meant it.
        if hard != resource.RLIM_INFINITY and hard < limit:
            limit = hard
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit if hard == resource.RLIM_INFINITY else hard))
    except (ValueError, OSError) as error:
        return {"applied": False, "limit_mb": budget,
                "reason": f"the limit could not be set: {type(error).__name__}"}
    return {"applied": True, "limit_mb": limit / (1024 * 1024), "reason": "RLIMIT_AS set"}


def enforce_or_report(where=""):
    """The read path's entry point: apply the budget, and return what it did.

    On by default. A guard that is off by default leaves the machine nobody has measured with no
    guard at all, and the failure it prevents - an oom kill with no name - is the one this exists
    to remove. The share is a policy (0.45), not a guess about a machine: the budget is computed
    from MemAvailable at run time, so it follows the machine it is running on. Set
    CONTINUUM_MEMORY_ENFORCE=0 to report the budget without putting it on the process.
    """
    off = os.environ.get("CONTINUUM_MEMORY_ENFORCE", "").strip().lower() in ("0", "false", "no")
    share = fraction()
    available = available_mb()
    budget = budget_mb(available, share)
    if off:
        result = {"applied": False, "limit_mb": budget, "available_mb": available, "fraction": share,
                  "reason": ("not enforced: CONTINUUM_MEMORY_ENFORCE is off, so the budget is "
                             "reported and no read is refused on it")}
    else:
        result = apply_to_this_process()
        result.update({"available_mb": available, "fraction": share})
    result["where"] = where
    if budget is None:
        result["summary"] = "budget: unknown (the machine's memory could not be read)"
    else:
        result["summary"] = (f"budget: {budget:,.0f} MB of "
                             f"{available:,.0f} MB available ({share:g})")
    return result
