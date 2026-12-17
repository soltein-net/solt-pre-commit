# -*- coding: utf-8 -*-
# Copyright 2026 Soltein SA. de CV.
# License LGPL-3 or later (http://www.gnu.org/licenses/lgpl.html)

"""A download cut halfway does not cost the shard its tests.

Real incident: on two nightly runs of solt-suite one index page arrived incomplete, pip gave up
at once and the shard ended in two minutes without running a test.

Runs the install step's own script, as written in the workflow, with a fake ``pip``."""

import os
import subprocess
from pathlib import Path

import yaml

_COVERAGE = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "solt-coverage.yml"

_FAKE_PIP = """#!/bin/bash
echo "$*" >> "$PIP_CALLS"
if [[ "$*" == *"$PIP_FAILS_ON"* ]] && [ "$(grep -cF -- "$PIP_FAILS_ON" "$PIP_CALLS")" -le "$PIP_FAILURES" ]; then
  echo "ERROR: Connection broken: IncompleteRead" >&2
  exit 1
fi
"""


def _install(tmp_path, failures):
    """Run the step with the Odoo requirements failing ``failures`` times; return (exit code, pip calls)."""
    workflow = yaml.safe_load(_COVERAGE.read_text())
    step = next(
        step
        for job in workflow["jobs"].values()
        for step in job.get("steps") or []
        if step.get("name") == "Install Odoo + coverage"
    )
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    for name, content in (("pip", _FAKE_PIP), ("sleep", "#!/bin/bash\n")):
        (fake_bin / name).write_text(content)
        (fake_bin / name).chmod(0o755)
    calls = tmp_path / "pip-calls"
    env = dict(
        os.environ,
        PATH="%s:%s" % (fake_bin, os.environ["PATH"]),
        PIP_CALLS=str(calls),
        PIP_FAILS_ON="odoo/requirements.txt",
        PIP_FAILURES=str(failures),
        SIBLING_REPOS="",
        SOLT_PRE_COMMIT_VERSION="v0",
    )
    result = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=tmp_path, env=env, capture_output=True, text=True)
    return result.returncode, calls.read_text().splitlines()


def test_a_cut_download_is_retried_and_the_install_goes_on(tmp_path):
    code, calls = _install(tmp_path, failures=2)
    assert code == 0
    assert calls.count("install -r odoo/requirements.txt") == 3
    assert "install coverage" in calls


def test_an_install_that_keeps_failing_stops_the_step(tmp_path):
    code, calls = _install(tmp_path, failures=3)
    assert code != 0
    assert calls.count("install -r odoo/requirements.txt") == 3
    assert "install coverage" not in calls
