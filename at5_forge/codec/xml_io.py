"""Deterministic XML parsing, schema detection, speaker normalization, and atomic .at5p writes."""

from __future__ import annotations

import os
import re
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Literal

from at5_forge.codec.juce_b64 import CodecError
from at5_forge.constants import AT5_ROOT_CHILD_TAGS

PresetSchemaVariant = Literal["at4_legacy", "at5_v1", "at5_v2", "unknown"]

_HEX_32_RE = re.compile(r"^[0-9a-fA-F]{32}$")
_TAG_ORDER: dict[str, int] = {tag: idx for idx, tag in enumerate(AT5_ROOT_CHILD_TAGS)}


def parse_at5p_xml(xml_text: str) -> ET.Element:
    """Parse an .at5p or <Program> XML string into an ElementTree Element."""
    try:
        return ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise CodecError(f"Invalid .at5p XML: {exc}") from exc


def detect_preset_schema_variant(root: ET.Element) -> PresetSchemaVariant:
    """Classify an XML preset root as at4_legacy (16-tag), at5_v1, at5_v2, or unknown."""
    if root.tag not in ("Preset", "Program"):
        return "unknown"
    child_tags = {child.tag for child in root}
    has_studio = "Studio" in child_tags
    if not has_studio and ("StompA" in child_tags or "RackA" in child_tags):
        return "at4_legacy"
    if has_studio and "AmpA" in child_tags and "CabA" in child_tags:
        version = root.attrib.get("Version")
        if version == "2":
            return "at5_v2"
        if version == "1":
            return "at5_v1"
    return "unknown"


def is_at5_modern_preset(root: ET.Element) -> bool:
    """Return True only for 27-tag AT5 v1/v2 presets (excludes legacy 16-tag AT4)."""
    return detect_preset_schema_variant(root) in ("at5_v1", "at5_v2")


def normalize_speaker_guid(guid: str) -> str:
    """Validate and convert a speaker UUID into lowercase 32-hex without hyphens."""
    compact = guid.strip().replace("-", "")
    if not _HEX_32_RE.match(compact):
        raise CodecError(f"Invalid speaker GUID {guid!r}: expected 32 hex chars (with or without hyphens)")
    return compact.lower()


def serialize_at5p_xml(root: ET.Element, *, canonical_order: bool = True) -> str:
    """Serialize an XML Element deterministically with UTF-8 XML declaration."""
    target = root
    if canonical_order:
        ordered = ET.Element(root.tag, dict(root.attrib))
        children = list(root)
        children.sort(key=lambda el: _TAG_ORDER.get(el.tag, len(_TAG_ORDER)))
        for child in children:
            ordered.append(child)
        target = ordered
    return '<?xml version="1.0" encoding="UTF-8"?>\n\n' + ET.tostring(target, encoding="unicode")


def write_at5p_atomic(path: Path, xml_text: str) -> None:
    """Atomically write UTF-8 .at5p XML to path via same-directory temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.stem}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(xml_text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
