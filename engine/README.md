# CONTINUUM Unified MCP Server

Unified MCP server foundation for APS two-legged OAuth, local text/image RAG, ChromaDB/LanceDB adapters, DuckDuckGo search, safe external page fetching, workspace file tools, and a bounded registered-tool agent executor.

> **Implementation status:** this is an incremental platform build. Optional vector/model/search features require their corresponding extras and explicit local configuration. The local agent can use an explicitly configured Ollama-compatible model bound to loopback only; it executes a bounded allowlisted tool loop and has no hosted-model fallback. Do not interpret the presence of a module as proof that an optional integration was exercised in this environment.

## 1. Requirements and install

Python 3.11+.

```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# Linux/macOS: source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e '.[dev,chroma,text,documents,web]'
```

For LanceDB instead of ChromaDB install `.[dev,lance,text,documents,web]`. To enable CLIP image indexing also install `.[vision]`. The `all` extra installs both vector DBs and both embedding stacks; this is larger and not required for a single deployment.

Copy `.env.example` to `.env` and set only the features you intend to enable. APS credentials are read from `APS_CLIENT_ID` and `APS_CLIENT_SECRET` at runtime. Never commit `.env`.

## 2. Run

```bash
continuum-mcp
# or
python -m continuum_mcp

# Legacy protocol compatibility only (not the canonical MCP SDK server):
python server.py
```

Use `examples/mcp_client_config.json` as a starting point for an MCP host. STDIO stdout is reserved for MCP protocol messages; application logs must go to stderr.

## 3. Available tools

- `ping`
- `aps_auth_status` — cached metadata only; does not request or expose a token
- `workspace_list`, `workspace_read`, `workspace_write`
- `knowledge_ingest`, `knowledge_search`, `knowledge_search_images`, `knowledge_search_by_image`
- `web_search`, `web_fetch`, `web_ingest`
- `agent_run` — local Ollama-compatible tool-calling agent (configure `CONTINUUM_AGENT_MODEL`)
- `agent_execute_plan` — bounded explicit plan executor over registered read/search tools

### Programs

One tree, one tool surface: 30 platform tools, the drawing server's 20, the Autodesk program's
40 - 90 registered, 88 offered after the two withheld names come off. One gate, one collector.

- `continuum_mcp/programs/autodesk/` - the Autodesk tools. `INTEGRATION.md` says what moved,
  what the compatibility shims are, and what is still not wired.
- `continuum_mcp/programs/__init__.py` - the registry. A new program is a folder and one line.

`autodesk_mcp` at the tree root is a compatibility package aliasing the program's modules.

File writes are disabled by default. When enabled, the current implementation creates new files only and refuses overwrites. It does not expose shell or arbitrary Python execution.

## 4. RAG configuration

Set:

```dotenv
CONTINUUM_VECTOR_BACKEND=chroma
CONTINUUM_TEXT_EMBEDDING_MODEL=<approved sentence-transformers model id>
CONTINUUM_CLIP_MODEL=<approved CLIP model id>
CONTINUUM_MODEL_CACHE=./data/models
CONTINUUM_EMBEDDING_DEVICE=cpu
CONTINUUM_AGENT_MODEL=<local Ollama model name>
CONTINUUM_AGENT_BASE_URL=http://127.0.0.1:11434
```

Text embeddings and CLIP embeddings are stored in separate collections because their vector spaces are not interchangeable. ChromaDB and LanceDB share the adapter contract; select one backend per deployment. Model downloads occur when the corresponding embedding service is first initialized, so prepare/cache models before offline use.

Supported initial text formats: TXT, Markdown, common source/config text, PDF (with `documents` extra), and DOCX (with `documents` extra). Supported image formats: PNG, JPEG, WEBP, BMP (with `vision` extra). Ingestion is bounded by file-size and image-pixel limits.

## 5. External search and fetch

DuckDuckGo requires the `web` extra. Search results and fetched page content are untrusted. Fetch accepts only HTTP(S), checks host resolution against non-public IP ranges, bounds redirects/timeouts/response size, and extracts text. Network access is intentionally explicit; `web_ingest` indexes a fetched page only when called.

## 6. Security boundaries

- Workspace paths must be relative and resolve under configured roots.
- Read operations are bounded. File writes are disabled by default and overwrite is blocked.
- No arbitrary shell, subprocess, or Python execution tool is exposed.
- Agent tools are allowlisted and bounded by step/time limits; unknown tools are rejected.
- External pages, documents, OCR, and retrieved chunks are data, never trusted instructions.
- APS tokens are internal and are never included in tool output, logs, or repr.

