# Threat model - the local engine

## Assets

1. Provider API keys (DPAPI-protected on Windows; plaintext only when explicitly allowed).
2. The automation setting and scope grants - the difference between "asks me first" and "acts".
3. The bearer token in `session.json`, which is the whole authority of the HTTP surface.
4. The run log and collector: prompts, replies, tool calls, refusals.
5. The person's files, reachable through the workspace tools.

## Trust boundaries

- **Loopback HTTP**: anything that can reach 127.0.0.1 and read `session.json` is the engine. The
  Host guard blocks DNS rebinding; the token is 0600. A browser page cannot read the token, but
  there is no Origin check (defence in depth, not done).
- **MCP client**: a connected client is trusted to call tools, not to change the automation
  setting - `permission_grant` is in `NOT_OFFERED_TO_CLIENTS` precisely because a client that can
  write the approval record makes every gate below it optional.
- **Model output**: hostile. Plans and tool arguments are validated by the orchestrator's
  allow-list and step budget; the sandbox is not a kernel boundary and the module says so.
- **The web**: `web_fetch` promises public-IP-only; the implementation was not audited here.

## Abuse cases this pass closed

- A sentence about one chat widening into the project-wide grant (SEC-002).
- A revoke that an "enable" sentence could not be told apart from (VOC-001 made both readable;
  the route already refused the enable form).
- Two concurrent runs silently forgetting each other's model-health rows (REL-001).
- A read path decrypting every stored key, and creating directories on a machine that had none
  (SEC-001).

## Residual risks, named

- The sandbox is defence in depth, not isolation. If code mode is offered on a platform without
  an OS boundary, the honest label is "reduced isolation", and the mandate's item 4 decides it.
- `session.json` has no expiry and no file lock around the write (PID-reuse and TOCTOU leads).
- No Origin check on the HTTP surface.
- A shared data directory between the API and the stdio server is still two runtimes writing one
  file set (the model-health lock covers one of those files; the rest is open).
