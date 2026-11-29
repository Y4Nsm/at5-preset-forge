"""JUCE MemoryBlock Base64 encoding and binary ValueTree primitives."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final

JUCE_B64_ALPHABET: Final[str] = ".ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+"
_JUCE_B64_REV: Final[dict[str, int]] = {ch: idx for idx, ch in enumerate(JUCE_B64_ALPHABET)}

VAR_MARKER_INT: Final[int] = 0x01
VAR_MARKER_BOOL_TRUE: Final[int] = 0x02
VAR_MARKER_BOOL_FALSE: Final[int] = 0x03
VAR_MARKER_DOUBLE: Final[int] = 0x04
VAR_MARKER_STRING: Final[int] = 0x08


class CodecError(ValueError):
    """Raised when JUCE Base64, ValueTree, raw_state, or .at5p XML framing is invalid."""


def juce_b64_encode(data: bytes) -> str:
    """Encode raw bytes using JUCE MemoryBlock::toBase64Encoding format."""
    out: list[str] = []
    val = 0
    bits = 0
    for byte in data:
        val |= byte << bits
        bits += 8
        while bits >= 6:
            out.append(JUCE_B64_ALPHABET[val & 0x3F])
            val >>= 6
            bits -= 6
    if bits > 0:
        out.append(JUCE_B64_ALPHABET[val & 0x3F])
    return f"{len(data)}." + "".join(out)


def juce_b64_decode(encoded: str) -> bytes:
    """Decode JUCE MemoryBlock::toBase64Encoding string with strict length and padding checks."""
    dot = encoded.find(".")
    if dot <= 0:
        raise CodecError("Missing '<byte_len>.' prefix in JUCE Base64 string")
    len_str = encoded[:dot]
    if not len_str.isdigit():
        raise CodecError(f"Invalid JUCE Base64 byte length prefix: {len_str!r}")
    num_bytes = int(len_str)
    payload = encoded[dot + 1 :]
    expected_chars = (num_bytes * 8 + 5) // 6
    if len(payload) != expected_chars:
        raise CodecError(
            f"JUCE Base64 payload length mismatch: got {len(payload)} chars, expected {expected_chars} for {num_bytes} bytes"
        )

    out = bytearray(num_bytes)
    pos = 0
    val = 0
    bits = 0
    for idx, ch in enumerate(payload):
        digit = _JUCE_B64_REV.get(ch)
        if digit is None:
            raise CodecError(f"Invalid JUCE Base64 character {ch!r} at payload index {idx}")
        val |= digit << bits
        bits += 6
        if bits >= 8 and pos < num_bytes:
            out[pos] = val & 0xFF
            pos += 1
            val >>= 8
            bits -= 8

    if pos != num_bytes:
        raise CodecError(f"Decoded {pos} bytes, expected {num_bytes}")
    if val != 0:
        raise CodecError("Non-zero unused trailing padding bits in JUCE Base64 payload")
    return bytes(out)


def read_compressed_int(buf: bytes, offset: int) -> tuple[int, int]:
    """Read JUCE OutputStream::writeCompressedInt (0..4 byte little-endian length prefix)."""
    if offset < 0 or offset >= len(buf):
        raise CodecError(f"Compressed int offset {offset} out of bounds for length {len(buf)}")
    num_bytes = buf[offset]
    if num_bytes == 0:
        return 0, offset + 1
    if num_bytes > 4:
        raise CodecError(f"Invalid compressed int byte count {num_bytes} at offset {offset}")
    end = offset + 1 + num_bytes
    if end > len(buf):
        raise CodecError(f"Truncated compressed int at offset {offset}: need {num_bytes} bytes")
    value = int.from_bytes(buf[offset + 1 : end], "little")
    return value, end


def write_compressed_int(value: int) -> bytes:
    """Encode non-negative integer using JUCE writeCompressedInt dynamic 0..4 byte framing."""
    if value < 0 or value > 0xFFFFFFFF:
        raise CodecError(f"Compressed int value out of uint32 range: {value}")
    if value == 0:
        return b"\x00"
    num_bytes = (value.bit_length() + 7) // 8
    return bytes([num_bytes]) + value.to_bytes(num_bytes, "little")


def _read_cstr(buf: bytes, offset: int) -> tuple[str, int]:
    try:
        nul = buf.index(0, offset)
    except ValueError as exc:
        raise CodecError(f"Unterminated C-string starting at offset {offset}") from exc
    try:
        text = buf[offset:nul].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CodecError(f"Invalid UTF-8 in C-string at offset {offset}") from exc
    return text, nul + 1


@dataclass
class ValueTreeNode:
    """Lossless representation of a JUCE binary ValueTree node."""

    tag: str
    props: list[tuple[str, bytes]] = field(default_factory=list)
    children: list[ValueTreeNode] = field(default_factory=list)

    @classmethod
    def parse(cls, buf: bytes, offset: int = 0) -> tuple[ValueTreeNode, int]:
        """Parse a ValueTreeNode and all descendants from buf starting at offset."""
        tag, pos = _read_cstr(buf, offset)
        num_props, pos = read_compressed_int(buf, pos)
        props: list[tuple[str, bytes]] = []
        for _ in range(num_props):
            key, pos = _read_cstr(buf, pos)
            val_len, pos = read_compressed_int(buf, pos)
            end = pos + val_len
            if end > len(buf):
                raise CodecError(
                    f"Truncated ValueTree property {key!r}: need {val_len} bytes at {pos}, len={len(buf)}"
                )
            props.append((key, buf[pos:end]))
            pos = end
        num_children, pos = read_compressed_int(buf, pos)
        children: list[ValueTreeNode] = []
        for _ in range(num_children):
            child, pos = cls.parse(buf, pos)
            children.append(child)
        return cls(tag=tag, props=props, children=children), pos

    def serialize(self) -> bytes:
        """Serialize this ValueTreeNode back to JUCE binary ValueTree bytes."""
        parts: list[bytes] = [
            self.tag.encode("utf-8") + b"\x00",
            write_compressed_int(len(self.props)),
        ]
        for key, val_bytes in self.props:
            parts.append(key.encode("utf-8") + b"\x00")
            parts.append(write_compressed_int(len(val_bytes)))
            parts.append(val_bytes)
        parts.append(write_compressed_int(len(self.children)))
        for child in self.children:
            parts.append(child.serialize())
        return b"".join(parts)

    def get_prop_bytes(self, key: str) -> bytes | None:
        """Return raw var-encoded property bytes or None if absent."""
        for k, v in self.props:
            if k == key:
                return v
        return None

    def set_prop_bytes(self, key: str, val_bytes: bytes) -> None:
        """Update an existing property's raw bytes or append a new property."""
        for idx, (k, _) in enumerate(self.props):
            if k == key:
                self.props[idx] = (key, val_bytes)
                return
        self.props.append((key, val_bytes))

    def get_string_prop(self, key: str) -> str | None:
        """Decode a varMarker_String property to UTF-8 str, or None if missing/non-string."""
        raw = self.get_prop_bytes(key)
        if raw is None or not raw or raw[0] != VAR_MARKER_STRING:
            return None
        body = raw[1:-1] if raw.endswith(b"\x00") else raw[1:]
        try:
            return body.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CodecError(f"Invalid UTF-8 in string property {key!r}") from exc

    def set_string_prop(self, key: str, text: str) -> None:
        """Encode a UTF-8 string property as varMarker_String + utf8 + NUL."""
        self.set_prop_bytes(key, bytes([VAR_MARKER_STRING]) + text.encode("utf-8") + b"\x00")

    def get_bool_prop(self, key: str) -> bool | None:
        """Decode a JUCE var boolean property (0x02=True, 0x03=False)."""
        raw = self.get_prop_bytes(key)
        if raw is None or len(raw) != 1:
            return None
        if raw[0] == VAR_MARKER_BOOL_TRUE:
            return True
        if raw[0] == VAR_MARKER_BOOL_FALSE:
            return False
        return None

    def set_bool_prop(self, key: str, value: bool) -> None:
        """Encode a JUCE var boolean property (0x02=True, 0x03=False)."""
        marker = VAR_MARKER_BOOL_TRUE if value else VAR_MARKER_BOOL_FALSE
        self.set_prop_bytes(key, bytes([marker]))
