"""Every example must run. Executes each example script as a subprocess with the
embedded sink (no backend required) and asserts a clean exit."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
EXAMPLES = ["simple_llm.py", "rag_app.py", "tool_agent.py", "multi_agent.py",
            "mcp_workflow.py", "enterprise_app.py"]


@pytest.mark.parametrize("name", EXAMPLES)
def test_example_runs(name, tmp_path):
    env = dict(os.environ)
    env.pop("AEGISTRACE_EXTERNAL", None)
    env["AEGISTRACE_EXAMPLES_TMP"] = str(tmp_path)
    proc = subprocess.run([sys.executable, str(REPO / "examples" / name)],
                          cwd=str(REPO), env=env, capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stdout + "\n" + proc.stderr
    assert "==" in proc.stdout  # summary printed
    # privacy invariant: no fixture secret text in the emitted event summary
    assert "do-not-leak-detail" not in proc.stdout
