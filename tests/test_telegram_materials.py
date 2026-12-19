"""Telegram text building tests (TZ sections 3, 4.1, 5).

Traceability: INV-SRC-004, INV-TEL-001, INV-TEL-005, REQ-SRC-005, REQ-TEL-001, REQ-TEL-002,
REQ-TEL-007, REQ-TEL-011, REQ-TEL-012, REQ-TEL-013
"""

from dataclasses import replace as dc_replace
from datetime import date, datetime
from pathlib import Path

from publisher.model import (
    Address,
    AddressSlice,
    Event,
    Territory,
    parse_address_slice,
    parse_profile,
)
from publisher.source import FixtureFetcher, SourceClient, SourceSnapshot
from publisher.telegram_materials import (
    MONTHS_GENITIVE_FALLBACK,
    TELEGRAM_TEXT_LIMIT,
    MaterialDraft,
    SectionDraft,
    build_history_drafts,
    build_telegram_drafts,
    cover_caption,
    esc,
    load_months_genitive,
    period_label,
    render_drafts,
    status_caption,
    summary_fits_caption,
    uk_sort_key,
    visible_len,
)
from publisher.timectx import KYIV, RunContext

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
REPO = Path(__file__).resolve().parents[1]
CTX = RunContext.fix(now=datetime(2026, 12, 11, 10, 0, tzinfo=KYIV))


def _drafts(ctx: RunContext = CTX):
    fetcher = FixtureFetcher(FIXTURES)
    snapshot = SourceClient(fetcher, fetcher).collect(ctx)
    slices = {}
    for key, item in snapshot.datasets.items():
        if item.usable and item.payload is not None and not key.startswith("gpv/"):
            slices[key] = parse_address_slice(key, item.payload)
    profile = parse_profile(snapshot.profile) if snapshot.profile else None
    months = load_months_genitive(REPO / "design" / "design.json")
    return snapshot, build_telegram_drafts(
        snapshot=snapshot, address_slices=slices, profile=profile, ctx=ctx, months=months
    )


def _event(starts: str, ends: str | None) -> Event:
    return Event(
        event_uid="em-test",
        event_id="em-test",
        kind="emergency",
        state="active",
        is_overdue=False,
        starts_at=datetime.fromisoformat(starts),
        ends_at=datetime.fromisoformat(ends) if ends else None,
        resolved_at=None,
        territory=Territory("UA", "UA1", "м. Місто", "administrative_center", None, None),
        addresses=(Address("вул. Миру", ("1",), "1", "verified"),),
        changes=(),
    )


def test_build_fixture_drafts() -> None:
    _snapshot, drafts = _drafts()
    keys = [d.base_key for d in drafts]
    # Summary fits the cover caption, so no separate summary posts are built.
    assert not any(k.startswith("telegram:summary:") for k in keys)
    for draft in drafts:
        if draft.role == "okrug":
            titles = [line for line in draft.header_lines if "округ" in line]
            assert titles and all(line.count("старостинський округ") == 1 for line in titles)
    assert any(k.startswith("telegram:city:2026-12-11:planned:") for k in keys)
    assert not any(k.startswith("telegram:city:2026-12-11:emergency:") for k in keys)
    # Status post is a photo material since step 3, not a text draft.
    assert not any(k.startswith("telegram:monitor_status") for k in keys)
    desired = render_drafts(drafts)
    assert len({d.material_key for d in desired}) == len(desired)
    for item in desired:
        assert visible_len(item.text) <= 4096
        assert item.part is not None and item.material_key.endswith(f":part{item.part}")


