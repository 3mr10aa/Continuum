"""What the local model is, pinned to the byte.

A model that arrives from the internet is a supply-chain hole with a chat box on
top of it: whoever answers the download request decides what runs on the person's
machine. So every artefact here is pinned by name, by size and by sha256, and a
mismatch is a refusal rather than a warning. The numbers below are measured, not
chosen - one core, 1.9 GiB, CPU only - and the caveat travels with them: on a
4-to-8-core laptop the same model is several times faster than the tok/s figure.

Two builds of llama.cpp are listed, one per platform this product runs on. The
Windows asset is the CPU build on purpose: it runs on a machine with no usable
GPU, which is the promise the local route makes.
"""
from __future__ import annotations

from pathlib import Path

LLAMA_BUILD = "b13269"
LLAMA_RELEASE = "https://github.com/ggml-org/llama.cpp/releases/download/{build}/{asset}"

# `binary` is the name to look for inside the archive; the archive puts it in the
# root for Windows and under the build directory for Linux, so the extractor
# searches instead of assuming a path.
LLAMA_ASSETS: dict[str, dict] = {
    "windows-x86_64": {
        "asset": "llama-b13269-bin-win-cpu-x64.zip",
        "bytes": 27236400,
        "sha256": "a3e2427a5b3ad338328836e5a1567b3b93a0ac03a80551a3dc129255c45e5a8a",
        "binary": "llama-server.exe",
        "archive": "zip",
    },
    "linux-x86_64": {
        "asset": "llama-b13269-bin-ubuntu-x64.tar.gz",
        "bytes": 24235618,
        "sha256": "b959b714177c61bd86e0bb227c930513e592ca2d27b84b35dbc81bf879e02bd4",
        "binary": "llama-server",
        "archive": "tar.gz",
    },
}

# `chat_template_kwargs` is not decoration: Qwen3 spends its budget on a reasoning
# trace unless thinking is turned off, and a 0.6B model has no budget to spare.
MODELS: dict[str, dict] = {
    "qwen3-0.6b-q4_k_m": {
        "display": "Qwen3 0.6B",
        "params": "0.6B",
        "quant": "Q4_K_M",
        "tier": "amateur",
        "url": "https://huggingface.co/unsloth/Qwen3-0.6B-GGUF/resolve/main/Qwen3-0.6B-Q4_K_M.gguf",
        "file": "Qwen3-0.6B-Q4_K_M.gguf",
        "bytes": 396705472,
        "sha256": "ac2d97712095a558e31573f62f466a3f9d93990898b0ec79d7c974c1780d524a",
        # 8192, from a measurement rather than from the old 2048: on a 16 GB machine the same
        # weights cost 1053 MiB peak at 2048, 1277 at 4096 and 1724 at 8192, with the load time
        # flat at 1.02 s. On Amr's 8 GB laptop that leaves room, and 16384 would not. 2048 was
        # never a fit for a drawing question: the server refused a 5047-token request with
        # "exceeds the available context size (2048 tokens)", and that refusal reached the person
        # as "no provider without a key answered".
        "context": 8192,
        "context_measured": {"2048": {"peak_rss_mib": 1053, "load_seconds": 1.02},
                             "4096": {"peak_rss_mib": 1277, "load_seconds": 1.02},
                             "8192": {"peak_rss_mib": 1724, "load_seconds": 1.02},
                             "machine": "ubuntu runner, 15700 MiB total, 13710 MiB available",
                             "source": "run 51969155799, local request probe, 26 December 2026"},
        "chat_template_kwargs": {"enable_thinking": False},
        "measured": {"peak_rss_mib": 909, "load_seconds": 1.0, "tokens_per_second_one_core": 22.0,
                     "arabic_quality_5": 3.5},
        "note": "the default: 378 MiB on disk, 909 MiB peak RAM, 22 tok/s on one core",
    },
    "qwen3-1.7b-q4_k_m": {
        "display": "Qwen3 1.7B",
        "params": "1.7B",
        "quant": "Q4_K_M",
        "tier": "professional",
        "url": "https://huggingface.co/unsloth/Qwen3-1.7B-GGUF/resolve/main/Qwen3-1.7B-Q4_K_M.gguf",
        "file": "Qwen3-1.7B-Q4_K_M.gguf",
        "bytes": 1107409472,
        "sha256": "b139949c5bd74937ad8ed8c8cf3d9ffb1e99c866c823204dc42c0d91fa181897",
        "context": 8192,
        "chat_template_kwargs": {"enable_thinking": False},
        # Two RAM numbers, named, because they answer two different questions. peak_rss_mib is
        # what a session costs - the number a person needs to know whether the model fits on
        # their machine - measured inside a real session in the CI (run 50614741905). The 1798
        # that used to stand here was a short request's footprint, 260 MiB under the session and
        # therefore the wrong number to decide with.
        "measured": {"peak_rss_mib": 2062, "peak_rss_short_request_mib": 1798,
                     "load_seconds": 2.5, "tokens_per_second_one_core": 8.4,
                     "arabic_quality_5": 4.0},
        "note": "the optional download: better Arabic, 1.05 GiB on disk, 2062 MiB peak RAM in a "
                "session (1798 MiB for a short request), 8.4 tok/s on one core",
    },
}

