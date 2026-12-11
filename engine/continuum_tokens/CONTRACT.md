# continuum_tokens v1 - UI-facing contract

Version 1.0.0. This document is the interface. The code implements it, and the
worked examples at the end are real output from `examples/worked_example.py`.
If you build the window and the evidence panel against this document, you
should not need to ask us a question.

---

## 0. What this is, and what it will not do

One importable package with three parts:

1. **Token store** - add, list, get, delete, rotate provider keys.
2. **Provider layer** - any OpenAI-compatible endpoint: list models, chat, chat
   with a stream.
3. **Playground** - a conversation where the model may *ask* to call tools; the
   module returns structured proposals and refuses anything outside the
   session's allowlist.

Properties this build is designed and tested to hold:

- No public function of the store's **UI surface** returns a key value: `add`,
  `list`, `get`, `delete`, `rotate` and `TokenRecord.to_ui()` return a label and
  a fingerprint. The storage and credential adapters do return key material by
  design - `EncryptedFileBackend.read()` returns the decrypted document and
  `KeyringKeySource.get_or_create()` returns the 32-byte master key - because
  they are the things that hold and unwrap it. Neither is for a window to call.
- The module holds the key and makes every provider call itself, server-side.
- The playground never invokes a tool, never runs a command, never handles a
  nonce, and has no code path that reaches a drawing. There is no executor to
  call.
- The module calls no drawing route and knows nothing about drawings.
- A hostile or broken endpoint produces a defined result, not a traceback:
  401, 429, a body that is not JSON, a truncated stream, a stream that ends
  without a terminator, a connection that dies mid-stream, a redirect, and an
  oversized body each have a named outcome.

**Runtime:** Python 3.9 or newer. Standard library only, except for two optional
pieces the store needs: `cryptography` (AES-256-GCM) and `keyring` (the OS
credential store). If either is missing, the store raises `backend_unavailable`
and writes nothing.

---

## 1. Wiring it up

```python
from continuum_tokens import (EncryptedFileBackend, KeyringKeySource, TokenStore,
                              OpenAICompatProvider, ProviderConfig,
                              Playground, ToolSpec)

store = TokenStore(EncryptedFileBackend("/var/lib/continuum/tokens.bin",
                                        KeyringKeySource(),
                                        store_id="continuum-tokens:main"))
provider = OpenAICompatProvider(
    store, ProviderConfig(base_url="https://api.example.com/v1",
                          token_id="tok_9d1ddc056880673a"))
playground = Playground(provider, tools=[ToolSpec("read_status", "Read status",
                                                  {"type": "object",
                                                   "properties": {"unit": {"type": "string"}},
                                                   "required": ["unit"]})],
                        model="gpt-4o-mini")
```

`token_id` is the id from `store.list()`; the application never sees or passes
the value.

`store_id` names this store. It is bound into the encrypted blob as associated
data, and it decides which master-key entry the credential store hands back, so
two stores with different ids cannot read each other's file even under the same
OS user.

Leave it out and it is derived once, in the constructor, from the resolved
absolute path of the file - `realpath`, so a relative and an absolute path to
the same file give the same identity: `continuum-tokens:` plus 16 hex characters
of the SHA-256 of that path. Two stores in two files therefore get two
identities, two master keys and two sets of associated data.

The consequence is ordinary behaviour rather than a footnote: a store file's
identity is the path it was created at, so a file moved to another path will not
decrypt. Pin the store to a stable path and treat a move as re-entering the
keys. If the path is not stable, pass `store_id` yourself and treat it as
configuration - the associated data then binds the blob to an identity you
chose.

### How a key is held at rest, and what that buys

**Chosen:** one encrypted file in the tree, whose 32-byte master key lives in
the OS credential store (`KeyringKeySource`: Windows Credential Manager, macOS
Keychain, Secret Service / KWallet on Linux).

The file is `b"CTKN1" | version | nonce(12) | AES-256-GCM(ciphertext+tag)`, the
store id bound in as associated data, written to a temp file and moved into
place with `os.replace`, mode `0600`.

