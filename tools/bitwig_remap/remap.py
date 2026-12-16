#!/usr/bin/env python3
"""Propose GridGraphAccess private-symbol tables for a new Bitwig build.

Bitwig renames its obfuscated classes and members in every build, so the
private Grid bindings need one role table per exact ``getHostVersion()``.
This tool reads an existing table from ``GridGraphAccess.java``, compares the
two builds' ``bitwig.jar`` structurally, and prints the new table with a
confidence level for every role. It never edits the Java source.

Example::

    uv run python tools/bitwig_remap/remap.py \\
        --from-version 6.1.1 --from-app "/Applications/Bitwig Studio 4.app" \\
        --to-app "/Applications/Bitwig Studio 5.app" --write-roles

If the target version already has a table, it is compared role by role (a
regression check for this tool). Review every ``REVIEW``/``CONFLICT`` row,
paste the table into ``LAYOUTS``, then run ``verify.py`` against the new build.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:  # package import (tests) or script run
    from .classfile import host_version, index_jar
    from .matcher import ClassMap, is_obfuscated_class, map_method, match_classes
except ImportError:
    from classfile import host_version, index_jar  # type: ignore[no-redef]
    from matcher import (  # type: ignore[no-redef]
        ClassMap, is_obfuscated_class, map_method, match_classes,
    )

ROOT = Path(__file__).resolve().parents[2]
JAVA = ROOT / "extension/src/main/java/io/github/critxjt/bitwig/gridbridge/GridGraphAccess.java"
ROLES = Path(__file__).resolve().parent / "roles.json"
_LAYOUT = re.compile(r'"([^"]+)",\s*layout\((.*?)\)', re.DOTALL)
_PAIR = re.compile(r'"([^"]+)",\s*"([^"]+)"')


def read_layouts(java: Path) -> dict[str, dict[str, str]]:
    """Parse the ordered role tables of every version in GridGraphAccess.LAYOUTS."""
    text = java.read_text(encoding="utf-8")
    return {version: dict(_PAIR.findall(body)) for version, body in _LAYOUT.findall(text)}


def jar_for(app: str | None, jar: str | None) -> Path:
    if jar:
        return Path(jar)
    if app:
        return Path(app) / "Contents" / "Java" / "bitwig.jar"
    raise SystemExit("give --from-app/--from-jar and --to-app/--to-jar")


def is_class_role(role: str, value: str) -> bool:
    return role.endswith("Class") or role.endswith("Model") or "." in value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--from-version", required=True, help="existing LAYOUTS key, e.g. 6.1.1")
    parser.add_argument("--from-app")
    parser.add_argument("--from-jar")
    parser.add_argument("--to-app")
    parser.add_argument("--to-jar")
    parser.add_argument("--to-version", help="defaults to the new build's getHostVersion() constant")
    parser.add_argument("--java", type=Path, default=JAVA)
    parser.add_argument("--roles", type=Path, default=ROLES)
    parser.add_argument("--write-roles", action="store_true", help="record the new build's role owners")
    parser.add_argument("--cache-dir", type=Path, help="cache parsed jar indexes here")
    args = parser.parse_args()

    layouts = read_layouts(args.java)
    if args.from_version not in layouts:
        raise SystemExit(f"no table for {args.from_version!r} in {args.java}; have {sorted(layouts)}")
    table = layouts[args.from_version]
    roles_doc = json.loads(args.roles.read_text(encoding="utf-8"))
    usages = roles_doc["versions"].get(args.from_version)
    if usages is None:
        raise SystemExit(f"{args.roles} has no role owners for {args.from_version!r}")

    print("indexing jars...", file=sys.stderr)
    old = index_jar(jar_for(args.from_app, args.from_jar), args.cache_dir)
    new = index_jar(jar_for(args.to_app, args.to_jar), args.cache_dir)
    old_version = host_version(old)
    target = args.to_version or host_version(new)
    if old_version and old_version != args.from_version:
        raise SystemExit(f"--from build reports {old_version!r}, not {args.from_version!r}")
    if not target:
        raise SystemExit("cannot read the new build's host version; pass --to-version")
    print(f"matching classes {args.from_version} -> {target}...", file=sys.stderr)
    cmap: ClassMap = match_classes(old, new)

    result: dict[str, str] = {}
    rows: list[tuple[str, str, str, str, str]] = []
    new_usages: dict[str, list[dict[str, str]]] = {}
    attention = 0
    for role, value in table.items():
        if is_class_role(role, value):
            old_name = value.replace(".", "/")
            mapped = cmap.forward.get(old_name) if is_obfuscated_class(old_name) else old_name
            if mapped is None or mapped not in new:
                rows.append((role, value, "?", "UNMAPPED", "no structural match"))
                attention += 1
                continue
            best, second = cmap.score.get(old_name, (1.0, 0.0))
            confidence = "class" if best - second >= 0.15 else "REVIEW"
            attention += confidence == "REVIEW"
            result[role] = mapped.replace("/", ".")
            rows.append((role, value, result[role], confidence, f"score {best:.2f} vs {second:.2f}"))
            continue
        if role not in usages:
            rows.append((role, value, "?", "NO-ROLE", "add this role's owners to roles.json"))
            attention += 1
            continue
        answers = []
        for usage in usages[role]:
            answers.append(map_method(old, new, cmap, usage["owner"], value, usage["params"]))
        names = {a.new_name for a in answers if a.new_name}
        common = set.intersection(*(set(a.candidates) for a in answers if a.candidates)) \
            if any(a.candidates for a in answers) else set()
        if len(names) == 1:
            name = names.pop()
            confidence = min((a.confidence for a in answers),
                             key=["REVIEW", "voted", "position", "field-order", "unique", "real-name"].index)
            note = "; ".join(sorted({a.note for a in answers if a.note}))
        elif len(common) == 1:
            name, confidence, note = common.pop(), "unique", "agreed across usages"
        else:
            name = None
            confidence = "CONFLICT" if names else "UNMAPPED"
            note = "; ".join(f"{u['owner'].rsplit('/', 1)[-1]}->{a.new_name}({a.confidence}: {a.note})"
                             for u, a in zip(usages[role], answers))
        attention += confidence in {"REVIEW", "CONFLICT", "UNMAPPED"}
        if name:
            result[role] = name
            new_usages[role] = [
                {"owner": cmap.forward.get(u["owner"], u["owner"]),
                 "params": cmap.canon_desc(f"({u['params']})", "old")[1:-1]}
                for u in usages[role]
            ]
        rows.append((role, value, name or "?", confidence, note))

    width = max(len(r[0]) for r in rows)
    for role, before, after, confidence, note in rows:
        print(f"{role:<{width}}  {before.rsplit('.', 1)[-1]:>6} -> {after.rsplit('.', 1)[-1]:<6}  {confidence:<11} {note}")

    if target in layouts:
        known = layouts[target]
        wrong = [r for r in result if known.get(r) != result[r]]
        missing = [r for r in known if r not in result]
        print(f"\ncompared with the existing {target!r} table: {len(result) - len(wrong)}/{len(known)} correct",
              file=sys.stderr)
        for role in wrong + missing:
            print(f"  MISMATCH {role}: proposed {result.get(role)!r}, table has {known.get(role)!r}", file=sys.stderr)

    print(f'\n            "{target}", layout(')
    items = [f'                    "{role}", "{result.get(role, "?")}"' for role in table]
    print(",\n".join(items) + ")")
    print(f"\n{attention} role(s) need review" if attention else "\nall roles mapped with structural evidence",
          file=sys.stderr)

    if args.write_roles:
        missing_classes = [u["owner"] for us in new_usages.values() for u in us if "?" in u["owner"] + u["params"]]
        if missing_classes:
            print("not writing roles: some owners/params are unmapped", file=sys.stderr)
        else:
            roles_doc["versions"][target] = new_usages
            args.roles.write_text(json.dumps(roles_doc, indent=1) + "\n", encoding="utf-8")
            print(f"recorded role owners for {target!r} in {args.roles}", file=sys.stderr)
    return 1 if attention else 0


if __name__ == "__main__":
    raise SystemExit(main())
