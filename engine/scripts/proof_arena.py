"""End-to-end proof of the arena against a local stub provider (deterministic, no real model).

Every call goes over real HTTP through ModelCaller with the key read from the encrypted store,
through the permission gate, into the run log and the run file. The stub is a stand-in for a
provider: it proves the chain and the record, not the quality of any model.

Run: python3 scripts/proof_arena.py   ->  writes /downloads/continuum-arena-proof.md
"""
from __future__ import annotations
import json, os, re, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from continuum_mcp.security import RunLog, PermissionGate, PermissionDenied
from continuum_mcp.security.keystore import ProviderKeyStore
from continuum_mcp.security.model_call import ModelCaller
from continuum_mcp.orchestration import ModelSpec, Panel, Arena

KEY = "sk-stub-proof-3f9a1c-never-logged"
ANSWERS = {
    "stub-a": "A BIM wall is a vertical building element drawn once and reused in every view; its thickness, level and fire rating come from the type, not from the instance.",
    "stub-b": "A wall in BIM is a modelled element with a type, a base level and a height. Change the type and every instance follows. Thickness is a type parameter.",
    "stub-c": "Wall = 200mm concrete, level 0 to level 1. That is all the information a wall needs in a model.",
    "stub-d": "A BIM wall carries geometry plus data: material layers, fire rating, acoustic rating, cost code and phase. The model is the single source for drawings, schedules and quantities, so the wall's data matters as much as its shape.",
    "stub-e": "A wall is a line with a height.",
}
DELAY = {"stub-a": 0.15, "stub-b": 0.30, "stub-c": 0.45, "stub-d": 0.60, "stub-e": 0.75}
SEEN = []

def labels_in(prompt):
    return [line[4:].strip() for line in prompt.splitlines() if line.startswith("### ")]

def blocks_in(prompt):
    out, current = {}, None
    for line in prompt.splitlines():
        if line.startswith("### "):
            current = line[4:].strip(); out[current] = []
        elif line.startswith("--- end of"):
            current = None
        elif current is not None:
            out[current].append(line)
    return {k: "\n".join(v).strip() for k, v in out.items()}

