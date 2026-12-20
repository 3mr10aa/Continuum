"""Ask the payload's own engine whether it can actually reach the Vulkan llama.cpp build.

The manifest pins a Vulkan build, `backend_assets` puts it first when it is asked for, and
`_binary_for` knows where to look. None of that says the file is in the payload, and a missing
file does not raise: the engine logs "vulkan skipped: its build is not on this machine" and runs
on the CPU. That is a feature that reads as working and is not, so this asks the two questions
that decide it, through the payload's own interpreter and the payload's own engine:

  with nothing set        the order must be CPU only, and the CPU binary must be the CPU build;
  with CONTINUUM_LOCAL_BACKEND=vulkan
                          the order must be vulkan then cpu, the vulkan path must be the
                          llama-server.exe under <llama>/<build>/vulkan and must exist, and the
                          CPU path must not be that file.

`--selftest` builds the failing case first - a tree with no vulkan folder - and requires this
checker to reject it. A check that can only pass is not a check.
"""
import argparse
import os
import sys
import tempfile
from pathlib import Path

from continuum_mcp.local_runtime.manifest import DEFAULT_MODEL, LLAMA_BUILD, backend_assets
from continuum_mcp.local_runtime.server import LocalRuntime


def _runtime(llama_root: Path, backend: str) -> LocalRuntime:
    if backend:
        os.environ["CONTINUUM_LOCAL_BACKEND"] = backend
    else:
        os.environ.pop("CONTINUUM_LOCAL_BACKEND", None)
    # models_dir is never read here: the only question is which binary the engine would pick.
    return LocalRuntime(models_dir=llama_root.parent.parent / "models",
                        llama_dir=llama_root, model=DEFAULT_MODEL)


def check(llama_root: Path) -> list[str]:
    """The two answers, and every way they can be wrong, named."""
    bad: list[str] = []
    plain = _runtime(llama_root, "")
    default_order = [b for b, _ in backend_assets(plain.preferred_backend)]
    print("default order:", default_order, "| default binary:", plain.binary_path or "(none)")

    vk = _runtime(llama_root, "vulkan")
    order = [b for b, _ in backend_assets(vk.preferred_backend)]
    found = vk._binary_for("vulkan")
    cpu = vk._binary_for("cpu")
    print("vulkan order:", order)
    print("vulkan binary:", found or "(none)")
    print("cpu binary:", cpu or "(none)")

    if default_order != ["cpu"]:
        bad.append("with nothing set the order is %r, not ['cpu']" % (default_order,))
    if order != ["vulkan", "cpu"]:
        bad.append("with vulkan asked for the order is %r, not ['vulkan', 'cpu']" % (order,))
    if not found:
        bad.append("vulkan resolved to no binary at all: its build is not where the engine looks")
    else:
        path = Path(found)
        if path.name != "llama-server.exe" or path.parent.name != "vulkan":
            bad.append("vulkan resolved to %r, which is not the vulkan folder's llama-server.exe" % (found,))
        elif not path.exists():
            bad.append("vulkan resolved to %r, which is not on disk" % (found,))
    if not cpu:
        bad.append("the cpu backend resolved to no binary")
    else:
        path = Path(cpu)
        if path.parent.name == "vulkan":
            bad.append("the cpu backend resolved to the vulkan build at %r" % (cpu,))
        elif not path.exists():
            bad.append("the cpu backend resolved to %r, which is not on disk" % (cpu,))
    return bad


def _fake_tree(base: Path, with_vulkan: bool) -> Path:
    root = base / "llama" / LLAMA_BUILD
    (root / "vulkan").mkdir(parents=True, exist_ok=True)
    (root / "llama-server.exe").write_bytes(b"cpu")
    if with_vulkan:
        (root / "vulkan" / "llama-server.exe").write_bytes(b"vulkan")
    return root


def selftest() -> int:
    """The checker must pass on a tree that has the build and fail on one that has not."""
    problems = 0
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        good = _fake_tree(base / "good", with_vulkan=True)
        print("--- selftest: a tree that carries the Vulkan build")
        passed = check(good)
        if passed:
            print("FAIL: the checker rejected a tree that carries the build: " + "; ".join(passed))
            problems += 1
        missing = _fake_tree(base / "missing", with_vulkan=False)
        print("--- selftest: a tree with no Vulkan build")
        rejected = check(missing)
        if not rejected:
            print("FAIL: the checker accepted a tree with no Vulkan build, so it cannot fail")
            problems += 1
        else:
            print("the checker rejected it: " + "; ".join(rejected))
    if problems:
        return 1
    print("selftest ok: it passes on a tree that has the build and fails on one that has not")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default="", help="the payload's llama build folder; default package/llama/<build>")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()
    if args.selftest:
        return selftest()
    root = Path(args.root) if args.root else Path("package") / "llama" / LLAMA_BUILD
    print("llama root:", root)
    bad = check(root)
    if bad:
        print("FAIL: " + "; ".join(bad))
        return 1
    print("ok: the engine resolves the payload's Vulkan build, and the CPU build is still the default")
    return 0


if __name__ == "__main__":
    sys.exit(main())
