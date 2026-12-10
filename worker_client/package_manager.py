"""
Code Package Downloader, SHA-256 Verifier, and Local Version Cache (Server B).
Supports both `current` and `serpbear_modified` process tracks independently.
"""

import hashlib
import hmac
import io
import json
import shutil
import subprocess
import sys
import urllib.parse
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Tuple

from api_client import ApiRequestError, ServerAClient

PACKAGE_DIR_MAP = {
    "current": "keyword_ranking_service",
    "serpbear_modified": "keyword_ranking_service_serpbear",
}


def _safe_extract_zip(zip_bytes: bytes, dest_dir: Path) -> None:
    """Extract zip archive while preventing Zip Slip path traversal."""
    dest_resolved = dest_dir.resolve()
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        for member in zf.infolist():
            member_path = (dest_resolved / member.filename).resolve()
            if not str(member_path).startswith(str(dest_resolved)):
                raise RuntimeError(f"Unsafe zip entry path detected: {member.filename}")
        zf.extractall(dest_resolved)


def sync_and_verify_code(
    client: ServerAClient,
    cache_dir: Path,
    process_type: str = "current",
    requested_version: Optional[str] = None,
    allow_offline_cache: bool = False,
) -> Tuple[str, Path]:
    """
    Fetch active/requested code version metadata from Server A for `process_type`,
    check local cache, download & SHA-256 verify if needed, and return (version, package_dir).
    """
    expected_pkg_subdir = PACKAGE_DIR_MAP.get(process_type, "keyword_ranking_service")
    track_cache_dir = cache_dir / process_type
    track_cache_dir.mkdir(parents=True, exist_ok=True)
    latest_marker = track_cache_dir / "latest_verified.json"

    params = {"process_type": process_type}
    if requested_version:
        params["version"] = requested_version
    qs = urllib.parse.urlencode(params)

    try:
        meta = client.get_json(f"code/version.php?{qs}")
        version = str(meta["version"])
        expected_sha256 = str(meta["sha256"]).lower()
    except ApiRequestError as e:
        if allow_offline_cache and latest_marker.exists():
            cached_meta = json.loads(latest_marker.read_text(encoding="utf-8"))
            cached_dir = track_cache_dir / f"v{cached_meta['version']}"
            if (cached_dir / ".verified.json").exists():
                print(
                    f"[Cache] Server A unavailable ({e}); using offline cached {process_type} v{cached_meta['version']}",
                    flush=True,
                )
                return str(cached_meta["version"]), cached_dir
        raise

    version_dir = track_cache_dir / f"v{version}"
    verified_file = version_dir / ".verified.json"

    if verified_file.exists() and (version_dir / expected_pkg_subdir).is_dir():
        try:
            vdata = json.loads(verified_file.read_text(encoding="utf-8"))
            if hmac.compare_digest(str(vdata.get("sha256", "")).lower(), expected_sha256):
                print(f"[Cache] Verified local package {process_type} v{version} (SHA-256 match)", flush=True)
                return version, version_dir
        except Exception:
            pass

    print(f"[Sync] Downloading {process_type} v{version} from Server A...", flush=True)
    dl_qs = urllib.parse.urlencode({"process_type": process_type, "version": version})
    zip_bytes, headers = client.download_bytes(f"code/download.php?{dl_qs}")

    header_sha = headers.get("x-package-sha256", "").lower()
    actual_sha256 = hashlib.sha256(zip_bytes).hexdigest().lower()

    if not hmac.compare_digest(actual_sha256, expected_sha256):
        raise RuntimeError(
            f"Package verification failed for {process_type} v{version}: expected {expected_sha256}, got {actual_sha256}"
        )
    if header_sha and not hmac.compare_digest(actual_sha256, header_sha):
        raise RuntimeError(
            f"Header checksum mismatch for {process_type} v{version}: header {header_sha}, actual {actual_sha256}"
        )

    tmp_dir = track_cache_dir / f".tmp_v{version}"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    _safe_extract_zip(zip_bytes, tmp_dir)

    if not (tmp_dir / expected_pkg_subdir).is_dir():
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise RuntimeError(f"Downloaded package is missing '{expected_pkg_subdir}/' directory")

    verified_payload = {
        "process_type": process_type,
        "version": version,
        "sha256": actual_sha256,
        "verified_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    (tmp_dir / ".verified.json").write_text(json.dumps(verified_payload, indent=2), encoding="utf-8")

    if version_dir.exists():
        shutil.rmtree(version_dir)
    tmp_dir.replace(version_dir)

    latest_marker.write_text(json.dumps(verified_payload, indent=2), encoding="utf-8")
    print(f"[Sync] Verified & cached {process_type} v{version} -> {version_dir}", flush=True)
    return version, version_dir


def ensure_dependencies(package_dir: Path, force: bool = False) -> None:
    """Install pip dependencies from the verified package's requirements.txt once per version."""
    req_file = package_dir / "requirements.txt"
    if not req_file.is_file():
        return

    marker = package_dir / ".deps_installed"
    req_hash = hashlib.sha256(req_file.read_bytes()).hexdigest()

    if not force and marker.is_file():
        try:
            if marker.read_text(encoding="utf-8").strip() == req_hash:
                return
        except Exception:
            pass

    print(f"[Deps] Installing dependencies from {req_file}...", flush=True)
    cmd = [sys.executable, "-m", "pip", "install", "-r", str(req_file)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        combined = (proc.stderr or "") + "\n" + (proc.stdout or "")
        if "externally-managed-environment" in combined:
            print("[Deps] PEP 668 system Python detected — retrying with --break-system-packages...", flush=True)
            subprocess.check_call(cmd + ["--break-system-packages"])
        else:
            if proc.stdout:
                print(proc.stdout, flush=True)
            if proc.stderr:
                print(proc.stderr, file=sys.stderr, flush=True)
            raise subprocess.CalledProcessError(proc.returncode, cmd)
    else:
        if proc.stdout:
            print(proc.stdout, flush=True)
    marker.write_text(req_hash, encoding="utf-8")
    print("[Deps] Dependencies installed.", flush=True)
