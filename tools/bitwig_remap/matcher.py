"""Structural matching of obfuscated classes and members between two Bitwig builds.

Bitwig regenerates obfuscated names (1-3 characters, e.g. ``KVE`` or ``Qrv``)
for every release. Classes keep their package, supertypes, member signatures,
string constants and code references, so they can be matched by structure:

* classes: iterative weighted-Jaccard matching, anchored on non-obfuscated
  names and refined as each round maps more descriptor types;
* members: same canonical signature within a matched class, then interface
  constraints, field-order evidence for trivial getters, and code similarity.
"""
from __future__ import annotations

import collections
import re
import sys
from dataclasses import dataclass, field
try:  # package import (tests) or script directory on sys.path
    from .classfile import ClassInfo
except ImportError:
    from classfile import ClassInfo  # type: ignore[no-redef]

LIBRARY_PREFIXES = ("java/", "javax/", "jdk/", "sun/")
REAL_SHORT_NAMES = frozenset({
    "run", "get", "set", "add", "put", "min", "max", "abs", "of", "is", "to", "end", "map",
    "key", "id", "or", "and", "not", "xor", "pow", "log", "sin", "cos", "tan", "exp", "sum",
    "<init>", "<clinit>",
})
_DESCRIPTOR_CLASS = re.compile(r"L([^;]+);")
_SYNTHETIC_OR_BRIDGE = 0x1040


def simple_name(name: str) -> str:
    return name.rsplit("/", 1)[-1].split("$", 1)[0]


def package(name: str) -> str:
    return name.rsplit("/", 1)[0] if "/" in name else ""


def is_obfuscated_class(name: str) -> bool:
    return not name.startswith(LIBRARY_PREFIXES) and len(simple_name(name)) <= 3


def is_obfuscated_member(name: str) -> bool:
    return len(name) <= 3 and name not in REAL_SHORT_NAMES


