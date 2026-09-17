"""Exercise consumer archives with private files present in a disposable checkout."""

import importlib
import io
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

# The release CLI uses stdlib tomllib (the release job runs Python 3.13).
pytest.importorskip("tomllib")
release = importlib.import_module("scripts.build_release_bundle")


PRIVATE_CONTENT = b"private-release-regression-capture-not-for-publication"
PRIVATE_FILES = (
    "examples/capture.wav",
    "examples/song.mid",
    "examples/session-manifest.json",
    "examples/compositions/private-song.json",
    "examples/projects/polygrid-remote-controls/private.bwproject",
    "examples/projects/polygrid-remote-controls/auto-backups/project.bwproject",
    "data/song-delivery/manifest.json",
    "data/native-save/song.bwproject",
    ".impeccable/critique/review.md",
    ".maintainer/engineering.md",
    ".omp/mcp.json",
    ".omp/sessions/manifest.json",
    "docs/captures/private.png",
    "docs/private-session.md",
    "docs/assets/private-capture.png",
    "bitwig_mcp_server/private.capture.json",
    "extension/src/main/resources/private.capture.json",
)
PUBLIC_FIXTURES = {
    "examples/README.md",
    "examples/automation/grid_bridge_demo.py",
    "examples/compositions/ember-pulse.json",
    "examples/compositions/glass-aperture.json",
    "examples/compositions/style-presets.json",
    "examples/projects/polygrid-fx-chain/.bitwig-project",
    "examples/projects/polygrid-fx-chain/polygrid-fx-chain.bwproject",
    "examples/projects/polygrid-remote-controls/.bitwig-project",
    "examples/projects/polygrid-remote-controls/polygrid-remote-controls.bwproject",
}


