# Route inventory - read from the handler's own dispatch

Source: `continuum_mcp/http_api.py`, the `rest == [...]` comparisons in `Handler._get` and
`Handler._post`. Auth on every route: the bearer token from `session.json` plus the Host guard
(`_authorised`). Validation, side effects and tests are recorded where they were inspected in
this pass; `-` means not inspected yet.

| method | route | notes |
|---|---|---|
| GET | `/v1/health` | reads the session file; key_store_path only, never a key |
| GET | `/v1/providers` | no key decrypted after SEC-005; 10,000-row run-log read (REL-003, open) |
| GET | `/v1/local` | - |
| GET | `/v1/audio/state` | - |
| GET | `/v1/history` | - |
| GET | `/v1/log` | 10,000-row run-log read |
| GET | `/v1/definitions` | - |
| GET | `/v1/geometry` | - |
| GET | `/v1/local-model` | - |
| GET | `/v1/terms` | - |
| GET | `/v1/settings/automation` | - |
| POST | `/v1/definitions` | - |
| POST | `/v1/solid` | - |
| POST | `/v1/settings/automation` | settings surface; `automatic` required |
| POST | `/v1/audio/transcribe` | - |
| POST | `/v1/audio/state` | - |
| POST | `/v1/local/prepare` | - |
| POST | `/v1/local/cancel` | - |
| POST | `/v1/local/select` | - |
| POST | `/v1/chat` | no idempotency key (CON-003, open) |
| POST | `/v1/plan` | - |
| POST | `/v1/images` | - |
| POST | `/v1/terms` | - |
| POST | `/v1/permissions/grant` | automation setting must be on; a chat-scoped sentence is refused (SEC-006) |
| POST | `/v1/permissions/revoke` | an 'enable' sentence is refused (test added) |
| POST | `/v1/runs` | may call the provider from inside the handler (CON-004, open) |