@dataclass
class ClassMap:
    """Old-to-new class mapping with the score evidence behind each match."""
    forward: dict[str, str] = field(default_factory=dict)
    score: dict[str, tuple[float, float]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.inverse = {v: k for k, v in self.forward.items()}

    def add(self, old: str, new: str, best: float, second: float) -> None:
        self.forward[old] = new
        self.inverse[new] = old
        self.score[old] = (best, second)

    def canon_class(self, name: str | None, side: str) -> str | None:
        """Express a class in the new build's namespace ('?' when unknown)."""
        if name is None or not is_obfuscated_class(name):
            return name
        if side == "old":
            return self.forward.get(name, "?")
        return name if name in self.inverse else "?"

    def canon_desc(self, descriptor: str, side: str) -> str:
        def replace(match: re.Match[str]) -> str:
            return "L" + str(self.canon_class(match.group(1), side)) + ";"
        return _DESCRIPTOR_CLASS.sub(replace, descriptor)


def _class_features(info: ClassInfo, side: str, cmap: ClassMap) -> collections.Counter[str]:
    features: collections.Counter[str] = collections.Counter()
    features["acc:%x" % (info["acc"] & 0x7631)] += 2
    features["sup:" + str(cmap.canon_class(info["sup"], side))] += 2
    for interface in info["ifs"]:
        features["if:" + str(cmap.canon_class(interface, side))] += 2
    for flags, name, desc in info["fields"]:
        features["f:%d:%s:%s" % (flags & 8, "?" if is_obfuscated_member(name) else name,
                                 cmap.canon_desc(desc, side))] += 1
    for flags, name, desc, _refs, _length in info["methods"]:
        features["m:%d:%s:%s" % (flags & 8, "?" if is_obfuscated_member(name) else name,
                                 cmap.canon_desc(desc, side))] += 1
    for text in info["strings"]:
        features["s:" + text] += 3
    seen: set[str] = set()
    for method in info["methods"]:
        for ref in method[3]:
            if ref[0] in "FM":
                key = "r:%s:%s:%s" % (cmap.canon_class(ref[1], side),
                                      "?" if is_obfuscated_member(ref[2]) else ref[2],
                                      cmap.canon_desc(ref[3], side))
                if key not in seen:
                    seen.add(key)
                    features[key] += 1
    return features


def weighted_jaccard(a: collections.Counter[str], b: collections.Counter[str]) -> float:
    intersection = sum(min(v, b[k]) for k, v in a.items() if k in b)
    union = sum(a.values()) + sum(b.values()) - intersection
    return intersection / union if union else 0.0


def match_classes(old: dict[str, ClassInfo], new: dict[str, ClassInfo], rounds: int = 10,
                  verbose: bool = True) -> ClassMap:
    cmap = ClassMap({name: name for name in old if not is_obfuscated_class(name) and name in new})
    for name in cmap.forward:
        cmap.score[name] = (1.0, 0.0)
    for round_index in range(rounds):
        unmatched_old = [n for n in old if n not in cmap.forward]
        unmatched_new = [n for n in new if n not in cmap.inverse]
        new_features = {n: _class_features(new[n], "new", cmap) for n in unmatched_new}
        old_features = {n: _class_features(old[n], "old", cmap) for n in unmatched_old}
        inverted: dict[tuple[str, str], list[str]] = collections.defaultdict(list)
        for name in unmatched_new:
            for key in new_features[name]:
                if not key.startswith(("acc:", "sup:?", "m:0:?:()V", "m:0:<init>:()V")):
                    inverted[(package(name), key)].append(name)
        best: dict[str, tuple[float, str, float]] = {}
        for name in unmatched_old:
            shared: collections.Counter[str] = collections.Counter()
            for key in old_features[name]:
                candidates = inverted.get((package(name), key))
                if candidates and len(candidates) < 400:
                    shared.update(candidates)
            scored = sorted(((weighted_jaccard(old_features[name], new_features[c]), c)
                             for c, _ in shared.most_common(15)), reverse=True)
            if scored:
                best[name] = (scored[0][0], scored[0][1], scored[1][0] if len(scored) > 1 else 0.0)
        claims: dict[str, list[tuple[float, str]]] = collections.defaultdict(list)
        for name, (score, candidate, _second) in best.items():
            claims[candidate].append((score, name))
        added = 0
        for name, (score, candidate, second) in best.items():
            if score >= 0.45 and score - second >= 0.08 and max(claims[candidate])[1] == name:
                cmap.add(name, candidate, score, second)
                added += 1
        if verbose:
            print(f"  class round {round_index}: +{added} (total {len(cmap.forward)})", file=sys.stderr)
        if not added:
            break
    return cmap


# ------------------------------------------------------------------ members

def supertypes(index: dict[str, ClassInfo], name: str) -> list[str]:
    out: list[str] = []
    todo = [name]
    while todo:
        current = todo.pop(0)
        if current in index and current not in out:
            out.append(current)
            todo.append(index[current]["sup"])
            todo.extend(index[current]["ifs"])
    return out


def declaring_types(index: dict[str, ClassInfo], owner: str, name: str, descriptor: str) -> list[str]:
    return [c for c in supertypes(index, owner)
            if any(m[1] == name and m[2] == descriptor and not m[0] & _SYNTHETIC_OR_BRIDGE
                   for m in index[c]["methods"])]


def resolve_method(index: dict[str, ClassInfo], owner: str, name: str, params: str) -> tuple[str, tuple] | None:
    """Find (declaring class, method) for ``name`` whose descriptor starts with ``(params)``."""
    for current in supertypes(index, owner):
        for method in index[current]["methods"]:
            if (method[1] == name and method[2].startswith("(" + params + ")")
                    and not method[0] & _SYNTHETIC_OR_BRIDGE):
                return current, method
    return None


def _code_features(method: tuple, side: str, cmap: ClassMap) -> collections.Counter[str]:
    features: collections.Counter[str] = collections.Counter()
    for ref in method[3]:
        if ref[0] in "FM":
            features["%s:%s:%s:%s" % (ref[0], cmap.canon_class(ref[1], side),
                                      "?" if is_obfuscated_member(ref[2]) else ref[2],
                                      cmap.canon_desc(ref[3], side))] += 1
        elif ref[0] == "S":
            features["S:" + ref[1]] += 2
        elif ref[0] == "C":
            features["C:" + str(cmap.canon_class(ref[1], side))] += 1
        else:
            features["N:" + ref[1].hex()] += 1
    return features


def _own_field_read(index: dict[str, ClassInfo], owner: str, method: tuple) -> tuple[str, int] | None:
    """For a trivial getter, return (field descriptor, position among same-type fields)."""
    static = {f[1] for f in index[owner]["fields"] if f[0] & 8}
    reads = {(r[2], r[3]) for r in method[3]
             if r[0] == "F" and r[1] == owner and r[2] not in static}
    if len(reads) != 1 or method[4] > 64:
        return None
    name, descriptor = next(iter(reads))
    same_type = [f[1] for f in index[owner]["fields"] if f[2] == descriptor and not f[0] & 8]
    if name not in same_type:
        return None
    return descriptor, same_type.index(name)


@dataclass
class MemberResult:
    new_name: str | None
    confidence: str
    candidates: list[str]
    note: str = ""


def map_method(old: dict[str, ClassInfo], new: dict[str, ClassInfo], cmap: ClassMap,
               owner: str, name: str, params: str) -> MemberResult:
    """Map one method used on ``owner`` (runtime type, old build) to the new build."""
    resolved = resolve_method(old, owner, name, params)
    if resolved is None:
        return MemberResult(None, "missing", [], f"{owner}.{name}({params}) not found in old build")
    declaring, method = resolved
    if not is_obfuscated_member(name):
        return MemberResult(name, "real-name", [name])
    new_owner = cmap.forward.get(owner) if is_obfuscated_class(owner) else owner
    if new_owner is None or new_owner not in new:
        return MemberResult(None, "unmapped-owner", [], f"owner class {owner} has no match")
    descriptor = method[2]
    canonical = cmap.canon_desc(descriptor, "old")
    is_static = method[0] & 8

    # Candidates: same canonical signature anywhere in the new owner's hierarchy.
    candidates: dict[str, tuple[str, tuple, int]] = {}
    for current in supertypes(new, new_owner):
        methods = new[current]["methods"]
        for position, candidate in enumerate(methods):
            if (candidate[0] & 8) == is_static and not candidate[0] & _SYNTHETIC_OR_BRIDGE \
                    and cmap.canon_desc(candidate[2], "new") == canonical:
                candidates.setdefault(candidate[1], (current, candidate, position))
    if not candidates:
        return MemberResult(None, "no-candidate", [], f"no {canonical} in {new_owner} hierarchy")
    names = sorted(candidates)

    # Interface constraint: an override keeps the name of every declaring type.
    for old_type in declaring_types(old, owner, name, descriptor):
        new_type = cmap.forward.get(old_type) if is_obfuscated_class(old_type) else old_type
        if new_type in new and new_type in supertypes(new, new_owner):
            declared = {m[1] for m in new[new_type]["methods"]
                        if cmap.canon_desc(m[2], "new") == canonical}
            narrowed = [n for n in names if n in declared]
            if narrowed:
                names = narrowed
    if len(names) == 1:
        return MemberResult(names[0], "unique", names)

    # Trivial getters: same-type fields keep source order, so map the field read.
    # An interface declaration has no body; use the first implementation above
    # the owner instead.
    body_type, body = declaring, method
    if not method[4]:
        for current in supertypes(old, owner):
            implementation = next((m for m in old[current]["methods"]
                                   if m[1] == name and m[2] == descriptor and m[4]), None)
            if implementation:
                body_type, body = current, implementation
                break
    new_declaring = cmap.forward.get(body_type) if is_obfuscated_class(body_type) else body_type
    field_read = _own_field_read(old, body_type, body)
    if field_read and new_declaring in new:
        descriptor_read, position = field_read
        canonical_field = cmap.canon_desc(descriptor_read, "old")
        same_type = [f[1] for f in new[new_declaring]["fields"]
                     if cmap.canon_desc(f[2], "new") == canonical_field and not f[0] & 8]
        if position < len(same_type):
            target = same_type[position]
            implementations = {m[1]: m for m in new[new_declaring]["methods"]
                               if m[1] in names and m[4] and (m[0] & 8) == is_static
                               and cmap.canon_desc(m[2], "new") == canonical}
            readers = [n for n, m in implementations.items()
                       if any(r[0] == "F" and r[1] == new_declaring and r[2] == target for r in m[3])]
            if len(readers) == 1:
                return MemberResult(readers[0], "field-order", names,
                                    f"reads field #{position} of type {canonical_field}")

    # Abstract interface methods keep declaration order when the interface is unchanged.
    interface_new = cmap.forward.get(declaring) if is_obfuscated_class(declaring) else declaring
    if not method[4] and interface_new in new and old[declaring]["acc"] & 0x200:
        old_methods = old[declaring]["methods"]
        new_methods = new[interface_new]["methods"]
        position = old_methods.index(method)
        if len(old_methods) == len(new_methods) and new_methods[position][1] in names \
                and cmap.canon_desc(new_methods[position][2], "new") == canonical:
            return MemberResult(new_methods[position][1], "position", names,
                                f"interface method #{position}/{len(old_methods)}")

    # Otherwise vote by code similarity, size and relative declaration position.
    old_methods = old[declaring]["methods"]
    old_position = old_methods.index(method) / max(len(old_methods), 1)
    old_code = _code_features(method, "old", cmap)
    scored = []
    for candidate_name in names:
        current, candidate, position = candidates[candidate_name]
        similarity = weighted_jaccard(old_code, _code_features(candidate, "new", cmap)) if old_code else 1.0
        size = 1 - abs(method[4] - candidate[4]) / max(method[4], candidate[4], 1)
        place = 1 - abs(old_position - position / max(len(new[current]["methods"]), 1))
        scored.append((0.7 * similarity + 0.15 * size + 0.15 * place, candidate_name))
    scored.sort(reverse=True)
    margin = scored[0][0] - scored[1][0]
    confidence = "voted" if margin >= 0.05 else "REVIEW"
    return MemberResult(scored[0][1], confidence, names,
                        f"score {scored[0][0]:.3f}, margin {margin:.3f} over {scored[1][1]}")