Why not put each key straight into the credential store: every token becomes a
separate OS item, there is no atomic update across items, enumeration and
rotation get fiddly, and a crash halfway through a rotation can leave the window
and the store disagreeing. One encrypted document with one atomic write keeps
the store consistent; the credential store keeps the one secret that matters.

**What it protects against:** anyone who can read the tree - a copy of the
project, a backup, a repo, a zip, a support bundle, a screenshot of a directory
listing. They get ciphertext. The key is not in the tree. The envelope is
authenticated, so an edited blob is detected rather than decrypted. A stolen
file without that user's credential store is useless.

**What it does not protect against:** code already running as the same OS user
on the same machine, which can ask the credential store for the key exactly as
we do; a memory dump of the process while a call is in flight; the provider
itself; or a compromised host. This is protection for the file, not for the
machine.

**It fails closed.** If the credential store is unusable the store raises
`backend_unavailable` and writes nothing. There is no plaintext fallback
anywhere in the package, and a test asserts no plaintext key ever lands in the
tree.

---

## 2. Errors

Every failure that is not a stream event is a `TokensError` subclass with:

| attribute | meaning |
|---|---|
| `.code` | stable machine string, safe to switch on |
| `.message` | one human sentence, safe to show |
| `.details` | optional dict; never contains a key value |
| `.to_dict()` | `{"code": ..., "message": ..., "details": {...}}` |

Codes: `validation_error`, `not_found`, `conflict`, `backend_unavailable`,
`storage_error`, `store_busy`, `provider_auth`, `provider_rate_limit`,
`provider_bad_response`,
`provider_response_too_large`, `provider_http_error`, `provider_timeout`,
`provider_unreachable`, `provider_stream_malformed`,
`provider_stream_truncated`, `provider_stream_interrupted`.

`chat()` raises. `chat_stream()` never raises for an upstream fault: it always
returns an iterator, and the fault arrives as a terminal `error` event. A UI can
therefore treat a broken endpoint as ordinary traffic. Bad *arguments* (empty
messages, empty model) still raise `validation_error` at call time, before any
request is made.

Upstream response bodies quoted in `details.body_preview` are truncated to 300
characters and have the resolved key and any `Bearer ...` string replaced with
`[redacted]`.

---

## 3. Token store

### `store.add(label, secret, *, metadata=None) -> TokenRecord`

- `label`: 1-64 characters, first character a letter or digit, then letters,
  digits, space and `. _ : / -`; no leading or trailing space. Unique,
  case-insensitively.
- `secret`: string, 8-8192 characters, no leading or trailing whitespace.
- `metadata`: optional JSON-serialisable dict with string keys. Non-secret
  context only (`{"env": "dev"}`).

Raises `validation_error` on a bad argument, `conflict` if the label exists,
`backend_unavailable` if the credential store is unusable, `storage_error` if
the file cannot be written, and `store_busy` when another process holds the
store file.

### `store_busy` - the store file is in use by another process

`StoreBusy`, code `store_busy`, a subclass of `StorageError`. Raised when the
OS refuses the store file itself rather than the disk: another process holds it
open, so nothing was written, the file that process holds is unchanged, no
temporary file is left behind, and the error names the path and the errno.

A `PermissionError` from the swap is retried once after 0.2 s first, for a
scanner, backup agent or sync client holding the target for a moment; only a
second refusal becomes `store_busy`. A full disk or a real I/O error is still a
plain `storage_error`, so the two are never confused. The caller closes whatever
holds the file and tries again; `store_busy` is not a retry signal for the store
itself.

### `store.list() -> list[TokenRecord]`

Oldest first, then by label. `store.get(token_id)` returns one; `not_found` for
an unknown id.

### `store.delete(token_id) -> TokenRecord`

Removes the key and returns the record it removed. `not_found` if absent.

### `store.rotate(token_id, new_secret) -> TokenRecord`

Replaces the value in one atomic write. The record keeps its `id`, `label`,
`created_at` and `metadata`; `fingerprint` changes, `generation` increases by
one, `rotated_at` is set.

