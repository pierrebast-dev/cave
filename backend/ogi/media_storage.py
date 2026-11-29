"""Local on-disk media storage (person images) under ``settings.media_dir``."""
from __future__ import annotations

import mimetypes
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

from ogi.config import settings


# Raster formats accepted for person images. SVG is refused on purpose: it can
# carry scripts that would run in the API's origin when the file is opened.
_IMAGE_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"BM", "image/bmp"),
)


def sniff_image_type(content: bytes) -> str | None:
    """Image MIME type detected from the file's first bytes, or None if unsupported."""
    for signature, mime in _IMAGE_SIGNATURES:
        if content.startswith(signature):
            return mime
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    return None


@dataclass
class StoredMediaRef:
    backend: str
    path: str
    content_type: str


@dataclass
class MediaPayload:
    content: bytes
    content_type: str


def _safe_extension(filename: str | None, content_type: str | None) -> str:
    name_ext = Path(filename or "").suffix.lower()
    if name_ext in {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}:
        return name_ext

    guessed = mimetypes.guess_extension(content_type or "")
    if guessed:
        return ".jpg" if guessed == ".jpe" else guessed
    return ".bin"


def _store_local_media(
    *,
    project_id: UUID,
    entity_id: UUID,
    filename: str | None,
    content_type: str,
    content: bytes,
) -> StoredMediaRef:
    normalized_content_type = sniff_image_type(content)
    if normalized_content_type is None:
        raise ValueError("Unsupported image format")
    ext = _safe_extension(None, normalized_content_type)
    rel_path = (
        Path("projects")
        / str(project_id)
        / "entities"
        / str(entity_id)
        / f"{uuid4().hex}{ext}"
    )
    abs_path = settings.abs_media_path / rel_path
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_bytes(content)
    return StoredMediaRef(
        backend="local",
        path=rel_path.as_posix(),
        content_type=normalized_content_type,
    )


def store_person_visual_image(
    *,
    project_id: UUID,
    entity_id: UUID,
    filename: str | None,
    content_type: str,
    content: bytes,
) -> StoredMediaRef:
    return _store_local_media(
        project_id=project_id,
        entity_id=entity_id,
        filename=filename,
        content_type=content_type,
        content=content,
    )


def load_local_media(path: str, *, content_type: str | None = None) -> MediaPayload:
    rel_path = Path(path)
    abs_path = (settings.abs_media_path / rel_path).resolve()
    media_root = settings.abs_media_path.resolve()
    if media_root not in abs_path.parents and abs_path != media_root:
        raise FileNotFoundError("Invalid media path")
    content = abs_path.read_bytes()
    # Trust the bytes, not the stored type: files saved before SVG was refused
    # are served as opaque binary instead of an executable document.
    resolved_type = sniff_image_type(content) or "application/octet-stream"
    return MediaPayload(content=content, content_type=resolved_type)
