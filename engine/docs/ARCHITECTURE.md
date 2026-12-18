# CONTINUUM Platform Architecture

## Runtime boundaries

- `continuum_mcp.server` is the canonical MCP SDK entry point.
- `legacy_protocol.py` and root `server.py` preserve the prior custom protocol for regression compatibility only.
- `aps/` owns asynchronous APS two-legged OAuth. It is independent of RAG and external web access.
- `knowledge/` owns parsing, chunking, indexing, retrieval, and source provenance.
- `embeddings/` owns the text sentence-transformer adapter and shared CLIP text/image embedding adapter.
- `vectorstores/` owns the common adapter contract and ChromaDB/LanceDB implementations.
- `web/` owns DuckDuckGo search and bounded public-page fetching.
- `filesystem/` enforces workspace roots and file operation limits.
- `agent/` owns tool registration, policy, bounded orchestration, and the optional Ollama-compatible local model loop.

## Data flow

1. MCP tool validates inputs and delegates to a service.
2. Local file operations resolve under configured workspace roots.
3. Text chunks use the configured sentence-transformers model and `continuum_text` collection.
4. Image assets use CLIP and `continuum_clip`; text and CLIP vectors are never compared directly.
5. Retrieval results retain source IDs, URI, modality, and metadata.
6. External web pages are fetched only on request; `web_ingest` is a separate explicit operation.
7. The local model can call only registered tools. It cannot add tools or change the policy engine.

## Vector store selection

Set `CONTINUUM_VECTOR_BACKEND=chroma` or `lancedb`. One backend is active per process. Both adapters implement `upsert`, `query`, `delete`, and `close`. The adapter conformance suite and actual database integration must be run after installing the relevant extra; those database packages were unavailable in the current build environment.

## Agent

Set `CONTINUUM_AGENT_MODEL` to a model already available in the local Ollama server. The configured endpoint must be HTTP loopback. No hosted model fallback exists. The agent has a bounded number of tool calls, validates tool schemas, blocks unknown tools, suppresses raw exception details, and stops repeated identical calls. The first release agent tool set is read/search-oriented; it does not expose shell, Python, file deletion, or file overwrite.

## The HTTP chat stream (`POST /v1/chat`)

The route answers as server-sent events. The event names the shell parses are:

| event | payload | when |
|---|---|---|
| `delta` | `{"text": ...}` | a piece of the answer, as it arrives |
| `log` | `{"event": ..., ...}` | a fact about the turn: `model_call`, `tool_call`, `empty_reply`, `tool_step_limit`, `reply_cut_short` |
| `notice` | `{"model_refused"\|"fell_back_from", ...}` | the engine moved to another model, and which one |
| `error` | `{"code", "message"}` | the turn failed, with the reason the provider gave (redacted) |
| `done` | `{"text", "session_id", "set_aside", "model", "usage"}` | last event of a successful turn |

**A turn that may call a tool is not streamed word by word.** The reply arrives whole, the tools
run, and the answer is emitted after them. Streaming a tool turn means carrying tool-call deltas
through the stream and holding the turn open across several model calls, which is a separate
change; until it exists this is the honest order - tools work, and the words arrive at the end of
the turn rather than during it. The tool calls themselves are visible as they happen, one `log`
event with `event: tool_call` per call, so a turn that runs a tool is not silent.

A turn may try at most `MAX_FALLBACKS` (3) other models before it gives up and says so; each
switch is a `notice` and a `model_fallback` row in the run log.
