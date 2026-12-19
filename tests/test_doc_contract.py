"""Documentation contract self-check (REQ-DOC-002, REQ-DOC-006).

Traceability: REQ-DOC-002, REQ-DOC-006
"""

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_documentation_contract_passes_on_the_repository() -> None:
    result = subprocess.run(
        [sys.executable, str(REPO / "tools" / "doc_contract.py")],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
