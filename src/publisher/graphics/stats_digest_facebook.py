"""Facebook weekly 4-square carousel renderer (1440x1440, Swiss Typography).

Renders four independent RGB PNG cards styled in ``THEME_LIGHT_FB`` (``#F6F2EA``)
for a single Facebook multi-photo carousel post:

1. ``summary`` — cover, Variant 1A equal metrics, 24h bar, 3-column teasers;
2. ``gpv`` — 12x7 light-mode Variant A heatmap with left-aligned weekly totals;
3. ``outages`` — frameless emergency/planned bands with TOP-4 2x2 sub-grid;
4. ``okrugs`` — city-first bar chart, TOP-3 starostyn okrugs, orange lightest row.

Pure Pillow (no Playwright, Qt, browser or network imports).  All user-visible
Ukrainian strings live in ``messages/uk.yml`` under ``stats_digest.card.*``.

Traceability: REQ-STATS-006, INV-STATS-003.
"""

from __future__ import annotations

import io
from collections.abc import Mapping
from typing import Any

from PIL import Image

from publisher.graphics.stats_digest import (
    THEME_LIGHT_FB,
    DigestTextBox,
    StatsDigestCardSpec,
    WeeklyCardTheme,
    _capitalized,
    _draw_brand_lockup,
    _draw_duration_run,
    _draw_outage_metric_line,
    _draw_two_color_bar,
    _hm_tier,
    _measure_duration_run,
    _Painter,
)
from publisher.messages import msg
from publisher.stats_digest_materials import (
    SUBQUEUE_ORDER,
    WEEKLY_TELEGRAM_SLOTS,
    DigestData,
    OkrugDigestData,
    SectionDigestData,
    day_month_label,
    extract_digest_data,
    format_compact_hours,
    format_duration_uk,
    format_int,
    format_pct,
    monthly_gpv_week_matrix,
    period_label,
    plural_days,
    plural_events,
    plural_word,
    range_label,
    weekday_label,
)

FB_CARD_SIZE = 1440
FB_MARGIN_X = 72
FB_CONTENT_WIDTH = FB_CARD_SIZE - FB_MARGIN_X * 2  # 1296
FB_WEEKLY_SLOTS: tuple[str, ...] = WEEKLY_TELEGRAM_SLOTS


def _format_hours_range(min_h: float, max_h: float) -> str:
    fb_base = "stats_digest.card.facebook_weekly"
    if min_h == max_h:
        return msg(f"{fb_base}.single_hours", hours=format_compact_hours(min_h))
    return msg(
        f"{fb_base}.range_hours",
        min_h=format_compact_hours(min_h),
        max_h=format_compact_hours(max_h),
    )


def _draw_fb_footer(
    p: _Painter,
    *,
    index: int,
    total: int,
    theme: WeeklyCardTheme,
) -> None:
    left = FB_MARGIN_X
    right = FB_CARD_SIZE - FB_MARGIN_X
    base = "stats_digest.card.weekly_series"
    y = 1336
    p.draw.line((left, y, right, y), fill=theme.divider, width=2)
    baseline = y + 54
    p.text(
        (left, baseline),
        msg(f"{base}.footer_source"),
        font=p.spec.fonts.regular,
        size=28,
        fill=theme.text_muted,
        slot="footer_source",
    )
    p.text(
        (right, baseline),
        msg(f"{base}.series_counter", index=index, total=total),
        font=p.spec.fonts.bold,
        size=28,
        fill=theme.text_muted,
        slot="series_counter",
        anchor="rs",
    )


def _draw_fb_compact_header(
    p: _Painter,
    *,
    eyebrow: str,
    period_text: str,
    theme: WeeklyCardTheme,
) -> int:
    left = FB_MARGIN_X
    right = FB_CARD_SIZE - FB_MARGIN_X
    p.text(
        (left, 98),
        eyebrow,
        font=p.spec.fonts.sans_bold,
        size=34,
        fill=theme.brand_orange,
        slot="eyebrow",
        max_width=920,
        min_size=28,
    )
    _draw_brand_lockup(p, right_x=right, center_y=86, theme=theme, font_size=46, bulb_height=50)
    p.text(
        (left, 160),
        period_text,
        font=p.spec.fonts.bold,
        size=46,
        fill=theme.text_primary,
        slot="period",
        max_width=FB_CONTENT_WIDTH,
        min_size=32,
    )
    p.draw.line((left, 198, right, 198), fill=theme.divider, width=2)
    return 198


