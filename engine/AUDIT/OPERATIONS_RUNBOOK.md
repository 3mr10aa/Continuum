# Operations runbook - the engine on one machine

## Run

    cd engine
    python3 -m continuum_mcp.server                 # MCP on stdio + the local HTTP surface
    CONTINUUM_API_ONLY=1 python3 -m continuum_mcp.server   # HTTP only (what the shell launches)

The HTTP surface writes `session.json` (port, pid, version, token, endpoint, created_at, 0600).
A second instance refuses to overwrite a live one; `_pid_alive` decides.

## Check

    GET /v1/health          with: Authorization: Bearer <token from session.json>

It answers the pid, the version, whether the pid is alive, and the key-store path - never a key.

## Diagnose

- `data/run_log/*.jsonl` - the append-only record, redacted at write.
- `data/collector/*.jsonl` - one sink for replies, questions, key events, refusals.
- `data/model_health.json` - what each provider did with each model id. Written under
  `model_health.lock`; a failed write is a `model_health_write_failed` row in the run log, not a
  silence.
- `data/automation_unmatched.log` - every sentence the permission reader did not understand,
  verbatim, with the chat it was typed in. This file is how the vocabulary grows.

## Recover

- Corrupt key store: it refuses to load and says so; move it aside and save the keys again.
  Nothing is overwritten while it cannot be read.
- Stale session: delete `session.json` when no engine is running.
- A refused grant or revoke is a 403 with the reason in `error.message`, and a
  `permission_denied` row in the run log.

## Upgrade

`engine/version.txt` is the one place the version is written; `pyproject.toml` reads it. No
migration steps exist for the persisted files in this pass - that is an open item.
