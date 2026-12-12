"""The local HTTP surface the shell talks to: 127.0.0.1 only, bearer token, JSON + SSE + NDJSON.

Binding: the platform binds a free port first, then writes {port, pid, version, token, endpoint,
created_at} to session.json with owner-only permissions. A second instance refuses to overwrite a
live one. Auth: every request needs the bearer token from that file, and the Host header must be
127.0.0.1:<port> so a web page cannot reach this server through DNS rebinding.
"""
from __future__ import annotations
import hashlib, json, os, secrets, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

from .security.permission import GRANT_SURFACES, PermissionDenied, read_automation_words
from .security.keystore import KeyStoreError
from .security.keystate import KeyStateRegistry
from .collector import Collector
from . import model_listing
from .orchestration.panel import ModelSpec, RunNotDecidable, RunStopped
from .orchestration.arena import Arena

from .version import app_version

VERSION = app_version()
CODES = {PermissionDenied: (403, "permission_denied"), KeyError: (404, "not_found"),
         KeyStoreError: (503, "keystore_unavailable")}


def default_providers_path() -> Path:
    """The packaged catalogue ships with the app; a user copy at data/providers.json wins if present."""
    return Path(__file__).resolve().parent / "data" / "providers.json"


#: The one place the two spellings of a provider's link state meet.
#:
#: The pack names its sections `key_route_verified`, `key_route_gated_login` and
#: `homepage_only_listed`. `gated_login` is the canonical state because it says what the gate
#: is - a sign-in wall - where the short "gated" could equally mean paywalled or rate-limited.
#: Consumers that already carry the short spelling read it from `state_alias`, so one state
#: never travels under two names again. A state with no alias here fails the tests rather than
#: reaching a client as an empty string.
STATE_ALIASES = {
    "verified": "verified",
    "gated_login": "gated",
    "homepage_only": "homepage_only",
}


def load_providers(path: Path | None = None) -> list:
    path = Path(path) if path else default_providers_path()
    if not path.exists():
        path = default_providers_path()
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = []
    for state, key in (("verified", "key_route_verified"), ("gated_login", "key_route_gated_login"),
                       ("homepage_only", "homepage_only_listed")):
        for row in data.get(key, []):
            facts = row.get("capability_facts") or {}
            rows.append({"id": row.get("id"), "name": row.get("display_name") or row.get("id"),
                         "homepage": row.get("homepage"), "key_url": row.get("key_url"),
                         "api_base": row.get("api_base"), "state": state,
                         "openai_compatible": facts.get("openai_compatible") or row.get("openai_compatible") or "unknown",
                         "docs": row.get("docs"), "category": row.get("category"),
                         # The short spelling travels with the row; see STATE_ALIASES for which
                         # one is canonical and why.
                         "state_alias": STATE_ALIASES.get(state, state)})
    return rows


