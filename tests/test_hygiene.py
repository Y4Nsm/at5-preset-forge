"""Clean-room, IP hygiene, local-path, and modularity enforcement tests."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from at5_forge.constants import EMPTY_SLOT_GUID

REPO_ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_EXTENSIONS = {".at5p", ".at4p", ".wav", ".flac", ".pak", ".cry", ".db", ".sqlite", ".sqlite3"}
FORBIDDEN_FILENAMES = {"inventory.json", "Presets.db"}

# Construct local-path patterns dynamically so this file does not match itself.
LOCAL_PATH_PATTERNS = [
    re.compile(r"C:\\\\Us" + r"ers\\\\", re.IGNORECASE),
    re.compile(r"C:/Us" + r"ers/", re.IGNORECASE),
    re.compile(r"D:\\\\Pl" + r"ugins", re.IGNORECASE),
    re.compile(r"D:/Pl" + r"ugins", re.IGNORECASE),
    re.compile(r"(?<![A-Za-z0-9_])/Us" + r"ers/", re.IGNORECASE),
]

UUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
FORBIDDEN_CLEAN_ROOM_CODE_PATTERNS = [
    re.compile(r"\.cr" + r"y\b", re.IGNORECASE),
    re.compile(r"AmpliTube 5\.app\.p" + r"ak", re.IGNORECASE),
    re.compile(r"CustomShop\.l" + r"ic", re.IGNORECASE),
    re.compile(r"IK Product Mana" + r"ger", re.IGNORECASE),
]


def _tracked_files() -> list[Path]:
    res = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=REPO_ROOT,
        capture_output=True,
        check=True,
    )
    entries = [p for p in res.stdout.decode("utf-8").split("\x00") if p]
    return [REPO_ROOT / p for p in entries if (REPO_ROOT / p).is_file()]


def test_no_forbidden_files_or_local_paths_in_git_tree() -> None:
    tracked = _tracked_files()
    assert tracked, "git ls-files returned empty file list"
    for path in tracked:
        rel = path.relative_to(REPO_ROOT).as_posix()
        assert path.suffix.lower() not in FORBIDDEN_EXTENSIONS, f"Forbidden extension in git tree: {rel}"
        assert path.name not in FORBIDDEN_FILENAMES, f"Forbidden filename in git tree: {rel}"
        if path.suffix.lower() in {".py", ".md", ".yml", ".yaml", ".toml", ".txt", ".json"}:
            text = path.read_text(encoding="utf-8")
            for pat in LOCAL_PATH_PATTERNS:
                assert not pat.search(text), f"Personal local path matched in tracked file {rel}: {pat.pattern}"


def test_no_static_ik_guids_or_clean_room_violations_in_package() -> None:
    for py_file in sorted((REPO_ROOT / "at5_forge").rglob("*.py")):
        rel = py_file.relative_to(REPO_ROOT).as_posix()
        text = py_file.read_text(encoding="utf-8")
        for pat in FORBIDDEN_CLEAN_ROOM_CODE_PATTERNS:
            assert not pat.search(text), f"Clean-room violation in {rel}: {pat.pattern}"
        for match in UUID_RE.findall(text):
            assert match.lower() == EMPTY_SLOT_GUID, f"Unauthorized static UUID {match} in {rel}"


def test_package_modules_respect_350_loc_cap() -> None:
    for py_file in sorted((REPO_ROOT / "at5_forge").rglob("*.py")):
        rel = py_file.relative_to(REPO_ROOT).as_posix()
        line_count = len(py_file.read_text(encoding="utf-8").splitlines())
        assert line_count <= 350, f"Module {rel} has {line_count} lines (soft cap is 350)"
