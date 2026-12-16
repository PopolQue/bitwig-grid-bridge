#!/usr/bin/env python3
"""Check that a built extension's private Grid bindings resolve in a Bitwig build.

Runs the extension's real ``GridGraphAccess.initialize(version)`` against an
installed Bitwig's ``bitwig.jar`` in a separate JVM: every class and member of
that version's role table is looked up and type-checked, exactly as inside
Bitwig, without starting Bitwig. It proves the names resolve, not that each
role is semantically right; test in Bitwig after this passes.

Example::

    uv run python tools/bitwig_remap/verify.py \\
        --app "/Applications/Bitwig Studio 5.app" \\
        --extension extension/target/bitwig-6.1/BitwigGridBridge-6.1.jar

The JVM must read the Bitwig build's class files (Bitwig 6.2 needs Java 25+);
pass --java-home or set JAVA_HOME if the default java is too old.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:  # package import (tests) or script run
    from .classfile import host_version, index_jar
except ImportError:
    from classfile import host_version, index_jar  # type: ignore[no-redef]

PROBE = """
package io.github.critxjt.bitwig.gridbridge;

public final class RemapProbe {
    public static void main(String[] args) throws Exception {
        GridGraphAccess.initialize(args[0]);
        String[] fields = {"runtimeProblem", "hostModulatorsAvailable", "numberFormatFlags"};
        for (String name : fields) {
            java.lang.reflect.Field field = GridGraphAccess.class.getDeclaredField(name);
            field.setAccessible(true);
            System.out.println(name + "=" + field.get(null));
        }
    }
}
"""


def java_tools(java_home: str | None) -> tuple[str, str]:
    home = java_home or os.environ.get("JAVA_HOME")
    if home:
        return str(Path(home) / "bin" / "javac"), str(Path(home) / "bin" / "java")
    javac, java = shutil.which("javac"), shutil.which("java")
    if not javac or not java:
        raise SystemExit("no javac/java found; pass --java-home")
    return javac, java


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--app", required=True, help="Bitwig Studio .app (or install dir containing Contents/Java)")
    parser.add_argument("--extension", required=True, type=Path, help="built BitwigGridBridge*.jar")
    parser.add_argument("--version", help="host version; defaults to the build's getHostVersion()")
    parser.add_argument("--java-home")
    args = parser.parse_args()

    java_dir = Path(args.app) / "Contents" / "Java"
    bitwig_jar = java_dir / "bitwig.jar"
    version = args.version or host_version(index_jar(bitwig_jar))
    if not version:
        raise SystemExit("cannot read the host version; pass --version")
    javac, java = java_tools(args.java_home)
    classpath = os.pathsep.join(str(p) for p in (args.extension, bitwig_jar, java_dir / "libs.jar"))
    with tempfile.TemporaryDirectory() as work:
        source = Path(work) / "RemapProbe.java"
        source.write_text(PROBE, encoding="utf-8")
        subprocess.run([javac, "-d", work, "-cp", classpath, str(source)], check=True)
        completed = subprocess.run(
            [java, "-cp", os.pathsep.join([work, classpath]),
             "io.github.critxjt.bitwig.gridbridge.RemapProbe", version],
            capture_output=True, text=True,
        )
    output = completed.stdout + completed.stderr
    print(f"Bitwig {version}:")
    print("  " + output.strip().replace("\n", "\n  "))
    ok = completed.returncode == 0 and "runtimeProblem=null" in output \
        and "hostModulatorsAvailable=true" in output
    print("PASS: all private bindings resolve" if ok else "FAIL: see runtimeProblem above")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
