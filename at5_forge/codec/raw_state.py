"""6-layer AmpliTube 5 VST3 raw_state envelope parser, builder, and Program<->Preset converter."""

from __future__ import annotations

import struct
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Final

from at5_forge.codec.juce_b64 import (
    CodecError,
    ValueTreeNode,
    juce_b64_decode,
    juce_b64_encode,
)

OUTER_MAGIC: Final[bytes] = b"VC2!"
INNER_HEADER_SIZE: Final[int] = 176
JUCE_PRIVATE_MAGIC: Final[bytes] = b"JUCEPrivateData"


@dataclass
class RawStateEnvelope:
    """Decoded 6-layer AmpliTube 5 VST3 raw_state container."""

    outer_prefix: bytes
    outer_xml_str: str
    outer_trailer: bytes
    header_176: bytes
    state_vt: ValueTreeNode
    private_prefix: bytes
    private_vt: ValueTreeNode | None
    raw_trailer_fallback: bytes = b""

    @property
    def preset_data(self) -> str:
        """Return XML string stored inside State/PresetData."""
        val = self.state_vt.get_string_prop("PresetData")
        if val is None:
            raise CodecError("PresetData string property missing from State ValueTree")
        return val

    @preset_data.setter
    def preset_data(self, xml_text: str) -> None:
        """Replace State/PresetData XML string."""
        self.state_vt.set_string_prop("PresetData", xml_text)

    @property
    def bypass(self) -> bool | None:
        """Return host VST3 Bypass flag from JUCEPrivateData, or None if unavailable."""
        if self.private_vt is None:
            return None
        return self.private_vt.get_bool_prop("Bypass")

    def set_bypass(self, enabled: bool) -> None:
        """Update host VST3 Bypass flag in JUCEPrivateData."""
        if self.private_vt is None:
            raise CodecError("Cannot set Bypass: JUCEPrivateData ValueTree not present")
        self.private_vt.set_bool_prop("Bypass", enabled)

    def serialize_trailer(self) -> bytes:
        """Serialize FBCh trailing section including JUCEPrivateData footer."""
        if self.private_vt is None:
            return self.raw_trailer_fallback
        vt_bytes = self.private_vt.serialize()
        return self.private_prefix + vt_bytes + struct.pack("<Q", len(vt_bytes)) + JUCE_PRIVATE_MAGIC


def _parse_fbch_trailer(trailer: bytes) -> tuple[bytes, ValueTreeNode | None, bytes]:
    if trailer.endswith(JUCE_PRIVATE_MAGIC) and len(trailer) >= len(JUCE_PRIVATE_MAGIC) + 8:
        size_offset = len(trailer) - len(JUCE_PRIVATE_MAGIC) - 8
        vt_len = struct.unpack_from("<Q", trailer, size_offset)[0]
        vt_start = size_offset - vt_len
        if vt_start >= 0:
            private_vt, end_pos = ValueTreeNode.parse(trailer, vt_start)
            if end_pos == size_offset:
                return trailer[:vt_start], private_vt, b""
    return b"", None, trailer


def parse_raw_state(raw: bytes) -> RawStateEnvelope:
    """Decode all 6 layers of AmpliTube 5.vst3 raw_state bytes."""
    if len(raw) < 8 or raw[:4] != OUTER_MAGIC:
        raise CodecError(f"Expected {OUTER_MAGIC!r} outer magic, got {raw[:4]!r}")
    xml_len = struct.unpack_from("<I", raw, 4)[0]
    if 8 + xml_len > len(raw):
        raise CodecError(f"Truncated outer VST3 XML: declared {xml_len} bytes, total {len(raw)}")

    try:
        outer_xml_str = raw[8 : 8 + xml_len].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CodecError("Outer VST3 state XML is not valid UTF-8") from exc
    outer_trailer = raw[8 + xml_len :]

    try:
        root = ET.fromstring(outer_xml_str)
    except ET.ParseError as exc:
        raise CodecError(f"Invalid outer VST3PluginState XML: {exc}") from exc
    icomp = root.find("IComponent")
    if icomp is None or not icomp.text:
        raise CodecError("Missing <IComponent> payload inside <VST3PluginState>")

    inner = juce_b64_decode(icomp.text)
    if len(inner) < INNER_HEADER_SIZE:
        raise CodecError(f"Inner chunk too short ({len(inner)} < {INNER_HEADER_SIZE})")
    if inner[:4] != b"VstW" or inner[16:20] != b"CcnK" or inner[24:28] != b"FBCh":
        raise CodecError("Invalid Layer 4 VstW/CcnK/FBCh framing")

    ccnk_size = struct.unpack_from(">I", inner, 20)[0]
    fbch_size = struct.unpack_from(">I", inner, 172)[0]
    if ccnk_size != len(inner) - 24:
        raise CodecError(f"CcnK byteSize mismatch: {ccnk_size} != {len(inner) - 24}")
    if fbch_size != len(inner) - INNER_HEADER_SIZE:
        raise CodecError(f"FBCh chunkSize mismatch: {fbch_size} != {len(inner) - INNER_HEADER_SIZE}")

    state_vt, end_pos = ValueTreeNode.parse(inner, INNER_HEADER_SIZE)
    private_prefix, private_vt, fallback = _parse_fbch_trailer(inner[end_pos:])
    return RawStateEnvelope(
        outer_prefix=raw[:4],
        outer_xml_str=outer_xml_str,
        outer_trailer=outer_trailer,
        header_176=inner[:INNER_HEADER_SIZE],
        state_vt=state_vt,
        private_prefix=private_prefix,
        private_vt=private_vt,
        raw_trailer_fallback=fallback,
    )


