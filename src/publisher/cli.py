"""Publisher command-line entry point (TZ sections 8 and 9.1).

Core modes ``dry-run``, ``full`` and ``telegram-only`` run source verification,
model building, reporting and (when Telegram env is configured) text
publishing (phase 1 steps 1-2). Other modes stay registered stubs until
their phase lands; mode names
must stay exactly the fixed TZ section 9.1 enumeration.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime
from pathlib import Path

from publisher.alerts import ALERT_MODES, notify_alert
from publisher.errors import PublisherError
from publisher.facebook_client import DEFAULT_API_VERSION, FacebookClient, RealFacebookClient
from publisher.history import append_report
from publisher.lock import DEFAULT_TTL_MINUTES, acquire_lock, release_lock
from publisher.runner import run_core
from publisher.source import FixtureFetcher, RawFetcher, SourceClient
from publisher.state import FileStateStore
from publisher.stats_digest_runner import (
    DEFAULT_MONTHLY_START_PERIOD,
    run_stats_digest,
)
from publisher.stats_source import StatsSource
from publisher.subqueue_changes_runner import (
    DEFAULT_MIN_REFERENCE_VERSION,
    run_subqueue_changes,
)
from publisher.subqueue_changes_source import SubqueueChangesSource
from publisher.telegram_client import RealTelegramClient, TelegramTextClient
from publisher.timectx import KYIV, RunContext

MODES: tuple[str, ...] = (
    "full",
    "dry-run",
    "event",
    "fallback",
    "rollover",
    "telegram-only",
    "facebook-only",
    "feed-only",
    "graphic-only",
)

DATA_BASE_URL = "https://raw.githubusercontent.com/ATomchuk/Parser-Svitlosk-2/data/"
MAIN_BASE_URL = "https://raw.githubusercontent.com/ATomchuk/Parser-SvitloSk-2/main/"
CORE_MODES = ("full", "dry-run", "telegram-only", "feed-only", "facebook-only")


def _not_implemented(command: str) -> int:
    print(f"publisher {command}: not implemented yet (phase 1 step pending)", file=sys.stderr)
    return 2


def _read_previous_report(path: Path | None) -> dict[str, object] | None:
    """Previous run report (still on disk before this run overwrites it), if any."""
    if path is None:
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _add_run_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--fixtures", type=Path, default=None, help="read packaged fixtures instead of network"
    )
    parser.add_argument(
        "--state-dir", type=Path, default=Path("state-data"), help="directory with state.json"
    )
    parser.add_argument(
        "--report-out", type=Path, default=None, help="write run-report.json to this path"
    )
    parser.add_argument(
        "--feed-dir",
        type=Path,
        default=None,
        help="directory containing data/ (feed branch checkout)",
    )
    parser.add_argument(
        "--rebuild-forecast",
        action="store_true",
        help="delete tomorrow's materials and recreate them in correct order",
    )
    parser.add_argument(
        "--rebuild-day",
        action="store_true",
        help="delete today's and tomorrow's materials and recreate the whole set in correct order",
    )
    parser.add_argument(
        "--date", type=date.fromisoformat, default=None, help="override today (YYYY-MM-DD)"
    )
    parser.add_argument(
        "--lock-ttl-minutes",
        type=int,
        default=DEFAULT_TTL_MINUTES,
        help="a run lock older than this is taken over (backlog item 8)",
    )


def _add_stats_digest_options(parser: argparse.ArgumentParser) -> None:
    """Register the ``stats-digest`` subcommand flags (REQ-STATS-003)."""
    parser.add_argument(
        "--kind",
        choices=("auto", "weekly", "monthly"),
        default="auto",
        help="digest kind to evaluate; auto considers both expected periods (default: auto)",
    )
    parser.add_argument(
        "--period",
        default=None,
        help="explicit period YYYY-WNN or YYYY-MM (manual; window-gated unless --force/--dry-run)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="verify/render only: no posts, no alerts, no state writes",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="bypass the Europe/Kyiv publish window (never the quality gate)",
    )
    parser.add_argument(
        "--replace",
        action="store_true",
        help="republish a changed, already-published digest as new posts",
    )
    parser.add_argument(
        "--fixtures",
        type=Path,
        default=None,
        help="read stats fixtures from this directory instead of the network",
    )
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=Path("state-data"),
        help="directory containing digest-state.json (default: state-data)",
    )
    parser.add_argument(
        "--report-out",
        type=Path,
        default=None,
        help="write stats-digest-report.json to this path",
    )
    parser.add_argument(
        "--image-out",
        type=Path,
        default=None,
        help="write the rendered PNG here: a .png path is a file, anything else a directory",
    )
    parser.add_argument(
        "--monthly-start-period",
        default=DEFAULT_MONTHLY_START_PERIOD,
        metavar="YYYY-MM",
        help=(
            "auto mode ignores expected monthly periods before this bootstrap cutoff "
            f"(default: {DEFAULT_MONTHLY_START_PERIOD}); pass an empty value to disable"
        ),
    )


def _add_subqueue_changes_options(parser: argparse.ArgumentParser) -> None:
    """Register the ``subqueue-changes`` subcommand flags (REQ-OPS-011)."""
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="verify and render only: no posts, no alerts, no state writes",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="bypass the bootstrap min-reference-version cutoff (never bypasses integrity checks)",
    )
    parser.add_argument(
        "--reference-version",
        default=None,
        metavar="YYYY-MM-DD",
        help="process only one explicit reference_version wave",
    )
    parser.add_argument(
        "--min-reference-version",
        default=DEFAULT_MIN_REFERENCE_VERSION,
        metavar="YYYY-MM-DD",
        help=(
            "ignore waves before this bootstrap cutoff "
            f"(default: {DEFAULT_MIN_REFERENCE_VERSION}); pass an empty value to disable"
        ),
    )
    parser.add_argument(
        "--fixtures",
        type=Path,
        default=None,
        help="read subqueues/changes fixtures from this directory instead of the network",
    )
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=Path("state-data"),
        help="directory containing subqueue-changes-state.json (default: state-data)",
    )
    parser.add_argument(
        "--report-out",
        type=Path,
        default=None,
        help="write subqueue-changes-report.json to this path",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="publisher",
        description="Publisher-SvitloSk-2 command line (modes per TZ section 9.1).",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    for mode in MODES:
        mode_parser = subparsers.add_parser(mode, help=f"run mode: {mode}")
        if mode in CORE_MODES:
            _add_run_options(mode_parser)
    subparsers.add_parser(
        "status", help="regenerate status/index.html without publishing (phase 2)"
    )
    state_parser = subparsers.add_parser("state", help="inspect publication state")
    state_subparsers = state_parser.add_subparsers(dest="state_command", required=True)
    dump_parser = state_subparsers.add_parser("dump", help="print current state (no secrets)")
    dump_parser.add_argument("--state-dir", type=Path, default=Path("state-data"))
    stats_digest_parser = subparsers.add_parser(
        "stats-digest",
        help="publish weekly/monthly statistical digests (stats_digest module)",
    )
    _add_stats_digest_options(stats_digest_parser)
    subqueue_changes_parser = subparsers.add_parser(
        "subqueue-changes",
        help="publish Telegram/Facebook announcements for mass subqueue changes",
    )
    _add_subqueue_changes_options(subqueue_changes_parser)
    return parser


def _run_core(args: argparse.Namespace) -> int:
    mode = str(args.command)
    ctx = RunContext.fix(today=args.date)
    if args.fixtures is not None:
        fetcher = FixtureFetcher(args.fixtures)
        source = SourceClient(fetcher, fetcher)
    else:
        source = SourceClient(
            RawFetcher(os.environ.get("PUBLISHER_SOURCE_DATA_URL", DATA_BASE_URL)),
            RawFetcher(os.environ.get("PUBLISHER_SOURCE_MAIN_URL", MAIN_BASE_URL)),
        )
    store = FileStateStore(args.state_dir / "state.json")
    telegram_client: TelegramTextClient | None = None
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")
    if bot_token and chat_id and mode in ("full", "telegram-only"):
        telegram_client = RealTelegramClient(bot_token, chat_id)
    admin_chat_id = os.environ.get("TELEGRAM_ADMIN_CHAT_ID", "")
    alert_client: RealTelegramClient | None = None
    if bot_token and admin_chat_id and mode in ALERT_MODES:
        alert_client = RealTelegramClient(bot_token, admin_chat_id)
    # Facebook publishing stays off until the owner flips FACEBOOK_ENABLED
    # at cutover (the channel already has posts from the previous tool).
    facebook_enabled = os.environ.get("FACEBOOK_ENABLED", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    fb_page_id = os.environ.get("FACEBOOK_PAGE_ID", "")
    fb_token = os.environ.get("FACEBOOK_PAGE_ACCESS_TOKEN", "")
    facebook_client: RealFacebookClient | None = None
    if facebook_enabled and fb_page_id and fb_token and mode in ("full", "facebook-only"):
        facebook_client = RealFacebookClient(
            fb_page_id,
            fb_token,
            api_version=os.environ.get("FACEBOOK_GRAPH_API_VERSION") or DEFAULT_API_VERSION,
        )
    write_state = (
        mode in ("full", "feed-only")
        or (mode == "telegram-only" and telegram_client is not None)
        or (mode == "facebook-only" and facebook_client is not None)
    )
    run_id = ctx.run_id()
    lock_taken = False
    if write_state:
        blocking = acquire_lock(
            args.state_dir,
            run_id=run_id,
            now=ctx.now,
            ttl_minutes=args.lock_ttl_minutes,
        )
        if blocking is not None:
            print(
                f"publisher {mode}: another run holds the lock "
                f"(run_id={blocking.run_id}, started_at={blocking.started_at}); "
                "wait for it to finish or remove state-data/run.lock.json when it is stale",
                file=sys.stderr,
            )
            return 3
        lock_taken = True
    try:
        return _run_locked(
            args,
            mode,
            ctx,
            store,
            source,
            telegram_client,
            facebook_client,
            alert_client,
            write_state,
        )
    finally:
        if lock_taken:
            release_lock(args.state_dir, run_id=run_id)


def _run_locked(
    args: argparse.Namespace,
    mode: str,
    ctx: RunContext,
    store: FileStateStore,
    source: SourceClient,
    telegram_client: TelegramTextClient | None,
    facebook_client: RealFacebookClient | None,
    alert_client: RealTelegramClient | None,
    write_state: bool,
) -> int:
    previous_report = _read_previous_report(args.report_out)
    run = run_core(
        source=source,
        ctx=ctx,
        mode=mode,
        state_store=store,
        write_state=write_state,
        telegram_client=telegram_client,
        facebook_client=facebook_client,
        feed_dir=args.feed_dir,
        rebuild_forecast=args.rebuild_forecast,
        rebuild_day=args.rebuild_day,
        history_dir=args.state_dir,
        config={
            "source": "fixtures" if args.fixtures is not None else "raw",
            "telegram": "configured" if telegram_client is not None else "not-configured",
            "alerts": "configured" if alert_client is not None else "not-configured",
            "facebook": "configured" if facebook_client is not None else "not-configured",
            "feed": "configured" if args.feed_dir is not None else "not-configured",
        },
    )
    if args.report_out is not None:
        args.report_out.parent.mkdir(parents=True, exist_ok=True)
        args.report_out.write_text(
            json.dumps(run.report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    if mode != "dry-run":
        try:
            append_report(run.report, history_dir=args.state_dir, run_date=ctx.today)
        except OSError as exc:  # report history must never break a live run
            print(f"  report history: skipped ({exc.__class__.__name__})", file=sys.stderr)
    print(f"publisher {mode}: result={run.result} run_id={run.report['run_id']}")
    if alert_client is not None:
        # TZ section 9.2: one admin alert per run, best-effort (dry-run excluded).
        alert_status = notify_alert(
            run.report, alert_client, run.fatal_error, previous=previous_report
        )
        if alert_status != "no-alert":
            print(f"  alert: {alert_status}")
    if run.feed_action:
        print(f"  feed: {run.feed_action}")
    for key in sorted(run.snapshot.datasets):
        item = run.snapshot.datasets[key]
        suffix = f" error={item.error}" if item.error else ""
        usable = "usable" if item.usable else "not-usable"
        print(f"  dataset {key}: status={item.status} {usable}{suffix}")
    if run.snapshot.profile_error:
        print(f"  profile: error={run.snapshot.profile_error}", file=sys.stderr)
    if run.fatal_error:
        print(f"publisher {mode}: {run.fatal_error}", file=sys.stderr)
    return 1 if run.result == "failed" else 0


def _digest_clients() -> tuple[
    TelegramTextClient | None, FacebookClient | None, TelegramTextClient | None
]:
    """Build digest publishing clients from the existing environment variables.

    Dry-run never calls these clients; the runner performs no channel calls and
    no alert sends when ``dry_run`` is set.
    """
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")
    admin_chat_id = os.environ.get("TELEGRAM_ADMIN_CHAT_ID", "")
    telegram_client: TelegramTextClient | None = None
    if bot_token and chat_id:
        telegram_client = RealTelegramClient(bot_token, chat_id)
    alert_client: TelegramTextClient | None = None
    if bot_token and admin_chat_id:
        alert_client = RealTelegramClient(bot_token, admin_chat_id)
    facebook_enabled = os.environ.get("FACEBOOK_ENABLED", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    fb_page_id = os.environ.get("FACEBOOK_PAGE_ID", "")
    fb_token = os.environ.get("FACEBOOK_PAGE_ACCESS_TOKEN", "")
    facebook_client: FacebookClient | None = None
    if facebook_enabled and fb_page_id and fb_token:
        facebook_client = RealFacebookClient(
            fb_page_id,
            fb_token,
            api_version=os.environ.get("FACEBOOK_GRAPH_API_VERSION") or DEFAULT_API_VERSION,
        )
    return telegram_client, facebook_client, alert_client


def _print_stats_digest_summary(report: dict[str, object]) -> None:
    """Print a concise human summary of a stats-digest run report."""
    mode_label = "dry-run" if report.get("dry_run") else str(report.get("mode", "auto"))
    print(
        f"publisher stats-digest ({mode_label}): "
        f"result={report.get('result')} run_id={report.get('run_id')}"
    )
    items = report.get("items")
    if isinstance(items, list):
        for raw_item in items:
            if not isinstance(raw_item, dict):
                continue
            channels = raw_item.get("channels")
            channel_text = ""
            if isinstance(channels, dict):
                channel_text = ",".join(
                    f"{name}:{info.get('state') if isinstance(info, dict) else info}"
                    for name, info in sorted(channels.items())
                )
            reason = raw_item.get("reason")
            reason_text = f" reason={str(reason)[:160]}" if reason else ""
            print(
                f"  {raw_item.get('kind')} {raw_item.get('period')}: "
                f"state={raw_item.get('state')} channels=[{channel_text}]{reason_text}"
            )
    alerts = report.get("alerts")
    if isinstance(alerts, list):
        for alert in alerts:
            if isinstance(alert, dict) and alert.get("status") in ("sent", "would_send"):
                print(f"  alert: {alert.get('status')} {alert.get('key')}")


def _run_stats_digest(args: argparse.Namespace) -> int:
    """Run ``publisher stats-digest`` and return its exit code."""
    if args.fixtures is not None:
        source = StatsSource(FixtureFetcher(args.fixtures))
    else:
        source = StatsSource(RawFetcher(os.environ.get("PUBLISHER_SOURCE_DATA_URL", DATA_BASE_URL)))
    telegram_client, facebook_client, alert_client = _digest_clients()
    result = run_stats_digest(
        kind=str(args.kind),
        period=args.period,
        dry_run=bool(args.dry_run),
        force=bool(args.force),
        replace=bool(args.replace),
        now=datetime.now(KYIV),
        state_dir=args.state_dir,
        source=source,
        telegram_client=telegram_client,
        facebook_client=facebook_client,
        alert_client=alert_client,
        report_out=args.report_out,
        image_out=args.image_out,
        monthly_start_period=args.monthly_start_period,
    )
    _print_stats_digest_summary(result.report)
    report_error = result.report.get("report_error")
    if report_error:
        print(f"publisher stats-digest: {report_error}", file=sys.stderr)
    return result.exit_code


def _print_subqueue_changes_summary(report: dict[str, object]) -> None:
    """Print a concise human summary of a subqueue-changes run report."""
    mode_label = "dry-run" if report.get("dry_run") else "live"
    print(
        f"publisher subqueue-changes ({mode_label}): "
        f"result={report.get('result')} run_id={report.get('run_id')}"
    )
    skipped = report.get("skipped_bootstrap_versions")
    if isinstance(skipped, list) and skipped:
        print(f"  skipped_bootstrap_versions: {', '.join(str(v) for v in skipped)}")
    items = report.get("items")
    if isinstance(items, list):
        for raw_item in items:
            if not isinstance(raw_item, dict):
                continue
            channels = raw_item.get("channels")
            channel_text = ""
            if isinstance(channels, dict):
                channel_text = ",".join(
                    f"{name}:{info.get('state') if isinstance(info, dict) else info}"
                    for name, info in sorted(channels.items())
                )
            print(
                f"  {raw_item.get('reference_version')} ({raw_item.get('batch_id')}): "
                f"state={raw_item.get('state')} channels=[{channel_text}]"
            )
    alerts = report.get("alerts")
    if isinstance(alerts, list):
        for alert in alerts:
            if isinstance(alert, dict) and alert.get("status") in ("sent", "would_send"):
                print(f"  alert: {alert.get('status')} {alert.get('key')}")


def _run_subqueue_changes(args: argparse.Namespace) -> int:
    """Run ``publisher subqueue-changes`` and return its exit code."""
    if args.fixtures is not None:
        source = SubqueueChangesSource(FixtureFetcher(args.fixtures))
    else:
        source = SubqueueChangesSource(
            RawFetcher(os.environ.get("PUBLISHER_SOURCE_DATA_URL", DATA_BASE_URL))
        )
    telegram_client, facebook_client, alert_client = _digest_clients()
    try:
        result = run_subqueue_changes(
            state_dir=args.state_dir,
            source=source,
            now=datetime.now(KYIV),
            dry_run=bool(args.dry_run),
            force=bool(args.force),
            reference_version=args.reference_version,
            min_reference_version=args.min_reference_version,
            telegram_client=telegram_client,
            facebook_client=facebook_client,
            alert_client=alert_client,
            report_out=args.report_out,
        )
    except ValueError as exc:
        print(f"publisher subqueue-changes: {exc}", file=sys.stderr)
        return 1
    _print_subqueue_changes_summary(result.report)
    report_error = result.report.get("report_error")
    if report_error:
        print(f"publisher subqueue-changes: {report_error}", file=sys.stderr)
    return result.exit_code


def _state_dump(args: argparse.Namespace) -> int:
    store = FileStateStore(args.state_dir / "state.json")
    try:
        state = store.read()
    except PublisherError as exc:
        print(f"publisher state dump: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "state":
        return _state_dump(args)
    if args.command == "stats-digest":
        try:
            return _run_stats_digest(args)
        except PublisherError as exc:
            print(f"publisher stats-digest: {exc}", file=sys.stderr)
            return 1
    if args.command == "subqueue-changes":
        try:
            return _run_subqueue_changes(args)
        except PublisherError as exc:
            print(f"publisher subqueue-changes: {exc}", file=sys.stderr)
            return 1
    if args.command in CORE_MODES:
        try:
            return _run_core(args)
        except PublisherError as exc:
            print(f"publisher {args.command}: {exc}", file=sys.stderr)
            return 1
    return _not_implemented(str(args.command))


if __name__ == "__main__":
    raise SystemExit(main())
