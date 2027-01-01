"""Static GitHub Actions workflow checks.

Traceability: REQ-OPS-010, REQ-OPS-011, REQ-DOC-005, REQ-STATE-002, REQ-FEED-006, REQ-FEED-009,
REQ-STATS-003, REQ-STATS-004, INV-STATS-002
"""

from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[1]
PUBLISHER = REPO / ".github" / "workflows" / "publisher.yml"
WATCHDOG = REPO / ".github" / "workflows" / "watchdog.yml"
DRIFT = REPO / ".github" / "workflows" / "parser-contract-drift.yml"
STATS_DIGEST = REPO / ".github" / "workflows" / "stats-digest.yml"
SUBQUEUE_CHANGES = REPO / ".github" / "workflows" / "subqueue-changes.yml"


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


def test_publisher_workflow_stores_state_on_state_branch() -> None:
    """REQ-STATE-002: state and reports live on the state branch, not artifacts."""
    wf = _workflow(PUBLISHER)
    steps = _steps(wf)
    by_name = {step["name"]: step for step in steps}
    checkout_state = by_name["Checkout state branch"]
    assert checkout_state["with"]["ref"] == "state"
    assert checkout_state["with"]["path"] == "state_branch"
    assert "--state-dir ../state_branch" in by_name["Publish data feed and heartbeat"]["run"]
    assert "--state-dir ../state_branch" in by_name["Run publisher"]["run"]
    commit_state = by_name["Commit state branch"]
    assert commit_state["working-directory"] == "state_branch"
    assert "git push origin state" in commit_state["run"]
    assert all("upload-artifact" not in str(step.get("uses", "")) for step in steps)


def test_publisher_workflow_rebuilds_feed_before_fingerprint_gate() -> None:
    """REQ-FEED-006: data feed is rebuilt and committed regardless of fingerprint gate."""
    steps = _steps(_workflow(PUBLISHER))
    names = [step["name"] for step in steps]
    by_name = {step["name"]: step for step in steps}
    feed_step = by_name["Publish data feed and heartbeat"]
    assert names.index("Publish data feed and heartbeat") < names.index("Manifest fingerprint gate")
    assert "feed-only" in feed_step["run"]
    assert "fingerprint" not in str(feed_step.get("if", ""))
    commit_feed = by_name["Commit feed branch"]
    assert "fingerprint" not in str(commit_feed.get("if", ""))
    assert "data/display/today.json" in commit_feed["run"]
    assert "data/display/tomorrow.json" in commit_feed["run"]


def test_stats_digest_workflow_runs_auto_with_state_only_commit() -> None:
    """REQ-STATS-003/004: one digest workflow, auto kind, state branch only."""
    wf = _workflow(STATS_DIGEST)
    assert wf["permissions"] == {"contents": "write"}
    assert wf["concurrency"] == {"group": "publisher-main", "cancel-in-progress": False}

    triggers = _triggers(wf)
    manual = triggers["workflow_dispatch"]["inputs"]
    assert set(manual) == {"kind", "period", "dry_run", "force", "replace"}
    assert manual["kind"]["default"] == "auto"
    assert len(triggers["schedule"]) == 3

    steps = wf["jobs"]["stats-digest"]["steps"]
    by_name = {step["name"]: step for step in steps}
    assert by_name["Checkout publisher code (main)"]["with"]["path"] == "publisher"
    assert by_name["Checkout state branch"]["with"]["path"] == "state_branch"
    assert by_name["Sync dependencies"]["working-directory"] == "publisher"

    run_step = by_name["Run stats digest"]
    assert run_step["working-directory"] == "publisher"
    assert "publisher.cli stats-digest" in run_step["run"]
    assert "--kind $KIND" in run_step["run"]
    assert "--state-dir ../state_branch" in run_step["run"]
    assert "--dry-run" in run_step["run"]
    assert "--force" in run_step["run"]
    assert "--replace" in run_step["run"]
    assert "TELEGRAM_BOT_TOKEN" in run_step["env"]
    assert "FACEBOOK_PAGE_ACCESS_TOKEN" in run_step["env"]

    commit_state = by_name["Commit state branch"]
    assert "always()" in commit_state["if"]
    assert commit_state["working-directory"] == "state_branch"
    assert '[ -f "$f" ]' in commit_state["run"]
    assert "digest-state.json" in commit_state["run"]
    assert "stats-digest-report.json" in commit_state["run"]
    assert "git add digest-state.json stats-digest-report.json" not in commit_state["run"]
    assert "git push origin state" in commit_state["run"]
    assert all("upload-artifact" not in str(step.get("uses", "")) for step in steps)
    assert all("feed" not in str(step.get("path", "")) for step in steps)


def test_subqueue_changes_workflow_runs_with_state_only_commit() -> None:
    """REQ-OPS-011: subqueue-changes workflow commits only state files."""
    wf = _workflow(SUBQUEUE_CHANGES)
    assert wf["permissions"] == {"contents": "write"}
    assert wf["concurrency"] == {"group": "publisher-main", "cancel-in-progress": False}

    triggers = _triggers(wf)
    manual = triggers["workflow_dispatch"]["inputs"]
    assert set(manual) == {"dry_run", "force", "reference_version"}
    assert triggers["schedule"] == [{"cron": "10 4,13 * * *"}]

    steps = wf["jobs"]["subqueue-changes"]["steps"]
    by_name = {step["name"]: step for step in steps}
    assert by_name["Checkout publisher code (main)"]["with"]["path"] == "publisher"
    assert by_name["Checkout state branch"]["with"]["path"] == "state_branch"

    run_step = by_name["Run subqueue changes"]
    assert run_step["working-directory"] == "publisher"
    assert "publisher.cli subqueue-changes" in run_step["run"]
    assert "--state-dir ../state_branch" in run_step["run"]
    assert "--dry-run" in run_step["run"]
    assert "--force" in run_step["run"]
    assert "--reference-version" in run_step["run"]
    assert "TELEGRAM_BOT_TOKEN" in run_step["env"]
    assert "FACEBOOK_PAGE_ACCESS_TOKEN" in run_step["env"]

    commit_state = by_name["Commit state branch"]
    assert "always()" in commit_state["if"]
    assert commit_state["working-directory"] == "state_branch"
    assert "subqueue-changes-state.json" in commit_state["run"]
    assert "subqueue-changes-report.json" in commit_state["run"]
    assert "git push origin state" in commit_state["run"]
    assert all("upload-artifact" not in str(step.get("uses", "")) for step in steps)
    assert all("feed" not in str(step.get("path", "")) for step in steps)
