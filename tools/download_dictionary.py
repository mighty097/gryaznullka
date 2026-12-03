"""Download the pinned JMdict JSON export and verify its published SHA-256."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from urllib.request import Request, urlopen

SOURCE_URL = (
    "https://github.com/scriptin/jmdict-simplified/releases/download/"
    "3.6.2%2B20261201004531/"
    "jmdict-all-3.6.2%2B20261201004531.json.tgz"
)
SOURCE_SHA256 = "b3079eb97f7fd08d29988d52a64aedc62b224fe9d6ed32084e885eef1dea1dbf"
SOURCE_TAG = "3.6.2+20261201004531"
LATEST_RELEASE_API = "https://api.github.com/repos/scriptin/jmdict-simplified/releases/latest"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _latest_release() -> dict[str, str]:
    request = Request(
        LATEST_RELEASE_API,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "Japanese-Sensei/0.6"},
    )
    with urlopen(request, timeout=30) as response:
        release = json.load(response)
    assets = [
        asset
        for asset in release.get("assets", [])
        if asset.get("name", "").startswith("jmdict-all-")
        and asset.get("name", "").endswith(".json.tgz")
    ]
    if len(assets) != 1:
        raise ValueError(
            "Latest jmdict-simplified release has no unique multilingual JMdict archive"
        )
    asset = assets[0]
    digest = str(asset.get("digest", ""))
    if not digest.startswith("sha256:"):
        raise ValueError("Latest JMdict release does not provide a SHA-256 asset digest")
    return {
        "tag_name": str(release.get("tag_name", "unknown")),
        "published_at": str(release.get("published_at", "unknown")),
        "asset_name": str(asset["name"]),
        "url": str(asset["browser_download_url"]),
        "sha256": digest.removeprefix("sha256:"),
    }


def download_dictionary(destination: str | Path, *, latest: bool = False) -> dict[str, str | Path]:
    output = Path(destination).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    if latest:
        source = _latest_release()
    else:
        source = {
            "tag_name": SOURCE_TAG,
            "published_at": "2026-12-01",
            "asset_name": "jmdict-all-3.6.2+20261201004531.json.tgz",
            "url": SOURCE_URL,
            "sha256": SOURCE_SHA256,
        }
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{output.name}.", suffix=".download", dir=output.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        request = Request(source["url"], headers={"User-Agent": "Japanese-Sensei/0.6"})
        with urlopen(request, timeout=60) as response, temporary.open("wb") as target:
            while chunk := response.read(1024 * 1024):
                target.write(chunk)
        actual_hash = _sha256(temporary)
        if actual_hash != source["sha256"]:
            raise ValueError(
                f"JMdict archive checksum mismatch: expected {source['sha256']}, got {actual_hash}"
            )
        os.replace(temporary, output)
        manifest = {
            **source,
            "downloaded_sha256": actual_hash,
            "source_url": source["url"],
        }
        manifest_path = output.with_suffix(output.suffix + ".manifest.json")
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return {"destination": output, "manifest": manifest_path, **manifest}
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Download the pinned JMdict data archive.")
    parser.add_argument(
        "--output",
        type=Path,
        default=project_root / "data/dictionaries/JMdict-current.json.tgz",
    )
    parser.add_argument(
        "--latest",
        action="store_true",
        help="получить последний релиз и проверить SHA-256 из GitHub Releases API",
    )
    args = parser.parse_args(argv)
    try:
        result = download_dictionary(args.output, latest=args.latest)
    except (OSError, ValueError) as exc:
        print(f"Dictionary download failed: {exc}", file=sys.stderr)
        return 2
    print(
        f"Verified JMdict archive: {result['destination']}\n"
        f"Release: {result['tag_name']}\n"
        f"Release published at: {result['published_at']}\n"
        f"SHA-256: {result['sha256']}\n"
        f"Manifest: {result['manifest']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
