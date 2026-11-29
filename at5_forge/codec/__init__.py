"""6-layer AmpliTube 5 VST3 raw_state and .at5p XML codec."""

from __future__ import annotations

from at5_forge.codec.juce_b64 import (
    JUCE_B64_ALPHABET,
    VAR_MARKER_BOOL_FALSE,
    VAR_MARKER_BOOL_TRUE,
    VAR_MARKER_DOUBLE,
    VAR_MARKER_INT,
    VAR_MARKER_STRING,
    CodecError,
    ValueTreeNode,
    juce_b64_decode,
    juce_b64_encode,
    read_compressed_int,
    write_compressed_int,
)
from at5_forge.codec.raw_state import (
    RawStateEnvelope,
    build_raw_state,
    extract_preset_from_raw_state,
    inject_preset_into_raw_state,
    parse_raw_state,
    preset_xml_to_program_xml,
    program_xml_to_preset_xml,
)
from at5_forge.codec.xml_io import (
    PresetSchemaVariant,
    detect_preset_schema_variant,
    is_at5_modern_preset,
    normalize_speaker_guid,
    parse_at5p_xml,
    serialize_at5p_xml,
    write_at5p_atomic,
)

__all__ = [
    "CodecError",
    "JUCE_B64_ALPHABET",
    "PresetSchemaVariant",
    "RawStateEnvelope",
    "VAR_MARKER_BOOL_FALSE",
    "VAR_MARKER_BOOL_TRUE",
    "VAR_MARKER_DOUBLE",
    "VAR_MARKER_INT",
    "VAR_MARKER_STRING",
    "ValueTreeNode",
    "build_raw_state",
    "detect_preset_schema_variant",
    "extract_preset_from_raw_state",
    "inject_preset_into_raw_state",
    "is_at5_modern_preset",
    "juce_b64_decode",
    "juce_b64_encode",
    "normalize_speaker_guid",
    "parse_at5p_xml",
    "parse_raw_state",
    "preset_xml_to_program_xml",
    "program_xml_to_preset_xml",
    "read_compressed_int",
    "serialize_at5p_xml",
    "write_at5p_atomic",
    "write_compressed_int",
]
