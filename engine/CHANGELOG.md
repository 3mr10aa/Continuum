# Changelog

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
