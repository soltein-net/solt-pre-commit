# -*- coding: utf-8 -*-
# Copyright 2026 Soltein SA. de CV.
# License LGPL-3 or later (http://www.gnu.org/licenses/lgpl.html)

"""A re-run is judged by its latest attempt, shard by shard.

Real incident: soltein-net/solt-agency run 52626585697 passed its tests on the second attempt and
Combine still reported the failure of the first. Both attempts had uploaded ``coverage-shard-data-0``,
and actions/download-artifact keeps, of the artifacts sharing a name, the one with the highest id -
ids do not follow upload order, and that time the older artifact had the higher one.

Runs Combine's own steps, as written in the workflow, against shard artifacts named the way the
Coverage legs name them."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

_COVERAGE = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "solt-coverage.yml"


def _steps(job_name):
    return yaml.safe_load(_COVERAGE.read_text())["jobs"][job_name]["steps"]


def _artifact_name(shard, attempt):
    """The name the Coverage leg of ``shard`` gives its data on ``attempt``."""
    step = next(step for step in _steps("Coverage") if step.get("name") == "Upload shard data for Combine")
    name = step["with"]["name"].replace("${{ matrix.shard }}", str(shard))
    name = name.replace("${{ github.run_attempt }}", str(attempt))
    assert "${{" not in name, "unexpected expression in the artifact name: %s" % name
    return name


def _combine(tmp_path, uploads):
    """Run Combine over ``uploads`` ({(shard, attempt): result}); return (exit code, outputs, log)."""
    for (shard, attempt), test_result in uploads.items():
        shard_dir = tmp_path / "shard-artifacts" / _artifact_name(shard, attempt)
        shard_dir.mkdir(parents=True)
        (shard_dir / "modules-tested.txt").write_text("module_%d_attempt_%d" % (shard, attempt))
        (shard_dir / "result.txt").write_text(test_result)
    output = tmp_path / "github_output"
    output.write_text("")
    env = dict(os.environ, GITHUB_OUTPUT=str(output), SKIP_IF_ERRORS="", COVERAGE_RESULT="success")
    script = next(step for step in _steps("Combine") if step.get("id") == "combine")["run"]
    completed = subprocess.run(["bash", "-c", script], cwd=tmp_path, env=env, capture_output=True, text=True)
    outputs = dict(line.split("=", 1) for line in output.read_text().splitlines() if "=" in line)
    return completed.returncode, outputs, completed.stdout


@pytest.mark.parametrize("job_name", ["Coverage", "Combine"])
def test_no_two_attempts_upload_the_same_name(job_name):
    names = [
        step["with"]["name"] for step in _steps(job_name) if step.get("uses", "").startswith("actions/upload-artifact@")
    ]
    assert names
    assert [name for name in names if "${{ github.run_attempt }}" not in name] == []


@pytest.mark.parametrize(
    "uploads, expected_code, expected_modules",
    [
        pytest.param({(0, 1): "1", (0, 2): "0"}, 0, "module_0_attempt_2", id="fails-then-passes"),
        pytest.param({(0, 1): "0", (0, 2): "1"}, 1, "module_0_attempt_2", id="passes-then-fails"),
        pytest.param({(0, 9): "1", (0, 10): "0"}, 0, "module_0_attempt_10", id="tenth-attempt"),
        pytest.param(
            {(0, 1): "0", (1, 1): "1", (1, 2): "0"},
            0,
            "module_0_attempt_1,module_1_attempt_2",
            id="only-the-failed-shard-re-run",
        ),
        pytest.param(
            {(0, 1): "1", (1, 1): "1", (1, 2): "0"},
            1,
            "module_0_attempt_1,module_1_attempt_2",
            id="a-shard-not-re-run-keeps-its-failure",
        ),
    ],
)
def test_each_shard_counts_by_its_latest_attempt(tmp_path, uploads, expected_code, expected_modules):
    code, outputs, log = _combine(tmp_path, uploads)
    assert "modules tested: %s\n" % expected_modules in log
    assert (code, outputs["test_result"]) == (expected_code, str(expected_code))


def test_data_left_by_another_run_is_not_read(tmp_path):
    """A self-hosted runner may keep its workspace: a leftover attempt 3 would win over this run's attempt 1."""
    leftover = tmp_path / "shard-artifacts" / _artifact_name(0, 3)
    leftover.mkdir(parents=True)
    steps = _steps("Combine")
    download = next(
        index for index, step in enumerate(steps) if step.get("uses", "").startswith("actions/download-artifact@")
    )
    for step in steps[:download]:
        if "run" in step:
            subprocess.run(["bash", "-e", "-c", step["run"]], cwd=tmp_path, check=True)
    assert not leftover.exists()