DEFAULT_MODEL = "qwen3-0.6b-q4_k_m"

# What the picker calls each tier, in the order it shows them. The id is what the engine
# stores and the manifest pins; these two labels are what the screen says. A model whose
# tier has no label yet still appears - under its own display name - because a model the
# engine can run is a choice the person is allowed to see, not a secret.
TIER_LABELS: dict[str, dict] = {
    "amateur": {"ar": "مبتدئ", "en": "Amateur"},
    "professional": {"ar": "محترف", "en": "Professional"},
}


def model_rows(models_dir: Path | None = None, selected: str = DEFAULT_MODEL) -> list[dict]:
    """Every tier this build can run: what it costs, and whether it is on this machine.

    The screen is built from this list and from nothing else, so a bigger model is one new
    entry in MODELS: it then appears in the same list, says its own size in bytes and MiB,
    and downloads when it is chosen. No screen has to learn about it.

    `downloaded` is the size check the runtime itself trusts on the fast path - the sha256
    is verified once, when the file is written, not on every poll of this list.
    """
    rows: list[dict] = []
    for model_id, spec in MODELS.items():
        present = False
        if models_dir is not None:
            path = Path(models_dir) / str(spec["file"])
            try:
                present = path.exists() and path.stat().st_size == int(spec["bytes"])
            except OSError:
                present = False
        labels = TIER_LABELS.get(str(spec.get("tier", "")), {})
        size = int(spec.get("bytes") or 0)
        rows.append({
            "id": model_id,
            "tier": str(spec.get("tier", "")),
            "tier_ar": labels.get("ar", ""),
            "tier_en": labels.get("en", ""),
            "display": spec.get("display", model_id),
            "params": spec.get("params", ""),
            "quant": spec.get("quant", ""),
            "bytes": size,
            "mib": round(size / (1 << 20)),
            "downloaded": present,
            "selected": model_id == selected,
            "measured": spec.get("measured", {}),
            "note": spec.get("note", ""),
        })
    return rows

# The one system line the local route sends. Not the English formatting contract the hosted
# models get: measured on the test box, that contract pushed the 0.6B into a degenerate reply
# ("لا، لا.") to a question it answered coherently under this line. A 0.6B cannot follow a list
# of nine formatting rules, and pretending it can costs the answer.
#
# What is left is one instruction, and it is the one that was measured to answer. What is
# actually established, and no more than this: with the old line the model gave a poor
# reply, and with this line it answers. Measured on windows-latest, run 49438242121 and
# run 49440192471, same question and same sampling:
#   "أنت مساعد هندسي. أجب بالعربية."  -> a poor reply about a table, not an answer
#   "أنت مساعد هندسي. أجب بالعربية."            -> the same poor reply
#   "أنت مساعد هندسي."                          -> a table with rows in it
#   "أجب بالعربية."                             -> a table with rows in it
#   no system line at all                       -> a table with rows in it
# The line says the language because the product is Arabic. Why the shorter line answers
# is not established: an independent run of the same weights on Linux gave a poor reply
# rather than a copy for the old line, so "the model copies what it is told" is a guess
# and is not written here as a cause.
LOCAL_SYSTEM_PROMPT = (
    # Amr's words, 20 Dec: "طبعا موافق على التعريفات، وضيف كل حاجة طبعا في المحرك". A model under
    # 3B holds a short block or none, so this one names the tabs, names the tools and stops:
    # SYSTEM_BLOCK_MAX_CHARS is the ceiling and a test fails if it is passed.
    "CONTINUUM تطبيق محلي واحد للشغل الهندسي وغيره، بيمشي على جهاز الشخص.\n"
    "تاباته: المحادثة، مساحة العمل، النواة (Core)، التقارير، المفاتيح، الساحة، السجل، "
    "الإعدادات، حول.\n"
    "Core هو محرك الرسم: بيقرا الرسومات ويعرضها ويبني منها موديل ويتحقق منه.\n"
    "لما حد يطلب رسمة أو تعديل: نفّذ بأداة، ماتشرحش. الأدوات: geometry_to_model، "
    "model_to_dxf، model_verify.\n"
    "الشغل على نسخة من ملفه، والأصل مايتلمسش.\n"
    "لو الأداة رجّعت خطأ، قول الخطأ زي ما هو. لو مش عارف، قول مش عارف.\n"
    # The line that makes the tabs reachable. The prompt named them and never said they could
    # be opened, so "افتح النواة" was answered with a paragraph about DXF while the window sat
    # there able to do it. Four words and a tool name, because the block has a 500-character
    # ceiling and a test that fails when it is passed.
    "تنقّل بين التابات بأداة app.command.\n"
    "أجب بالعربية."
)

