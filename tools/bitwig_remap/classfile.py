"""Minimal JVM class-file reader for structural comparison of Bitwig jars.

Reads only what the matcher needs: class flags, supertypes, field and method
signatures, string constants, and the constant-pool references made by each
method body. No bytecode is executed and nothing is loaded into a JVM.
"""
from __future__ import annotations

import pickle
import struct
import zipfile
from pathlib import Path
from typing import Any

ClassInfo = dict[str, Any]

# Opcodes followed by a two-byte constant-pool index.
_CP_INDEX_OPS = frozenset({0x13, 0x14, 0xB2, 0xB3, 0xB4, 0xB5, 0xB6, 0xB7, 0xB8, 0xBB, 0xBD, 0xC0, 0xC1})
_ONE_BYTE_OPERAND = frozenset({0x10, 0x15, 0x16, 0x17, 0x18, 0x19, 0x36, 0x37, 0x38, 0x39, 0x3A, 0xA9, 0xBC})


def parse_class(data: bytes) -> ClassInfo:
    count = struct.unpack(">H", data[8:10])[0]
    pool: list[Any] = [None] * count
    p, i = 10, 1
    while i < count:
        tag = data[p]
        p += 1
        if tag == 1:
            length = struct.unpack(">H", data[p:p + 2])[0]
            pool[i] = ("u", data[p + 2:p + 2 + length].decode("utf-8", "replace"))
            p += 2 + length
        elif tag in (3, 4):
            pool[i] = ("n", data[p:p + 4])
            p += 4
        elif tag in (5, 6):
            pool[i] = ("n", data[p:p + 8])
            p += 8
            i += 1
        elif tag == 7:
            pool[i] = ("c", struct.unpack(">H", data[p:p + 2])[0])
            p += 2
        elif tag == 8:
            pool[i] = ("s", struct.unpack(">H", data[p:p + 2])[0])
            p += 2
        elif tag in (9, 10, 11, 12, 17, 18):
            a, b = struct.unpack(">HH", data[p:p + 4])
            pool[i] = ("r", tag, a, b)
            p += 4
        elif tag == 15:
            p += 3
        elif tag in (16, 19, 20):
            p += 2
        else:
            raise ValueError(f"unknown constant-pool tag {tag}")
        i += 1

    def utf(k: int) -> str:
        return pool[k][1]

    def class_name(k: int) -> str:
        return utf(pool[k][1])

    def ref(k: int) -> tuple | None:
        entry = pool[k] if 0 < k < count else None
        if not entry:
            return None
        if entry[0] == "s":
            return ("S", utf(entry[1]))
        if entry[0] == "c":
            return ("C", class_name(k))
        if entry[0] == "r" and entry[1] in (9, 10, 11):
            name_type = pool[entry[3]]
            return ("F" if entry[1] == 9 else "M", class_name(entry[2]), utf(name_type[2]), utf(name_type[3]))
        if entry[0] == "n":
            return ("N", entry[1])
        return None

    def code_refs(code: bytes) -> list[tuple]:
        refs: list[tuple] = []
        j, end = 0, len(code)
        while j < end:
            op = code[j]
            if op == 0x12:  # ldc
                r = ref(code[j + 1])
                if r:
                    refs.append(r)
                j += 2
            elif op in _CP_INDEX_OPS:
                r = ref(struct.unpack(">H", code[j + 1:j + 3])[0])
                if r:
                    refs.append(r)
                j += 3
            elif op == 0xB9:  # invokeinterface
                r = ref(struct.unpack(">H", code[j + 1:j + 3])[0])
                if r:
                    refs.append(r)
                j += 5
            elif op == 0xBA:  # invokedynamic
                j += 5
            elif op == 0xC5:  # multianewarray
                r = ref(struct.unpack(">H", code[j + 1:j + 3])[0])
                if r:
                    refs.append(r)
                j += 4
            elif op == 0xAA:  # tableswitch
                k = (j + 4) & ~3
                low, high = struct.unpack(">ii", code[k + 4:k + 12])
                j = k + 12 + 4 * (high - low + 1)
            elif op == 0xAB:  # lookupswitch
                k = (j + 4) & ~3
                pairs = struct.unpack(">i", code[k + 4:k + 8])[0]
                j = k + 8 + 8 * pairs
            elif op == 0xC4:  # wide
                j += 6 if code[j + 1] == 0x84 else 4
            elif op in _ONE_BYTE_OPERAND:
                j += 2
            elif op in (0x11, 0x84, 0xC6, 0xC7) or 0x99 <= op <= 0xA8:
                j += 3
            elif op in (0xC8, 0xC9):
                j += 5
            else:
                j += 1
        return refs

    access, this, sup = struct.unpack(">HHH", data[p:p + 6])
    p += 6
    n = struct.unpack(">H", data[p:p + 2])[0]
    p += 2
    interfaces = [class_name(struct.unpack(">H", data[p + 2 * k:p + 2 * k + 2])[0]) for k in range(n)]
    p += 2 * n

    def members(with_code: bool) -> list[tuple]:
        nonlocal p
        out = []
        total = struct.unpack(">H", data[p:p + 2])[0]
        p += 2
        for _ in range(total):
            flags, name_index, desc_index, attributes = struct.unpack(">HHHH", data[p:p + 8])
            p += 8
            refs: list[tuple] = []
            code_length = 0
            for _ in range(attributes):
                attribute = utf(struct.unpack(">H", data[p:p + 2])[0])
                length = struct.unpack(">I", data[p + 2:p + 6])[0]
                if with_code and attribute == "Code":
                    code_length = struct.unpack(">I", data[p + 10:p + 14])[0]
                    try:
                        refs = code_refs(data[p + 14:p + 14 + code_length])
                    except (struct.error, IndexError):
                        refs = []
                p += 6 + length
            if with_code:
                out.append((flags, utf(name_index), utf(desc_index), tuple(refs), code_length))
            else:
                out.append((flags, utf(name_index), utf(desc_index)))
        return out

    fields = members(False)
    methods = members(True)
    strings = {utf(e[1]) for e in pool if e and e[0] == "s"}
    return {
        "name": class_name(this),
        "acc": access,
        "sup": class_name(sup) if sup else None,
        "ifs": interfaces,
        "fields": fields,
        "methods": methods,
        "strings": strings,
    }