def test_forecast_posts_have_no_marker_line() -> None:
    from dataclasses import replace as dc_replace

    afternoon = RunContext.fix(now=datetime(2026, 12, 11, 13, 0, tzinfo=KYIV))
    fetcher = FixtureFetcher(FIXTURES)
    snapshot = SourceClient(fetcher, fetcher).collect(afternoon)
    slices = {}
    for key, item in snapshot.datasets.items():
        if item.usable and item.payload is not None and not key.startswith("gpv/"):
            slices[key] = parse_address_slice(key, item.payload)
    # Fixture tomorrow slices are empty; reuse today's planned events as
    # tomorrow's so forecast drafts are actually built.
    slices["planned/tomorrow"] = dc_replace(slices["planned/today"], key="planned/tomorrow")
    profile = parse_profile(snapshot.profile) if snapshot.profile else None
    months = load_months_genitive(REPO / "design" / "design.json")
    drafts = build_telegram_drafts(
        snapshot=snapshot, address_slices=slices, profile=profile, ctx=afternoon, months=months
    )
    forecast = [d for d in drafts if d.target_date == "2026-12-12"]
    assert forecast
    for draft in forecast:
        assert not any("ПРОГНОЗ ·" in line for line in draft.header_lines)
        assert draft.trailer_lines[-1] == "Попередні дані, можливі зміни."
    for item in render_drafts(forecast):
        assert "ПРОГНОЗ ·" not in item.text
        assert "Попередні дані, можливі зміни." in item.text


def test_no_forecast_drafts_before_noon() -> None:
    """REQ-TEL-007: at 11:59 only today's materials are planned."""
    morning = RunContext.fix(now=datetime(2026, 12, 11, 11, 59, tzinfo=KYIV))
    _snapshot, drafts = _drafts(morning)
    assert drafts
    assert all(draft.target_date == "2026-12-11" for draft in drafts)


def test_cover_caption_limit_1024() -> None:
    target = date(2026, 12, 11)
    short = ["<b>Планові:</b> с. Тестове"]
    assert summary_fits_caption(target, is_forecast=False, summary_lines=short)
    long_lines = ["<b>Планові:</b> " + "с. ДовгаНазва, " * 100]
    assert visible_len(cover_caption(target, is_forecast=False, summary_lines=long_lines)) > 1024
    assert not summary_fits_caption(target, is_forecast=False, summary_lines=long_lines)


def test_address_quality_statuses_are_not_hidden() -> None:
    """REQ-TEL-012 / INV-TEL-005: source statuses never hide an address."""
    template = _event("2026-12-11T03:25:00+02:00", "2026-12-11T04:25:00+02:00")
    rows = (
        ("вул. Невідома", ("1",), "1", "unverified_street"),
        ("вул. Межова", ("2",), "2", "ambiguous_range"),
        ("вул. Перенесена", (), "", "moved"),
    )
    events = tuple(
        dc_replace(
            template,
            event_uid=f"em-address-{index}",
            event_id=f"em-address-{index}",
            addresses=(Address(street, houses, display, status),),
        )
        for index, (street, houses, display, status) in enumerate(rows)
    )
    slices = {
        "emergency/today": AddressSlice("emergency/today", "2026-12-11", "ok", events),
        "planned/today": AddressSlice("planned/today", "2026-12-11", "ok", ()),
    }
    drafts = build_telegram_drafts(
        snapshot=SourceSnapshot(),
        address_slices=slices,
        profile=None,
        ctx=CTX,
        months=MONTHS_GENITIVE_FALLBACK,
    )
    text = "\n".join(item.text for item in render_drafts(drafts))
    assert "вул. Невідома, буд. 1" in text
    assert "вул. Межова, буд. 2" in text
    assert "вул. Перенесена" in text
    assert "вул. Перенесена, буд." not in text
    assert "(усі будинки)" not in text


def test_period_label_five_forms() -> None:
    target = CTX.today
    months = MONTHS_GENITIVE_FALLBACK
    same_day = _event("2026-12-11T09:00:00+02:00", "2026-12-11T17:00:00+02:00")
    assert period_label(same_day, target, months) == "(09:00–17:00)"
    crosses = _event("2026-12-10T20:00:00+02:00", "2026-12-11T17:00:00+02:00")
    assert period_label(crosses, target, months) == "(з 10 грудня 20:00 до 11 грудня 17:00)"
    open_same = _event("2026-12-11T09:00:00+02:00", None)
    assert period_label(open_same, target, months) == "(09:00, до відновлення)"
    open_before = _event("2026-12-10T20:00:00+02:00", None)
    assert period_label(open_before, target, months) == "(з 10 грудня 20:00, до відновлення)"