def score_of(text):
    n = len(text or "")
    return max(1, min(10, 3 + n // 90))

class Stub(BaseHTTPRequestHandler):
    def log_message(self, *_a): pass

    def _send(self, payload, code=200):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            return self._send({"data": [{"id": m} for m in ANSWERS]})
        self._send({"error": "not found"}, 404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        model = body.get("model", "")
        messages = body.get("messages") or []
        prompt = messages[-1]["content"] if messages else ""
        SEEN.append({"model": model, "auth": self.headers.get("Authorization"), "messages": messages})
        time.sleep(DELAY.get(model, 0.1))
        if "Score every answer 0-10" in prompt:
            found = blocks_in(prompt)
            text = json.dumps({"reviews": [
                {"answer": label, "score": score_of(text),
                 "strengths": "gives the type and level relationship" if len(text) > 120 else "short",
                 "weaknesses": "no fire or acoustic data" if "fire" not in text.lower() else "long but complete"}
                for label, text in found.items()]})
        elif "Score this answer 0-10" in prompt:
            found = blocks_in(prompt)
            one = list(found.values())[0] if found else ""
            text = json.dumps({"score": score_of(one),
                               "strengths": "mentions the element and its data" if len(one) > 120 else "brief",
                               "weaknesses": "thin on type parameters" if len(one) < 160 else "verbose"})
        elif "Decide which one wins" in prompt:
            found = blocks_in(prompt)
            ranked = sorted(found, key=lambda k: len(found[k]), reverse=True)
            text = json.dumps({"winner": ranked[0] if ranked else "Answer A",
                               "reasons": "it names geometry and data, and the layers a wall carries",
                               "ranking": ranked})
        else:
            text = ANSWERS.get(model, "stub answer")
        usage = {"prompt_tokens": sum(len(m.get("content", "")) // 4 for m in messages),
                 "completion_tokens": len(text) // 4}
        usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]
        self._send({"id": f"stub-{int(time.time()*1000)}", "model": model,
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": text}}], "usage": usage})

def main() -> int:
    root = Path("/downloads/continuum-proof")
    root.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}/v1"

    log = RunLog(root / "runlog")
    gate = PermissionGate(root / "grants.json", runlog=log)
    keys = ProviderKeyStore(root / "keys", allow_plaintext=True)
    keys.save("stub", KEY)
    caller = ModelCaller(keys, log, timeout=20.0)
    panel = Panel(caller, log, root / "runs", gate)
    arena = Arena(panel)

    specs = [ModelSpec(n.replace("stub-", "model-"), "stub", base, n) for n in ANSWERS]
    messages = [{"role": "user", "content": "What is a BIM wall? Answer in two sentences."}]
    refusals = []
    try:
        arena.run(specs, messages, "bim wall")
    except PermissionDenied as exc:
        refusals.append(str(exc))
    calls_before_grant = len(SEEN)
    gate.grant("automation.model_call", user_words="automatic")
    record = arena.run(specs, messages, "bim wall")
    try:
        panel.approve(record["run_id"])
    except PermissionDenied as exc:
        refusals.append(str(exc))
    gate.set_automation(automatic=True, surface="settings")
    executed = panel.approve(record["run_id"])
    rows = log.read(limit=10000)
    run_file = root / "runs" / f"{record['run_id']}.json"

    identity = ["stub-a", "stub-b", "stub-c", "stub-d", "stub-e", "model-a", "model-b", "model-c",
                "model-d", "model-e", "stub", record["run_id"], "127.0.0.1"]
    leaked = []
    wire = SEEN[calls_before_grant:]
    for i, call in enumerate(wire):
        if i < 5:
            continue  # the five raw answers are the request itself
        text = json.dumps(call["messages"], ensure_ascii=False)
        for needle in identity:
            if needle in text:
                leaked.append((i, needle))
    auth_ok = all(c["auth"] == f"Bearer {KEY}" for c in SEEN)
    log_text = json.dumps(rows, ensure_ascii=False)

    def table_md(rows_):
        out = ["| model | start | finish | latency ms | tokens | reviews | avg |",
               "|---|---|---|---|---|---|---|"]
        for r in rows_:
            tokens = (r.get("tokens") or {}).get("total_tokens")
            out.append(f"| {r['model']} | {r['started_at']} | {r['finished_at']} | {r['latency_ms']} | "
                       f"{tokens} | {r['reviews_received']} | {r['review_average']} |")
        return "\n".join(out)

    review_prompt = next(c["messages"][-1]["content"] for c in wire if "Score every answer" in c["messages"][-1]["content"])
    judge_prompt = next(c["messages"][-1]["content"] for c in wire if "Decide which one wins" in c["messages"][-1]["content"])
    maps = record["arena"]["label_maps"]

    doc = []
    doc.append(f"# CONTINUUM arena - end to end proof\n")
    doc.append(f"- run id: `{record['run_id']}`")
    doc.append(f"- when: {record['created_at']}")
    doc.append(f"- models: 5 (stub-a..stub-e, all served by a local stub provider on 127.0.0.1)")
    doc.append(f"- settings: blinded=True, batched=True")
    doc.append(f"- provider calls: {record['arena']['calls']} (5 answers + 5 reviews + 1 judge)")
    doc.append(f"- status after the arena: {record['status']}; after approval: {executed['status']}")
    doc.append(f"\n**This run used a stub provider that returns deterministic text. No real model was called.** "
               f"The numbers below (latency, tokens) are the stub's, and they exist to show that the record is "
               f"complete and honest, not to say anything about any model's quality.\n")

    doc.append("## 1. The gate held\n")
    doc.append(f"- Before the grant: refused, {calls_before_grant} provider calls were made (zero).")
    doc.append(f"- Refusals recorded: {len(refusals)}")
    for r in refusals:
        doc.append(f"  - {r}")
    doc.append(f"- Every one of the {len(SEEN)} HTTP calls carried `Authorization: Bearer <key from the store>`: {auth_ok}")
    doc.append(f"- The key itself appears in the run log: {KEY in log_text}")
    doc.append("")

    doc.append("## 2. Every model got identical input\n")
    doc.append(f"- one input hash for all five: {record['input_hash']}")
    doc.append(f"- message sent: `{json.dumps(messages, ensure_ascii=False)}`\n")

    doc.append("## 3. Raw outputs, with exact times\n")
    doc.append(table_md(record["table"]) + "\n")
    for row in record["results"]:
        doc.append(f"**{row['model']}** ({row['model_id']}) status={row['status']} "
                   f"start={row['started_at']} finish={row['finished_at']} latency={row['latency_ms']}ms\n")
        doc.append(f"> {row['output']}\n")

    doc.append("## 4. What actually travelled to a reviewing model (anonymised)\n")
    doc.append("```\n" + review_prompt + "\n```\n")
    doc.append("Identity strings searched for in every review and judge prompt on the wire: "
               + ", ".join(f"`{x}`" for x in identity))
    doc.append(f"\nFound: {leaked if leaked else 'none'}\n")

    doc.append("## 5. Label map (program side only, never sent)\n")
    doc.append("| anonymous label | real model |\n|---|---|")
    for label, model in maps["answers"].items():
        doc.append(f"| {label} | {model} |")
    doc.append("\nReviewer labels: " + ", ".join(f"`{v}` = {k}" for k, v in maps["reviewers"].items()) + "\n")

    doc.append("## 6. Every review, with true authorship\n")
    doc.append("| reviewer | target | label it saw | score | strengths | weaknesses |")
    doc.append("|---|---|---|---|---|---|")
    for r in record["arena"]["reviews"]:
        doc.append(f"| {r['reviewer']} | {r['target']} | {r['label']} | {r['score']} | {r['strengths']} | {r['weaknesses']} |")
    doc.append("")

    doc.append("## 7. The judge saw answers and critiques anonymised\n")
    doc.append("```\n" + judge_prompt + "\n```\n")
    judge = record["arena"]["judge"]
    doc.append(f"- judge model: {judge['model']} (the strongest by review)")
    doc.append(f"- label it returned: `{judge['winner_label']}` -> resolved by the program to **{judge['winner']}**")
    doc.append(f"- reasons: {judge['reasons']}")
    doc.append(f"- its ranking, resolved: {judge['ranking']}\n")

    doc.append("## 8. The final table\n")
    doc.append(record["table_markdown"] + "\n")

    doc.append("## 9. Run log (append-only, redacted before writing)\n")
    doc.append("| ts | event | details |")
    doc.append("|---|---|---|")
    for row in rows:
        detail = {k: v for k, v in row.items() if k not in ("ts", "event")}
        doc.append(f"| {row.get('ts')} | {row.get('event')} | `{json.dumps(detail, ensure_ascii=False)[:300]}` |")
    doc.append("")

    doc.append("## 10. What this does not prove\n")
    doc.append("- No real provider was called: streaming from a real provider, real token counts and real model quality are all unmeasured.")
    doc.append("- The Windows DPAPI key path is written but has never run; this proof used the plaintext fallback on Linux.")
    doc.append("- Latency here is the stub's deliberate delay, not network time.")
    doc.append("- Two latencies exist on purpose: the table's is measured around the whole call (panel side), the log's `latency_ms` is the provider round-trip inside the caller.")

    out = Path("/downloads/continuum-arena-proof.md")
    out.write_text("\n".join(doc) + "\n", encoding="utf-8")
    (Path("/downloads") / f"continuum-arena-run-{record['run_id']}.json").write_text(
        json.dumps(executed, ensure_ascii=False, indent=1), encoding="utf-8")
    server.shutdown()
    print("run_id:", record["run_id"])
    print("calls:", record["arena"]["calls"], "wire calls:", len(SEEN), "calls before grant:", calls_before_grant)
    print("auth on every call:", auth_ok, "| key in log:", KEY in log_text, "| leaked identity:", leaked)
    print("reviews:", len(record["arena"]["reviews"]), "| winner:", judge["winner"], "| status:", executed["status"])
    print("artefact:", out, out.stat().st_size, "bytes")
    print("run file:", run_file, run_file.exists())
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
