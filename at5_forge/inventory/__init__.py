"""Inventory subsystem for local gear discovery and progressive lookup."""

from __future__ import annotations

from at5_forge.inventory.corpus_miner import CorpusMineResult, MinedGear, mine_presets_corpus
from at5_forge.inventory.init_cmd import build_inventory
from at5_forge.inventory.models import (
    GearCategory,
    GearItem,
    InventoryDocument,
    ParamSpec,
    ParamValueType,
    allocate_slug,
    load_inventory,
    save_inventory_atomic,
    slugify_name,
)
from at5_forge.inventory.pak_reader import (
    PakEntry,
    PakError,
    PakGearRecord,
    read_gear_info_from_pak,
)
from at5_forge.inventory.probe_auth import build_minimal_probe_xml, probe_inventory_authorization
from at5_forge.inventory.query import (
    inventory_inspect,
    inventory_search,
    inventory_summary,
    suggest_similar,
)

__all__ = [
    "CorpusMineResult",
    "GearCategory",
    "GearItem",
    "InventoryDocument",
    "MinedGear",
    "PakEntry",
    "PakError",
    "PakGearRecord",
    "ParamSpec",
    "ParamValueType",
    "allocate_slug",
    "build_inventory",
    "build_minimal_probe_xml",
    "inventory_inspect",
    "inventory_search",
    "inventory_summary",
    "load_inventory",
    "mine_presets_corpus",
    "probe_inventory_authorization",
    "read_gear_info_from_pak",
    "save_inventory_atomic",
    "slugify_name",
    "suggest_similar",
]
