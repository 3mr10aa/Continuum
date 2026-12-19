# SPDX-License-Identifier: GPL-3.0-or-later
"""Command line: run a project, serve MCP, or ask a model."""
import argparse
import json
import os
import sys
from pathlib import Path

from .agent import run_agent
from .server import MODEL_FILE, Workspace, export_all, export_from_document, serve_stdio


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # Arabic on Windows consoles
    parser = argparse.ArgumentParser(prog="unified_bim")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="drawings -> model, report, IFC, viewer, BCF")
    run.add_argument("project")
    run.add_argument("--out", default="out")
    run.add_argument("--previous", help="earlier report.json (default: the one already in --out)")
    again = sub.add_parser("export", help="re-export every output from a project-model.json")
    again.add_argument("model")
    again.add_argument("--out", default="out")
    serve = sub.add_parser("serve", help="MCP server over stdio")
    serve.add_argument("--workspace", default=".")
    serve.add_argument("--apps", help="JSON file of other programs' MCP servers")
    agent = sub.add_parser("agent", help="ask a local or cloud model about a project")
    agent.add_argument("question")
    agent.add_argument("--workspace", default=".")
    agent.add_argument("--base-url", default="http://127.0.0.1:11434/v1")
    agent.add_argument("--model", required=True)
    agent.add_argument("--online", action="store_true", help="allow a remote https provider")
    agent.add_argument("--key-env", default="UNIFIED_API_KEY")
    args = parser.parse_args(argv)

    if args.command == "export":
        out = Path(args.out).resolve()
        previous = out / "report.json"
        earlier = json.loads(previous.read_text(encoding="utf-8")) if previous.exists() else None
        result = export_from_document(Path(args.model).resolve(), out, earlier)
        print(f"wrote {len(result['files'])} files to {out}; model: {result['model']}")
        return 0
    if args.command == "serve":
        serve_stdio(Workspace(args.workspace, args.apps))
    elif args.command == "agent":
        result = run_agent(args.question, Workspace(args.workspace), base_url=args.base_url, model=args.model,
                           api_key=os.environ.get(args.key_env, ""), offline=not args.online)
        print(result.get("answer") or result.get("error", ""))
    else:
        project, out = Path(args.project).resolve(), Path(args.out).resolve()
        root = Path(os.path.commonpath([project.parent, out]))
        space = Workspace(root)
        previous = Path(args.previous).resolve() if args.previous else out / "report.json"
        earlier = json.loads(previous.read_text(encoding="utf-8")) if previous.exists() else None
        space.unified_build_model(str(project))
        result = export_all(space.document, out, earlier)
        counts = space.report["counts"]
        print(f"elements={space.report['element_count']} critical={counts['critical']} "
              f"major={counts['major']} minor={counts['minor']} resolved={len(space.report['resolved'])}")
        print(f"model: {out / MODEL_FILE}")
        print(f"objects={result['ledger']['objects']} unclassified={result['ledger']['objects_unclassified']} "
              f"unplaced={result['ledger']['objects_unplaced']}")
        print(f"report: {out / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