class ApiApp:
    """Holds the pieces the HTTP layer serves; the shell never sees a key or a raw provider object."""

    def __init__(self, *, providers_path, key_store, run_log, permissions, panel, model_caller,
                 catalog=None, clarifier=None, version: str = VERSION, key_states=None,
                 prober=None, collector=None):
        self.providers = load_providers(providers_path)
        self.by_id = {p["id"]: p for p in self.providers}
        self.key_store, self.run_log, self.permissions = key_store, run_log, permissions
        self.panel, self.model_caller, self.catalog, self.clarifier = panel, model_caller, catalog, clarifier
        self.key_states = key_states or KeyStateRegistry()
        self.prober = prober or self._probe_with_httpx
        self.collector = collector or Collector(Path(getattr(run_log, "dir", Path("data/run_log"))) / "collector")
        self.version = version
        self.started_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")

    def provider_rows(self) -> list:
        described = self.key_store.describe()
        stored = set(described.get("providers", []))
        # A provider is callable when it has answered a call. The key, the base URL and the
        # OpenAI-compatible flag are what makes a row *configured* for calls; none of them is
        # evidence that the provider answers, and a count of them is a count of predictions.
        answered = {row.get("provider") for row in self.run_log.read(limit=10000)
                    if row.get("event") == "model_call" and row.get("status") == 200}
        out = []
        for p in self.providers:
            row = dict(p)
            row["has_key"] = p["id"] in stored
            row["configured"] = bool(row["has_key"] and p.get("api_base") and p.get("openai_compatible") == "yes")
            row["callable"] = bool(row["configured"] and p["id"] in answered)
            state = self.key_states.state(p["id"], has_key=row["has_key"])
            row["key_state"] = state
            if state["state"] == "verified":
                row["callable"] = True
            row["fingerprint_scheme"] = described.get("fingerprint_scheme", "sha256-8")
            out.append(row)
        return out

    def check_provider(self, provider: str) -> dict:
        """One cheap real call, recorded. This is what turns `callable` into a measurement."""
        row = self.by_id[provider]
        if provider not in set(self.key_store.describe().get("providers", [])):
            raise KeyError(f"No key stored for provider {provider!r}.")
        result = self.prober(row) or {}
        state = self.key_states.record_call(provider, status=result.get("status"),
                                            error_code=result.get("error_code", ""),
                                            latency_ms=result.get("latency_ms"))
        self.run_log.append({"event": "key_check", "provider": provider,
                             "status": result.get("status"), "state": state["state"]})
        self.collector.record("key_check", {"provider": provider, "state": state["state"],
                                            "status": result.get("status")})
        return state

    def list_models(self, provider: str) -> dict:
        """What this provider's key can reach, and which of those ids can hold a chat.

        The shell cannot ask the provider itself, because listing means sending the key and the
        shell must never hold one. So the engine asks here and the shell reads the answer.

        A provider we cannot list answers with a refusal and `models: None`, never with an empty
        list: an empty list would claim the provider has no models, when the truth is that we could
        not ask. The refusal carries the code and the reason so a screen can say which it is.
        """
        row = self.by_id[provider]  # KeyError -> 404 not_found, the same as every other route
        stored = set(self.key_store.describe().get("providers", []))
        if provider not in stored:
            return self._record_model_list(
                model_listing.refusal(provider, "no_key",
                                      f"No key is stored for {provider!r}, so there is nothing to ask with."))
        base = (row.get("api_base") or "").rstrip("/")
        if not base:
            return self._record_model_list(
                model_listing.refusal(provider, "no_api_base",
                                      f"{provider!r} has no API base in the catalogue, so its model list cannot be asked for."))
        try:
            key = self.key_store.load(provider)
        except Exception as exc:
            return self._record_model_list(
                model_listing.refusal(provider, "key_unreadable",
                                      f"The stored key could not be read ({type(exc).__name__})."))
        try:
            status, payload, elapsed = model_listing.fetch(base, key)
        except Exception as exc:
            return self._record_model_list(
                model_listing.refusal(provider, "unreachable",
                                      f"The provider could not be reached ({type(exc).__name__}).",
                                      api_base=base))
        models = model_listing.normalise(payload, provider)
        if status != 200:
            return self._record_model_list(
                model_listing.refusal(provider, "provider_refused",
                                      f"The provider answered HTTP {status} for its model list. "
                                      "The key was not echoed and nothing was changed.",
                                      upstream_status=status, api_base=base))
        if not models:
            return self._record_model_list(
                model_listing.refusal(provider, "no_models_in_answer",
                                      "The provider answered 200 but the payload held no model ids. "
                                      "That is not the same as the provider having none.",
                                      upstream_status=status, api_base=base))
        answer = model_listing.listing(provider, models, base, upstream_status=status, elapsed_ms=elapsed)
        return self._record_model_list(answer, latency_ms=elapsed)

    def pick_judge(self, contestants: list):
        """A model that is not in the run, chosen from what the stored keys can actually reach.

        The arena rule is that a contestant may never judge, so the judge is looked for outside the
        competition: for each provider with a key, ask for its model list (the same route the shell
        uses) and take the first chat-capable id that is not one of the contestants. None when there
        is no such model - the run then records itself as incomplete rather than decided.
        """
        names = {getattr(spec, "name", "") for spec in contestants}
        ids = {getattr(spec, "model", "") for spec in contestants}
        for row in self.providers:
            if not row.get("api_base"):
                continue
            answer = self.list_models(row["id"])
            if not answer.get("listed"):
                continue
            for model in answer.get("models") or []:
                if not model.get("chat_capable"):
                    continue
                if model["id"] in ids or model["id"] in names:
                    continue
                return ModelSpec(model["id"], row["id"], row["api_base"], model["id"])
        return None

    def _record_model_list(self, answer: dict, latency_ms: int | None = None) -> dict:
        """Record the attempt either way. A refusal is a fact about the provider worth keeping."""
        row = {"event": "model_list", "provider": answer.get("provider"),
               "listed": answer.get("listed"), "count": answer.get("count"),
               "chat_count": answer.get("chat_count"), "latency_ms": latency_ms,
               "refusal": (answer.get("refusal") or {}).get("code")}
        try:
            self.run_log.append(row)
            self.collector.record("model_list", {k: row[k] for k in
                                                 ("provider", "listed", "count", "chat_count", "refusal")})
        except Exception:
            # A log that cannot be written must not turn a truthful answer into an error.
            pass
        return answer

    def _probe_with_httpx(self, row: dict) -> dict:
        import time
        import httpx
        base = (row.get("api_base") or "").rstrip("/")
        if not base:
            return {"status": None, "error_code": "no_api_base"}
        started = time.time()
        try:
            key = self.key_store.load(row["id"])
            with httpx.Client(timeout=20.0) as client:
                response = client.get(base + "/models",
                                      headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
            return {"status": response.status_code, "latency_ms": round((time.time() - started) * 1000)}
        except Exception as exc:
            return {"status": None, "error_code": type(exc).__name__,
                    "latency_ms": round((time.time() - started) * 1000)}


def _write_session(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
            pid = int(old.get("pid") or 0)
            if pid and pid != os.getpid() and _alive(pid):
                raise RuntimeError(f"Continuum is already running (pid {pid}); refusing to overwrite session.json.")
        except (ValueError, OSError):
            pass
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


class ApiServer:
    def __init__(self, app: ApiApp, *, port: int = 0, session_path: Path | None = None):
        self.app = app
        self.token = secrets.token_urlsafe(32)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), self._handler())
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.session_path = Path(session_path) if session_path else None
        self.info = {"port": self.port, "pid": os.getpid(), "version": app.version, "token": self.token,
                     "endpoint": f"http://127.0.0.1:{self.port}", "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}

    def start(self) -> dict:
        if self.session_path is not None:
            _write_session(self.session_path, self.info)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return self.info

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        if self.session_path is not None and self.session_path.exists():
            try:
                if json.loads(self.session_path.read_text()).get("pid") == os.getpid():
                    self.session_path.unlink()
            except (ValueError, OSError):
                pass

    # ---- request handling -------------------------------------------------
    def _handler(self):
        app, token = self.app, self.token

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_a):  # never write request lines anywhere
                pass

            # helpers
            def _send(self, code: int, payload: dict, ctype: str = "application/json"):
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _fail(self, code: int, err: str, message: str):
                self._send(code, {"ok": False, "error": {"code": err, "message": message}})

            def _grant_list(self, app) -> list:
                """Each grant with the one call that takes it back, ready for a settings screen."""
                out = app.permissions.grants_view()
                for item in out:
                    item["revoke"] = {"route": "/v1/permissions/revoke",
                                      "body": {"scope": item["scope"], "confirmed": True},
                                      "says": "one press takes it back"}
                return out

            def _refuse_with_route(self, exc, scope: str):
                """A refusal a screen can act on: what is missing, and the one call that fixes it.

                The plain 403 told a client "not granted" and left it there, which is how the arena
                screen ended up refused forever with nothing to press. The code stays
                permission_denied, so nothing that already reads it changes; the scope and the route
                are added beside it.
                """
                if scope == "automation.execute":
                    grant = {"route": "/v1/settings/automation", "body": {"automatic": True},
                             "says": "the person turns automation on from the settings screen"}
                else:
                    grant = {"route": "/v1/permissions/grant",
                             "body": {"scope": scope, "confirmed": True},
                             "says": "the person approves the spend from the app's own screen"}
                self._send(403, {"ok": False, "error": {"code": "permission_denied",
                                                        "message": str(exc), "scope": scope,
                                                        "grant": grant,
                                                        "status": {"route": "/v1/permissions",
                                                                   "says": "what is granted right now"}}})

            def _body(self) -> dict:
                length = int(self.headers.get("Content-Length") or 0)
                if not length:
                    return {}
                raw = self.rfile.read(length)
                try:
                    return json.loads(raw.decode("utf-8"))
                except Exception:
                    raise ValueError("Request body is not valid JSON.")

            def _authorised(self) -> bool:
                host = (self.headers.get("Host") or "")
                expected = f"127.0.0.1:{self.server.server_address[1]}"
                if host != expected:
                    self._fail(403, "unauthorized", "Host is not the local loopback address.")
                    return False
                if self.headers.get("Authorization") != f"Bearer {token}":
                    self._fail(401, "unauthorized", "Missing or wrong bearer token.")
                    return False
                return True

            def _route(self):
                return [s for s in urlsplit(self.path).path.split("/") if s]

            def do_GET(self):
                if not self._authorised():
                    return
                try:
                    self._get()
                except Exception as exc:
                    self._error(exc)

            def do_POST(self):
                if not self._authorised():
                    return
                try:
                    self._post()
                except Exception as exc:
                    self._error(exc)

            def _error(self, exc):
                for cls, (code, name) in CODES.items():
                    if isinstance(exc, cls):
                        self._fail(code, name, str(exc))
                        return
                if isinstance(exc, ValueError):
                    code = "bad_panel_size" if "3 or 5" in str(exc) else "bad_request"
                    self._fail(400, code, str(exc))
                    return
                if isinstance(exc, RunNotDecidable):
                    self._fail(409, "run_not_decidable", str(exc))
                    return
                if isinstance(exc, RuntimeError) and "awaiting approval" in str(exc):
                    self._fail(409, "run_not_awaiting_approval", str(exc))
                    return
                self._fail(500, "provider_error", f"{type(exc).__name__}: {exc}")

            def _health(self):
                return {"ok": True, "version": app.version, "uptime_s": 0,
                        "started_at": app.started_at}

            def _get(self):
                parts, query = self._route(), parse_qs(urlsplit(self.path).query)
                if parts == ["health"]:
                    # The same payload at the root, additively: a supervisor and a person both
                    # probe /health, and the /v1 route stays byte-identical because the platform's
                    # own tests pin it. Only /health moved; every other root path still refuses.
                    return self._send(200, self._health())
                if parts[:1] != ["v1"]:
                    return self._fail(404, "not_found", "Unknown path.")
                rest = parts[1:]
                if rest == ["health"]:
                    return self._send(200, self._health())
                if rest == ["providers"]:
                    rows = app.provider_rows()
                    return self._send(200, {"ok": True, "providers": rows,
                                            "callable_now": sum(1 for r in rows if r["callable"])})
                if len(rest) == 3 and rest[0] == "providers" and rest[2] == "models":
                    # The shell asks the engine, not the provider: it must never hold a key.
                    return self._send(200, app.list_models(rest[1]))
                if rest == ["history"]:
                    session_id = (query.get("session_id") or [""])[0]
                    since = (query.get("since") or [""])[0]
                    return self._send(200, {"ok": True,
                                            "records": app.collector.read(session_id=session_id, since=since),
                                            "sessions": app.collector.sessions() if not session_id else []})
                if rest == ["log"]:
                    since = (query.get("since") or [""])[0]
                    rows = app.run_log.read(limit=10000)
                    if since:
                        rows = [r for r in rows if str(r.get("ts", "")) >= since]
                    body = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-ndjson")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    return self.wfile.write(body)
                if rest == ["settings", "automation"]:
                    # The settings surface reads the one record it writes, and what is granted beside
                    # it, so the screen that already renders this shows the spend grant without a
                    # second call and without the person having to go looking for it.
                    return self._send(200, {"ok": True, "automation": app.permissions.automation_records(),
                                            "grant_list": self._grant_list(app)})
                if rest == ["permissions"]:
                    # The settings screen reads what is granted, so a person can see and revoke it.
                    return self._send(200, {"ok": True, "grants": app.permissions.describe(),
                                            "grant_list": self._grant_list(app),
                                            "automation": app.permissions.automation_records(),
                                            "surfaces": list(GRANT_SURFACES)})
                if len(rest) == 2 and rest[0] == "runs":
                    record = app.panel.get(rest[1])
                    return self._send(200, {"ok": True, "run": _run_view(record)})
                return self._fail(404, "not_found", "Unknown path.")

            def _post(self):
                parts = self._route()
                if parts[:1] != ["v1"]:
                    return self._fail(404, "not_found", "Unknown path.")
                rest = parts[1:]
                if len(rest) == 3 and rest[0] == "providers" and rest[2] == "key":
                    provider = rest[1]
                    if provider not in app.by_id:
                        raise KeyError(f"Unknown provider {provider!r}.")
                    api_key = (self._body() or {}).get("api_key") or ""
                    stored = app.key_store.save(provider, api_key)
                    fingerprint = stored.get("fingerprint") or hashlib.sha256(api_key.encode()).hexdigest()[:8]
                    scheme = stored.get("fingerprint_scheme", "sha256-8")
                    state = app.key_states.record(provider, state="stored_unverified",
                                                  generation=stored.get("generation"))
                    app.collector.record("key_saved", {"provider": provider,
                                                       "fingerprint": fingerprint, "scheme": scheme})
                    return self._send(200, {"ok": True, "provider": provider,
                                            "fingerprint": fingerprint, "fingerprint_scheme": scheme,
                                            "protection": stored.get("protection"),
                                            "generation": stored.get("generation"),
                                            "key_state": state})
                if len(rest) == 3 and rest[0] == "providers" and rest[2] == "rotate":
                    provider = rest[1]
                    if provider not in app.by_id:
                        raise KeyError(f"Unknown provider {provider!r}.")
                    if not hasattr(app.key_store, "rotate"):
                        return self._fail(400, "bad_request",
                                          "This key store has no rotation; the key was not replaced.")
                    rotated = app.key_store.rotate(provider, (self._body() or {}).get("api_key") or "")
                    state = app.key_states.record(provider, state="stored_unverified",
                                                  generation=rotated.get("generation"))
                    return self._send(200, {"ok": True, **rotated, "key_state": state})
                if len(rest) == 3 and rest[0] == "providers" and rest[2] == "check":
                    provider = rest[1]
                    if provider not in app.by_id:
                        raise KeyError(f"Unknown provider {provider!r}.")
                    return self._send(200, {"ok": True, "provider": provider,
                                            "key_state": app.check_provider(provider)})
                if rest == ["settings", "automation"]:
                    body = self._body() or {}
                    if "automatic" not in body:
                        raise ValueError("settings/automation needs an explicit 'automatic' true or false.")
                    record = app.permissions.set_automation(
                        automatic=bool(body.get("automatic")),
                        surface="settings",
                        chat_id=(body.get("chat_id") or None))
                    return self._send(200, {"ok": True, "record": record,
                                            "automation": app.permissions.automation_records()})
                if rest == ["permissions", "grant"]:
                    # The same two surfaces the automation setting already accepts. A desktop client
                    # cannot write the approval record directly; it carries the person's click
                    # (confirmed) or their own words, and the gate decides.
                    body = self._body() or {}
                    scope = str(body.get("scope") or "")
                    if not scope:
                        raise ValueError("permissions/grant needs a scope.")
                    surface = str(body.get("surface") or ("person_words" if body.get("user_words") else "settings"))
                    record = app.permissions.grant_scope(
                        scope, surface=surface, user_words=str(body.get("user_words") or ""),
                        confirmed=bool(body.get("confirmed")))
                    app.collector.record("permission_granted", {"scope": scope, "surface": surface})
                    return self._send(200, {"ok": True, "scope": scope, "surface": surface,
                                            "grant": record, "grants": app.permissions.describe()})
                if rest == ["permissions", "revoke"]:
                    body = self._body() or {}
                    scope = str(body.get("scope") or "")
                    if not scope:
                        raise ValueError("permissions/revoke needs a scope.")
                    surface = str(body.get("surface") or "settings")
                    removed = app.permissions.revoke_scope(scope, surface=surface,
                                                           confirmed=bool(body.get("confirmed")))
                    return self._send(200, {"ok": True, "scope": scope, "removed": removed,
                                            "grants": app.permissions.describe()})
                if rest == ["chat"]:
                    return self._chat()
                if rest == ["plan"]:
                    body = self._body() or {}
                    request = body.get("request", "")
                    plan, questions = [], []
                    if app.clarifier is not None:
                        questions = list(app.clarifier.check(body.get("operation") or request, body.get("facts") or {}))
                    return self._send(200, {"ok": True, "plan": plan, "questions": questions})
                if rest == ["runs"]:
                    body = self._body()
                    specs = [ModelSpec(m["name"], m["provider"], m["base_url"], m["model"], bool(m.get("keyless")))
                             for m in body.get("models", [])]
                    messages = body.get("messages") or [{"role": "user", "content": body.get("request", "")}]
                    purpose = body.get("purpose", "run")
                    stop_key = str(body.get("stop_key") or "") or None
                    judge = None
                    if body.get("judge"):
                        given = body["judge"]
                        judge = ModelSpec(given.get("name") or given.get("model"), given["provider"],
                                          given["base_url"], given["model"])
                    try:
                        if body.get("arena"):
                            if judge is None:
                                judge = app.pick_judge(specs)
                            record = Arena(app.panel).run(specs, messages, purpose,
                                                          blinded=body.get("blinded", True),
                                                          batched=body.get("batched", True),
                                                          judge=judge, stop_key=stop_key)
                        else:
                            record = app.panel.run(specs, messages, purpose, stop_key=stop_key)
                    except PermissionDenied as exc:
                        return self._refuse_with_route(exc, "automation.model_call")
                    except ValueError as exc:
                        if "may not judge" in str(exc):
                            return self._fail(400, "contestant_cannot_judge", str(exc))
                        raise
                    except RunStopped as exc:
                        # A stop is not a refusal: the run was asked for, it ran, and a person ended
                        # it. The answer carries the record, with the spend and who stopped it.
                        return self._send(200, {"ok": True, "stopped": True, "run": _run_view(exc.record)})
                    return self._send(200, {"ok": True, "run": _run_view(record)})
                if len(rest) == 3 and rest[0] == "runs" and rest[2] == "stop":
                    # The person's control over a run that is still going. The key is the stop_key
                    # the caller chose when it started the run, because the run id is only known
                    # once the run answers.
                    body = self._body() or {}
                    record = app.panel.request_stop(rest[1], by=str(body.get("by") or "person"),
                                                    reason=str(body.get("reason") or ""))
                    app.collector.record("run_stop_requested", {"key": rest[1], "by": record["by"]})
                    return self._send(200, {"ok": True, "stop": record})
                if len(rest) == 3 and rest[0] == "runs" and rest[2] == "approve":
                    body = self._body() or {}
                    try:
                        record = app.panel.approve(rest[1], chat_id=(body.get("chat_id") or None))
                    except PermissionDenied as exc:
                        return self._refuse_with_route(exc, "automation.execute")
                    return self._send(200, {"ok": True, "run": _run_view(record)})
                return self._fail(404, "not_found", "Unknown path.")

            def _chat(self):
                body = self._body()
                # The person's own message is a surface that may set the automation record; a field
                # in the request body is not, so it is dropped rather than read.
                body.pop("automation", None)
                asked = read_automation_words(body.get("message") or "", chat_id=body.get("session_id"))
                if asked is not None and asked.understood:
                    app.permissions.set_automation(automatic=asked.automatic, surface="person_words",
                                                   chat_id=asked.chat_id, user_words=asked.phrase)
                elif asked is not None:
                    # Not understood: it goes in the file he can read, and he gets a question back
                    # instead of a guess. Nothing about the setting changes.
                    app.permissions.note_unmatched(asked)
                model = body.get("model") or {}
                messages = body.get("messages") or [{"role": "user", "content": body.get("message", "")}]
                attachments = body.get("attachments") or []
                attachment_names = [str(a.get("name") or "") for a in attachments if isinstance(a, dict)]
                if attachments:
                    messages = _with_attachments(messages, attachments)
                session_id = str(body.get("session_id") or "")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()

                def emit(event: str, data: dict):
                    self.wfile.write(f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8"))
                    self.wfile.flush()

                if asked is not None and not asked.understood:
                    emit("question", {"text": asked.question, "scopes": ["project", "chat"],
                                      "chat_id": body.get("session_id"), "phrase": asked.phrase})
                    emit("done", {"text": asked.question, "session_id": body.get("session_id"),
                                  "model": None, "asked": True})
                    return

                text, finish_reason, usage, latency = "", "", {}, None
                app.collector.record("chat_request", {"provider": model.get("provider"),
                                                      "model": model.get("model"),
                                                      "attachments": attachment_names},
                                     session_id=session_id)
                try:
                    if hasattr(app.model_caller, "stream"):
                        for kind, payload in app.model_caller.stream(
                                provider=model.get("provider", ""), base_url=model.get("base_url", ""),
                                model=model.get("model", ""), messages=messages,
                                purpose=body.get("purpose", "chat"), keyless=bool(model.get("keyless"))):
                            if kind == "delta":
                                emit("delta", {"text": payload})
                            elif kind == "finish":
                                text = payload.get("text", "")
                                finish_reason = payload.get("finish_reason", "")
                                usage = payload.get("usage") or {}
                                latency = payload.get("latency_ms")
                                if payload.get("empty_reason"):
                                    emit("log", {"event": "empty_reply", "reason": payload["empty_reason"],
                                                 "finish_reason": finish_reason, "model": model.get("model")})
                            elif kind == "error":
                                text = payload.get("partial_text", "")
                                emit("error", payload)
                    else:
                        out = app.model_caller.call(provider=model.get("provider", ""),
                                                    base_url=model.get("base_url", ""),
                                                    model=model.get("model", ""), messages=messages,
                                                    purpose=body.get("purpose", "chat"),
                                                    keyless=bool(model.get("keyless")))
                        text = out.get("text", "")
                        finish_reason = out.get("finish_reason", "")
                        usage = out.get("usage") or {}
                        latency = out.get("latency_ms")
                        for i in range(0, len(text), 120):
                            emit("delta", {"text": text[i:i + 120]})
                        if out.get("empty_reason"):
                            emit("log", {"event": "empty_reply", "reason": out["empty_reason"],
                                         "finish_reason": finish_reason, "model": model.get("model")})
                    if finish_reason in ("length", "max_tokens"):
                        emit("log", {"event": "reply_cut_short", "finish_reason": finish_reason,
                                     "chars_delivered": len(text)})
                    if model.get("provider"):
                        state = app.key_states.record_call(model["provider"], status=200, latency_ms=latency)
                        emit("log", {"event": "model_call", "provider": model.get("provider"),
                                     "model": model.get("model"), "latency_ms": latency,
                                     "usage": usage, "key_state": state["state"],
                                     "finish_reason": finish_reason})
                    app.collector.record_reply(session_id=session_id, provider=model.get("provider", ""),
                                               model=model.get("model", ""), text=text,
                                               finish_reason=finish_reason, usage=usage,
                                               attachments=attachment_names, latency_ms=latency)
                    emit("done", {"text": text, "session_id": session_id,
                                  "model": model.get("model"), "usage": usage,
                                  "finish_reason": finish_reason})
                except PermissionDenied as exc:
                    emit("error", {"code": "permission_denied", "message": str(exc)})
                except Exception as exc:
                    emit("error", {"code": "provider_error", "message": f"{type(exc).__name__}: {exc}"})

        return Handler


MAX_ATTACHMENTS = 10
MAX_ATTACHMENT_BYTES = 8 * 1024 * 1024


def _with_attachments(messages: list, attachments: list) -> list:
    """Turn the contract's `attachments` into content the model receives."""
    import base64
    if not isinstance(attachments, list):
        raise ValueError("attachments must be a list")
    if len(attachments) > MAX_ATTACHMENTS:
        raise ValueError(f"at most {MAX_ATTACHMENTS} attachments per message")
    parts, total = [], 0
    for index, item in enumerate(attachments):
        if not isinstance(item, dict):
            raise ValueError(f"attachment {index} is not an object")
        kind = str(item.get("kind") or "").lower()
        name = str(item.get("name") or f"attachment-{index}")
        if kind == "image":
            mime = str(item.get("mime") or "image/png")
            raw = item.get("data_b64")
            if not mime.startswith("image/") or not raw:
                raise ValueError(f"attachment {name!r} is not a usable image")
            payload = base64.b64decode(raw, validate=True)
            total += len(payload)
            if total > MAX_ATTACHMENT_BYTES:
                raise ValueError("attachments exceed the 8 MB limit")
            parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{raw}"}})
        elif kind == "text":
            body = item.get("text")
            if body is None and item.get("data_b64"):
                body = base64.b64decode(item["data_b64"]).decode("utf-8", "replace")
            if body is None:
                raise ValueError(f"attachment {name!r} has neither text nor data_b64")
            total += len(body.encode("utf-8"))
            if total > MAX_ATTACHMENT_BYTES:
                raise ValueError("attachments exceed the 8 MB limit")
            parts.append({"type": "text", "text": f"[attachment: {name}]\n{body}"})
        else:
            raise ValueError(f"attachment {name!r} has an unsupported kind {kind!r}")
    if not parts:
        return messages
    out = [dict(m) for m in messages]
    content = out[-1].get("content")
    out[-1]["content"] = ([{"type": "text", "text": str(content or "")}] if not isinstance(content, list) else list(content)) + parts
    return out


def _run_view(record: dict) -> dict:
    return {"run_id": record.get("run_id"), "status": record.get("status"), "created_at": record.get("created_at"),
            "input_hash": record.get("input_hash"), "purpose": record.get("purpose"),
            "models": [{"name": r.get("model"), "started_at": r.get("started_at"),
                        "finished_at": r.get("finished_at"), "output": r.get("output"),
                        "artifact_path": r.get("artifact_path") or "", "error": r.get("error")}
                       for r in record.get("results", [])],
            "arena": record.get("arena"), "table": record.get("table"), "decision": record.get("decision"),
            "spend": record.get("spend"), "stopped": record.get("stopped"),
            "table_markdown": record.get("table_markdown"), "tokens_total": record.get("tokens_total")}
