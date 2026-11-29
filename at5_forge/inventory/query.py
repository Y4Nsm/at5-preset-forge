"""3-level progressive inventory query API (<500B summary, <1.5KB search, inspect)."""

from __future__ import annotations

import difflib
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any

from at5_forge.inventory.models import GearCategory, InventoryDocument


def inventory_summary(doc: InventoryDocument) -> dict[str, Any]:
    """Return compact (<500B) category and authorization counts."""
    by_cat: Counter[str] = Counter()
    auth_counts = {"authorized": 0, "unauthorized": 0, "unverified": 0}
    for item in doc.items.values():
        by_cat[item.category] += 1
        if item.authorized is True:
            auth_counts["authorized"] += 1
        elif item.authorized is False:
            auth_counts["unauthorized"] += 1
        else:
            auth_counts["unverified"] += 1

    return {
        "schema_version": doc.schema_version,
        "total_items": len(doc.items),
        "by_category": dict(sorted(by_cat.items())),
        "authorization": auth_counts,
    }


def inventory_search(
    doc: InventoryDocument,
    *,
    category: GearCategory | None = None,
    query: str | None = None,
    licensed_only: bool = False,
    limit: int = 15,
) -> list[dict[str, Any]]:
    """Search inventory returning compact summaries (without parameter dumps)."""
    pattern = re.compile(query, re.IGNORECASE) if query else None
    matches: list[dict[str, Any]] = []
    for item in doc.items.values():
        if category is not None and item.category != category:
            continue
        if licensed_only and item.authorized is not True:
            continue
        if pattern is not None:
            haystack = f"{item.slug} {item.display_name} {item.short_name}"
            if not pattern.search(haystack):
                continue
        matches.append(
            {
                "slug": item.slug,
                "display_name": item.display_name,
                "category": item.category,
                "authorized": item.authorized,
                "large_pedal": item.large_pedal,
                "param_count": len(item.params),
            }
        )
    matches.sort(key=lambda r: str(r["slug"]))
    return matches[: max(0, limit)]


def inventory_inspect(doc: InventoryDocument, slug: str) -> dict[str, Any]:
    """Return full schema and parameter details for a single slug."""
    item = doc.items.get(slug)
    if item is None:
        close = suggest_similar(slug, doc.items.keys(), limit=5)
        raise KeyError(f"Unknown inventory slug {slug!r}. Suggestions: {close}")
    return item.model_dump()


def suggest_similar(
    term: str,
    candidates: Iterable[str],
    *,
    alias_map: Mapping[str, str] | None = None,
    limit: int = 5,
) -> list[str]:
    """Return close matches including known IK typo aliases."""
    cand_list = list(candidates)
    results: list[str] = []
    if alias_map:
        low_term = term.lower()
        for actual, alias in alias_map.items():
            if actual in cand_list and alias.lower() == low_term and actual not in results:
                results.append(actual)
    close = difflib.get_close_matches(term, cand_list, n=limit, cutoff=0.45)
    for m in close:
        if m not in results:
            results.append(m)
    if not results:
        low = term.lower()
        for c in cand_list:
            if low in c.lower() and c not in results:
                results.append(c)
    return results[:limit]
