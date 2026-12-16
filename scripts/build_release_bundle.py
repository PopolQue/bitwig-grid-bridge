#!/usr/bin/env python3
"""Assemble curated public assets locally; this command does not publish them."""

from __future__ import annotations

import argparse
import re
import shutil
import stat
import tarfile
import tempfile
import tomllib
import xml.etree.ElementTree as ET
import zipfile
from email.parser import BytesParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# These are authored demonstrations, not output directories. Keep the exact
# exceptions aligned with .gitignore and MANIFEST.in; new examples need review.
PUBLIC_EXAMPLES = (
    "examples/README.md",
    "examples/automation/grid_bridge_demo.py",
    "examples/compositions/ember-pulse.json",
    "examples/compositions/glass-aperture.json",
    "examples/compositions/style-presets.json",
    "examples/projects/polygrid-fx-chain/.bitwig-project",
    "examples/projects/polygrid-fx-chain/polygrid-fx-chain.bwproject",
    "examples/projects/polygrid-remote-controls/.bitwig-project",
    "examples/projects/polygrid-remote-controls/polygrid-remote-controls.bwproject",
)
PUBLIC_FILES = (
    ".gitignore",
    "README.md",
    "CONTRIBUTING.md",
    "LICENSE",
    "MANIFEST.in",
    "Makefile",
    "pyproject.toml",
    "uv.lock",
    "PRODUCT.md",
    "DESIGN.md",
    "design.json",
    ".omp/AGENTS.md",
    ".omp/extensions/bitwig-grid.ts",
    ".omp/skills/bitwig-grid-shaping/SKILL.md",
    "docs/index.md",
    "docs/quickstart.md",
    "docs/installation.md",
    "docs/release-0.2.0.md",
    "docs/release-0.2.1.md",
    "docs/workflows.md",
    "docs/scripting.md",
    "docs/cheatsheet.md",
    "docs/techno-quickstart.md",
    "docs/live-set.md",
    "docs/musical-styling.md",
    "docs/grid-device-inventory.md",
    "docs/grid-device-inventory.json",
    "docs/grid-modulator-catalog.md",
    "docs/agent/index.md",
    "docs/agent/models.md",
    "docs/agent/protocol.md",
    "docs/agent/tools.md",
    "docs/agent/workflows.md",
    "site/templates/base.html",
    "site/templates/page.html",
    "site/templates/search.html",
    "site/pages.json",
    "site/assets/docs.css",
    "site/assets/bridge-logo.svg",
    "site/assets/bridge-logo-static.svg",
    "site/assets/bridge-mark.svg",
    "site/assets/github-mark.svg",
    "site/assets/fonts/Silkscreen-Regular.woff2",
    "site/assets/fonts/Silkscreen-Bold.woff2",
    "site/assets/fonts/ibm-plex-mono-latin-400.woff2",
    "site/assets/fonts/provenance.json",
    "tools/prepare_docs.py",
    "tools/tool_reference.py",
    "extension/pom.xml",
    "extension/src/main/resources/META-INF/services/com.bitwig.extension.ExtensionDefinition",
    "scripts/build_release_bundle.py",
)
EGG_INFO_FILES = (
    "PKG-INFO", "SOURCES.txt", "dependency_links.txt", "entry_points.txt",
    "requires.txt", "top_level.txt",
)

SDIST_ASSETS = (
    "site/assets/bridge-logo-static.svg",
)


def source_versions() -> tuple[str, str, str, str]:
    with (ROOT / "pyproject.toml").open("rb") as file:
        python_version = tomllib.load(file)["project"]["version"]
    with (ROOT / "uv.lock").open("rb") as file:
        lock_version = next(
            package["version"] for package in tomllib.load(file)["package"]
            if package["name"] == "bitwig-grid-bridge"
        )

    pom_root = ET.parse(ROOT / "extension" / "pom.xml").getroot()
    namespace = "{http://maven.apache.org/POM/4.0.0}"
    maven_version = pom_root.findtext(f"{namespace}version")
    if maven_version is None:
        raise ValueError("extension/pom.xml has no project version")

    java_source = (
        ROOT
        / "extension"
        / "src/main/java/io/github/critxjt/bitwig/gridbridge/GridBridgeExtensionDefinition.java"
    ).read_text()
    match = re.search(r'getVersion\(\)\s*\{\s*return "([^"]+)"', java_source)
    if match is None:
        raise ValueError("GridBridgeExtensionDefinition.java has no extension version")
    return str(python_version), str(lock_version), maven_version, match.group(1)


