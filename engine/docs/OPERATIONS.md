# Operations

## Initial setup

1. Install Python 3.10 or newer. (3.10.12 is the version every measurement in this repository ran on; `pyproject.toml` requires >=3.10.)
2. Create a virtual environment.
3. Install the selected extras, e.g. `pip install -e '.[dev,chroma,text,documents,web]'`.
4. Copy `.env.example` to `.env`; keep secrets out of source control.
5. Configure a local workspace root and data directory.
6. Set a vector backend and exact embedding model identifiers before enabling RAG.
7. Download/cache models during a deliberate preparation step before offline operation.
8. For the local agent, install/run Ollama locally and set `CONTINUUM_AGENT_MODEL` to a model already pulled.
9. Start with `continuum-mcp` and connect an MCP host using the sample configuration.
10. On Linux or macOS there is no protected key store, because DPAPI is Windows-only. Start with
    `CONTINUUM_ALLOW_PLAINTEXT_KEYS=1 continuum-mcp` to keep provider keys in a 0600 file with a
    warning, or keep keys out of the store entirely. Without the flag the server refuses to start
    and the message says this. On Windows nothing is needed.

## Suggested staged enablement

- Stage 1: MCP ping and workspace read-only tools.
- Stage 2: APS credentials and owner-run authentication validation; never run real APS calls in CI.
- Stage 3: one vector backend and text RAG.
- Stage 4: CLIP image indexing/search.
- Stage 5: DuckDuckGo search and safe page fetch.
- Stage 6: local Ollama agent with read/search tools.
- Stage 7: consider write approvals only after implementing an out-of-band approval broker.

## Diagnostics

- Missing optional dependency: install the extra named in the returned error.
- Missing model: set the configured model ID and ensure it is available/downloadable in the model cache.
- Vector backend mismatch: verify selected backend and model dimension; do not mix text and CLIP collections.
- Agent unavailable: confirm the Ollama process is listening on loopback and that the model is already pulled.
- Web fetch rejected: check the URL scheme, DNS/IP classification, content type, redirect chain, and configured response cap.

## Data recovery

Original source files remain the source of truth. Back up `CONTINUUM_DATA_DIR`, especially vector-store files and image assets. If an index becomes inconsistent, rebuild it from approved source files using the same model IDs and parser configuration. A fully automated export/import migration tool is not included in this revision.
