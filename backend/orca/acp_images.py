"""Bounded, local validation for explicit ACP image prompt inputs.

Only PNG/JPEG files selected by the operator are read. Payload bytes are held
in memory for one invocation and are never copied to the Orca ledger.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat
import struct
import zlib

MAX_IMAGES = 4
MAX_IMAGE_BYTES = 4 * 1024 * 1024
MAX_TOTAL_BYTES = 8 * 1024 * 1024
MAX_DIMENSION = 8192
MAX_PIXELS = 20_000_000
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
JPEG_SOF_MARKERS = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                    0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


class ImageInputError(ValueError):
    """An explicitly selected image was unsafe, unsupported, or malformed."""


@dataclass(frozen=True)
class ImagePayload:
    mime_type: str
    data: bytes
    width: int
    height: int

    def fingerprint(self):
        return {"mimeType": self.mime_type, "sha256": hashlib.sha256(self.data).hexdigest(),
                "bytes": len(self.data), "width": self.width, "height": self.height}

    def prompt_block(self):
        return {"type": "image", "mimeType": self.mime_type,
                "data": base64.b64encode(self.data).decode("ascii")}


def _dimensions(width, height):
    if (type(width) is not int or type(height) is not int or width < 1 or height < 1
            or width > MAX_DIMENSION or height > MAX_DIMENSION or width * height > MAX_PIXELS):
        raise ImageInputError("image_dimensions_out_of_range")
    return width, height


def _png_dimensions(data):
    if not data.startswith(PNG_SIGNATURE):
        raise ImageInputError("image_format_unsupported")
    offset = len(PNG_SIGNATURE)
    width = height = None
    seen_data = False
    seen_end = False
    while offset + 12 <= len(data):
        length = struct.unpack_from(">I", data, offset)[0]
        kind = data[offset + 4:offset + 8]
        chunk_end = offset + 12 + length
        if chunk_end > len(data):
            raise ImageInputError("image_data_invalid")
        payload = data[offset + 8:offset + 8 + length]
        checksum = struct.unpack_from(">I", data, offset + 8 + length)[0]
        if zlib.crc32(kind + payload) & 0xFFFFFFFF != checksum:
            raise ImageInputError("image_data_invalid")
        if offset == len(PNG_SIGNATURE):
            if kind != b"IHDR" or length != 13:
                raise ImageInputError("image_data_invalid")
            width, height = struct.unpack_from(">II", payload, 0)
            _dimensions(width, height)
        elif kind == b"IHDR":
            raise ImageInputError("image_data_invalid")
        if kind in (b"acTL", b"fcTL", b"fdAT"):
            raise ImageInputError("animated_images_not_supported")
        if kind == b"IDAT":
            seen_data = True
        if kind == b"IEND":
            if length != 0 or not seen_data or chunk_end != len(data):
                raise ImageInputError("image_data_invalid")
            seen_end = True
            break
        if kind[:1].isupper() and kind not in (b"IHDR", b"PLTE", b"IDAT", b"IEND"):
            raise ImageInputError("image_data_invalid")
        offset = chunk_end
    if width is None or height is None or not seen_end:
        raise ImageInputError("image_data_invalid")
    return _dimensions(width, height)


def _jpeg_dimensions(data):
    if len(data) < 4 or data[:2] != b"\xff\xd8" or not data.endswith(b"\xff\xd9"):
        raise ImageInputError("image_format_unsupported")
    offset = 2
    width = height = None
    saw_scan = False
    while offset < len(data) - 2:
        if data[offset] != 0xFF:
            raise ImageInputError("image_data_invalid")
        while offset < len(data) and data[offset] == 0xFF:
            offset += 1
        if offset >= len(data):
            raise ImageInputError("image_data_invalid")
        marker = data[offset]
        offset += 1
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            continue
        if marker == 0xD9:
            break
        if offset + 2 > len(data):
            raise ImageInputError("image_data_invalid")
        length = struct.unpack_from(">H", data, offset)[0]
        end = offset + length
        if length < 2 or end > len(data):
            raise ImageInputError("image_data_invalid")
        if marker in JPEG_SOF_MARKERS:
            if length < 11:
                raise ImageInputError("image_data_invalid")
            height, width = struct.unpack_from(">HH", data, offset + 3)
            components = data[offset + 7]
            if components < 1 or components > 4 or length < 8 + 3 * components:
                raise ImageInputError("image_data_invalid")
            _dimensions(width, height)
        if marker == 0xDA:
            if width is None or height is None or length < 6:
                raise ImageInputError("image_data_invalid")
            saw_scan = True
            break
        offset = end
    if width is None or height is None or not saw_scan:
        raise ImageInputError("image_data_invalid")
    return _dimensions(width, height)


def _read_file(path):
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(Path(path).expanduser(), flags)
    except OSError as exc:
        raise ImageInputError("image_file_unavailable") from exc
    try:
        before = os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid()
                or before.st_size < 1 or before.st_size > MAX_IMAGE_BYTES):
            raise ImageInputError("image_file_unsafe_or_too_large")
        chunks = []
        remaining = MAX_IMAGE_BYTES + 1
        while remaining:
            chunk = os.read(fd, min(remaining, 1024 * 1024))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        data = b"".join(chunks)
        after = os.fstat(fd)
        if (len(data) != before.st_size or len(data) != after.st_size
                or before.st_dev != after.st_dev or before.st_ino != after.st_ino
                or len(data) > MAX_IMAGE_BYTES):
            raise ImageInputError("image_file_changed_while_reading")
        return data
    finally:
        os.close(fd)


def load_images(paths):
    """Read and validate up to four operator-selected PNG/JPEG files."""
    if not isinstance(paths, (list, tuple)) or len(paths) > MAX_IMAGES:
        raise ImageInputError("too_many_images")
    images = []
    total = 0
    for path in paths:
        data = _read_file(path)
        total += len(data)
        if total > MAX_TOTAL_BYTES:
            raise ImageInputError("total_image_bytes_exceeded")
        images.append(load_image_bytes(data))
    return tuple(images)


def load_image_bytes(data):
    """Validate one bounded in-memory PNG/JPEG without creating a temporary file."""
    if type(data) is not bytes or not data or len(data) > MAX_IMAGE_BYTES:
        raise ImageInputError("image_payload_invalid")
    if data.startswith(PNG_SIGNATURE):
        mime_type = "image/png"
        width, height = _png_dimensions(data)
    elif data.startswith(b"\xff\xd8"):
        mime_type = "image/jpeg"
        width, height = _jpeg_dimensions(data)
    else:
        raise ImageInputError("image_format_unsupported")
    return ImagePayload(mime_type, data, width, height)


def validate_images(images):
    """Revalidate in-memory payloads at the model-routing trust boundary."""
    if not isinstance(images, (tuple, list)) or len(images) > MAX_IMAGES:
        raise ImageInputError("too_many_images")
    total = 0
    for image in images:
        if (type(image) is not ImagePayload or type(image.data) is not bytes
                or len(image.data) < 1 or len(image.data) > MAX_IMAGE_BYTES):
            raise ImageInputError("image_payload_invalid")
        total += len(image.data)
        if total > MAX_TOTAL_BYTES:
            raise ImageInputError("total_image_bytes_exceeded")
        checked = load_image_bytes(image.data)
        mime_type, width, height = checked.mime_type, checked.width, checked.height
        if (image.mime_type != mime_type or image.width != width or image.height != height):
            raise ImageInputError("image_payload_invalid")
    return tuple(images)