def python_sources() -> set[str]:
    return {path.relative_to(ROOT).as_posix() for path in (ROOT / "bitwig_mcp_server").rglob("*.py")}


def public_bundle_files() -> list[str]:
    files = set(PUBLIC_FILES) | set(PUBLIC_EXAMPLES) | python_sources()
    files.update(path.relative_to(ROOT).as_posix() for path in (ROOT / "extension/src").rglob("*.java"))
    return sorted(files)


def copy_public_file(source: Path, destination: Path) -> None:
    # Never follow a public-path symlink into a private file or directory.
    if any(path.is_symlink() for path in (source, *source.parents)):
        raise ValueError("release inputs must not be symlinks")
    if not source.is_file():
        raise FileNotFoundError(f"release input not found: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def check_metadata(contents: bytes, version: str) -> None:
    metadata = BytesParser().parsebytes(contents, headersonly=True)
    if metadata["Name"] != "bitwig-grid-bridge" or metadata["Version"] != version:
        raise ValueError("distribution metadata does not match the release name/version")


def release_distributions(version: str) -> tuple[Path, Path]:
    # Exact names: 0.2.0 must never pick up 0.2.01, a prerelease, or an old build tag.
    wheel = ROOT / "dist" / f"bitwig_grid_bridge-{version}-py3-none-any.whl"
    sdist = ROOT / "dist" / f"bitwig_grid_bridge-{version}.tar.gz"
    sources = python_sources()
    dist_info = f"bitwig_grid_bridge-{version}.dist-info"
    wheel_allowed = sources | {
        f"{dist_info}/{name}" for name in (
            "METADATA", "WHEEL", "RECORD", "entry_points.txt", "top_level.txt", "licenses/LICENSE",
        )
    }
    with zipfile.ZipFile(wheel) as archive:
        wheel_members = [item for item in archive.infolist() if not item.is_dir()]
        wheel_names = [item.filename for item in wheel_members]
        if len(wheel_names) != len(set(wheel_names)) or set(wheel_names) - wheel_allowed:
            raise ValueError("wheel contains non-public or duplicate files; rebuild Python distributions")
        if any(stat.S_ISLNK(item.external_attr >> 16) for item in wheel_members):
            raise ValueError("wheel contains a symlink")
        check_metadata(archive.read(f"{dist_info}/METADATA"), version)
        for relative in sources:
            if archive.read(relative) != (ROOT / relative).read_bytes():
                raise ValueError("wheel is stale; rebuild Python distributions")

    public_source = sources | set(PUBLIC_EXAMPLES) | set(SDIST_ASSETS) | {"LICENSE", "README.md", "pyproject.toml", "MANIFEST.in"}
    sdist_allowed = public_source | {"PKG-INFO", "setup.cfg"} | {
        f"bitwig_grid_bridge.egg-info/{name}" for name in EGG_INFO_FILES
    }
    prefix = f"bitwig_grid_bridge-{version}/"
    with tarfile.open(sdist, "r:gz") as archive:
        sdist_members = [item for item in archive.getmembers() if not item.isdir()]
        sdist_names = [item.name for item in sdist_members]
        if (
            any(not item.isfile() or not item.name.startswith(prefix) for item in sdist_members)
            or len(sdist_names) != len(set(sdist_names))
            or {name.removeprefix(prefix) for name in sdist_names} - sdist_allowed
        ):
            raise ValueError("source distribution contains non-public files; rebuild Python distributions")
        metadata = archive.extractfile(prefix + "PKG-INFO")
        if metadata is None:
            raise ValueError("source distribution has no package metadata")
        check_metadata(metadata.read(), version)
        for relative in public_source:
            member = archive.extractfile(prefix + relative)
            if member is None or member.read() != (ROOT / relative).read_bytes():
                raise ValueError("source distribution is stale; rebuild Python distributions")
    return wheel, sdist


def check_extension(extension: Path, version: str) -> None:
    if not extension.is_file():
        raise FileNotFoundError(f"built extension not found: {extension}")
    with zipfile.ZipFile(extension) as archive:
        properties = archive.read("META-INF/maven/io.github.critxjt/bitwig-grid-bridge/pom.properties").decode()
    match = re.search(r"^version=(.+)$", properties, re.MULTILINE)
    if match is None or match.group(1).strip() != version:
        raise ValueError("built extension is stale; rebuild the extension for this version")


def build_bundle(
    version: str, extension: Path, output: Path, legacy_extension: Path | None = None
) -> tuple[Path, Path]:
    versions = source_versions()
    if versions != (version,) * len(versions):
        raise ValueError(f"source versions {versions} do not match release version {version}")
    check_extension(extension, version)
    if legacy_extension is not None:
        check_extension(legacy_extension, version)
    distributions = release_distributions(version)

    output.mkdir(parents=True, exist_ok=True)
    bundle_name = f"bitwig-grid-bridge-{version}"
    archive_path = output / f"{bundle_name}.zip"
    standalone = output / "BitwigGridBridge.bwextension"
    # A private staging directory is removed even on failure. Only completed
    # files replace outputs; no exploded tree or partial ZIP is left for upload.
    # Other versions' archives/directories are intentionally untouched.
    with tempfile.TemporaryDirectory(prefix=".bundle-", dir=output) as staging:
        stage = Path(staging)
        bundle = stage / bundle_name
        for relative in public_bundle_files():
            copy_public_file(ROOT / relative, bundle / relative)
        copy_public_file(extension, bundle / "BitwigGridBridge.bwextension")
        if legacy_extension is not None:
            copy_public_file(legacy_extension, bundle / "BitwigGridBridge-6.1.bwextension")
        for distribution in distributions:
            copy_public_file(distribution, bundle / "python" / distribution.name)
        (bundle / "INSTALL.txt").write_text(
            f"""Bitwig Grid Bridge {version}

1. Copy BitwigGridBridge.bwextension (Bitwig 6.2) and/or
   BitwigGridBridge-6.1.bwextension (Bitwig 6.1.x) to your Bitwig Extensions folder.
2. Restart Bitwig, then enable "Bitwig Grid Bridge" (6.2) or
   "Bitwig Grid Bridge (Bitwig 6.1)" under Settings > Controllers. Enable only one.
3. From this directory, run `uv sync --frozen` and then `uv run bitwig-mcp`
   when an MCP client needs the optional adapter. Configure your MCP client
   locally; machine-specific .omp/mcp.json settings are not distributed.
4. Use docs/quickstart.md and docs/workflows.md for the first verified change.

The Python wheel and source distribution are in python/. Maven is optional
for users of this bundle; rebuild the extension with `make build-extension`
only when developing the Java extension from source.

Generated music, captures, projects, sessions, listening and evidence records
stay local in data/. Only the explicitly authored examples are public fixtures.
""",
            encoding="utf-8",
        )
        staged_archive = Path(shutil.make_archive(str(stage / bundle_name), "zip", root_dir=stage, base_dir=bundle_name))
        staged_extension = stage / "BitwigGridBridge.bwextension"
        copy_public_file(extension, staged_extension)
        staged_archive.replace(archive_path)
        staged_extension.replace(standalone)
    return standalone, archive_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--extension", type=Path, required=True, help="Bitwig 6.2 build")
    parser.add_argument("--extension-6-1", type=Path, help="optional Bitwig 6.1 build")
    parser.add_argument("--output", type=Path, default=ROOT / "release")
    args = parser.parse_args()
    standalone, archive = build_bundle(
        args.version,
        ROOT / args.extension if not args.extension.is_absolute() else args.extension,
        ROOT / args.output if not args.output.is_absolute() else args.output,
        None if args.extension_6_1 is None
        else ROOT / args.extension_6_1 if not args.extension_6_1.is_absolute() else args.extension_6_1,
    )
    print(standalone)
    print(archive)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