@pytest.fixture(scope="module")
def built_public_source(tmp_path_factory):
    root = tmp_path_factory.mktemp("release-privacy-source")
    for relative in release.public_bundle_files():
        destination = root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(release.ROOT / relative, destination)
    for relative in PRIVATE_FILES:
        destination = root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(PRIVATE_CONTENT)
    # A previous egg-info run must not resurrect cached private file entries.
    stale_manifest = root / "bitwig_grid_bridge.egg-info/SOURCES.txt"
    stale_manifest.parent.mkdir()
    stale_manifest.write_text("\n".join(PRIVATE_FILES) + "\n")
    result = subprocess.run(
        [
            "uv", "build", "--offline", "--no-build-isolation", "--python", sys.executable,
            "--sdist", "--wheel", "--out-dir", "dist",
        ],
        cwd=root, check=False, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    return root


@pytest.fixture
def release_source(built_public_source, tmp_path, monkeypatch):
    root = tmp_path / "source"
    shutil.copytree(built_public_source, root)
    monkeypatch.setattr(release, "ROOT", root)
    version = release.source_versions()[0]
    extension = root / "extension/target/BitwigGridBridge.jar"
    extension.parent.mkdir()
    with zipfile.ZipFile(extension, "w") as archive:
        archive.writestr(
            "META-INF/maven/io.github.critxjt/bitwig-grid-bridge/pom.properties",
            f"groupId=io.github.critxjt\nartifactId=bitwig-grid-bridge\nversion={version}\n",
        )
    return root, version, extension


def test_public_archives_exclude_private_files_and_preserve_demo_fixtures(release_source, tmp_path):
    root, version, extension = release_source
    output = tmp_path / "release"
    output.mkdir()
    older_archive = output / "bitwig-grid-bridge-0.1.1.zip"
    older_archive.write_bytes(b"keep the previous release")
    older_tree = output / "bitwig-grid-bridge-0.1.1"
    older_tree.mkdir()
    (older_tree / "INSTALL.txt").write_bytes(b"previous installation")
    # The old prefix glob also matched these unrelated/stale version artifacts.
    for name in (
        f"bitwig_grid_bridge-{version}1-py3-none-any.whl",
        f"bitwig_grid_bridge-{version}rc1.tar.gz",
        "bitwig_grid_bridge-0.1.1.tar.gz",
    ):
        (root / "dist" / name).write_bytes(PRIVATE_CONTENT)

    standalone, bundle_path = release.build_bundle(version, extension, output)
    assert standalone.read_bytes() == extension.read_bytes()
    with zipfile.ZipFile(bundle_path) as archive:
        prefix = f"bitwig-grid-bridge-{version}/"
        files = {name.removeprefix(prefix) for name in archive.namelist() if not name.endswith("/")}
        assert PUBLIC_FIXTURES <= files
        assert "site/assets/bridge-logo.svg" in files
        assert "site/assets/bridge-logo-static.svg" in files
        assert "tools/prepare_docs.py" in files
        assert ".omp/skills/bitwig-grid-shaping/SKILL.md" in files
        assert not files.intersection(PRIVATE_FILES)
        assert not any(name.startswith(("data/", ".maintainer/", ".impeccable/")) for name in files)
        assert {name for name in files if name.startswith("python/")} == {
            f"python/bitwig_grid_bridge-{version}-py3-none-any.whl",
            f"python/bitwig_grid_bridge-{version}.tar.gz",
        }
        for relative in PUBLIC_FIXTURES:
            assert archive.read(prefix + relative) == (root / relative).read_bytes()
        assert all(PRIVATE_CONTENT not in archive.read(prefix + name) for name in files)

    with tarfile.open(root / "dist" / f"bitwig_grid_bridge-{version}.tar.gz") as archive:
        prefix = f"bitwig_grid_bridge-{version}/"
        files = {item.name.removeprefix(prefix) for item in archive.getmembers() if item.isfile()}
        assert "site/assets/bridge-logo-static.svg" in files
        assert PUBLIC_FIXTURES <= files
        assert not files.intersection(PRIVATE_FILES)
        for item in archive.getmembers():
            if item.isfile():
                assert PRIVATE_CONTENT not in archive.extractfile(item).read()
    with zipfile.ZipFile(root / "dist" / f"bitwig_grid_bridge-{version}-py3-none-any.whl") as archive:
        assert "bitwig_mcp_server/app.py" in archive.namelist()
        assert not set(archive.namelist()).intersection(PRIVATE_FILES)
        assert all(PRIVATE_CONTENT not in archive.read(name) for name in archive.namelist())

    assert older_archive.read_bytes() == b"keep the previous release"
    assert (older_tree / "INSTALL.txt").read_bytes() == b"previous installation"
    assert {path.name for path in output.iterdir()} == {
        older_archive.name, older_tree.name, standalone.name, bundle_path.name,
    }
    assert all((root / relative).read_bytes() == PRIVATE_CONTENT for relative in PRIVATE_FILES)


def test_git_keeps_generated_examples_and_local_state_private(release_source):
    root, _, _ = release_source
    subprocess.run(["git", "init", "--quiet"], cwd=root, check=True, capture_output=True)
    private = set(PRIVATE_FILES) - {"docs/private-session.md", "docs/assets/private-capture.png"}
    result = subprocess.run(
        ["git", "check-ignore", "--no-index", "--stdin"],
        cwd=root, input="\n".join(sorted(private | PUBLIC_FIXTURES)) + "\n",
        check=True, capture_output=True, text=True,
    )
    assert set(result.stdout.splitlines()) == private


def test_failed_archive_construction_preserves_releases_and_removes_staging(release_source, tmp_path, monkeypatch):
    _, version, extension = release_source
    output = tmp_path / "release"
    output.mkdir()
    existing = {
        f"bitwig-grid-bridge-{version}.zip": b"previous complete archive",
        "BitwigGridBridge.bwextension": b"previous complete extension",
        "bitwig-grid-bridge-0.1.1.zip": b"older archive",
    }
    for name, contents in existing.items():
        (output / name).write_bytes(contents)

    def interrupt_archive(base_name, *args, **kwargs):
        Path(base_name + ".zip").write_bytes(PRIVATE_CONTENT)
        raise OSError("simulated archive failure")

    monkeypatch.setattr(release.shutil, "make_archive", interrupt_archive)
    with pytest.raises(OSError, match="simulated archive failure"):
        release.build_bundle(version, extension, output)
    assert {path.name: path.read_bytes() for path in output.iterdir()} == existing


@pytest.mark.parametrize("problem", ["private-sdist", "stale-wheel", "stale-extension", "public-symlink"])
def test_unsafe_or_stale_release_inputs_fail_before_delivery(release_source, tmp_path, problem):
    root, version, extension = release_source
    if problem == "private-sdist":
        sdist = root / "dist" / f"bitwig_grid_bridge-{version}.tar.gz"
        with tarfile.open(sdist) as archive:
            entries = [(item, archive.extractfile(item).read()) for item in archive.getmembers() if item.isfile()]
        with tarfile.open(sdist, "w:gz") as archive:
            for item, contents in entries:
                archive.addfile(item, io.BytesIO(contents))
            private = tarfile.TarInfo(f"bitwig_grid_bridge-{version}/examples/session-manifest.json")
            private.size = len(PRIVATE_CONTENT)
            archive.addfile(private, io.BytesIO(PRIVATE_CONTENT))
    elif problem == "stale-wheel":
        wheel = root / "dist" / f"bitwig_grid_bridge-{version}-py3-none-any.whl"
        with zipfile.ZipFile(wheel) as archive:
            entries = [(item, archive.read(item)) for item in archive.infolist()]
        with zipfile.ZipFile(wheel, "w") as archive:
            for item, contents in entries:
                if item.filename == "bitwig_mcp_server/app.py":
                    contents += b"\n# a previous build at the same version\n"
                archive.writestr(item, contents)
    elif problem == "stale-extension":
        with zipfile.ZipFile(extension, "w") as archive:
            archive.writestr(
                "META-INF/maven/io.github.critxjt/bitwig-grid-bridge/pom.properties", "version=0.1.1\n",
            )
    else:
        public = root / ".omp/AGENTS.md"
        public.unlink()
        public.symlink_to(root / ".omp/mcp.json")

    output = tmp_path / "release"
    with pytest.raises(ValueError):
        release.build_bundle(version, extension, output)
    assert not output.exists() or not list(output.iterdir())