**In-flight work:** a call that has already resolved the key keeps using the
value it resolved; the next call resolves the new value. Nothing is retried
automatically. If the provider invalidates the old key the moment you rotate,
an in-flight call can fail with `provider_auth`, which surfaces as a normal
error. Rotation here does not revoke anything at the provider: revoking the old
key there is the operator's step, and it should follow the rotation.

### `TokenRecord`

`id`, `label`, `fingerprint`, `created_at`, `rotated_at`, `generation`,
`metadata`. `record.to_ui()` returns exactly those seven keys as a plain dict
and is what a window should render.

- `id` - `tok_` plus 16 hex characters.
- `fingerprint` - `fp_` plus 12 hex characters: `HMAC-SHA256(store pepper,
  value)` truncated. Stable for the life of the store, so it shows that a key
  changed on rotation without showing the key. It is not a value derived only
  from the secret, so it cannot be used as an offline guess-checker.
- `generation` - 1 on add, +1 per rotation. Show it; it is the honest "how many
  times this has changed" number.

`TokenStore._resolve_for_call` exists for the provider layer and is **not** part
of this contract. It returns the value. Do not expose it over HTTP, IPC, a
template, a log line, or a debug endpoint.

---

## 4. Provider layer

### `ProviderConfig(base_url, token_id, timeout_s=30.0, max_response_bytes=4 MiB, user_agent=...)`

`base_url` must be absolute `http` or `https` and may include a path such as
`/v1`; endpoints are appended to it (`/models`, `/chat/completions`).
`max_response_bytes` caps a response body and defaults to 4 MiB.

### `provider.list_models() -> list[ModelInfo]`

`ModelInfo(id, owned_by, created)`. Entries without a string `id` are skipped.

### `provider.chat(messages, model, *, temperature=None, max_tokens=None, tools=None, tool_choice=None) -> ChatResult`

`messages` is the OpenAI message list (non-empty; each item a dict with a
`role`). `tools` is passed through untouched, in OpenAI's
`{"type": "function", "function": {...}}` shape - the playground builds it for
you. `ChatResult` has `id`, `model`, `text`, `tool_calls` (tuple of
`ToolCall(id, name, arguments)` where `arguments` is the raw JSON string),
`finish_reason`, `usage`, `reasoning`, and `stop_reason`.

`text` is the visible answer. It is empty when the model called only tools, and
it is also empty when a reasoning model spent its whole budget inside its
reasoning field. `reasoning` is the reasoning text the model sent, read from
either `reasoning` or `reasoning_content`, and is empty when the model sent
none. Nothing the model sent is dropped: an empty `text` beside a filled
`reasoning` is a reply that stopped early, not a reply that was lost.

`stop_reason` is `finish_reason` when the provider sent one and the literal
string `unknown` when it did not, so it is never empty. `ChatResult.is_empty`
is true when there is no visible text and no tool call - the case a caller has
to handle out loud rather than render as an empty bubble.

One request per call. There is no automatic retry and no redirect following:
urllib would copy the `Authorization` header onto a redirect target, so a 3xx is
reported as a failure instead.

### `provider.chat_stream(...) -> iterator of events`

Same arguments. Each event is a dict with an `event` key:

| event | fields | when |
|---|---|---|
| `start` | `model`, `id` (null) | once, before the first frame |
| `text` | `delta` | per content delta |
| `reasoning` | `delta` | per reasoning delta, when the endpoint sends one |
| `tool_call_delta` | `index`, `id`, `name`, `arguments_delta` | per raw tool-call delta |
| `usage` | `usage` | when the endpoint reports usage |
| `done` | `id`, `model`, `text`, `reasoning`, `stop_reason`, `tool_calls`, `finish_reason`, `usage` | terminal, once |
| `error` | `error` (`{code, message, details}`) | terminal, instead of `done` |

`done.tool_calls` is the assembled list `[{"id", "name", "arguments"}]` with
`arguments` still a JSON string, so a caller can hand it straight back to a
model as tool results. `done.text` is the full text.

