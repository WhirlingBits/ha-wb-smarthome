"""Firmware updates (protocol section 14): manifest, verified download, version comparison.

A hub reads the manifest the build published, downloads the image with its own
credentials, verifies it and serves it to the device, which downloads it with
``Sys.Update`` (:meth:`WbSmarthomeDevice.update_firmware`).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any

import aiohttp
from yarl import URL

from .exceptions import WbSmarthomeError

MANIFEST_FORMAT = 1
MAX_FIRMWARE_SIZE = 16 * 1024 * 1024
ESP_IMAGE_MAGIC = 0xE9


class FirmwareError(WbSmarthomeError):
    """Manifest or image invalid, or the download failed."""


@dataclass(frozen=True, slots=True)
class FirmwareManifest:
    """A firmware release (protocol section 14.2). ``url`` is absolute."""

    version: str
    url: str
    sha256: str
    size: int | None = None
    project: str | None = None
    model: str | None = None
    release_notes: str | None = None
    release_url: str | None = None

    @classmethod
    def from_dict(cls, data: Any, base_url: str | None = None) -> FirmwareManifest:
        if not isinstance(data, dict):
            raise FirmwareError("manifest is not a JSON object")
        if data.get("format") != MANIFEST_FORMAT:
            raise FirmwareError(f"unsupported manifest format {data.get('format')!r}")
        version, url, sha256 = data.get("version"), data.get("url"), data.get("sha256")
        if not isinstance(version, str) or not version:
            raise FirmwareError("manifest: version missing")
        if not isinstance(url, str) or not url:
            raise FirmwareError("manifest: url missing")
        if not isinstance(sha256, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", sha256):
            raise FirmwareError("manifest: sha256 must be 64 hex digits")
        size = data.get("size")
        if size is not None and (not isinstance(size, int) or isinstance(size, bool) or not 0 < size <= MAX_FIRMWARE_SIZE):
            raise FirmwareError("manifest: invalid size")
        absolute = str(URL(base_url).join(URL(url))) if base_url else url
        if URL(absolute).scheme not in ("http", "https"):
            raise FirmwareError("manifest: url must be http(s)")

        def opt(key: str) -> str | None:
            value = data.get(key)
            return value if isinstance(value, str) and value else None

        return cls(
            version=version,
            url=absolute,
            sha256=sha256.lower(),
            size=size,
            project=opt("project"),
            model=opt("model"),
            release_notes=opt("release_notes"),
            release_url=opt("release_url"),
        )

    def matches(self, model: str | None) -> bool:
        """The manifest is for a device of this model (no ``model`` in the manifest: any)."""
        return self.model is None or self.model == model


def _headers(header: str | None) -> dict[str, str]:
    """``"Name: value"`` (e.g. ``PRIVATE-TOKEN: glpat-…``) as a header dict."""
    if not header:
        return {}
    name, sep, value = header.partition(":")
    if not sep or not name.strip() or "\n" in header or "\r" in header:
        raise FirmwareError("header must look like 'Name: value'")
    return {name.strip(): value.strip()}


async def fetch_manifest(
    session: aiohttp.ClientSession, url: str, header: str | None = None, timeout: float = 20
) -> FirmwareManifest:
    """Download and check a manifest. ``header``: optional ``"Name: value"`` for the registry."""
    try:
        async with session.get(url, headers=_headers(header), timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
            if resp.status != 200:
                raise FirmwareError(f"manifest: HTTP {resp.status}")
            data = await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        raise FirmwareError(f"manifest: {err}") from err
    return FirmwareManifest.from_dict(data, base_url=str(resp.url))


async def download_firmware(
    session: aiohttp.ClientSession, manifest: FirmwareManifest, header: str | None = None, timeout: float = 300
) -> bytes:
    """Download the image of a manifest and verify size, SHA-256 and the ESP image header."""
    limit = manifest.size or MAX_FIRMWARE_SIZE
    digest = hashlib.sha256()
    chunks: list[bytes] = []
    received = 0
    try:
        async with session.get(
            manifest.url, headers=_headers(header), timeout=aiohttp.ClientTimeout(total=timeout)
        ) as resp:
            if resp.status != 200:
                raise FirmwareError(f"firmware: HTTP {resp.status}")
            async for chunk in resp.content.iter_chunked(65536):
                received += len(chunk)
                if received > limit:
                    raise FirmwareError("firmware larger than announced")
                digest.update(chunk)
                chunks.append(chunk)
    except (aiohttp.ClientError, TimeoutError) as err:
        raise FirmwareError(f"firmware: {err}") from err
    data = b"".join(chunks)
    if manifest.size is not None and len(data) != manifest.size:
        raise FirmwareError(f"firmware has {len(data)} bytes, the manifest says {manifest.size}")
    if digest.hexdigest() != manifest.sha256:
        raise FirmwareError("firmware does not match the SHA-256 of the manifest")
    if not data or data[0] != ESP_IMAGE_MAGIC:
        raise FirmwareError("not an ESP firmware image")
    return data


def _version_key(version: str) -> tuple[tuple[int, ...], int, tuple[Any, ...]] | None:
    """Semantic version key: (numbers, release before pre-release, pre-release parts); None if not parsable."""
    match = re.fullmatch(r"v?(\d+(?:\.\d+)*)(?:-([0-9A-Za-z.-]+))?(?:\+.*)?", version.strip())
    if match is None:
        return None
    numbers = tuple(int(n) for n in match.group(1).split("."))
    numbers = numbers + (0,) * (3 - len(numbers)) if len(numbers) < 3 else numbers
    pre = match.group(2)
    if pre is None:
        return numbers, 1, ()
    parts = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre.split("."))
    return numbers, 0, parts


def is_newer(latest: str, installed: str | None) -> bool:
    """True if ``latest`` should be offered to a device running ``installed``.

    Semantic versions are compared (2.10.0 > 2.9.1, 2.1.0 > 2.1.0-rc1); versions that
    cannot be parsed (e.g. ``git describe`` output) are offered when they differ.
    """
    if not installed:
        return True
    a, b = _version_key(latest), _version_key(installed)
    if a is None or b is None:
        return latest.strip() != installed.strip()
    return a > b
