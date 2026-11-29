"""Inventory builder merging corpus mining (Layer A) and optional .pak metadata (Layer B)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from at5_forge.inventory.corpus_miner import CorpusMineResult, MinedGear, mine_presets_corpus
from at5_forge.inventory.models import (
    GearCategory,
    GearItem,
    InventoryDocument,
    ParamSpec,
    allocate_slug,
    save_inventory_atomic,
)
from at5_forge.inventory.pak_reader import PakGearRecord, read_gear_info_from_pak
from at5_forge.paths import ForgePaths


def build_inventory(
    paths: ForgePaths,
    *,
    no_pak: bool = False,
    output_path: Path | None = None,
) -> tuple[InventoryDocument, Path]:
    """Build local inventory.json from user .at5p corpus and optional AmpliTube 5.pak."""
    corpus: CorpusMineResult = mine_presets_corpus(paths.presets_dir, paths.presets_db_path)

    pak_records: list[PakGearRecord] = []
    pak_used = False
    if not no_pak and paths.pak_path is not None and paths.pak_path.is_file():
        pak_records = read_gear_info_from_pak(paths.pak_path)
        pak_used = True

    pak_by_cat_guid: dict[tuple[GearCategory, str], PakGearRecord] = {
        (rec.category, rec.guid): rec for rec in pak_records
    }
    pak_by_guid: dict[str, PakGearRecord] = {rec.guid: rec for rec in pak_records}
    pak_room_mic_by_name: dict[str, PakGearRecord] = {
        rec.name.lower(): rec for rec in pak_records if rec.category == "room_mic"
    }

    # Merge string-keyed corpus room_mic observations into pak GUID-keyed room_mic records when present.
    if pak_room_mic_by_name:
        for (cat, guid), mined_rm in list(corpus.items.items()):
            if cat == "room_mic" and (cat, guid) not in pak_by_cat_guid:
                matched_rm = pak_room_mic_by_name.get(guid.lower())
                if matched_rm is not None:
                    del corpus.items[(cat, guid)]
                    corpus.items[(cat, matched_rm.guid)] = mined_rm

    merged_keys: list[tuple[GearCategory, str]] = sorted(
        set(corpus.items.keys()) | set(pak_by_cat_guid.keys()),
        key=lambda item: (item[0], item[1]),
    )

    used_slugs: set[str] = set()
    items: dict[str, GearItem] = {}

    for cat, guid in merged_keys:
        mined: MinedGear | None = corpus.items.get((cat, guid))
        pak_rec: PakGearRecord | None = pak_by_cat_guid.get((cat, guid))
        if pak_rec is None and cat == "loop_fx":
            pak_rec = pak_by_guid.get(guid)

        # room_mic in GearInfo uses GUIDs whereas AT5 XML stores human RoomMicType name strings.
        # Avoid creating duplicate unmatchable room_mic entries if corpus mined string-keyed name.
        display_name = (
            pak_rec.name
            if pak_rec is not None
            else (mined.inferred_name if mined is not None and mined.inferred_name else f"{cat}-{guid[:8]}")
        )
        slug = allocate_slug(display_name, cat, guid, used_slugs)

        layers: list[str] = []
        if mined is not None:
            layers.append("corpus")
        if pak_rec is not None:
            layers.append("pak")

        params: dict[str, ParamSpec] = {}
        if mined is not None:
            params = {k: acc.to_spec() for k, acc in sorted(mined.params.items())}

        items[slug] = GearItem(
            slug=slug,
            display_name=display_name,
            short_name=pak_rec.short_name if pak_rec is not None else "",
            category=cat,
            guid=guid,
            authorized=None,
            large_pedal=pak_rec.large_pedal if pak_rec is not None else False,
            impedance=pak_rec.impedance if pak_rec is not None else None,
            thumbnail_name=pak_rec.thumbnail_name if pak_rec is not None else "",
            source_layers=layers,
            params=params,
        )

    doc = InventoryDocument(
        generated_at=datetime.now(UTC).isoformat(),
        sources={
            "presets_dir": str(paths.presets_dir),
            "scanned_at5p": corpus.scanned_files,
            "at5_v1": corpus.at5_v1_count,
            "at5_v2": corpus.at5_v2_count,
            "skipped_at4_legacy": corpus.skipped_at4_legacy,
            "skipped_invalid": corpus.skipped_invalid,
            "db_preset_count": corpus.db_preset_count,
            "pak_used": pak_used,
            "pak_records": len(pak_records),
        },
        items=items,
    )
    target = output_path if output_path is not None else paths.inventory_path
    save_inventory_atomic(target, doc)
    return doc, target