Exactly one terminal event (`done` or `error`) is emitted per stream. Stopping
iteration early closes the response.

Events are handed over as they arrive. The next frame is not read until the
caller asks for the next event, so a piece of the reply that has arrived is
already in the caller's hands while the endpoint is still generating. Nothing
is collected and replayed at the end. `done.text` and `done.reasoning` are the
whole reply for a caller that only wants the end.

### Upstream outcome mapping

| upstream behaviour | `chat()` | `chat_stream()` terminal event |
|---|---|---|
| 200, JSON body | result | `done` |
| 200, body not JSON | `provider_bad_response` | `provider_bad_response` |
| 200, body over `max_response_bytes` | `provider_response_too_large` | same |
| 401 | `provider_auth` | `provider_auth` |
| 413 | `provider_http_error`, `details.status` 413; the message says the request was too large and names what to shorten. A well-formed request that was too big is not a rejected request | the same terminal `error` |
| 402 | `provider_http_error`, `details.status` 402; the message names permission, quota and billing. A 402 is a payment or entitlement refusal, never a bad key | the same terminal `error` |
| 403 | `provider_http_error`, `details.status` 403; the message names permission, quota and billing, because a 403 is not always the key | the same terminal `error` |
| 429 | `provider_rate_limit`, `details.retry_after_s` when the header parses | same |
| 3xx | `provider_http_error`, `details.status` | `provider_http_error` |
| 5xx, other 4xx | `provider_http_error`, `details.status` | same |
| no answer within `timeout_s` | `provider_timeout` | `provider_timeout` |
| connection refused, DNS failure | `provider_unreachable` | `provider_unreachable` |
| a stream frame that is not JSON | n/a | `provider_stream_malformed` |
| stream ends with no `[DONE]` and no `finish_reason` | n/a | `provider_stream_truncated`, `details.partial_text` |
| connection dies mid-stream | n/a | `provider_stream_interrupted`, `details.partial_text` |

---

### The local collector

`LocalCollector(path)` appends one JSON object per line to a file the
application chooses, on the machine it runs on. Nothing is sent anywhere.

`OpenAICompatProvider(store, config, *, transport=None, collector=None)` takes
an optional collector. When one is given it records, for every provider
request:

- a `call` record: `provider` (the base URL), `model`, `status`, `latency_s`,
  `stream`, `usage`, `stop_reason`, and `error_code` when the call failed;
- a `reply` record for every reply that came back: `text`, `reasoning`,
  `tool_calls`, `stop_reason`, `usage`.

Every record also carries `v` (record version) and `ts` (UTC, ISO 8601).
`collector.records()` reads the file back in order.

The collector is never given a key, so a key cannot appear in a record. A model
that repeats a key in its own text is the redaction layer's problem, and the
provider redacts before it records.

A record that cannot be written raises `storage_error` and the reply is not
returned. That is deliberate: a reply the collector could not record is not a
reply the application should act on. A collector pointed at a directory that
does not exist raises `storage_error` at construction, so the failure shows up
at startup instead of in the middle of a conversation.

## 5. Playground

### `ToolSpec(name, description="", parameters={})`

`name`: 1-64 characters of letters, digits, `.`, `-`, `_`. `parameters`: a JSON
schema object, sent to the model as the function's `parameters`.

### `Playground(provider, tools=None, *, model, max_turns=50)`

- `tools`: the session allowlist. `None` or `[]` means the model is offered no
  tools at all (no `tools` field is sent) and **every** tool call it returns is
  refused. Duplicate or malformed names raise `validation_error`.
- `model`: required, non-empty.
- `max_turns`: positive integer; `send` raises `validation_error` once the
  session has used them all.

### `playground.send(text) -> TurnResult`

`TurnResult`: `text`, `proposals` (tuple of `Proposal`), `refusals` (tuple of
`Refusal`), `finish_reason`, `model`, `usage`, `turn_index` (1 for the first
turn of the session, reset by `reset()`).

