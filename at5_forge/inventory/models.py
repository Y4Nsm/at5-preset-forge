"""Inventory Pydantic models, slug allocation, and atomic JSON persistence."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

GearCategory = Literal[
    "amp",
    "cab",
    "speaker",
    "mic",
    "room_mic",
    "room",
    "stomp",
    "rack",
    "loop_fx",
]

ParamValueType = Literal["float", "int", "enum", "bool", "str"]


class ParamSpec(BaseModel):
    """Schema metadata for a single XML parameter on a gear model."""

    model_config = ConfigDict(extra="forbid")

    key: str
    value_type: ParamValueType = "float"
    min_val: float | None = None
    max_val: float | None = None
    default: str | float | int | None = None
    observed_values: list[str] = Field(default_factory=list)
    unit_hint: str | None = None
    has_typo_alias: str | None = None


class GearItem(BaseModel):
    """Canonical inventory entry for one AmpliTube 5 gear model or room."""

    model_config = ConfigDict(extra="forbid")

    slug: str
    display_name: str
    short_name: str = ""
    category: GearCategory
    guid: str
    authorized: bool | None = None
    large_pedal: bool = False
    impedance: str | None = None
    thumbnail_name: str = ""
    source_layers: list[str] = Field(default_factory=list)
    params: dict[str, ParamSpec] = Field(default_factory=dict)


class InventoryDocument(BaseModel):
    """Local machine-specific gear inventory document (never committed)."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    generated_at: str
    sources: dict[str, Any] = Field(default_factory=dict)
    items: dict[str, GearItem] = Field(default_factory=dict)


_SLUG_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def slugify_name(name: str) -> str:
    """Convert display name into deterministic kebab-case slug."""
    cleaned = name.strip().lower().replace("&", " and ").replace("+", " plus ")
    slug = _SLUG_NON_ALNUM_RE.sub("-", cleaned).strip("-")
    return slug or "unnamed-gear"


def allocate_slug(name: str, category: GearCategory, guid: str, used: set[str]) -> str:
    """Allocate a collision-free slug, disambiguating by category then short GUID."""
    base = slugify_name(name)
    if base not in used:
        used.add(base)
        return base
    cat_slug = f"{base}-{category.replace('_', '-')}"
    if cat_slug not in used:
        used.add(cat_slug)
        return cat_slug
    compact_guid = guid.replace("-", "").lower()
    suffix = compact_guid[:6] or "item"
    candidate = f"{cat_slug}-{suffix}"
    counter = 2
    while candidate in used:
        candidate = f"{cat_slug}-{suffix}-{counter}"
        counter += 1
    used.add(candidate)
    return candidate


def load_inventory(path: Path) -> InventoryDocument:
    """Load and validate inventory.json from disk."""
    raw = path.read_text(encoding="utf-8")
    return InventoryDocument.model_validate_json(raw)


def save_inventory_atomic(path: Path, doc: InventoryDocument) -> None:
    """Atomically write inventory.json via same-directory temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = doc.model_dump_json(indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.stem}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
