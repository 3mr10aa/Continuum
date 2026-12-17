"""A real eight-model arena through the engine's own HTTP surface.

Not a unit test and not a stub: this starts the same ApiApp/ApiServer the shell talks to,
stores a provider key the same way the app does, and POSTs /v1/runs with eight distinct
models and `arena: true`. Every answer is a real call to a real provider; the run file, the
run log and the label map are the engine's own.

    python3 scripts/proof_arena_eight.py --key-file /path/to/key --out /tmp/arena-eight.json

The key file holds one API key and is read here, never printed. `--models` takes
name=model-id pairs; the default is eight free models on OpenRouter. A provider that
rate-limits a model is reported as that model's error for that attempt - the arena keeps
going with the cards that answered, and the numbers then skip the missing cards, which is
what the shell shows too.
"""
from __future__ import annotations
import argparse, json, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

from continuum_mcp.security import RunLog, PermissionGate                      # noqa: E402
from continuum_mcp.security.keystore import ProviderKeyStore                    # noqa: E402
from continuum_mcp.security.model_call import ModelCaller                       # noqa: E402
from continuum_mcp.orchestration import Panel                                   # noqa: E402
from continuum_mcp.http_api import ApiApp, ApiServer                            # noqa: E402
import http.client                                                              # noqa: E402

PROVIDERS = HERE / "continuum_mcp" / "data" / "providers.json"
DEFAULT_MODELS = [
    ("glm", "z-ai/glm-5.3:free"),
    ("nemotron-lightning", "nvidia/nemotron-3.5-lightning:free"),
    ("nemotron-ultra", "nvidia/nemotron-3-ultra-550b-a55b:free"),
    ("nemotron-nano", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"),
    ("lfm-3", "liquid/lfm-3-1.7b:free"),
    ("flint", "recursive/flint-v1.1:free"),
    ("nemotron-super-vl", "nvidia/nemotron-3.5-super-vl:free"),
    ("gemma-4-26b", "google/gemma-4-26b-a4b-it:free"),
]
REQUEST = ("In three sentences, explain the difference between a load-bearing wall and a "
           "shear wall in a concrete building.")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--key-file", default="", help="file holding one provider API key")
    ap.add_argument("--specs", default="",
                    help='JSON list of {"name","provider","base_url","model","key_file"} for a panel '
                         "across several providers; each key_file is read here and never printed")
    ap.add_argument("--provider", default="openrouter")
    ap.add_argument("--base", default="https://openrouter.ai/api/v1")
    ap.add_argument("--models", default="", help="name=model-id,name=model-id,...")
    ap.add_argument("--request", default=REQUEST)
    ap.add_argument("--out", default="/tmp/arena-eight.json")
    ap.add_argument("--attempts", type=int, default=3, help="whole-run attempts when a provider rate-limits")
    args = ap.parse_args()

    root = Path(tempfile.mkdtemp(prefix="arena-eight-", dir="/tmp"))
    log = RunLog(root / "runlog")
    gate = PermissionGate(root / "grants.json", runlog=log)
    keys = ProviderKeyStore(root / "keys", allow_plaintext=True)
    if args.specs:
        specs_in = json.loads(Path(args.specs).read_text())
        for provider in {s["provider"] for s in specs_in}:
            key_file = next(s["key_file"] for s in specs_in if s["provider"] == provider)
            keys.save(provider, Path(key_file).read_text().strip())
        specs = [{"name": s["name"], "provider": s["provider"],
                  "base_url": s["base_url"], "model": s["model"]} for s in specs_in]
        models = [(s["name"], s["model"]) for s in specs]
    else:
        models = ([tuple(p.split("=", 1)) for p in args.models.split(",") if p] or DEFAULT_MODELS)
        keys.save(args.provider, Path(args.key_file).read_text().strip())
        specs = [{"name": n, "provider": args.provider, "base_url": args.base, "model": m} for n, m in models]
    caller = ModelCaller(keys, log, timeout=90.0)
    panel = Panel(caller, log, root / "runs", gate)
    app = ApiApp(providers_path=PROVIDERS, key_store=keys, run_log=log, permissions=gate,
                 panel=panel, model_caller=caller)
    server = ApiServer(app, session_path=root / "session.json")
    info = server.start()
    gate.grant("automation.model_call", user_words="automatic")

    result = {"asked": len(specs), "models": [s["model"] for s in specs], "attempts": []}
    try:
        for attempt in range(1, args.attempts + 1):
            conn = http.client.HTTPConnection("127.0.0.1", info["port"], timeout=2400)
            conn.request("POST", "/v1/runs",
                         body=json.dumps({"request": args.request, "models": specs,
                                          "arena": True, "purpose": f"arena-eight-{attempt}"}),
                         headers={"Authorization": f"Bearer {info['token']}",
                                  "Content-Type": "application/json"})
            response = conn.getresponse()
            payload = json.loads(response.read().decode())
            conn.close()
            if not payload.get("ok"):
                result["attempts"].append({"attempt": attempt, "refused": payload.get("error")})
                print(f"attempt {attempt}: refused {payload.get('error')}", file=sys.stderr, flush=True)
                time.sleep(15)
                continue
            run, arena = payload["run"], payload["run"].get("arena") or {}
            answered = sum(1 for m in run["models"] if not m["error"] and (m["output"] or "").strip())
            judge = arena.get("judge") or {}
            result["attempts"].append({
                "attempt": attempt, "run_id": run["run_id"], "answered": answered,
                "errors": [{"model": m["name"], "error": m["error"]} for m in run["models"] if m["error"]],
                "calls": arena.get("calls"), "reviews": len(arena.get("reviews") or []),
                "answer_labels": (arena.get("label_maps") or {}).get("answers"),
                "strongest": arena.get("strongest"),
                "judge": {"model": judge.get("model"), "verdict": judge.get("verdict"),
                          "attempts": judge.get("attempts"), "winner": judge.get("winner"),
                          "winner_label": judge.get("winner_label"), "reasons": judge.get("reasons"),
                          "ranking": judge.get("ranking")},
                "table": run.get("table"), "table_markdown": arena.get("table_markdown") or run.get("table_markdown"),
                "status": run.get("status"),
            })
            print(f"attempt {attempt}: {answered}/{len(specs)} answered, judge "
                  f"{judge.get('verdict')} -> {judge.get('winner')}", file=sys.stderr, flush=True)
            if answered == len(specs) and judge.get("verdict") == "judged":
                result["ok"] = True
                break
            time.sleep(15)
    finally:
        server.stop()
        Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=1))
    result.setdefault("ok", False)
    print(json.dumps({k: result[k] for k in ("ok", "asked")}, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