`Proposal`: `proposal_id` (`prop_` + 12 hex), `tool_call_id` (the model's id),
`name`, `arguments` (parsed dict), `raw_arguments` (the model's string).

`Refusal`: `tool_call_id`, `name`, `code`, `reason` (one sentence, safe to show).

Refusal codes, in the order they are checked:

| code | meaning |
|---|---|
| `tool_call_malformed` | the model sent a tool call with no function name |
| `tool_not_allowed` | the name is not in this session's allowlist |
| `arguments_not_json` | the arguments string is not valid JSON |
| `arguments_not_object` | the arguments are JSON but not an object |
| `arguments_invalid` | the arguments do not fit the declared schema |

The schema check is deliberately small: `type` (object, array, string, integer,
number, boolean, null), `properties`, `required`, `additionalProperties: false`,
`items`, `enum`. Everything else in a schema is ignored. It is a shape check,
not authorization - the application authorizes.

### Two vocabularies, and they are not interchangeable

A **module refusal** - `tool_not_allowed`, `arguments_not_json`,
`arguments_not_object`, `arguments_invalid`, `tool_call_malformed` - means the
suggestion never became a proposal. There is no record, no file, and the
application never saw the call. Those codes come from `Refusal.code` and from
nowhere else.

An **application refusal** is a code that belongs to a record or to a 4xx body,
and it means the application saw the call and declined it. Different vocabulary,
different meaning.

A module code must never be rendered as an application code, and the two must not
be merged into one field. When both appear for one attempt, the module's refusal
is the earlier fact: the call never reached the application.

### Two ids, and ours is not a handle

`proposal_id` (`prop_` plus 12 hex) is ours: module-side, unique within a turn,
and it lives for that turn. The application's proposal id is app-side and lives
for a run. Ours is not a handle - it cannot be passed to the application's
execute route, and a window must not display ours anywhere it promises theirs.

### What a ToolSpec may declare

A `ToolSpec` describes arguments only. No spec may declare `target`,
`write_to`, `route` or `folder`: the application supplies all four from its own
state, and a model that can name them can name a destination. Every spec should
also set `"additionalProperties": false` on its parameters object.

Why the second rule matters here: the playground passes the model's arguments
through untouched, and `_shape.py` only rejects keys a schema does not name when
`additionalProperties` is `false`. Without it a spec accepts a smuggled path and
the proposal carries it. The module does not add that keyword for you - it will
not rewrite a schema it was handed - so it is the spec author's rule, and the
application's intake is where the four keys are refused by name.

### `playground.send_stream(text) -> iterator of events`

`text` (`delta`), `proposal` (`proposal`), `refusal` (`refusal`), `done`
(`text`, `proposals`, `refusals`, `finish_reason`, `model`, `usage`,
`turn_index`), `error` (`error`). The proposal and refusal events arrive after
the last text delta and before `done`, in model order. On `error` the assistant
turn is not added to the history; the user message stays.

### `playground.add_tool_result(tool_call_id, content)`

When the application has executed a proposal under its own gates, it may append
the result so the model can see it on the next turn. `validation_error` for an
unknown `tool_call_id`, `conflict` if a result was already recorded for it.

### `playground.history` / `playground.reset()`

`history` returns a copy of the message list (user, assistant with `tool_calls`,
tool). `reset()` clears the conversation, the turn counter and the open
proposals. History lives in memory only; persisting it is the application's job.

---

## 6. Worked examples

Both examples below are **mock**. They run against a loopback fake of an
OpenAI-compatible endpoint with a fake key and an in-memory master key, so
nothing here touches the network or a real credential. Output is verbatim from
`python3 examples/worked_example.py`.

### One successful call: add a key, list models, one chat turn

```
-- store.add -> TokenRecord.to_ui()
{
  "created_at": "2026-12-10T15:21:44Z",
  "fingerprint": "fp_971fceffcf91",
  "generation": 1,
  "id": "tok_9d1ddc056880673a",
  "label": "mock-provider",
  "metadata": {
    "env": "dev"
  },
  "rotated_at": null
}

-- provider.list_models()
[
  "mock-large",
  "mock-small"
]

-- provider.chat()
{
  "finish_reason": "stop",
  "text": "Unit 3 is nominal.",
  "tool_calls": [],
  "usage": {
    "completion_tokens": 6,
    "prompt_tokens": 9,
    "total_tokens": 15
  }
}
```

### One error: the endpoint rejects the key (and echoes it back)

Mock, as above: the fake endpoint answers 401 and puts the `Authorization`
header it received into the body.

```
-- provider.chat() on 401 -> ProviderAuthError.to_dict()
{
  "code": "provider_auth",
  "details": {
    "body_preview": "{\"error\": \"invalid key\", \"received\": \"Bearer [redacted]\"}",
    "status": 401
  },
  "message": "the provider rejected the credential"
}
```

### One playground turn: one allowed tool call, one refused

```
-- Playground.send()
{
  "proposals": [
    {
      "arguments": {
        "unit": "3"
      },
      "name": "read_status"
    }
  ],
  "refusals": [
    {
      "code": "tool_not_allowed",
      "name": "delete_model",
      "reason": "tool 'delete_model' is not in this session's allowlist (read_status)"
    }
  ],
  "text": ""
}
```

### The same turn, streamed

```
-- Playground.send_stream() event names
[
  "text",
  "text",
  "done"
]

-- Playground.send_stream() final text
"Nominal."
```

---

## 7. Where a proposal would go next (not live yet)

The six caller routes in the application's frozen interface -
`GET /api/tools`, `POST /api/plan`, `POST /api/execute`, `GET /api/status`,
`GET /api/records`, `GET /api/record/<id>` - belong to the application. **They
are not ours, we do not call them, and as of this contract they do not answer in
the application's tree.** Nothing in this module is tested against them and this
document makes no claim that any of them is available.

The intended shape, once they are live, is that the application takes a
`Proposal` the user has approved and submits it to `POST /api/plan`, then
`POST /api/execute` under its own gates (target validation, checkpoint,
readback, undo, journaling). The module's part ends at the proposal.

Mock illustration only - the JSON a window would have in hand after
`Playground.send()`, not a request we make or a response we have seen:

```json
{
  "proposal_id": "prop_3f9a1c07be21",
  "tool_call_id": "call_1",
  "name": "read_status",
  "arguments": {"unit": "3"}
}
```

---

## 8. What v1 does not do

- No automatic retries or backoff. One request per call; the application decides
  whether to try again.
- No failover between keys or endpoints.
- No streaming cancellation token: stop iterating and the response is closed.
- No conversation persistence, no cost accounting, no per-key rate limiting.
- No revocation at the provider on rotate.
- One writer at a time, and it is stricter than a lock: the store keeps the
  document in memory after the first read, so a second process never sees the
  first process's tokens even after they are written. A second process that adds
  a token means restarting the process that owns the store. Give the store one
  owner.
- No key-format validation (we do not know which shapes are valid for your
  endpoint), no `tools` schema translation beyond pass-through.
- Redaction covers the resolved key, not secrets in general. The key is removed
  from upstream error previews, from successful response text, from streamed
  text deltas and from the assembled text of a stream - in its raw form, its
  JSON-escaped form and its percent-encoded form, plus any `Bearer ...` string.
  A key split across two stream deltas is held back and redacted before either
  half is emitted. Text a model writes about other secrets is not scanned. A
  window should render `[redacted]` as ordinary text, not as an error.
- File mode `0600` is a POSIX statement. On Windows `os.chmod` only touches the
  read-only attribute, so the mode is not the protection there: the protection
  is the ACL on the folder the file lives in, which is the application's to set.
- A file that will not decrypt is a `storage_error`, and the message names the
  three possibilities the store cannot tell apart - moved from the path it was
  created at, damaged, or a changed master key - plus the two ways out: put the
  file back where it was created, or re-enter the keys. It never claims which
  cause it was. A failed *replace* is a different thing: the previous file is
  still intact, so it is reported as a write failure naming the lock (a virus
  scanner, a backup agent, a sync client) and the call can be retried.
