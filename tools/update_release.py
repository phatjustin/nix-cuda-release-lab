#!/usr/bin/env python3
"""Fetch a GitHub release and write reviewable Nix source metadata."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import tempfile
from pathlib import Path
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class UpdateError(RuntimeError):
    """An upstream release could not be converted into safe metadata."""


Opener = Callable[..., object]
VERSION_RE = re.compile(
    r"^v?(?P<version>\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?)$"
)


def _request_bytes(url: str, opener: Opener = urlopen) -> bytes:
    request = Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "nix-cuda-release-lab-updater",
        },
    )
    try:
        with opener(request) as response:
            return response.read()
    except (HTTPError, URLError, OSError) as error:
        raise UpdateError(f"download failed for {url}: {error}") from error


def _release_endpoint(repository: str, api_url: str) -> str:
    if not re.fullmatch(r"[^/]+/[^/]+", repository):
        raise UpdateError("repository must have the form OWNER/REPOSITORY")
    return f"{api_url.rstrip('/')}/repos/{repository}/releases/latest"


def _parse_release(payload: bytes, repository: str) -> dict[str, str]:
    try:
        release = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise UpdateError(f"release metadata is not valid JSON: {error}") from error
    if not isinstance(release, dict):
        raise UpdateError("release metadata must be a JSON object")

    tag = release.get("tag_name")
    match = VERSION_RE.fullmatch(tag) if isinstance(tag, str) else None
    if match is None:
        raise UpdateError("release metadata has no semantic-version tag_name")

    tarball_url = release.get("tarball_url")
    if not isinstance(tarball_url, str) or not tarball_url.startswith(("http://", "https://")):
        raise UpdateError("release metadata has no valid tarball_url")

    release_url = release.get("html_url")
    if not isinstance(release_url, str) or not release_url.startswith("https://"):
        raise UpdateError("release metadata has no valid html_url")
    if release.get("draft") or release.get("prerelease"):
        raise UpdateError("draft and prerelease releases are not accepted")

    return {
        "repository": repository,
        "version": match.group("version"),
        "tag": tag,
        "tarball_url": tarball_url,
        "release_url": release_url,
    }


def _nix_hash(data: bytes) -> str:
    digest = hashlib.sha256(data).digest()
    return "sha256-" + base64.b64encode(digest).decode("ascii")


def _metadata(release: dict[str, str], archive: bytes) -> dict[str, object]:
    return {
        "repository": release["repository"],
        "version": release["version"],
        "tag": release["tag"],
        "source": {
            "url": release["tarball_url"],
            "hash": _nix_hash(archive),
        },
        "release": release["release_url"],
    }


def update_release(
    repository: str,
    output: Path,
    api_url: str = "https://api.github.com",
    opener: Opener = urlopen,
) -> tuple[dict[str, object], bool]:
    release = _parse_release(
        _request_bytes(_release_endpoint(repository, api_url), opener), repository
    )
    metadata = _metadata(release, _request_bytes(release["tarball_url"], opener))

    if output.exists():
        try:
            previous = json.loads(output.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise UpdateError(f"existing output is not valid JSON: {error}") from error
        if not isinstance(previous, dict):
            raise UpdateError("existing output must be a JSON object")
        previous_source = previous.get("source")
        previous_hash = (
            previous_source.get("hash")
            if isinstance(previous_source, dict)
            else None
        )
        if (
            previous.get("repository") == repository
            and previous.get("tag") == metadata["tag"]
            and previous_hash != metadata["source"]["hash"]
        ):
            raise UpdateError(
                "source hash changed for the existing release; inspect the upstream archive"
            )
        if previous == metadata:
            return metadata, False

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=output.parent, delete=False
    ) as temporary:
        json.dump(metadata, temporary, indent=2, sort_keys=True)
        temporary.write("\n")
        temporary_path = Path(temporary.name)
    temporary_path.replace(output)
    return metadata, True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", help="GitHub repository, for example NVIDIA/cuda-python")
    parser.add_argument(
        "--output", type=Path, default=Path("nix/upstream-release.json")
    )
    parser.add_argument("--api-url", default="https://api.github.com")
    args = parser.parse_args()

    try:
        metadata, changed = update_release(args.repository, args.output, args.api_url)
    except UpdateError as error:
        parser.error(str(error))
    state = "updated" if changed else "already current"
    print(f"{state}: {metadata['repository']} {metadata['version']} -> {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
