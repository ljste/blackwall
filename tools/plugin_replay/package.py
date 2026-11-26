"""Read locally packed Even Hub v1 plugin files without extracting to disk."""
import json
from dataclasses import dataclass
from hashlib import sha256, sha512
from io import BytesIO
from pathlib import Path, PurePosixPath
from struct import Struct

from compression.zstd import ZstdDecompressor, ZstdError

MASK = b"EVEN REALITIES"
UNMASK = tuple(bytes.maketrans(bytes(range(256)), bytes(i ^ key for i in range(256))) for key in MASK)
HEADER = Struct("<4sHHIII")
FILE_TAG, DIR_TAG, END_TAG = 0xBAA9BAE4, 0xBAA9BAE5, 0xBAA9BAE3
LIMIT = 100 * 1024 * 1024


def read(stream: BytesIO, size: int) -> bytes:
    data = stream.read(size)
    if len(data) != size:
        raise ValueError("Truncated EHPK record")
    return data


def unmask(payload: bytes) -> bytes:
    result = bytearray(len(payload))
    for offset, table in enumerate(UNMASK):
        result[offset :: len(MASK)] = payload[offset :: len(MASK)].translate(table)
    return bytes(result)


def package_path(data: bytes) -> str:
    name = unmask(data).decode("utf-8")
    if not name or "\\" in name or "\x00" in name or any(p in ("", ".", "..") for p in name.split("/")):
        raise ValueError("Invalid package-relative path")
    return name


@dataclass(frozen=True)
class Plugin:
    package_id: str
    version: str
    digest: str
    entry: str
    assets: dict[str, bytes]

    @classmethod
    def load(cls, path: Path) -> "Plugin":
        if path.stat().st_size > LIMIT:
            raise ValueError("EHPK exceeds the supported 100 MiB package size")
        data = path.read_bytes()
        stream = BytesIO(data)
        magic, major, minor, offset, count, reserved = HEADER.unpack(read(stream, HEADER.size))
        if (magic, major, minor, offset, reserved) != (b"EHPK", 1, 1, HEADER.size, 0) or count > 65535:
            raise ValueError("Unsupported EHPK header")
        entries: dict[str, bytes] = {}
        total = 0
        for _ in range(count):
            tag = int.from_bytes(read(stream, 4), "little")
            if tag == DIR_TAG:
                _, length = Struct("<HH").unpack(read(stream, 4))
                package_path(read(stream, length))
                continue
            if tag != FILE_TAG:
                raise ValueError("Unsupported EHPK record type")
            packed, size, compression, _, length = Struct("<IIBBH").unpack(read(stream, 12))
            name = package_path(read(stream, length))
            total += size
            if total > 2 * LIMIT or name in entries or compression not in (0, 1):
                raise ValueError("Invalid EHPK size, duplicate path or compression method")
            body = unmask(read(stream, packed))
            if compression:
                decoder = ZstdDecompressor()
                try:
                    body = decoder.decompress(body, size + 1)
                except ZstdError as exc:
                    raise ValueError("Invalid compressed package asset") from exc
                if not decoder.eof or decoder.unused_data:
                    raise ValueError("Incomplete or oversized compressed asset")
            if len(body) != size:
                raise ValueError("Package asset size mismatch")
            entries[name] = body
        if (
            int.from_bytes(read(stream, 4), "little") != END_TAG
            or stream.read() != sha512(data[:-68]).digest()
        ):
            raise ValueError("Invalid EHPK trailer or content digest")
        manifest = json.loads(entries.pop("app.json", b"{}"))
        if not isinstance(manifest, dict) or not all(
            isinstance(manifest.get(k), str) and manifest[k] for k in ("package_id", "version", "entrypoint")
        ):
            raise ValueError("Missing EHPK application manifest")
        entry = str(PurePosixPath(manifest["entrypoint"]))
        roots = {name.split("/", 1)[0] for name in entries if "/" in name}
        matches = [root + "/" for root in roots if root + "/" + entry in entries]
        if len(matches) != 1:
            raise ValueError("Could not identify a unique packaged web entrypoint")
        prefix = matches[0]
        assets = {
            name.removeprefix(prefix): value for name, value in entries.items() if name.startswith(prefix)
        }
        return cls(manifest["package_id"], manifest["version"], sha256(data).hexdigest(), entry, assets)