def index_jar(jar: Path, cache_dir: Path | None = None) -> dict[str, ClassInfo]:
    """Parse every class in a jar, optionally caching the index by jar size/mtime."""
    jar = Path(jar)
    cache = None
    if cache_dir is not None:
        stat = jar.stat()
        cache = Path(cache_dir) / f"{jar.parent.parent.parent.name}-{stat.st_size}-{int(stat.st_mtime)}.pickle"
        if cache.exists():
            with cache.open("rb") as handle:
                return pickle.load(handle)
    index: dict[str, ClassInfo] = {}
    with zipfile.ZipFile(jar) as archive:
        for name in archive.namelist():
            if name.endswith(".class") and not name.startswith("META-INF"):
                try:
                    info = parse_class(archive.read(name))
                except (ValueError, struct.error, IndexError):
                    continue
                index[info["name"]] = info
    if cache is not None:
        cache.parent.mkdir(parents=True, exist_ok=True)
        with cache.open("wb") as handle:
            pickle.dump(index, handle)
    return index


def host_version(index: dict[str, ClassInfo]) -> str | None:
    """Return the constant Bitwig's controller host reports from getHostVersion()."""
    host = index.get("com/bitwig/flt/control_surface/proxy/BitwigStudioHost")
    if not host:
        return None
    for method in host["methods"]:
        if method[1] == "getHostVersion" and method[2] == "()Ljava/lang/String;":
            for ref in method[3]:
                if ref[0] == "S":
                    return ref[1]
    return None
