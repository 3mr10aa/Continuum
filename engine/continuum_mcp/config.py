"""Validated configuration. Secrets are never included in repr output."""
from __future__ import annotations
import os
import sys
from pathlib import Path
from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CONTINUUM_", env_file=".env", extra="ignore", case_sensitive=False)
    log_level: str = "INFO"
    data_dir: Path = Path("./data")
    workspace_roots: str = "./workspace"
    max_tool_steps: int = Field(default=12, ge=1, le=100)
    # Code mode's budget, and it is a setting rather than a number in the source for a reason:
    # a program the model writes has to be stoppable, and a budget a person cannot raise is the
    # kind of ceiling the owner has banned. When one of these trips, the answer says which one
    # it was, what it was set to, and that it can be raised here.
    code_mode_timeout_seconds: float = Field(default=10.0, gt=0, le=600)
    code_mode_memory_mb: int = Field(default=256, ge=64, le=8192)
    code_mode_max_calls: int = Field(default=60, ge=1, le=10000)
    code_mode_max_output: int = Field(default=24000, ge=1000, le=1_000_000)
    agent_model: str = ""
    # The knowledge hub, by public link. It lives here and nowhere else: not in a client bundle,
    # not in a log line, not in an error message. `hub.redact()` strips it before anything is
    # written, and the reader never needs a Google credential because the access is the link's.
    hub_url: str = ""
    # The hub a fresh install actually has: a folder on this machine. `hub_url` wins when it is
    # set, and with neither the hub is `not_configured` - never `no_match`, which would claim a
    # base was searched when there was nothing to search.
    knowledge_dir: Path = Path("./data/knowledge")
    # How long a question may wait for a cold index before the answer says the base is still being
    # read. A timeout must never be reported as "no match".
    hub_budget_seconds: float = 8.0
    agent_base_url: str = "http://127.0.0.1:11434"
    agent_timeout_seconds: float = Field(default=60, gt=0, le=300)
    # How long the engine may spend rolling from a model that is not answering to the next one,
    # in seconds. It is a setting because the cost is the person's time: six attempts at a
    # fifteen-second timeout is two and a half minutes of waiting, and a chain of dead providers
    # must stop on the clock even when attempts are left.
    rollover_seconds: float = Field(default=60.0, gt=0, le=600)
    # Which one the roll reaches first. True means the machine's own model is tried before any
    # provider, so a message costs nothing until the machine cannot answer it; False puts the
    # providers first and the local model last. Decided by Amr on 20 Dec, through his own words
    # ("شوف أي أذكى حل وطبقه لكل القرارات"): a stored key answers first, then the keyless route,
    # then the machine's model - because a 1.7B local answer is weak and he wants a good
    # experience, not a cheap one. With no key at all the local model is chosen directly, without
    # asking. Flipping this back puts the local model first in one line.
    rollover_local_first: bool = False
    # The local model: the app answers with no key at all on the machine it runs on.
    # `local_autostart` fetches the pinned weights in the background at start-up and starts
    # nothing, so no RAM is held until a question is actually asked; `local_idle_seconds`
    # gives the memory back when the app has been quiet for a while.
    local_model: str = "qwen3-0.6b-q4_k_m"
    local_models_dir: Path = Path("./data/models")
    local_llama_dir: Path = Path("./data/llama/b13269")
    local_llama_binary: str = ""
    local_threads: int = Field(default=0, ge=0, le=64)
    # The context the local server is started with (-c). 0 means "use the model's own pin",
    # which was 2048 for every tier - smaller than the chat prompt plus a tool surface plus a
    # useful answer, so a tool turn could never fit. The chat prompt measured 1965 tokens on the
    # model's own tokenizer, so 4096 leaves about 2100 for the answer, and 8192 cost 648 MiB more
    # than 4096 for room nothing needed. It is a setting, not a number in the source, because what
    # it costs is memory on the person's machine and that is theirs to spend.
    local_context: int = Field(default=4096, ge=0, le=32768)
    # Where the DWG converter lives, for a process started without the environment variable that
    # names it. The app's launcher starts the engine with an environment of its own, so a machine
    # can have dwg2dxf installed and still hand the engine no way to find it - which is exactly
    # what happened in the Windows run: the tool answered "dwg2dxf is not available" while the
    # converter was on disk. Empty means "look at DWG2DXF and then PATH", as before.
    dwg2dxf_path: str = ""
    dwgread_path: str = ""
    local_gpu_layers: int = Field(default=0, ge=0, le=200)
    local_allow_download: bool = True
    # Nothing downloads until a tier is chosen. The person's own instruction, and the
    # reason the Local model row exists: a start-up fetch of 378 MB is the opposite of
    # it, and it is the first thing they would meet. Choosing a tier asks
    # /v1/local/prepare, and that is what fetches.
    local_autostart: bool = False
    # Where the whisper.cpp executable sits. The installer puts it beside the app; a
    # build without it refuses voice with backend_not_built rather than failing silently.
    voice_binary_path: Path = Path("./voice/whisper-cli.exe")
    # Where the Metro engine lives: metro.exe, onnxruntime.dll, the exported model and the
    # piece vocabulary, all in one folder beside the app.
    voice_metro_path: Path = Path("./voice/metro")
    # Empty means <data>/voice_models.json. Set it to put the list somewhere else.
    voice_registry_path: Path | None = None
    # The glossary applied to a transcript after the recogniser, so his technical terms come
    # back as themselves. One switch: the measurement that decides it needs both runs.
    voice_terms_correct: bool = True
    # Live transcription, while the person is still speaking. The window is what one decode
    # sees, the hop is how often it runs, and the margin is the tail that is never committed
    # because it can still change. 8 s / 0.8 s / 0.8 s is what his own clips measured: a 6 s
    # window disagreed with the final transcript by 51% and an 8 s window by 37%, and the cost
    # of a step is linear in the window (247 ms at 8 s on one core here).
    voice_stream_enabled: bool = True
    voice_stream_window_ms: int = Field(default=8000, ge=2000, le=20000)
    voice_stream_hop_ms: int = Field(default=800, ge=300, le=3000)
    voice_stream_margin_ms: int = Field(default=800, ge=0, le=3000)
    # One core by default: the model is small and the app is not allowed to take the machine.
    voice_stream_threads: int = Field(default=1, ge=1, le=8)
    # A word the model is less sure of than this is left for the next step instead of written
    # down. 0 shows everything the model produced; 0.5 measured better on the hardest clip and
    # worse on another, so the default is the one with no opinion in it.
    voice_stream_min_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    local_start_timeout_seconds: float = Field(default=180.0, gt=0, le=600)
    local_idle_seconds: float = Field(default=600.0, ge=0, le=86400)
    vector_backend: str = "chroma"
    chroma_path: Path = Path("./data/vectorstore/chroma")
    lancedb_path: Path = Path("./data/vectorstore/lancedb")
    text_embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    clip_model: str = "openai/clip-vit-base-patch32"
    model_cache: Path = Path("./data/models")
    embedding_device: str = "cpu"
    search_provider: str = "duckduckgo"
    allow_plaintext_keys: bool = False
    key_store_dir: Path = Path("./data/secrets")
    run_log_dir: Path = Path("./data/run_log")
    grants_path: Path = Path("./data/grants.json")
    runs_dir: Path = Path("./data/runs")
    providers_path: Path = Path("./data/providers.json")
    models_catalog_path: Path = Path("./data/models_catalog.json")
    api_session_path: Path = Path("./data/session.json")
    retrieval_mode: str = "vector"
    hybrid_text_collection: str = "continuum_text_400"
    hybrid_chunk_size: int = Field(default=400, ge=100, le=2000)
    hybrid_overlap: int = Field(default=80, ge=0, le=1000)
    web_fetch_timeout_seconds: float = Field(default=10, gt=0, le=60)
    web_max_response_bytes: int = Field(default=5_000_000, ge=1024, le=50_000_000)
    web_max_redirects: int = Field(default=3, ge=0, le=10)
    filesystem_mode: str = "read_only"
    allow_file_writes: bool = False
    revit_exe: str = ""
    revit_base_dir: str = ""
    require_approval_for_overwrite: bool = True
    require_approval_for_delete: bool = True
    aps_client_id: str | None = Field(default=None, validation_alias="APS_CLIENT_ID")
    aps_client_secret: SecretStr | None = Field(default=None, repr=False, validation_alias="APS_CLIENT_SECRET")
    aps_scope: str = Field(default="data:read", validation_alias="APS_SCOPE")

    @field_validator("retrieval_mode")
    @classmethod
    def valid_retrieval_mode(cls, v: str) -> str:
        v = v.lower()
        if v not in {"vector", "hybrid"}: raise ValueError("retrieval_mode must be vector or hybrid")
        return v

    @field_validator("vector_backend")
    @classmethod
    def valid_backend(cls, v: str) -> str:
        v = v.lower()
        if v not in {"chroma", "lancedb"}: raise ValueError("vector_backend must be chroma or lancedb")
        return v

    @field_validator("filesystem_mode")
    @classmethod
    def valid_fs_mode(cls, v: str) -> str:
        v = v.lower()
        if v not in {"read_only", "read_write"}: raise ValueError("filesystem_mode must be read_only or read_write")
        return v

    def workspace_paths(self) -> list[Path]:
        return [Path(p.strip()).expanduser().resolve() for p in self.workspace_roots.split(";") if p.strip()]

