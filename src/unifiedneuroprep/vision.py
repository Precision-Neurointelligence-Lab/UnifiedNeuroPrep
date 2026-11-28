"""Explicit, bounded review of local QC figures with a configured vision model."""
from __future__ import annotations

import base64
from pathlib import Path
import re
import struct
import xml.etree.ElementTree as ET
import zlib

from .project import Project


IMAGE_MIMES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".webp": "image/webp", ".svg": "image/png"}
MAX_IMAGES = 4
MAX_IMAGE_BYTES = 8 * 1024 * 1024
WARNING = ("Selected images will be sent to the configured AI provider. "
           "Images may consume many model tokens and may incur API charges. "
           "Review the selected files and your provider's pricing before sending. "
           "Generated SVG overlays are converted to PNG; their text captions are not included.")


def _supported(path: Path) -> bool:
    return path.suffix.lower() in IMAGE_MIMES and (path.suffix.lower() != ".svg" or
            path.name == "wmh_overlay.svg" or path.name.endswith(("_dwi_mask.svg", "_smri_mask_overlay.svg")))


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def _svg_overlay_png(path: Path) -> bytes:
    """Rasterize the rectangle-based QC overlays we generate, without external SVG fetches."""
    source = path.read_bytes()
    if len(source) > MAX_IMAGE_BYTES or b"<!DOCTYPE" in source.upper() or b"<!ENTITY" in source.upper():
        raise ValueError("selected QC SVG is too large or contains unsupported XML declarations")
    root = ET.fromstring(source)
    if root.tag.rsplit("}", 1)[-1] != "svg":
        raise ValueError("selected QC SVG has no SVG root")
    view = root.get("viewBox", "").replace(",", " ").split()
    if len(view) != 4 or view[:2] != ["0", "0"]:
        raise ValueError("selected QC SVG has an unsupported viewBox")
    width, height = (int(float(value)) for value in view[2:])
    scale = 2
    if not 0 < width <= 1024 or not 0 < height <= 1024 or width * height > 1_000_000:
        raise ValueError("selected QC SVG dimensions are too large")
    image_width, image_height = width * scale, height * scale
    pixels = bytearray(image_width * image_height * 3)
    translate = re.compile(r"translate\(\s*([-\d.]+)(?:[ ,]+([-\d.]+))?\s*\)")
    rectangles = 0

    def coordinate(value: str | None, size: int) -> float:
        if value is None:
            return 0.0
        return size * float(value[:-1]) / 100 if value.endswith("%") else float(value)

    def visit(element: ET.Element, offset_x: float = 0, offset_y: float = 0) -> None:
        nonlocal rectangles
        tag = element.tag.rsplit("}", 1)[-1]
        if tag not in ("svg", "g", "rect", "text", "title", "desc"):
            raise ValueError("selected QC SVG uses unsupported graphics")
        transform = element.get("transform")
        if transform:
            match = translate.fullmatch(transform)
            if not match:
                raise ValueError("selected QC SVG uses unsupported transforms")
            offset_x += float(match.group(1))
            offset_y += float(match.group(2) or 0)
        if tag == "rect":
            rectangles += 1
            if rectangles > 200_000:
                raise ValueError("selected QC SVG has too many rectangles")
            fill = element.get("fill", "")
            if not re.fullmatch(r"#[0-9a-fA-F]{6}", fill):
                raise ValueError("selected QC SVG uses unsupported colors")
            color = bytes.fromhex(fill[1:])
            x0 = max(0, min(image_width, round((coordinate(element.get("x"), width) + offset_x) * scale)))
            y0 = max(0, min(image_height, round((coordinate(element.get("y"), height) + offset_y) * scale)))
            x1 = max(0, min(image_width, round((coordinate(element.get("x"), width) +
                                                 coordinate(element.get("width"), width) + offset_x) * scale)))
            y1 = max(0, min(image_height, round((coordinate(element.get("y"), height) +
                                                  coordinate(element.get("height"), height) + offset_y) * scale)))
            row = color * max(0, x1 - x0)
            for y in range(y0, y1):
                start = (y * image_width + x0) * 3
                pixels[start:start + len(row)] = row
        for child in element:
            visit(child, offset_x, offset_y)

    visit(root)
    if rectangles == 0:
        raise ValueError("selected QC SVG has no rasterizable overlay")
    raw = b"".join(b"\0" + pixels[y * image_width * 3:(y + 1) * image_width * 3]
                   for y in range(image_height))
    png = (b"\x89PNG\r\n\x1a\n" +
           _png_chunk(b"IHDR", struct.pack(">IIBBBBB", image_width, image_height, 8, 2, 0, 0, 0)) +
           _png_chunk(b"IDAT", zlib.compress(raw, 6)) + _png_chunk(b"IEND", b""))
    if len(png) > MAX_IMAGE_BYTES:
        raise ValueError("selected QC SVG exceeds the image size limit after conversion")
    return png


def _figure_roots(project: Project) -> list[Path]:
    roots = []
    for modality in project.modalities:
        root = project.output / modality
        for folder in (root / "qc", root / "derivatives"):
            if folder.is_dir():
                roots.append(folder)
    return roots


def qc_images(project: Project) -> list[dict]:
    """List bounded QC figures produced under a configured modality output."""
    output = project.output.resolve()
    images = []
    for folder in _figure_roots(project):
        for path in folder.rglob("*"):
            if not _supported(path) or not path.is_file():
                continue
            resolved = path.resolve()
            if output not in resolved.parents or not any(
                    part in ("qc", "qc_figures", "figures", "figure", "figs")
                    for part in path.relative_to(output).parts[:-1]):
                continue
            size = path.stat().st_size
            if 0 < size <= MAX_IMAGE_BYTES:
                images.append({"path": str(path.relative_to(output)), "bytes": size})
    return sorted(images, key=lambda item: item["path"])


def selected_images(project: Project, selected: list[str]) -> list[tuple[str, str, str]]:
    """Resolve a small, explicit subset of the current QC image inventory."""
    if not isinstance(selected, list) or not 1 <= len(selected) <= MAX_IMAGES or any(
            not isinstance(name, str) for name in selected) or len(selected) != len(set(selected)):
        raise ValueError(f"select 1 to {MAX_IMAGES} distinct QC images")
    allowed = {item["path"] for item in qc_images(project)}
    if any(name not in allowed for name in selected):
        raise ValueError("selected image is not an available QC figure; refresh the list")
    output = project.output.resolve()
    result = []
    for name in selected:
        path = (output / name).resolve()
        if output not in path.parents or path.stat().st_size > MAX_IMAGE_BYTES:
            raise ValueError("selected QC image is unavailable or too large")
        data = _svg_overlay_png(path) if path.suffix.lower() == ".svg" else path.read_bytes()
        if len(data) > MAX_IMAGE_BYTES:
            raise ValueError("selected QC image exceeds the image size limit")
        result.append((name, IMAGE_MIMES[path.suffix.lower()],
                       base64.b64encode(data).decode("ascii")))
    return result
