"""Static GitHub Actions workflow checks (REQ-OPS-010, REQ-DOC-005).

Traceability: REQ-OPS-010, REQ-DOC-005
"""

from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[1]
PUBLISHER = REPO / ".github" / "workflows" / "publisher.yml"
WATCHDOG = REPO / ".github" / "workflows" / "watchdog.yml"
DRIFT = REPO / ".github" / "workflows" / "parser-contract-drift.yml"


def _workflow(path: Path = PUBLISHER) -> dict[str, Any]:
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _triggers(workflow: dict[str, Any]) -> dict[str, Any]:
    # PyYAML 1.1 parses the bare key ``on`` as boolean True.
    raw = workflow.get("on", workflow.get(True))
    assert isinstance(raw, dict)
    return raw


def _steps(workflow: dict[str, Any]) -> list[dict[str, Any]]:
    steps = workflow["jobs"]["publisher"]["steps"]
    assert isinstance(steps, list)
    return steps


def test_publisher_commit_steps_run_after_a_failed_heavy_phase() -> None:
    """A failed Run publisher must not discard the feed/report artifacts."""
    steps = _steps(_workflow())
    by_name = {step["name"]: step for step in steps}

    assert by_name["Checkout feed branch"]["id"] == "checkout-feed"
    assert by_name["Checkout state branch"]["id"] == "checkout-state"

    feed = by_name["Commit feed branch"]
    state = by_name["Commit state branch"]
    assert "always()" in feed["if"]
    assert "steps.checkout-feed.outcome == 'success'" in feed["if"]
    assert "always()" in state["if"]
    assert "steps.checkout-state.outcome == 'success'" in state["if"]
    assert "rm -f run.lock.json" in state["run"]

    names = [step["name"] for step in steps]
    assert names.index("Commit feed branch") > names.index("Run publisher")
    assert names.index("Commit state branch") > names.index("Run publisher")


def test_publisher_trigger_is_workflow_dispatch_not_repository_dispatch() -> None:
    """The parser triggers workflow_dispatch; repository_dispatch is unused."""
    triggers = _triggers(_workflow())
    assert "workflow_dispatch" in triggers
    assert "schedule" in triggers
    assert "repository_dispatch" not in triggers


def test_watchdog_workflow_enables_dedup_with_read_only_permissions() -> None:
    """Watchdog deduplicates repeat alerts using read-only Actions access."""
    wf = _workflow(WATCHDOG)
    assert wf["permissions"] == {"contents": "read", "actions": "read"}
    steps = wf["jobs"]["watchdog"]["steps"]
    by_name = {step["name"]: step for step in steps}
    check = by_name["Check publisher freshness"]
    assert "GITHUB_TOKEN" in check["env"]
    assert "feed_watchdog.py" in check["run"]
    assert "--dedup-workflow watchdog.yml" in check["run"]


def test_drift_workflow_wires_issue_and_telegram_alert() -> None:
    """Drift check opens a deduplicated issue and alerts admin on Telegram."""
    wf = _workflow(DRIFT)
    assert wf["permissions"] == {"contents": "read", "issues": "write"}
    steps = wf["jobs"]["drift"]["steps"]
    by_name = {step["name"]: step for step in steps}
    step = by_name["Compare the snapshot with the live parser contract"]
    assert "GITHUB_TOKEN" in step["env"]
    assert "TELEGRAM_BOT_TOKEN" in step["env"]
    assert "TELEGRAM_ADMIN_CHAT_ID" in step["env"]
    assert "sync_parser_contract.py" in step["run"]
    assert "--check" in step["run"]
    assert "--open-issue" in step["run"]
    assert "--notify-telegram" in step["run"]