settings = Settings()


# The local model's two folders, as the defaults name them. A default that is relative is
# resolved against whatever working directory the engine happens to be started in, and on a
# machine where the launcher starts it somewhere else that is a folder the person's weights are
# not in - which is how a 1.03 GB file on disk reads as absent.
DEFAULT_MODELS_DIR = Path("./data/models")
DEFAULT_LLAMA_DIR = Path("./data/llama/b13269")


def app_data_dir() -> Path:
    """The folder this app owns on this machine, resolved without the process's cwd.

    %LOCALAPPDATA%\\Continuum\\data on Windows - the folder settings.json is written into and the
    one the weights were found in - ~/.local/share/continuum/data on Linux, and
    ~/Library/Application Support/Continuum/data on macOS. CONTINUUM_DATA_DIR wins over all
    three, because a test or a portable install has to be able to say where its data is.
    """
    override = os.environ.get("CONTINUUM_DATA_DIR", "").strip()
    if override:
        return Path(override)
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "Continuum" / "data"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Continuum" / "data"
    return Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")) / "continuum" / "data"


def resolve_local_dir(configured: Path, *, default: Path, name: str) -> Path:
    """A local-model folder, with the app's own data folder ahead of the relative default.

    An explicit setting wins: somebody who named a folder meant that folder. Otherwise the
    app's own data folder is used when it already exists - that is where a person's files
    actually are, and it does not move with the working directory - and the relative default
    stays as the fallback for a tree that has never had one. Nothing is moved or deleted:
    this only decides which folder is read.
    """
    configured = Path(configured)
    if configured != default:
        return configured
    absolute = app_data_dir() / name
    return absolute if absolute.is_dir() else default
