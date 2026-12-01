"""MIT (TONE3000) guitar DI pack downloader with SHA-256 verification and TarSlip-safe extraction."""

from __future__ import annotations

import hashlib
import os
import tarfile
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import urlopen

from at5_forge.dsp.di_loader import load_di_manifest

DEFAULT_DI_RELEASE_URL = (
    "https://github.com/Y4Nsm/at5-preset-forge/releases/download/di-v1.0/at5-di-suite-v1.0.tar.gz"
)
DEFAULT_DI_SHA256 = "4f4ebc9d10f9da3445ddbd1bd029d472b2d998a20584baff2553b0b6f7987958"


class DIFetchError(RuntimeError):
    """Raised when downloading, SHA-256 verification, or archive extraction fails."""


def compute_sha256_file(path: Path) -> str:
    """Compute lowercase hexadecimal SHA-256 digest of a file in 64 KB chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _safe_extract_tar_gz(archive_path: Path, dest_dir: Path) -> list[Path]:
    dest_root = dest_dir.resolve()
    extracted: list[Path] = []
    with tarfile.open(archive_path, mode="r:gz") as tf:
        members = tf.getmembers()
        for member in members:
            raw_name = member.name.replace("\\", "/")
            if raw_name.startswith("/") or ":" in raw_name or ".." in Path(raw_name).parts:
                raise DIFetchError(f"Blocked unsafe archive path: {member.name!r}")
            if member.issym() or member.islnk() or member.isdev():
                raise DIFetchError(f"Blocked unsafe special archive entry: {member.name!r}")
            target = (dest_root / raw_name).resolve()
            if target != dest_root and not target.is_relative_to(dest_root):
                raise DIFetchError(f"Archive path escapes destination: {member.name!r}")

        for member in members:
            target = (dest_root / member.name.replace("\\", "/")).resolve()
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if not member.isreg():
                continue
            src = tf.extractfile(member)
            if src is None:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix=".di_ext_", dir=str(target.parent))
            tmp_p = Path(tmp_name)
            try:
                with os.fdopen(fd, "wb") as out_f, src:
                    while True:
                        buf = src.read(65536)
                        if not buf:
                            break
                        out_f.write(buf)
                os.replace(tmp_p, target)
            except Exception:
                tmp_p.unlink(missing_ok=True)
                raise
            extracted.append(target)
    return extracted


def fetch_di_suite(
    dest_dir: Path,
    *,
    url: str | None = None,
    manifest_path: Path | None = None,
    expected_sha256: str | None = None,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """Download DI suite archive or WAV into dest_dir with SHA-256 verification and safe extraction."""
    eff_url = (url or os.environ.get("AT5_DI_RELEASE_URL") or DEFAULT_DI_RELEASE_URL).strip()
    parsed = urlparse(eff_url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise DIFetchError(f"Unsupported or invalid DI download URL: {eff_url!r}")

    exp_hash = expected_sha256.strip().lower() if expected_sha256 else None
    if exp_hash is None and manifest_path is not None and manifest_path.is_file():
        man = load_di_manifest(manifest_path)
        if man.sha256:
            exp_hash = man.sha256.strip().lower()
    if exp_hash is None and eff_url == DEFAULT_DI_RELEASE_URL:
        exp_hash = DEFAULT_DI_SHA256

    dest_dir.mkdir(parents=True, exist_ok=True)
    url_name = Path(parsed.path).name or "di-suite.tar.gz"
    fd, tmp_name = tempfile.mkstemp(prefix=".di_dl_", suffix=f"_{url_name}", dir=str(dest_dir))
    tmp_path = Path(tmp_name)
    files: list[Path] = []
    try:
        with os.fdopen(fd, "wb") as out_f:
            try:
                with urlopen(eff_url, timeout=timeout) as resp:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        out_f.write(chunk)
            except Exception as exc:
                raise DIFetchError(f"Failed downloading DI suite from {eff_url}: {exc}") from exc

        actual_hex = compute_sha256_file(tmp_path)
        if exp_hash is not None and actual_hex != exp_hash:
            raise DIFetchError(f"SHA-256 mismatch for {url_name}: expected {exp_hash}, got {actual_hex}")

        low_name = url_name.lower()
        if low_name.endswith(".tar.gz") or low_name.endswith(".tgz"):
            files = _safe_extract_tar_gz(tmp_path, dest_dir)
            tmp_path.unlink(missing_ok=True)
        else:
            final_file = dest_dir / url_name
            os.replace(tmp_path, final_file)
            files = [final_file]
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    return {
        "ok": True,
        "url": eff_url,
        "dest_dir": str(dest_dir),
        "sha256": actual_hex,
        "verified_sha256": exp_hash is not None,
        "files": [str(p) for p in files],
    }