# The ceiling on the block above for any model too small to hold more. Enforced in code rather
# than remembered: a block that grows past this one line at a time is how a 1.7B stops answering
# at all, and nobody notices because the request still succeeds.
SYSTEM_BLOCK_MAX_CHARS = 500

# The 135M and 270M models are not offered here on purpose. Measured: the 135M one
# repeats the question back, and the 270M one is fluent and says almost nothing
# true. A model that cannot answer is worse than no model, because it looks like one.


#: The same llama.cpp build with the Vulkan backend.
#:
#: It ships BESIDE the CPU build and never instead of it. On a machine whose driver exposes
#: Vulkan it puts the work on the card; on one that does not, the archive still carries its
#: own CPU kernels, and the CPU build remains the last word either way. The hash was taken
#: from the downloaded archive on 2026-12-21 and the archive was checked to contain
#: `llama-server.exe` and `ggml-vulkan.dll`.
LLAMA_GPU_ASSETS: dict[str, dict] = {
    "windows-x86_64": {
        "asset": "llama-b13269-bin-win-vulkan-x64.zip",
        "bytes": 30464111,
        "sha256": "54d8616d3d0578d1244d015a2a8c3402da8acff10c6e5be25f439ba4f4ff48d9",
        "binary": "llama-server.exe",
        "archive": "zip",
        "backend": "vulkan",
    },
}

#: The backends to try, in order, for this machine. The CPU build is always last, and it is
#: always there: a card that cannot answer must never be the reason a model does not start.
def backend_assets(preferred: str = "") -> list[tuple[str, dict]]:
    ordered: list[tuple[str, dict]] = []
    gpu = LLAMA_GPU_ASSETS.get(platform_key())
    if preferred and gpu and gpu.get("backend") == preferred:
        ordered.append((preferred, gpu))
    cpu = asset_for_this_platform()
    if cpu:
        ordered.append(("cpu", cpu))
    return ordered


#: Models that are pinned but not offered.
#:
#: A model becomes a `MODELS` entry only after it has been measured on the machine this
#: product targets - tokens per second and peak RSS in `measured` - because an unmeasured
#: model in the picker is a promise nobody kept. These two are the next tier above the 1.7B:
#: the pins are recorded once, from the publisher's own metadata, so the download can never
#: mean something different later. Sizes and hashes were read from the Hugging Face file
#: metadata on 2026-12-21, not typed from memory.
CANDIDATE_MODELS: dict[str, dict] = {
    "qwen3-4b-instruct-2507-q4_k_m": {
        "display": "Qwen3 4B Instruct 2507",
        "params": "4B",
        "quant": "Q4_K_M",
        "licence": "Apache-2.0",
        "url": "https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/resolve/main/"
               "Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
        "file": "Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
        "bytes": 2497281120,
        "sha256": "3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597",
        "context": 4096,
        "note": "2.33 GiB on disk: the first size that fits a 4 GB card at Q4_K_M. Not offered "
                "until tok/s and peak RSS are measured on the target machine.",
    },
    "granite-4.0-h-tiny-q4_k_m": {
        "display": "Granite 4.0 H Tiny",
        "params": "6.9B total, 1B active (MoE)",
        "quant": "Q4_K_M",
        "licence": "Apache-2.0",
        "url": "https://huggingface.co/ibm-granite/granite-4.0-h-tiny-GGUF/resolve/main/"
               "granite-4.0-h-tiny-Q4_K_M.gguf",
        "file": "granite-4.0-h-tiny-Q4_K_M.gguf",
        "bytes": 4230976352,
        "sha256": "5a38b08c441ae1adbafb1d2b8a7167e0d48734d83af68b268cefea1eec553dcd",
        "context": 4096,
        "note": "3.94 GiB on disk, 1B active: the fastest thing that fits 8 GB of RAM on a CPU. "
                "Not offered until measured; its chat template carries tool definitions.",
    },
}


def platform_key() -> str:
    """The one string the asset table is keyed by: what this process can run."""
    import platform
    system = platform.system().lower()
    machine = platform.machine().lower()
    if machine in ("amd64", "x86_64"):
        machine = "x86_64"
    elif machine in ("arm64", "aarch64"):
        machine = "arm64"
    return f"{system}-{machine}"


def asset_for_this_platform() -> dict | None:
    return LLAMA_ASSETS.get(platform_key())


def model_spec(model_id: str | None = None) -> dict:
    model_id = model_id or DEFAULT_MODEL
    if model_id not in MODELS:
        raise KeyError(f"Unknown local model {model_id!r}. Known: {', '.join(sorted(MODELS))}.")
    spec = dict(MODELS[model_id])
    spec["id"] = model_id
    return spec