def build_raw_state(env: RawStateEnvelope) -> bytes:
    """Rebuild raw_state bytes, recomputing all 6 coupled lengths dynamically."""
    if len(env.header_176) != INNER_HEADER_SIZE:
        raise CodecError(f"header_176 must be {INNER_HEADER_SIZE} bytes, got {len(env.header_176)}")

    inner = bytearray(env.header_176 + env.state_vt.serialize() + env.serialize_trailer())
    total_len = len(inner)
    struct.pack_into(">I", inner, 20, total_len - 24)
    struct.pack_into(">I", inner, 172, total_len - INNER_HEADER_SIZE)

    b64_payload = juce_b64_encode(bytes(inner))
    start_tag = "<IComponent>"
    end_tag = "</IComponent>"
    try:
        i0 = env.outer_xml_str.index(start_tag) + len(start_tag)
        i1 = env.outer_xml_str.index(end_tag, i0)
    except ValueError as exc:
        raise CodecError("Outer XML template missing <IComponent>...</IComponent>") from exc

    new_outer_xml = env.outer_xml_str[:i0] + b64_payload + env.outer_xml_str[i1:]
    new_outer_bytes = new_outer_xml.encode("utf-8")
    return env.outer_prefix + struct.pack("<I", len(new_outer_bytes)) + new_outer_bytes + env.outer_trailer


def preset_xml_to_program_xml(
    preset_xml: str,
    template_program_xml: str,
    preset_name: str,
    preset_path: str = "",
) -> str:
    """Convert disk <Preset ...> XML into runtime <Program ...> XML with <Settings>/<Automation>."""
    try:
        p_root = ET.fromstring(preset_xml)
        t_root = ET.fromstring(template_program_xml)
    except ET.ParseError as exc:
        raise CodecError(f"Invalid XML during Preset->Program conversion: {exc}") from exc

    prog_attrib = dict(p_root.attrib)
    prog_attrib["PresetName"] = preset_name
    prog_attrib["PresetPath"] = preset_path

    prog = ET.Element("Program", prog_attrib)
    for child in p_root:
        if child.tag in ("Settings", "Automation"):
            continue
        prog.append(child)

    for tag in ("Settings", "Automation"):
        t_child = t_root.find(tag)
        if t_child is not None:
            prog.append(t_child)

    return '<?xml version="1.0" encoding="UTF-8"?>\n\n' + ET.tostring(prog, encoding="unicode")


def program_xml_to_preset_xml(program_xml: str) -> str:
    """Convert runtime <Program ...> XML back into disk <Preset ...> XML."""
    try:
        prog = ET.fromstring(program_xml)
    except ET.ParseError as exc:
        raise CodecError(f"Invalid XML during Program->Preset conversion: {exc}") from exc

    attrib = {k: v for k, v in prog.attrib.items() if k not in ("PresetName", "PresetPath")}
    preset = ET.Element("Preset", attrib)
    for child in prog:
        if child.tag in ("Settings", "Automation"):
            continue
        preset.append(child)
    return '<?xml version="1.0" encoding="UTF-8"?>\n\n' + ET.tostring(preset, encoding="unicode")


def inject_preset_into_raw_state(
    template_raw_state: bytes,
    preset_xml: str,
    *,
    preset_name: str = "ForgePreset",
    preset_path: str = "",
    bypass: bool = False,
) -> bytes:
    """Inject a disk <Preset> XML into a template raw_state and return updated bytes."""
    env = parse_raw_state(template_raw_state)
    env.preset_data = preset_xml_to_program_xml(
        preset_xml,
        env.preset_data,
        preset_name=preset_name,
        preset_path=preset_path,
    )
    if env.private_vt is not None:
        env.set_bypass(bypass)
    return build_raw_state(env)


def extract_preset_from_raw_state(raw_state: bytes) -> str:
    """Extract runtime PresetData from raw_state and normalize to <Preset> XML."""
    env = parse_raw_state(raw_state)
    return program_xml_to_preset_xml(env.preset_data)