def test_two_source_events_with_same_addresses_stay_two_blocks() -> None:
    """2026-12-17: the two Раштівка blocks are two source events, not a split.

    The first event spans two days and is rendered once with both dates; the
    second has its own event_uid and interval. The publisher must not merge
    events or cut the overnight interval at midnight.
    """
    cross_day = dc_replace(
        _event("2026-12-16T15:30:00+02:00", "2026-12-17T13:00:00+02:00"),
        event_uid="em-cross-day",
        event_id="em-cross-day",
        territory=Territory(
            "UA",
            "UA1",
            "с. Тестівка",
            "starostynskyi_okrug",
            "test-okrug",
            "Тестовий старостинський округ",
        ),
    )
    same_day = dc_replace(
        _event("2026-12-17T13:40:00+02:00", "2026-12-17T19:40:00+02:00"),
        event_uid="em-same-day",
        event_id="em-same-day",
        territory=cross_day.territory,
    )
    drafts = build_history_drafts(
        events={"emergency": [cross_day, same_day], "planned": []},
        profile=None,
        target=date(2026, 12, 17),
    )
    okrug = next(draft for draft in drafts if draft.role == "okrug")
    blocks = [
        section
        for section in okrug.sections
        if section.heading.startswith("<b>АВАРІЙНІ ЗНЕСТРУМЛЕННЯ")
    ]
    assert [block.heading for block in blocks] == [
        "<b>АВАРІЙНІ ЗНЕСТРУМЛЕННЯ (з 16 грудня 15:30 до 17 грудня 13:00)</b>",
        "<b>АВАРІЙНІ ЗНЕСТРУМЛЕННЯ (13:40–19:40)</b>",
    ]
    assert okrug.event_uids == ("em-cross-day", "em-same-day")


def test_split_long_material_safely() -> None:
    lines = tuple(
        f"- вул. Довга{index}, буд. {index}, {index + 1}, {index + 2}" for index in range(300)
    )
    draft = MaterialDraft(
        base_key="telegram:city:2026-12-11:planned:UA1",
        role="city",
        target_date="2026-12-11",
        header_lines=("<b>м. Місто</b>",),
        sections=(SectionDraft("<b>ПЛАНОВІ (09:00–17:00)</b>", lines, emergency=True),),
    )
    parts = render_drafts([draft])
    assert len(parts) > 1
    for index, part in enumerate(parts, start=1):
        assert visible_len(part.text) <= 4096
        assert part.material_key.endswith(f":part{index}")
        assert part.text.count("<blockquote>") == part.text.count("</blockquote>")
    assert "продовження 1/" in parts[0].text
    joined = "\n".join(p.text for p in parts)
    for line in lines[::37]:
        assert line in joined


def test_escaping_and_ukrainian_sort() -> None:
    assert esc("<b>&") == "&lt;b&gt;&amp;"
    assert uk_sort_key("Ґанок") < uk_sort_key("Двір")
    assert uk_sort_key("вул. Миру") < uk_sort_key("вул. Шевченка")


def test_months_from_design() -> None:
    months = load_months_genitive(REPO / "design" / "design.json")
    assert len(months) == 12
    assert months[11] == "грудня"


def test_okrug_posts_name_each_settlement() -> None:
    _snapshot, drafts = _drafts()
    by_key = {d.material_key: d.text for d in render_drafts(drafts)}
    pashkivtsi = by_key["telegram:okrug:2026-12-11:planned:pashkovetskyi:part1"]
    title_at = pashkivtsi.index("<b>Пашковецький старостинський округ</b>")
    settlement_at = pashkivtsi.index("<b>с. Попівці</b>")
    category_at = pashkivtsi.index("<b>ПЛАНОВІ ЗНЕСТРУМЛЕННЯ (09:00–17:00)</b>")
    address_at = pashkivtsi.index("- вул.")
    assert title_at < settlement_at < category_at < address_at
    rosolivtsi = by_key["telegram:okrug:2026-12-11:planned:rosolivetskyi:part1"]
    assert "<b>с. Росолівці</b>" in rosolivtsi