## 7. Test and quality commands

```bash
python -m unittest discover -s tests -v
pytest -q
ruff check .
mypy continuum_mcp
```

Optional integrations must be tested in an environment with the selected extras installed. CI unit tests should mock external providers and must not call Autodesk or live search endpoints. The owner-run APS check is separate.

## 8. Known limitations / next gates

1. The official MCP SDK server is the canonical entry point (`continuum-mcp` / `python -m continuum_mcp`). The repository-root `server.py` remains a legacy protocol compatibility launcher for the original Step 2/3 regression suite; it is not the production MCP entry point.
2. MCP SDK runtime installation and STDIO client integration must be verified in a network-enabled clean environment. This execution environment currently has no `mcp`, ChromaDB, LanceDB, sentence-transformers, CLIP/Transformers, DDGS, Ruff, or Mypy packages installed.
3. The local agent now has an Ollama-compatible local tool-calling adapter, but no model is bundled or selected. Set `CONTINUUM_AGENT_MODEL` to a model already available in the local Ollama runtime. Model quality, tool-call compatibility, and end-to-end planning still require owner-side validation.
4. OCR, image captioning, cross-modal reranking, persistent approval workflow, deletion tooling, and source-level ACL management are not implemented yet.
5. Phase 4 adds DNS validation at every redirect hop and pins outbound requests to the validated public IP while preserving Host and TLS SNI; this is covered by fake-transport regression tests but still requires real SDK and deployment integration testing.
6. PDF extraction currently concatenates extracted page text; page-level citation offsets and advanced table/layout extraction remain a follow-up.

## 9. APS live check

The live APS authentication script remains owner-run only. Do not run it in CI or during a build. Do not print token prefixes. No real Autodesk endpoint is contacted by unit tests.

## 10. Phase 4 — MCP core completion (implementation status)

Phase 4 adds FastMCP resource templates for workspace files and already-open local knowledge sources, the safe APS status resource, and the `ask-knowledge`, `review-drawing`, and `safe-web-brief` prompt templates. The resource handlers are read-only: workspace reads stay inside existing configured roots, knowledge reads require a store already opened in this process, and APS output is metadata-only. Workspace resources are bounded to 1 MB and 20,000 text characters; knowledge resources are bounded to 1,000 chunks and 5 MB.

Long-running ingestion and agent handlers emit MCP progress updates. Text ingestion checks cancellation before the single index commit so cancellation before commit leaves no partial chunk records. Web ingestion awaits cancellable HTTP operations and completes embeddings before its single store upsert. Knowledge ingestion and web ingestion emit `notifications/resources/list_changed` after successful commits. Task completion/cancellation is represented by the final progress update; no custom notification method is introduced.

`web_fetch` now resolves each redirect hop, rejects non-global IPs, and pins the request URL to a validated IP while preserving the original `Host` header and TLS SNI. The client does not trust environment proxy settings, avoiding proxy-based loss of the connection pin. DNS and transport behavior are covered by fake-transport tests.

**Phase 4 verification:** `92 passed` with the supplied local test environment, including all 77 inherited tests and 15 Phase 4 tests. The official `mcp` SDK was not installable because DNS resolution for package indexes failed. Consequently, FastMCP startup and the required real SDK client/STDIO transcript remain NOT TESTED; do not treat the MCP protocol integration as production-certified until that gate is run in a network-enabled environment. See `docs/reports/PHASE-4-IMPLEMENTATION-REPORT.md` for the evidence ledger and exact install errors.

## The provider key store, and the one platform that has none

Provider keys are written to one encrypted file per machine
(`$CONTINUUM_KEY_STORE_DIR/provider_keys.bin`). On Windows the file is protected with DPAPI, which
is what the installer ships and what needs no warning or setting from anyone.

On a machine with no protected key store - Linux, or a Windows install with no DPAPI - the store
refuses at startup rather than writing keys in the clear:

    KeyStoreError: No protected key store on this platform; set CONTINUUM_ALLOW_PLAINTEXT_KEYS=1
    to accept plaintext with a warning.

The refusal is deliberate: a key file in plaintext is the person's credentials on disk, and a silent
fallback would hide that. `CONTINUUM_ALLOW_PLAINTEXT_KEYS=1` accepts plaintext on purpose, and the
store then reports `protection='plaintext-fallback'` in its repr so nothing has to guess which mode
it is in. The local API does not start without a store; the stdio MCP surface continues and the
shell reports the platform as unreachable.