def _render_fb_summary(
    data: DigestData, theme: WeeklyCardTheme, spec: StatsDigestCardSpec
) -> tuple[Image.Image, tuple[DigestTextBox, ...]]:
    image = Image.new("RGB", (FB_CARD_SIZE, FB_CARD_SIZE), theme.bg)
    p = _Painter(image, spec)
    left = FB_MARGIN_X
    right = FB_CARD_SIZE - FB_MARGIN_X
    base = "stats_digest.card.weekly_series"
    fb_base = "stats_digest.card.facebook_weekly"
    is_monthly = data.kind == "monthly"
    eyebrow_text = (
        msg("stats_digest.card.monthly_series.summary_eyebrow")
        if is_monthly
        else msg(f"{base}.summary_eyebrow")
    )
    period_text = (
        _capitalized(period_label("monthly", data.period))
        if is_monthly
        else period_label("weekly", data.period)
    )

    # Full cover header.
    p.text(
        (left, 118),
        eyebrow_text,
        font=spec.fonts.sans_bold,
        size=34,
        fill=theme.brand_orange,
        slot="eyebrow",
        max_width=920,
        min_size=28,
    )
    _draw_brand_lockup(p, right_x=right, center_y=106, theme=theme, font_size=48, bulb_height=54)
    p.text(
        (left, 252),
        period_text,
        font=spec.fonts.black,
        size=90,
        fill=theme.text_primary,
        slot="period",
        max_width=FB_CONTENT_WIDTH,
        min_size=56,
    )
    p.text(
        (left, 326),
        msg(f"{base}.community_full"),
        font=spec.fonts.regular,
        size=38,
        fill=theme.text_secondary,
        slot="community",
        max_width=FB_CONTENT_WIDTH,
        min_size=30,
    )
    p.draw.line((left, 386, right, 386), fill=theme.divider, width=3)

    # Hero block.
    p.text(
        (left, 488),
        msg(f"{base}.summary_lead"),
        font=spec.fonts.sans_bold,
        size=44,
        fill=theme.text_primary,
        slot="summary_lead",
        max_width=FB_CONTENT_WIDTH,
        min_size=34,
    )
    p.text(
        (left, 542),
        msg(f"{base}.summary_footnote"),
        font=spec.fonts.regular,
        size=32,
        fill=theme.text_muted,
        slot="summary_footnote",
        max_width=FB_CONTENT_WIDTH,
        min_size=26,
    )

    # Variant 1A scaled to 1440: equal font sizes across a dynamic divider.
    daily_label = msg(f"{base}.per_day")
    weekly_label = (
        msg("stats_digest.card.monthly_series.per_month") if is_monthly else msg(f"{base}.per_week")
    )
    num_size, unit_size, gap = 104, 46, 56
    min_num_size = 56 if is_monthly else 68
    while num_size > min_num_size:
        left_w = max(
            _measure_duration_run(
                p, hours=data.avg_daily_hours, num_size=num_size, unit_size=unit_size
            ),
            p.length(daily_label, font=spec.fonts.semibold, size=34),
        )
        right_w = max(
            _measure_duration_run(
                p, hours=data.avg_hours_per_house, num_size=num_size, unit_size=unit_size
            ),
            p.length(weekly_label, font=spec.fonts.semibold, size=34),
        )
        if left_w + right_w + gap * 2 <= FB_CONTENT_WIDTH:
            break
        num_size -= 4
        unit_size = max(28, int(round(num_size * 46 / 104)))
        gap = max(36, gap - 4)

    left_w = max(
        _measure_duration_run(
            p, hours=data.avg_daily_hours, num_size=num_size, unit_size=unit_size
        ),
        p.length(daily_label, font=spec.fonts.semibold, size=34),
    )
    div_x = left + left_w + gap
    right_x = div_x + gap

    _draw_duration_run(
        p,
        x=left,
        baseline_y=712,
        hours=data.avg_daily_hours,
        num_size=num_size,
        unit_size=unit_size,
        num_color=theme.text_primary,
        unit_color=theme.text_secondary,
        slot_prefix="hero_daily",
    )
    p.text(
        (left, 774),
        daily_label,
        font=spec.fonts.semibold,
        size=34,
        fill=theme.text_muted,
        slot="per_day",
    )
    p.draw.line((div_x, 628, div_x, 784), fill=theme.divider, width=3)
    _draw_duration_run(
        p,
        x=right_x,
        baseline_y=712,
        hours=data.avg_hours_per_house,
        num_size=num_size,
        unit_size=unit_size,
        num_color=theme.text_primary,
        unit_color=theme.text_secondary,
        slot_prefix="hero_week",
        max_width=right - right_x,
    )
    p.text(
        (right_x, 774),
        weekly_label,
        font=spec.fonts.semibold,
        size=34,
        fill=theme.text_muted,
        slot="per_week",
    )

    # 24-hour two-color bar.
    off_frac = min(1.0, max(0.0, data.avg_daily_hours / 24.0))
    off_pct = min(100, max(0, round(off_frac * 100.0)))
    on_pct = 100 - off_pct
    light_hours = max(0.0, 24.0 - data.avg_daily_hours)
    _draw_two_color_bar(
        p,
        x0=left,
        y0=846,
        x1=right,
        y1=894,
        off_fraction=off_frac,
        radius=24,
        theme=theme,
        outline_width=2,
    )
    dot_y = 942
    p.draw.ellipse(
        (left, dot_y - 10, left + 20, dot_y + 10),
        fill=theme.bar_off,
        outline=theme.bar_off_outline,
        width=2,
    )
    p.text(
        (left + 32, dot_y + 12),
        msg(f"{base}.bar_off", pct=off_pct),
        font=spec.fonts.semibold,
        size=32,
        fill=theme.text_secondary,
        slot="bar_off",
    )
    on_label = msg(f"{base}.bar_on", pct=on_pct, duration=format_duration_uk(light_hours))
    on_w = p.length(on_label, font=spec.fonts.semibold, size=32)
    on_dot_x = right - on_w - 32
    p.draw.ellipse((on_dot_x, dot_y - 10, on_dot_x + 20, dot_y + 10), fill=theme.bar_on)
    p.text(
        (right, dot_y + 12),
        on_label,
        font=spec.fonts.semibold,
        size=32,
        fill=theme.accent_num,
        slot="bar_on",
        anchor="rs",
    )

    # Bottom 3-column carousel teaser (Option 2A).
    p.draw.line((left, 1034, right, 1034), fill=theme.divider, width=3)
    dash = msg("stats_digest.day.none")
    totals = data.gpv_total_hours_by_subqueue or {}
    gpv_range = _format_hours_range(min(totals.values()), max(totals.values())) if totals else dash
    okrug_vals = [item.avg_hours_per_house for item in data.okrugs]
    okrug_range = _format_hours_range(min(okrug_vals), max(okrug_vals)) if okrug_vals else dash

    teasers = (
        (
            msg(f"{fb_base}.teaser_gpv_tag"),
            gpv_range,
            msg(f"{fb_base}.teaser_gpv_desc"),
        ),
        (
            msg(f"{fb_base}.teaser_outages_tag"),
            msg(
                f"{fb_base}.teaser_outages_val",
                em=format_int(data.emergency.events_count),
                pl=format_int(data.planned.events_count),
            ),
            msg(f"{fb_base}.teaser_outages_desc"),
        ),
        (
            msg(f"{fb_base}.teaser_okrugs_tag"),
            okrug_range,
            msg(f"{fb_base}.teaser_okrugs_desc"),
        ),
    )
    col_w = FB_CONTENT_WIDTH // 3
    for idx, (tag, value, desc) in enumerate(teasers):
        cx = left + idx * col_w
        if idx > 0:
            p.draw.line((cx, 1084, cx, 1268), fill=theme.divider, width=2)
        tx = cx + (36 if idx > 0 else 0)
        col_max_w = col_w - (48 if idx > 0 else 20)
        p.text(
            (tx, 1126),
            tag,
            font=spec.fonts.sans_bold,
            size=28,
            fill=theme.brand_orange,
            slot=f"teaser_tag_{idx}",
            max_width=col_max_w,
            min_size=22,
        )
        p.text(
            (tx, 1196),
            value,
            font=spec.fonts.black,
            size=44,
            fill=theme.text_primary,
            slot=f"teaser_val_{idx}",
            max_width=col_max_w,
            min_size=28,
        )
        p.text(
            (tx, 1246),
            desc,
            font=spec.fonts.regular,
            size=26,
            fill=theme.text_muted,
            slot=f"teaser_desc_{idx}",
            max_width=col_max_w,
            min_size=22,
        )

    _draw_fb_footer(p, index=1, total=4, theme=theme)
    return image, tuple(p.boxes)


