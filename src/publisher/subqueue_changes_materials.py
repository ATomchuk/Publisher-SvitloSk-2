"""Build text announcements for mass subqueue changes (Telegram & Facebook).

Traceability: REQ-OPS-011.

Consumes ``summary.mass_changes`` plus ``items[]`` from a verified
``data/subqueues/changes.json`` payload.  Each ``reference_version`` wave with
at least one unseen canonical group key produces one batch containing both
the Telegram HTML text and the Facebook plain text.
"""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from publisher.facebook_materials import FACEBOOK_TEXT_LIMIT
from publisher.messages import msg
from publisher.telegram_materials import TELEGRAM_TEXT_LIMIT, esc, uk_sort_key, visible_len

MAX_STREETS_PER_GROUP = 5


@dataclass(frozen=True)
class SubqueueChangeBatch:
    """One wave's unseen mass subqueue changes rendered for both channels."""

    batch_id: str
    reference_version: str
    item_keys: tuple[str, ...]
    telegram_text: str
    facebook_text: str
    group_count: int


def _sorted_subqueues(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(sorted(str(item) for item in raw))


def mass_change_key(entry: Mapping[str, Any]) -> str:
    """Canonical deduplication key for one ``summary.mass_changes`` group."""
    ref = str(entry.get("reference_version", ""))
    sid = str(entry.get("settlement_id", ""))
    old = ",".join(_sorted_subqueues(entry.get("old_subqueues")))
    new = ",".join(_sorted_subqueues(entry.get("new_subqueues")))
    return f"{ref}|{sid}|{old}>{new}"


def compute_batch_id(reference_version: str, item_keys: Sequence[str]) -> str:
    """Deterministic batch id ``YYYY-MM-DD:<12-hex>`` from sorted group keys."""
    digest = hashlib.sha256("\n".join(sorted(set(item_keys))).encode("utf-8")).hexdigest()[:12]
    return f"{reference_version}:{digest}"


def _format_ref_date(reference_version: str) -> str:
    return date.fromisoformat(reference_version).strftime("%d.%m.%Y")


def _subqueues_label(raw: Any) -> str:
    return ", ".join(_sorted_subqueues(raw))


def _is_full_settlement(entry: Mapping[str, Any]) -> bool:
    changed = entry.get("changed_count")
    total = entry.get("total_addresses")
    if isinstance(changed, bool) or not isinstance(changed, int):
        return False
    if isinstance(total, bool) or not isinstance(total, int):
        return False
    return changed >= total


def _streets_index(items: Sequence[Any]) -> dict[str, Counter[str]]:
    """Map canonical mass-change group key -> street address counts."""
    index: dict[str, Counter[str]] = defaultdict(Counter)
    for item in items:
        if not isinstance(item, Mapping):
            continue
        if item.get("change_type") != "subqueue_changed":
            continue
        street = item.get("street")
        if not isinstance(street, str) or not street.strip():
            continue
        key = mass_change_key(item)
        index[key][street.strip()] += 1
    return index


def _format_streets(counts: Counter[str], *, escape_html: bool) -> str | None:
    if not counts:
        return None
    ordered = sorted(counts.items(), key=lambda pair: (-pair[1], uk_sort_key(pair[0])))
    shown_raw = [name for name, _count in ordered[:MAX_STREETS_PER_GROUP]]
    shown = [esc(name) if escape_html else name for name in shown_raw]
    joined = ", ".join(shown)
    rest = len(ordered) - MAX_STREETS_PER_GROUP
    if rest > 0:
        return msg("subqueue_changes.streets_more", streets=joined, rest=rest)
    return joined


def _render_line(
    entry: Mapping[str, Any],
    street_counts: Counter[str],
    *,
    channel: str,
    escape_html: bool,
) -> str:
    settlement_raw = str(entry.get("settlement", ""))
    settlement = esc(settlement_raw) if escape_html else settlement_raw
    old_raw = _subqueues_label(entry.get("old_subqueues"))
    new_raw = _subqueues_label(entry.get("new_subqueues"))
    old_label = esc(old_raw) if escape_html else old_raw
    new_label = esc(new_raw) if escape_html else new_raw
    changed = int(entry.get("changed_count", 0))
    total = entry.get("total_addresses")
    prefix = f"subqueue_changes.{channel}"

    if _is_full_settlement(entry):
        return msg(
            f"{prefix}.line_full",
            settlement=settlement,
            changed=changed,
            total=int(total),  # type: ignore[arg-type]
            old=old_label,
            new=new_label,
        )

    streets_text = _format_streets(street_counts, escape_html=escape_html)
    if streets_text:
        return msg(
            f"{prefix}.line_partial_streets",
            settlement=settlement,
            streets=streets_text,
            changed=changed,
            old=old_label,
            new=new_label,
        )

    if isinstance(total, int) and not isinstance(total, bool):
        return msg(
            f"{prefix}.line_partial_ratio",
            settlement=settlement,
            changed=changed,
            total=total,
            old=old_label,
            new=new_label,
        )

    return msg(
        f"{prefix}.line_partial_count",
        settlement=settlement,
        changed=changed,
        old=old_label,
        new=new_label,
    )


def _assemble_message(
    header: str,
    lines: Sequence[str],
    footer: str,
    *,
    channel: str,
    limit: int,
    measure: Any,
) -> str:
    """Join header + body lines + footer within the channel character limit."""
    overflow_template_key = f"subqueue_changes.{channel}.overflow"
    total = len(lines)

    full_body = "\n".join(lines)
    candidate = f"{header}\n\n{full_body}\n\n{footer}"
    if measure(candidate) <= limit:
        return candidate

    kept: list[str] = []
    for line in lines:
        remaining = total - (len(kept) + 1)
        trial_lines = [*kept, line]
        if remaining > 0:
            trial_lines.append(msg(overflow_template_key, count=remaining))
        trial = f"{header}\n\n" + "\n".join(trial_lines) + f"\n\n{footer}"
        if measure(trial) <= limit:
            kept.append(line)
        else:
            break

    final_remaining = total - len(kept)
    if final_remaining > 0:
        kept = [*kept, msg(overflow_template_key, count=final_remaining)]
    return f"{header}\n\n" + "\n".join(kept) + f"\n\n{footer}"


def _group_sort_key(entry: Mapping[str, Any]) -> tuple[int, tuple[tuple[int, int], ...], str, str]:
    changed = entry.get("changed_count")
    count = int(changed) if isinstance(changed, int) and not isinstance(changed, bool) else 0
    return (
        -count,
        uk_sort_key(str(entry.get("settlement", ""))),
        _subqueues_label(entry.get("old_subqueues")),
        _subqueues_label(entry.get("new_subqueues")),
    )


def build_batches(
    payload: Mapping[str, Any],
    *,
    known_keys: set[str],
    min_reference_version: str | None = None,
    reference_version: str | None = None,
    force: bool = False,
) -> tuple[list[SubqueueChangeBatch], list[str]]:
    """Group unseen ``summary.mass_changes`` into per-wave announcement batches.

    Returns ``(batches, skipped_bootstrap_versions)`` sorted chronologically.
    """
    summary = payload.get("summary")
    raw_mass = summary.get("mass_changes") if isinstance(summary, Mapping) else None
    if not isinstance(raw_mass, list) or not raw_mass:
        return [], []

    raw_items = payload.get("items")
    street_map = _streets_index(raw_items if isinstance(raw_items, list) else [])

    grouped: dict[str, dict[str, Mapping[str, Any]]] = defaultdict(dict)
    skipped_versions: set[str] = set()

    for entry in raw_mass:
        if not isinstance(entry, Mapping):
            continue
        ref = entry.get("reference_version")
        if not isinstance(ref, str) or not ref:
            continue
        if reference_version is not None and ref != reference_version:
            continue
        if (
            reference_version is None
            and not force
            and min_reference_version is not None
            and ref < min_reference_version
        ):
            skipped_versions.add(ref)
            continue
        key = mass_change_key(entry)
        if key in known_keys:
            continue
        grouped[ref][key] = entry

    batches: list[SubqueueChangeBatch] = []
    for ref in sorted(grouped):
        entries_by_key = grouped[ref]
        ordered_entries = sorted(entries_by_key.values(), key=_group_sort_key)
        item_keys = tuple(sorted(entries_by_key))
        batch_id = compute_batch_id(ref, item_keys)
        date_label = _format_ref_date(ref)

        tg_header = msg("subqueue_changes.telegram.header", date=date_label)
        tg_footer = msg("subqueue_changes.telegram.footer")
        tg_lines = [
            _render_line(
                entry,
                street_map.get(mass_change_key(entry), Counter()),
                channel="telegram",
                escape_html=True,
            )
            for entry in ordered_entries
        ]
        tg_text = _assemble_message(
            tg_header,
            tg_lines,
            tg_footer,
            channel="telegram",
            limit=TELEGRAM_TEXT_LIMIT,
            measure=visible_len,
        )

        fb_header = msg("subqueue_changes.facebook.header", date=date_label)
        fb_footer = msg("subqueue_changes.facebook.footer")
        fb_lines = [
            _render_line(
                entry,
                street_map.get(mass_change_key(entry), Counter()),
                channel="facebook",
                escape_html=False,
            )
            for entry in ordered_entries
        ]
        fb_text = _assemble_message(
            fb_header,
            fb_lines,
            fb_footer,
            channel="facebook",
            limit=FACEBOOK_TEXT_LIMIT,
            measure=len,
        )

        batches.append(
            SubqueueChangeBatch(
                batch_id=batch_id,
                reference_version=ref,
                item_keys=item_keys,
                telegram_text=tg_text,
                facebook_text=fb_text,
                group_count=len(ordered_entries),
            )
        )

    return batches, sorted(skipped_versions)
