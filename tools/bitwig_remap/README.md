# Bitwig private-symbol remapping

The native Grid graph features call Bitwig internals whose class and member
names are obfuscated (`KVE`, `Qrv`, ...) and **regenerated for every Bitwig
build**, including bugfix releases. `GridGraphAccess.LAYOUTS` therefore keeps
one role table per exact `host.getHostVersion()` string; any other version fails
closed. These tools produce and check the table for a new build.

| File | Purpose |
|---|---|
| `remap.py` | Proposes the table for a new build from an existing one by comparing the two `bitwig.jar` files structurally. |
| `verify.py` | Runs the extension's real `GridGraphAccess.initialize()` against an installed build and reports whether every binding resolves. |
| `roles.json` | Where each member role is invoked (runtime owner class and parameters) per build; jars alone cannot tell this. |
| `matcher.py`, `classfile.py` | Class-file reader and structural matcher. Nothing is executed or loaded from Bitwig's jars. |

## Adding a Bitwig build

You need the new build installed and a nearby already-supported build installed
side by side (rename the older `.app`, as with `/Applications/Bitwig Studio 5.app`).

```bash
# 1. Propose the table (prints it; exits 1 while any row needs review).
make remap FROM=6.1.4 FROM_APP="/Applications/Bitwig Studio 5.app" \
    TO_APP="/Applications/Bitwig Studio.app" ARGS="--write-roles"

# 2. Review rows marked REVIEW / CONFLICT / UNMAPPED (see below), then paste the
#    printed "VERSION", layout(...) block into GridGraphAccess.LAYOUTS.

# 3. Build the matching variant and check that every binding resolves.
make build-extension
make verify-bindings APP="/Applications/Bitwig Studio.app" \
    EXT=extension/target/bitwig-6.2/BitwigGridBridge.jar
```

Bitwig 6.2 class files need Java 25 or newer for `verify.py` (`ARGS="--java-home ..."`).
Use the variant whose Controller API the build supports: `bitwig-6.1` (API 25)
for 6.1.x, `bitwig-6.2` (API 26) for 6.2.

Finally, test in Bitwig: select a Grid device and read the graph
(module x/y, ports, connections, parameter values and ranges).

## Reading the confidence column

| Confidence | Evidence |
|---|---|
| `class` | Class matched with a clear score margin. |
| `unique` / `real-name` | Only one member with that canonical signature exists, or the name is not obfuscated. |
| `field-order` | Same-type getters disambiguated by the field they read; fields keep source order. |
| `position` | Abstract interface method at the same index of an unchanged interface. |
| `voted` | Several candidates; bytecode similarity picked one with a clear margin. |
| `REVIEW` | Close vote. Inspect both candidates with `javap -p -c` from both builds. |
| `CONFLICT` / `UNMAPPED` | Usages disagree or nothing matched; the role needs manual work. |

Example of a review: `hostModulatorMapping` has two identical-looking getters.
In each build the right one leads to a property accessor whose constructor
names the string `modulation_mappings` (the other is
`auxiliary_modulation_mappings`), so following the call into that accessor
with `javap -c` settles it.

## Regression check

If the target version already has a table, `remap.py` compares its proposal
with it. `6.1.1 → 6.2 Beta 1` reproduces all 72 roles, flagging only
`inputClass` and `hostModulatorMapping` for review.
`6.2 Beta 1 → 6.2 Beta 3` maps all 73 roles; only `hostModulatorMapping` needs review
(`uNm.tHJ` reads property id 3616, the same as Beta 1's `uca`; `sKf` reads 11497).
