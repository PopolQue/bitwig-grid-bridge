"""Consistency checks for per-build private symbol tables and the remap tooling."""

import json

from tools.bitwig_remap.matcher import ClassMap, is_obfuscated_class, is_obfuscated_member
from tools.bitwig_remap.remap import JAVA, ROLES, is_class_role, read_layouts

SUPPORTED = {"6.1.1", "6.1.4", "6.2 Beta 1", "6.2 Beta 3"}


def test_every_supported_build_has_a_complete_symbol_table():
    layouts = read_layouts(JAVA)
    assert set(layouts) == SUPPORTED
    reference = set(layouts["6.1.1"])
    assert len(reference) == 73
    for version, table in layouts.items():
        assert set(table) == reference, version
        assert all(value and value != "?" for value in table.values()), version


def test_role_owners_cover_every_member_role():
    layouts = read_layouts(JAVA)
    roles = json.loads(ROLES.read_text(encoding="utf-8"))["versions"]
    assert set(roles) == SUPPORTED
    for version, usages in roles.items():
        members = {role for role, value in layouts[version].items() if not is_class_role(role, value)}
        assert set(usages) == members, version
        for role, entries in usages.items():
            assert entries, (version, role)
            assert all(entry["owner"] and "?" not in entry["owner"] + entry["params"] for entry in entries)


def test_obfuscated_names_are_recognized():
    assert is_obfuscated_class("KVE")
    assert is_obfuscated_class("com/bitwig/flt/app/ERr")
    assert not is_obfuscated_class("com/bitwig/flt/control_surface/proxy/BitwigStudioHost")
    assert not is_obfuscated_class("java/util/UUID")
    assert is_obfuscated_member("Qrv")
    assert not is_obfuscated_member("get")
    assert not is_obfuscated_member("asyncExec")


def test_descriptors_are_expressed_in_the_new_builds_names():
    classes = ClassMap({"KVE": "X1K"})
    assert classes.canon_desc("(Ljava/util/UUID;LKVE;)Ljava/io/File;", "old") == "(Ljava/util/UUID;LX1K;)Ljava/io/File;"
    assert classes.canon_desc("(LAbc;)V", "old") == "(L?;)V"
    assert classes.canon_desc("(LX1K;LZzz;)V", "new") == "(LX1K;L?;)V"
