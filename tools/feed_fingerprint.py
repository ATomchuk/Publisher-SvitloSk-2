"""Cheap manifest fingerprint gate for the publisher workflow (TZ section 8).

Compares sha256 of the six used datasets in the live parser manifest with
the previous run report stored on the state branch. Prints GitHub Actions
outputs (``changed=true|false`` and ``reason=...``) to stdout; the reason
also goes to stderr so it stays visible in step logs.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

USED_KEYS = (
    "emergency/today",
    "emergency/tomorrow",
    "planned/today",
    "planned/tomorrow",
    "gpv/today",
    "gpv/tomorrow",
)
DEFAULT_MANIFEST_URL = (
    "https://raw.githubusercontent.com/ATomchuk/Parser-SvitloSk-2/data/data/manifest.json"
)


def _manifest_shas(url: str) -> dict[str, str] | None:
    try:
        with urllib.request.urlopen(url, timeout=30) as response:  # noqa: S310 - fixed https URL
            manifest = json.loads(response.read().decode("utf-8"))
    except Exception:
        return None
    datasets = manifest.get("datasets")
    if not isinstance(datasets, dict):
        return None
    result: dict[str, str] = {}
    for key in USED_KEYS:
        entry = datasets.get(key)
        if isinstance(entry, dict) and isinstance(entry.get("sha256"), str):
            result[key] = entry["sha256"]
    return result


def _previous_shas(report_path: str | None) -> dict[str, str] | None:
    if not report_path:
        return None
    try:
        with open(report_path, encoding="utf-8") as handle:
            report = json.loads(handle.read())
    except (OSError, ValueError):
        return None
    datasets = report.get("datasets")
    if not isinstance(datasets, dict):
        return None
    result: dict[str, str] = {}
    for key in USED_KEYS:
        entry = datasets.get(key)
        if isinstance(entry, dict) and isinstance(entry.get("sha256"), str):
            result[key] = entry["sha256"]
    return result


def _in_gate_window(now: datetime) -> bool:
    return (now.hour == 12 or now.hour == 0) and now.minute < 30


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest-url", default=DEFAULT_MANIFEST_URL)
    parser.add_argument("--previous-report", default=None)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)

    force = args.force or os.environ.get("PUBLISHER_FORCE") == "true"
    now_kyiv = datetime.now(ZoneInfo("Europe/Kyiv"))
    current = _manifest_shas(args.manifest_url)
    previous = _previous_shas(args.previous_report)

    if force:
        changed, reason = True, "forced"
    elif current is None:
        changed, reason = True, "manifest_unavailable"
    elif previous is None:
        changed, reason = True, "no_previous_report"
    elif _in_gate_window(now_kyiv):
        changed, reason = True, "time_gate"
    elif current != previous:
        changed, reason = True, "datasets_changed"
    else:
        changed, reason = False, "datasets_unchanged"

    print(f"changed={'true' if changed else 'false'}")
    print(f"reason={reason}")
    print(f"fingerprint: changed={changed} reason={reason}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
