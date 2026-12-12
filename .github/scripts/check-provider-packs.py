"""Fail when the two halves of the app ship different provider tables.

The shell compiles a pack into the exe (include_str! in shell/src/main.rs) and the engine
serves its own file over /v1/providers. They are two copies of one catalogue, and when they
disagree the app shows one number on the catalogue screen and another on the keys screen -
which is exactly what it did on 2026-12-12: 446 in the shell, 80 in the engine.

Both files have moved shape over time, so the ids are read from whatever the file actually
has: a top-level "providers" list, the four link-state buckets of the rev-10 pack, or the
three buckets of the rev-3 engine pack. A file whose ids cannot be found is a failure, not a
pass - the point of this check is that nobody has to guess.
"""
from __future__ import annotations

import json
import sys

LINK_STATE_BUCKETS = ("verified_key_link", "key_route_one_step_short", "homepage_only", "no_link")
REV3_BUCKETS = ("key_route_verified", "key_route_gated_login", "homepage_only_listed")


def ids_from(path: str) -> set[str]:
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)

    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict) and isinstance(data.get("providers"), list):
        rows = data["providers"]
    else:
        rows = []
        for key in LINK_STATE_BUCKETS + REV3_BUCKETS:
            bucket = data.get(key) if isinstance(data, dict) else None
            if isinstance(bucket, list):
                rows.extend(bucket)

    ids = {str(row["id"]) for row in rows if isinstance(row, dict) and row.get("id")}
    if not ids:
        raise SystemExit(f"{path}: no provider ids found - the file is not a pack this check understands")
    return ids


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        raise SystemExit("usage: check-provider-packs.py <shell-pack.json> <engine-pack.json>")
    shell_path, engine_path = argv[1], argv[2]
    shell_ids, engine_ids = ids_from(shell_path), ids_from(engine_path)

    print(f"shell pack  {shell_path}: {len(shell_ids)} providers")
    print(f"engine pack {engine_path}: {len(engine_ids)} providers")

    if shell_ids == engine_ids:
        print("provider tables agree")
        return 0

    only_shell = sorted(shell_ids - engine_ids)
    only_engine = sorted(engine_ids - shell_ids)
    print("THE TWO HALVES SHIP DIFFERENT PROVIDER TABLES", file=sys.stderr)
    if only_shell:
        print(f"  in the shell only ({len(only_shell)}): {', '.join(only_shell[:10])}", file=sys.stderr)
    if only_engine:
        print(f"  in the engine only ({len(only_engine)}): {', '.join(only_engine[:10])}", file=sys.stderr)
    print("Replace the engine's file in the same tree that carries the shell's pack.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
