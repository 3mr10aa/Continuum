# Changelog

## Unreleased - the model path: what a model is told, what it remembers, what it leaves

Six fixes and one shell change, each with a test that fails without it.

- **The chat model is told what it is** (`continuum_mcp/chat_instructions.py`, `http_api.py`):
  the chat route sent the formatting contract and nothing else, so a greeting came back as
  "I am a cloud model, how can I help you inside Continuum" - a true description of the one
  system line it had been given. The route now sends, after the contract, who the model is,
  what this program can actually do (the same `GROUPS` table the MCP instructions use), how to
  open a conversation (one line and up to three reachable options, in the shape the owner
  wrote), how to write, and what a turn leaves behind. The caller's own system message still
  follows ours and is never rewritten.
- **The local model is no longer told only "أجب بالعربية."** (`manifest.py` unchanged,
  `chat_instructions.LOCAL_IDENTITY`): the 0.6B gets one Arabic line with the identity in it,
  because the opening answer was the worst thing it wrote.
- **The instructions are recorded** (`http_api.py`): a turn recorded the provider, the model and
  the attachments, and never the instructions the model was handed, so "the instructions are
  empty" could be neither proved nor refuted. Every turn now carries a hash of the stable
  blocks, and the text is written once per distinct version, with the memory's size beside it.
- **One memory every model reads from, with no embeddings** (`continuum_mcp/memory.py`,
  `http_api.py`): the collector wrote every reply and nothing read it back. A turn is now
  written as one record - the question, the answer, the model, the tools that ran, the files
  that were touched, the status - and the turns of this conversation, plus the last few of the
  conversations before it, are put in front of the next model. It is plain JSONL in the
  collector the app already writes: `orchestration/history.py` needs a sentence-transformer and
  a vector store, and neither is in `requirements-lock-win.txt`, so that index cannot answer on
  a shipped machine.
- **A turn is stored with the question beside the answer** (`collector.py` unchanged,
  `memory.turn_record`): `record_reply` stored the answer alone, and the `chat_request` record
  stored neither, so no reader could rebuild a conversation from the log.
- **Redaction knows the default provider's key prefix** (`security/redaction.py`): `gsk_` was
  not in the pattern list, so a Groq key - the default provider in this build - pasted into the
  chat was written to the collector in the clear while the collector's docstring promised no
  key is ever stored. `tgp_`, `xai-` and `hf_` were missing for the same reason.
- **The program opens the chat, not the model** (`shell-slint/src/main.rs`, `chat_instructions.py`):
  an empty conversation starts with his own line - «أهلاً أنا كونتينيوم هنا لمساعدتك يا بشمهندس —
  تحب نبدأ بإيه؟» - and three things this build can do (a drawing in the Core, the Arena, a file
  in the workspace). It is written into the conversation file once, so the model that answers
  the first real message reads it. The instruction that used to ask a model to write a greeting
  now tells it the opposite: the line is not yours to write.
- **A round of the arena goes into the same memory, and writes its report**
  (`http_api.py` `_remember_run`, `_run_view`; `shell-slint/src/main.rs`): the round's question,
  how many models answered, the judge's verdict and why, in the collector beside the chat turns.
  The shell writes one report file per round in the folder the Reports page reads - the page
  existed and nothing had ever written there, so the tab was empty whatever the app did.
- **The shell sends the conversation, not one message** (`shell-slint/src/main.rs`): every turn
  was `{"message": …}` with no history and no session id, so the engine could not tell one
  conversation from another and the model began each turn from zero. The shell now sends the
  conversation it already keeps on disk (the last forty turns) and the conversation's own id.


## Unreleased - section 3 of the 18 December review

Five fixes, each with a test that fails without it.

- **Approval question rendered** (`server.py`, `agent_execute_plan`): the plan question asked
  "Execute this plan of {n} steps?" and replaced `{v}`, so the person saw the placeholder. All nine
  question templates are f-strings now.
- **One tool registry** (`agent/chat_tools.py`, `server.py`): the chat catalogue called
  `create_mcp_server()` to read the tool list, building a second full server (0.237s) and a second
  runtime. It reads `offered_tools()` now, and the registry is rebuilt only when the paths the
  build bakes in change.
- **model_health.json serialised** (`http_api.py`): read-modify-write under a cross-process lock,
  atomic replace, and a failed write logged instead of swallowed.
- **Key store read paths** (`security/keystore.py`): constructing the store no longer creates its
  directory, and the fingerprint is recorded at save time so listing providers no longer decrypts
  every key.
- **Permission scope** (`http_api.py`, `security/permission.py`): a sentence about one chat is no
  longer written as the project-wide grant in either direction, the chat is passed as context, and
  the reader understands "الأتمتة" and words carrying a shadda.
- **Read-only workspace** (`filesystem/workspace.py`): constructing it creates no directories, and
  a read no longer opens the audit file.

Compatibility: the key store file format gained a fingerprint beside the ciphertext. The old shape
(bare ciphertext) still loads, and a read never rewrites it.