def test_settlement_subheading_survives_splitting() -> None:
    lines = tuple(
        f"- вул. Довга{index}, буд. {index}, {index + 1}, {index + 2}" for index in range(300)
    )
    draft = MaterialDraft(
        base_key="telegram:okrug:2026-12-11:planned:pashkovetskyi",
        role="okrug",
        target_date="2026-12-11",
        header_lines=("<b>Пашковецький старостинський округ</b>",),
        sections=(
            SectionDraft("<b>с. Попівці</b>", (), heading_only=True),
            SectionDraft("<b>ПЛАНОВІ ЗНЕСТРУМЛЕННЯ (09:00–17:00)</b>", lines),
        ),
    )
    parts = render_drafts([draft])
    assert len(parts) > 1
    assert "<b>с. Попівці</b>" in parts[0].text
    for part in parts:
        assert visible_len(part.text) <= 4096
        body = [ln for ln in part.text.split("\n") if not ln.startswith("продовження")]
        assert body[-1] != "<b>с. Попівці</b>"


def test_status_caption_order() -> None:
    caption, restrictions = status_caption(SourceSnapshot(), CTX)
    assert restrictions == ("ГПВ-графік тимчасово не оновлюється",)
    assert caption.split("\n") == [
        "QR-код веде у вебзастосунок SvitloSk.",
        "<b>Стан моніторингу:</b> тимчасово недоступні",
        "<b>Обмеження:</b> ГПВ-графік тимчасово не оновлюється",
        "<b>Останнє оновлення журналу:</b> 10:00, 11.12.2026",
    ]


def test_city_title_comes_from_community_profile() -> None:
    """Backlog item 7: the city heading is taken from the profile, not the code."""
    import copy

    fetcher = FixtureFetcher(FIXTURES)
    snapshot = SourceClient(fetcher, fetcher).collect(CTX)
    assert snapshot.profile is not None
    slices = {
        key: parse_address_slice(key, item.payload)
        for key, item in snapshot.datasets.items()
        if item.usable and item.payload is not None and not key.startswith("gpv/")
    }
    payload = copy.deepcopy(snapshot.profile)
    payload["administrative_center"]["name"] = "Тестоград"
    payload["administrative_center"]["prefix"] = "м."
    profile = parse_profile(payload)
    drafts = build_telegram_drafts(
        snapshot=snapshot, address_slices=slices, profile=profile, ctx=CTX
    )
    city_headers = [line for draft in drafts if draft.role == "city" for line in draft.header_lines]
    assert city_headers
    assert all("Тестоград" in line for line in city_headers)


def test_parts_never_exceed_telegram_limit() -> None:
    """REQ-TEL-001: every rendered part fits the 4096-character limit.

    Regression 2026-12-17: the heading of a new block was added to the running
    length without a capacity check, so a nearly full part could render above
    the limit and the post creation failed with 400 "message is too long".
    """
    head = "<b>Радковецький старостинський округ</b>"
    block1 = "<b>АВАРІЙНІ ЗНЕСТРУМЛЕННЯ (11:58–17:58)</b>"
    block2 = "<b>АВАРІЙНІ ЗНЕСТРУМЛЕННЯ (13:40–19:40)</b>"
    address = "- вул. Тестова, буд. " + ", ".join(str(house) for house in range(1, 21))
    per_line = visible_len(address) + 1
    count = (3950 - (visible_len(block1) + 1)) // per_line
    short = "- вул. " + "Х" * (78 - len("- вул. "))
    draft = MaterialDraft(
        base_key="telegram:okrug:2026-12-17:emergency:test",
        role="okrug",
        target_date="2026-12-17",
        header_lines=(head,),
        sections=(
            SectionDraft(
                heading=block1,
                lines=tuple(address for _ in range(count)),
                emergency=True,
            ),
            SectionDraft(heading=block2, lines=(short,), emergency=True),
        ),
    )
    parts = render_drafts([draft])
    for part in parts:
        assert visible_len(part.text) <= TELEGRAM_TEXT_LIMIT, part.material_key
