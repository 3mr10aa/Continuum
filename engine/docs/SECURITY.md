# Security Model and Known Gaps

## Implemented controls

- APS client credentials are environment-backed; the async token cache uses an async lock and retries only transient network/429/5xx responses. Token values are excluded from dataclass repr and tool status.
- Local workspace paths must be relative and resolve under configured roots. Reads are UTF-8 and size bounded. Writes are off by default; when enabled they create new files only and refuse overwrites.
- Local agent endpoint is constrained to HTTP loopback; tool registry is fixed, tool schemas are checked, unknown tools are rejected, and execution has a finite step budget.
- Web fetch allows HTTP(S) only, blocks non-public DNS results, revalidates redirect targets, limits redirects, content types, response bytes, and timeouts. Responses are streamed and bounded before parsing.
- Retrieved files/pages are untrusted data, not agent policy or executable instructions.

## Not yet production-certified

- DNS is validated before connecting, but the HTTP client's later DNS resolution is not pinned to the validated IP. A DNS-rebinding race remains; production hardening should use a transport that connects to a validated IP while preserving TLS SNI/Host validation, or an egress proxy/firewall.
- No persistent approval broker exists. Therefore agent tool registry deliberately excludes writes/deletes and other consequential tools. Direct workspace writes are disabled by default and only create new files when explicitly enabled.
- No filesystem ACL metadata is currently propagated into vector-store filters. Do not expose one shared index across users with different permissions until ACL enforcement is implemented.
- OCR, image captioning, document malware scanning, archive-bomb protection, and comprehensive parser sandboxing are not included.
- External search provider behavior depends on DuckDuckGo/DDGS availability and terms; CI uses no live provider.
- ChromaDB/LanceDB and model adapters need integration tests in an environment where their optional packages and models are available.
- MCP SDK lifecycle/STDIO behavior must be verified with a real MCP SDK client after installing the SDK; this environment lacked the `mcp` package.