def _render_fb_gpv(
    data: DigestData, theme: WeeklyCardTheme, spec: StatsDigestCardSpec
) -> tuple[Image.Image, tuple[DigestTextBox, ...]]:
    image = Image.new("RGB", (FB_CARD_SIZE, FB_CARD_SIZE), theme.bg)
    p = _Painter(image, spec)
    left = FB_MARGIN_X
    right = FB_CARD_SIZE - FB_MARGIN_X
    base = "stats_digest.card.weekly_series"
    fb_base = "stats_digest.card.facebook_weekly"
    is_monthly = data.kind == "monthly"
    period_text = (
        _capitalized(period_label("monthly", data.period))
        if is_monthly
        else period_label("weekly", data.period)
    )
    total_scale_hours = float(data.expected_days * 24) if is_monthly else 168.0

    header_bottom = _draw_fb_compact_header(
        p,
        eyebrow=msg(f"{base}.gpv_eyebrow"),
        period_text=period_text,
        theme=theme,
    )

    # 136 + 12 + 804 + 24 + 320 = 1296
    sq_w = 136
    matrix_w = 804
    days_x0 = left + sq_w + 12
    week_x0 = days_x0 + matrix_w + 24
    if is_monthly:
        num_cols = len(data.week_bars)
        col_gap = 10
        col_w = (matrix_w - (num_cols - 1) * col_gap) // num_cols
        month_matrix = monthly_gpv_week_matrix(data)
    else:
        num_cols = 7
        col_w = 108
        col_gap = 8
        month_matrix = ()

    hdr_y = header_bottom + 54
    p.text(
        (left + sq_w // 2, hdr_y),
        msg(f"{base}.gpv_col_subqueue"),
        font=spec.fonts.semibold,
        size=26,
        fill=theme.text_muted,
        slot="gpv_hdr_sq",
        anchor="ms",
    )
    if is_monthly:
        for col_idx, week_item in enumerate(data.week_bars):
            cx = days_x0 + col_idx * (col_w + col_gap) + col_w // 2
            p.text(
                (cx, hdr_y - 4),
                range_label(week_item.start, week_item.end, include_month=False),
                font=spec.fonts.bold,
                size=26,
                fill=theme.text_primary,
                slot=f"gpv_wk_{col_idx}",
                anchor="ms",
                max_width=col_w,
                min_size=20,
            )
            p.text(
                (cx, hdr_y + 26),
                plural_days(week_item.days),
                font=spec.fonts.regular,
                size=22,
                fill=theme.text_muted,
                slot=f"gpv_wkd_{col_idx}",
                anchor="ms",
                max_width=col_w,
                min_size=18,
            )
    else:
        for col_idx, day_item in enumerate(data.gpv_days[:7]):
            cx = days_x0 + col_idx * (col_w + col_gap) + col_w // 2
            p.text(
                (cx, hdr_y - 4),
                weekday_label(day_item.day),
                font=spec.fonts.bold,
                size=28,
                fill=theme.text_primary,
                slot=f"gpv_wd_{col_idx}",
                anchor="ms",
            )
            p.text(
                (cx, hdr_y + 26),
                day_item.day.strftime("%d.%m"),
                font=spec.fonts.regular,
                size=24,
                fill=theme.text_muted,
                slot=f"gpv_dt_{col_idx}",
                anchor="ms",
            )
    p.text(
        (week_x0, hdr_y),
        msg("stats_digest.card.monthly_series.gpv_col_month")
        if is_monthly
        else msg(f"{base}.gpv_col_week"),
        font=spec.fonts.semibold,
        size=26,
        fill=theme.text_muted,
        slot="gpv_hdr_week",
        anchor="ls",
    )

    row_y0 = hdr_y + 48
    row_h = 66
    row_gap = 8
    dash = msg("stats_digest.day.none")
    totals = data.gpv_total_hours_by_subqueue or {}
    max_total = max(totals.values()) if totals else 0.0
    for row_idx, sq in enumerate(SUBQUEUE_ORDER):
        y0 = row_y0 + row_idx * (row_h + row_gap)
        y1 = y0 + row_h
        mid_y = (y0 + y1) // 2
        p.text(
            (left + sq_w // 2, mid_y + 11),
            sq,
            font=spec.fonts.black,
            size=32,
            fill=theme.text_primary,
            slot=f"gpv_sq_{sq}",
            anchor="ms",
        )
        for col_idx in range(num_cols):
            cx0 = days_x0 + col_idx * (col_w + col_gap)
            cx1 = cx0 + col_w
            val: float | None = None
            if is_monthly:
                val = month_matrix[col_idx].get(sq)
            else:
                day_item = data.gpv_days[col_idx]
                if day_item.hours_by_subqueue is not None and sq in day_item.hours_by_subqueue:
                    val = day_item.hours_by_subqueue[sq]
            cell = _hm_tier(val, theme)
            p.draw.rounded_rectangle(
                (cx0, y0, cx1, y1),
                radius=10,
                fill=cell.fill,
                outline=cell.outline,
                width=2 if val == 0 else 1,
            )
            label = dash if val is None else format_compact_hours(val)
            p.text(
                ((cx0 + cx1) // 2, mid_y + 10),
                label,
                font=spec.fonts.bold,
                size=30,
                fill=cell.text,
                slot=f"gpv_cell_{sq}_{col_idx}",
                anchor="ms",
                max_width=col_w - 10,
                min_size=22,
            )
        week_val = totals.get(sq)
        if week_val is None:
            p.text(
                (week_x0, y0 + 29),
                dash,
                font=spec.fonts.bold,
                size=28,
                fill=theme.text_muted,
                slot=f"gpv_sum_{sq}",
                anchor="ls",
            )
            p.draw.rounded_rectangle(
                (week_x0, y0 + 40, right, y0 + 58),
                radius=9,
                fill=theme.hm_missing.fill,
                outline=theme.hm_missing.outline,
                width=1,
            )
        else:
            is_peak_sq = max_total > 0.0 and week_val == max_total
            p.text(
                (week_x0, y0 + 29),
                msg(f"{base}.gpv_week_hours", hours=format_compact_hours(week_val)),
                font=spec.fonts.bold,
                size=28,
                fill=theme.accent_num if is_peak_sq else theme.text_primary,
                slot=f"gpv_sum_{sq}",
                anchor="ls",
            )
            _draw_two_color_bar(
                p,
                x0=week_x0,
                y0=y0 + 40,
                x1=right,
                y1=y0 + 58,
                off_fraction=min(1.0, max(0.0, week_val / total_scale_hours)),
                radius=9,
                theme=theme,
                outline_width=1,
            )

    leg_div_y = row_y0 + len(SUBQUEUE_ORDER) * (row_h + row_gap) + 18
    p.draw.line((left, leg_div_y, right, leg_div_y), fill=theme.divider, width=2)
    swatch_y = leg_div_y + 22
    swatch_items = (
        (theme.hm_zero, msg(f"{base}.gpv_legend_0")),
        (theme.hm_t1, msg(f"{base}.gpv_legend_1")),
        (theme.hm_t2, msg(f"{base}.gpv_legend_2")),
        (theme.hm_t3, msg(f"{base}.gpv_legend_3")),
        (theme.hm_t4, msg(f"{base}.gpv_legend_4")),
    )
    cursor = left
    for idx, (cell, text) in enumerate(swatch_items):
        p.draw.rounded_rectangle(
            (cursor, swatch_y, cursor + 34, swatch_y + 28),
            radius=6,
            fill=cell.fill,
            outline=cell.outline,
            width=2 if idx == 0 else 1,
        )
        cursor = p.text(
            (cursor + 44, swatch_y + 23),
            text,
            font=spec.fonts.regular,
            size=26,
            fill=theme.text_secondary,
            slot=f"gpv_leg_{idx}",
        )
        cursor += 30

    p.text(
        (right, swatch_y + 23),
        msg(
            "stats_digest.card.facebook_monthly.gpv_legend_bar_short",
            total_hours=data.expected_days * 24,
        )
        if is_monthly
        else msg(f"{fb_base}.gpv_legend_bar_short"),
        font=spec.fonts.regular,
        size=24,
        fill=theme.text_muted,
        slot="gpv_leg_bar",
        anchor="rs",
    )
    p.text(
        (left, 1304),
        msg("stats_digest.card.facebook_monthly.gpv_note")
        if is_monthly
        else msg(f"{fb_base}.gpv_note"),
        font=spec.fonts.regular,
        size=25,
        fill=theme.text_muted,
        slot="gpv_note",
        max_width=FB_CONTENT_WIDTH,
        min_size=22,
    )

    _draw_fb_footer(p, index=2, total=4, theme=theme)
    return image, tuple(p.boxes)


def _draw_fb_outage_band(
    p: _Painter,
    *,
    y0: int,
    title: str,
    accent: tuple[int, int, int],
    section: SectionDigestData,
    theme: WeeklyCardTheme,
    prefix: str,
    avg_caption: str | None = None,
    none_text: str | None = None,
) -> None:
    left = FB_MARGIN_X
    right = FB_CARD_SIZE - FB_MARGIN_X
    base = "stats_digest.card.weekly_series"
    fb_base = "stats_digest.card.facebook_weekly"
    band_h = 456
    p.draw.rounded_rectangle((left, y0, left + 10, y0 + band_h), radius=5, fill=accent)
    ix = left + 40

    p.text(
        (ix, y0 + 38),
        title,
        font=p.spec.fonts.sans_bold,
        size=36,
        fill=accent,
        slot=f"{prefix}_title",
        max_width=720,
        min_size=28,
    )
    peak_text = (
        msg(f"{base}.peak_day", date=day_month_label(section.peak_day))
        if section.peak_day is not None
        else msg(f"{base}.peak_day_none")
    )
    p.text(
        (right, y0 + 38),
        peak_text,
        font=p.spec.fonts.regular,
        size=30,
        fill=theme.text_secondary,
        slot=f"{prefix}_peak",
        anchor="rs",
        max_width=460,
        min_size=24,
    )

    # Metrics row.
    rcx = left + 650
    left_max_w = rcx - ix - 28
    _draw_outage_metric_line(
        p,
        x=ix,
        baseline_y=y0 + 150,
        number_text=format_int(section.events_count),
        word_text=plural_word("events", section.events_count),
        num_size=92,
        word_size=46,
        theme=theme,
        slot_prefix=f"{prefix}_events",
        max_width=left_max_w,
    )
    _draw_outage_metric_line(
        p,
        x=ix,
        baseline_y=y0 + 232,
        number_text=format_int(section.affected_settlements),
        word_text=plural_word("settlements", section.affected_settlements),
        num_size=50,
        word_size=34,
        theme=theme,
        slot_prefix=f"{prefix}_settlements",
        max_width=left_max_w,
    )

    hend = _draw_outage_metric_line(
        p,
        x=rcx,
        baseline_y=y0 + 128,
        number_text=format_int(section.unique_houses),
        word_text=plural_word("houses", section.unique_houses),
        num_size=48,
        word_size=32,
        theme=theme,
        slot_prefix=f"{prefix}_houses",
        max_width=max(180, right - rcx - 210),
    )
    p.text(
        (hend + 10, y0 + 128),
        f"· {msg(f'{base}.community_pct', pct=format_pct(section.affected_pct))}",
        font=p.spec.fonts.regular,
        size=28,
        fill=theme.text_secondary,
        slot=f"{prefix}_pct",
        max_width=max(80, right - (hend + 10)),
        min_size=22,
    )
    _draw_duration_run(
        p,
        x=rcx,
        baseline_y=y0 + 224,
        hours=section.avg_hours_per_house,
        num_size=68,
        unit_size=36,
        num_color=theme.text_primary,
        unit_color=theme.text_secondary,
        slot_prefix=f"{prefix}_avg",
        max_width=right - rcx,
    )
    p.text(
        (rcx, y0 + 270),
        avg_caption or msg(f"{base}.avg_per_house_week"),
        font=p.spec.fonts.regular,
        size=28,
        fill=theme.text_muted,
        slot=f"{prefix}_avg_cap",
        max_width=right - rcx,
        min_size=22,
    )

    # TOP-4 settlements inside each band (2x2 grid separated by subtle vertical hairline).
    p.draw.line((ix, y0 + 308, right, y0 + 308), fill=theme.divider, width=2)
    p.text(
        (ix, y0 + 348),
        msg(f"{fb_base}.outages_top_header"),
        font=p.spec.fonts.sans_bold,
        size=24,
        fill=theme.text_muted,
        slot=f"{prefix}_top_hdr",
    )
    if section.events_count == 0 or not section.top_settlements:
        p.text(
            (ix, y0 + 402),
            none_text or msg(f"{fb_base}.outages_none"),
            font=p.spec.fonts.regular,
            size=30,
            fill=theme.text_secondary,
            slot=f"{prefix}_zero",
        )
        return
    sub_w = (right - ix) // 2
    p.draw.line((ix + sub_w, y0 + 368, ix + sub_w, y0 + 448), fill=theme.divider, width=2)
    for idx, item in enumerate(section.top_settlements[:4]):
        col = idx % 2
        row = idx // 2
        sx = ix + col * sub_w + (24 if col == 1 else 0)
        sy = y0 + 394 + row * 48
        cnt_text = plural_events(item.events_count)
        cnt_w = p.length(cnt_text, font=p.spec.fonts.bold, size=26)
        col_right = ix + (col + 1) * sub_w - (24 if col == 0 else 0)
        name_max_w = max(120, col_right - sx - cnt_w - 16)
        p.text(
            (sx, sy),
            f"{idx + 1}. {item.settlement}",
            font=p.spec.fonts.semibold,
            size=28,
            fill=theme.text_primary,
            slot=f"{prefix}_st_name_{idx}",
            max_width=name_max_w,
            min_size=22,
        )
        p.text(
            (col_right, sy),
            cnt_text,
            font=p.spec.fonts.bold,
            size=26,
            fill=theme.accent_num,
            slot=f"{prefix}_st_cnt_{idx}",
            anchor="rs",
        )


def _render_fb_outages(
    data: DigestData, theme: WeeklyCardTheme, spec: StatsDigestCardSpec
) -> tuple[Image.Image, tuple[DigestTextBox, ...]]:
    image = Image.new("RGB", (FB_CARD_SIZE, FB_CARD_SIZE), theme.bg)
    p = _Painter(image, spec)
    left = FB_MARGIN_X
    right = FB_CARD_SIZE - FB_MARGIN_X
    base = "stats_digest.card.weekly_series"
    fb_base = "stats_digest.card.facebook_weekly"
    is_monthly = data.kind == "monthly"
    period_text = (
        _capitalized(period_label("monthly", data.period))
        if is_monthly
        else period_label("weekly", data.period)
    )
    avg_cap = (
        msg("stats_digest.card.monthly_series.avg_per_house_month")
        if is_monthly
        else msg(f"{base}.avg_per_house_week")
    )
    none_text = (
        msg("stats_digest.card.facebook_monthly.outages_none")
        if is_monthly
        else msg(f"{fb_base}.outages_none")
    )

    header_bottom = _draw_fb_compact_header(
        p,
        eyebrow=msg(f"{base}.outages_eyebrow"),
        period_text=period_text,
        theme=theme,
    )

    _draw_fb_outage_band(
        p,
        y0=header_bottom + 54,
        title=msg(f"{base}.emergency_title"),
        accent=theme.brand_orange,
        section=data.emergency,
        theme=theme,
        prefix="em",
        avg_caption=avg_cap,
        none_text=none_text,
    )
    mid = header_bottom + 556
    p.draw.line((left, mid, right, mid), fill=theme.divider, width=3)
    _draw_fb_outage_band(
        p,
        y0=mid + 46,
        title=msg(f"{base}.planned_title"),
        accent=theme.planned_accent,
        section=data.planned,
        theme=theme,
        prefix="pl",
        avg_caption=avg_cap,
        none_text=none_text,
    )
    p.text(
        (left, 1304),
        msg(f"{fb_base}.outages_note"),
        font=spec.fonts.regular,
        size=25,
        fill=theme.text_muted,
        slot="outages_note",
        max_width=FB_CONTENT_WIDTH,
        min_size=22,
    )

    _draw_fb_footer(p, index=3, total=4, theme=theme)
    return image, tuple(p.boxes)


def _draw_fb_okrug_row(
    p: _Painter,
    *,
    y: int,
    okrug: OkrugDigestData,
    theme: WeeklyCardTheme,
    slot_prefix: str,
    meta_text: str | None = None,
    scale_hours: float = 168.0,
) -> None:
    left = FB_MARGIN_X
    right = FB_CARD_SIZE - FB_MARGIN_X
    dend = _draw_duration_run(
        p,
        x=left,
        baseline_y=y + 34,
        hours=okrug.avg_hours_per_house,
        num_size=50,
        unit_size=34,
        num_color=theme.text_primary,
        unit_color=theme.text_secondary,
        slot_prefix=f"{slot_prefix}_dur",
    )
    lend = dend
    if meta_text:
        lend = p.text(
            (dend + 16, y + 34),
            meta_text,
            font=p.spec.fonts.regular,
            size=26,
            fill=theme.text_muted,
            slot=f"{slot_prefix}_meta",
        )
    p.text(
        (right, y + 34),
        okrug.name,
        font=p.spec.fonts.semibold,
        size=36,
        fill=theme.text_primary,
        slot=f"{slot_prefix}_name",
        anchor="rs",
        max_width=max(240, right - (lend + 28)),
        min_size=22,
    )
    _draw_two_color_bar(
        p,
        x0=left,
        y0=y + 56,
        x1=right,
        y1=y + 94,
        off_fraction=min(1.0, max(0.0, okrug.avg_hours_per_house / scale_hours)),
        radius=19,
        theme=theme,
        outline_width=2,
    )


def _render_fb_okrugs(
    data: DigestData, theme: WeeklyCardTheme, spec: StatsDigestCardSpec
) -> tuple[Image.Image, tuple[DigestTextBox, ...]]:
    image = Image.new("RGB", (FB_CARD_SIZE, FB_CARD_SIZE), theme.bg)
    p = _Painter(image, spec)
    left = FB_MARGIN_X
    right = FB_CARD_SIZE - FB_MARGIN_X
    base = "stats_digest.card.weekly_series"
    fb_base = "stats_digest.card.facebook_weekly"
    is_monthly = data.kind == "monthly"
    period_text = (
        _capitalized(period_label("monthly", data.period))
        if is_monthly
        else period_label("weekly", data.period)
    )
    scale_hours = float(data.expected_days * 24) if is_monthly else 168.0

    hb = _draw_fb_compact_header(
        p,
        eyebrow=msg(f"{base}.okrugs_eyebrow"),
        period_text=period_text,
        theme=theme,
    )

    p.text(
        (left, hb + 58),
        msg("stats_digest.card.monthly_series.avg_per_house_month")
        if is_monthly
        else msg(f"{base}.avg_per_house_week"),
        font=spec.fonts.regular,
        size=34,
        fill=theme.text_secondary,
        slot="okrugs_subtitle",
        max_width=900,
        min_size=26,
    )
    p.text(
        (right, hb + 58),
        msg("stats_digest.card.monthly_series.okrugs_scale", total_hours=data.expected_days * 24)
        if is_monthly
        else msg(f"{base}.okrugs_scale"),
        font=spec.fonts.regular,
        size=28,
        fill=theme.text_muted,
        slot="okrugs_scale",
        anchor="rs",
    )

    city = next((item for item in data.okrugs if item.okrug_id == "city_center"), None)
    starostyn = [item for item in data.okrugs if item.okrug_id != "city_center"]
    top_starostyn = starostyn[:3]
    overall_lightest = (
        min(
            data.okrugs,
            key=lambda item: (item.avg_hours_per_house, item.total_houses, item.name),
        )
        if data.okrugs
        else None
    )
    lightest_starostyn = (
        min(
            starostyn,
            key=lambda item: (item.avg_hours_per_house, item.total_houses, item.name),
        )
        if starostyn
        else None
    )
    show_lightest = lightest_starostyn is not None and (
        len(starostyn) > 3 or lightest_starostyn not in top_starostyn
    )
    city_is_lightest = city is not None and len(data.okrugs) > 1 and city == overall_lightest

    cursor_y = hb + 114
    if city is not None:
        city_daily = city.avg_hours_per_house / data.expected_days if data.expected_days else 0.0
        meta = msg(f"{fb_base}.okrugs_city_daily", daily=format_duration_uk(city_daily))
        if city_is_lightest:
            meta = f"{meta} {msg(f'{base}.okrugs_lightest_tag')}"
        _draw_fb_okrug_row(
            p,
            y=cursor_y,
            okrug=city,
            theme=theme,
            slot_prefix="okrug_city",
            meta_text=meta,
            scale_hours=scale_hours,
        )
        cursor_y += 162

    if top_starostyn:
        if city is not None:
            end_sec = p.text(
                (left, cursor_y + 10),
                msg(f"{base}.okrugs_starostyn_section"),
                font=spec.fonts.semibold,
                size=28,
                fill=theme.text_muted,
                slot="okrugs_starostyn_label",
            )
            p.draw.line((end_sec + 20, cursor_y, right, cursor_y), fill=theme.divider, width=2)
            cursor_y += 46
        for idx, okrug in enumerate(top_starostyn):
            _draw_fb_okrug_row(
                p,
                y=cursor_y + idx * 144,
                okrug=okrug,
                theme=theme,
                slot_prefix=f"okrug_{idx}",
                scale_hours=scale_hours,
            )
        cursor_y += len(top_starostyn) * 144 + 14

    if show_lightest and lightest_starostyn is not None:
        end_comp = p.text(
            (left, cursor_y + 10),
            msg(f"{base}.okrugs_comparison"),
            font=spec.fonts.semibold,
            size=28,
            fill=theme.accent_num,
            slot="okrugs_comparison_label",
        )
        p.draw.line((end_comp + 20, cursor_y, right, cursor_y), fill=theme.divider, width=2)
        _draw_fb_okrug_row(
            p,
            y=cursor_y + 46,
            okrug=lightest_starostyn,
            theme=theme,
            slot_prefix="okrug_lightest",
            scale_hours=scale_hours,
        )

    if city is None and not top_starostyn:
        p.text(
            (left, hb + 150),
            msg("stats_digest.card.facebook_monthly.okrugs_empty")
            if is_monthly
            else msg(f"{fb_base}.okrugs_empty"),
            font=spec.fonts.regular,
            size=34,
            fill=theme.text_secondary,
            slot="okrugs_empty",
            max_width=FB_CONTENT_WIDTH,
        )

    # Legend + spread summary.
    leg_y = 1216
    p.draw.ellipse(
        (left, leg_y - 10, left + 20, leg_y + 10),
        fill=theme.bar_off,
        outline=theme.bar_off_outline,
        width=2,
    )
    end_off = p.text(
        (left + 32, leg_y + 11),
        msg(f"{base}.legend_off"),
        font=spec.fonts.regular,
        size=28,
        fill=theme.text_secondary,
        slot="legend_off",
    )
    on_dot_x = end_off + 44
    p.draw.ellipse((on_dot_x, leg_y - 10, on_dot_x + 20, leg_y + 10), fill=theme.bar_on)
    p.text(
        (on_dot_x + 32, leg_y + 11),
        msg(f"{base}.legend_on"),
        font=spec.fonts.regular,
        size=28,
        fill=theme.accent_num,
        slot="legend_on",
    )
    if data.okrugs and overall_lightest is not None:
        diff = data.okrugs[0].avg_hours_per_house - overall_lightest.avg_hours_per_house
        if diff > 0:
            p.text(
                (right, leg_y + 11),
                msg(f"{fb_base}.okrugs_diff", diff=format_duration_uk(diff)),
                font=spec.fonts.semibold,
                size=26,
                fill=theme.text_secondary,
                slot="okrugs_diff",
                anchor="rs",
            )

    p.text(
        (left, 1304),
        msg(f"{fb_base}.okrugs_note"),
        font=spec.fonts.regular,
        size=25,
        fill=theme.text_muted,
        slot="okrugs_note",
        max_width=FB_CONTENT_WIDTH,
        min_size=22,
    )

    _draw_fb_footer(p, index=4, total=4, theme=theme)
    return image, tuple(p.boxes)


def _render_fb_card_data(
    slot: str,
    data: DigestData,
    theme: WeeklyCardTheme,
    spec: StatsDigestCardSpec,
) -> tuple[Image.Image, tuple[DigestTextBox, ...]]:
    if slot == "summary":
        return _render_fb_summary(data, theme, spec)
    if slot == "gpv":
        return _render_fb_gpv(data, theme, spec)
    if slot == "outages":
        return _render_fb_outages(data, theme, spec)
    if slot == "okrugs":
        return _render_fb_okrugs(data, theme, spec)
    raise ValueError(f"unsupported Facebook weekly card slot: {slot!r}")


def render_facebook_weekly_card(
    slot: str,
    period: str,
    payload: Mapping[str, Any],
    *,
    theme: WeeklyCardTheme = THEME_LIGHT_FB,
    spec: StatsDigestCardSpec | None = None,
) -> Image.Image:
    """Render one 1440x1440 Facebook carousel slide."""
    data = extract_digest_data("weekly", period, payload)
    image, _boxes = _render_fb_card_data(
        slot, data, theme, spec or StatsDigestCardSpec.from_design()
    )
    return image


def layout_facebook_weekly_card(
    slot: str,
    period: str,
    payload: Mapping[str, Any],
    *,
    theme: WeeklyCardTheme = THEME_LIGHT_FB,
    spec: StatsDigestCardSpec | None = None,
) -> tuple[DigestTextBox, ...]:
    """Return drawn text bounds for one 1440x1440 Facebook carousel slide."""
    data = extract_digest_data("weekly", period, payload)
    _image, boxes = _render_fb_card_data(
        slot, data, theme, spec or StatsDigestCardSpec.from_design()
    )
    return boxes


def render_facebook_weekly_card_png(
    slot: str,
    period: str,
    payload: Mapping[str, Any],
    *,
    theme: WeeklyCardTheme = THEME_LIGHT_FB,
    spec: StatsDigestCardSpec | None = None,
) -> bytes:
    """Render one 1440x1440 Facebook carousel slide as deterministic RGB PNG bytes."""
    image = render_facebook_weekly_card(slot, period, payload, theme=theme, spec=spec)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=False)
    return buffer.getvalue()


def render_facebook_weekly_carousel_pngs(
    period: str,
    payload: Mapping[str, Any],
    *,
    theme: WeeklyCardTheme = THEME_LIGHT_FB,
    spec: StatsDigestCardSpec | None = None,
) -> tuple[tuple[str, bytes], ...]:
    """Render all 4 Facebook weekly slides in canonical order as ``(slot, png)`` pairs."""
    data = extract_digest_data("weekly", period, payload)
    resolved_spec = spec or StatsDigestCardSpec.from_design()
    rendered: list[tuple[str, bytes]] = []
    for slot in FB_WEEKLY_SLOTS:
        image, _boxes = _render_fb_card_data(slot, data, theme, resolved_spec)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG", optimize=False)
        rendered.append((slot, buffer.getvalue()))
    return tuple(rendered)


def render_facebook_monthly_card(
    slot: str,
    period: str,
    payload: Mapping[str, Any],
    *,
    theme: WeeklyCardTheme = THEME_LIGHT_FB,
    spec: StatsDigestCardSpec | None = None,
) -> Image.Image:
    """Render one 1440x1440 Facebook monthly carousel slide."""
    data = extract_digest_data("monthly", period, payload)
    image, _boxes = _render_fb_card_data(
        slot, data, theme, spec or StatsDigestCardSpec.from_design()
    )
    return image


def layout_facebook_monthly_card(
    slot: str,
    period: str,
    payload: Mapping[str, Any],
    *,
    theme: WeeklyCardTheme = THEME_LIGHT_FB,
    spec: StatsDigestCardSpec | None = None,
) -> tuple[DigestTextBox, ...]:
    """Return drawn text bounds for one 1440x1440 Facebook monthly carousel slide."""
    data = extract_digest_data("monthly", period, payload)
    _image, boxes = _render_fb_card_data(
        slot, data, theme, spec or StatsDigestCardSpec.from_design()
    )
    return boxes


def render_facebook_monthly_card_png(
    slot: str,
    period: str,
    payload: Mapping[str, Any],
    *,
    theme: WeeklyCardTheme = THEME_LIGHT_FB,
    spec: StatsDigestCardSpec | None = None,
) -> bytes:
    """Render one 1440x1440 Facebook monthly carousel slide as deterministic RGB PNG bytes."""
    image = render_facebook_monthly_card(slot, period, payload, theme=theme, spec=spec)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=False)
    return buffer.getvalue()


def render_facebook_monthly_carousel_pngs(
    period: str,
    payload: Mapping[str, Any],
    *,
    theme: WeeklyCardTheme = THEME_LIGHT_FB,
    spec: StatsDigestCardSpec | None = None,
) -> tuple[tuple[str, bytes], ...]:
    """Render all 4 Facebook monthly slides in canonical order as ``(slot, png)`` pairs."""
    data = extract_digest_data("monthly", period, payload)
    resolved_spec = spec or StatsDigestCardSpec.from_design()
    rendered: list[tuple[str, bytes]] = []
    for slot in FB_WEEKLY_SLOTS:
        image, _boxes = _render_fb_card_data(slot, data, theme, resolved_spec)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG", optimize=False)
        rendered.append((slot, buffer.getvalue()))
    return tuple(rendered)
