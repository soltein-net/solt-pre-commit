# -*- coding: utf-8 -*-
# Copyright 2026 Soltein SA. de CV.
# License LGPL-3 or later (http://www.gnu.org/licenses/lgpl.html)

"""Regression test for solt-coverage.yml's shard split: the Coverage legs divide the
modules between them, each module tested by exactly one leg.

Real incident: for scope='changed' Plan sizes the matrix from the changed-module count,
but each leg read SHARDS from inputs.shards ('1' for every caller), so every leg kept the
whole module list - solt-suite PRs touching 16+ modules ran the same suite on 2-4 legs
until the 90-minute timeout cancelled them all.

Runs the workflow's own Plan script and narrowing block, as written in the file, with the
leg's SHARDS expression resolved the way GitHub Actions resolves it."""

import json
import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

_WORKFLOW_PATH = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "solt-coverage.yml"
_NARROWING_START = 'if [ "$SHARDS" -gt 1 ]; then'


def _load_workflow():
    return yaml.safe_load(_WORKFLOW_PATH.read_text())


_SELF_HOSTED = '["self-hosted","linux","x64","soltein"]'


def _plan_outputs(workflow, scope, shards_input, matched_count, tmp_path, **overrides):
    """Plan's own script run with the env the workflow gives it; returns its GITHUB_OUTPUT lines as a dict."""
    plan_step = next(step for step in workflow["jobs"]["Plan"]["steps"] if step.get("id") == "plan")
    output_path = tmp_path / "plan_output"
    output_path.write_text("")
    env = dict(
        os.environ,
        SCOPE=scope,
        SHARDS=shards_input,
        MATCHED_COUNT=str(matched_count),
        RUNS_ON='"ubuntu-latest"',
        RUNS_ON_OVERFLOW='"ubuntu-latest"',
        RUNNER_ENV="github-hosted",
        RESERVATION_ID="1-1",
        SHOULD_SKIP="false",
        GITHUB_OUTPUT=str(output_path),
        GITHUB_STEP_SUMMARY=str(tmp_path / "summary"),
    )
    env.update(overrides)
    assert set(plan_step["env"]) <= set(env), (
        f"Plan reads env this test does not set: {set(plan_step['env']) - set(env)}"
    )
    subprocess.run(["bash", "-c", plan_step["run"]], env=env, check=True)
    return dict(line.split("=", 1) for line in output_path.read_text().splitlines())


def _plan_legs(workflow, scope, shards_input, matched_count, tmp_path):
    """The matrix legs Plan's own script lays out."""
    return json.loads(_plan_outputs(workflow, scope, shards_input, matched_count, tmp_path)["shard-list"])


def _fake_capacity(tmp_path, answer):
    """A solt-ci-capacity on PATH that grants ``answer`` runners and logs what it was asked."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "solt-ci-capacity"
    script.write_text(f'#!/bin/sh\necho "$@" >> "{tmp_path / "asked"}"\necho {answer}\n')
    script.chmod(0o755)
    return f"{bin_dir}{os.pathsep}{os.environ['PATH']}"


def _narrowing_block(test_step):
    """The block of the test step that keeps this leg's share of MODULES_CSV."""
    script_lines = test_step["run"].splitlines()
    start = script_lines.index(_NARROWING_START)
    end = next(index for index in range(start, len(script_lines)) if script_lines[index] == "fi")
    return "\n".join(script_lines[start : end + 1])


def _resolve_shards(expression, legs, shards_input):
    """What GitHub Actions puts in the leg's SHARDS for the expressions this step may use."""
    resolved = {"${{ strategy.job-total }}": str(len(legs)), "${{ inputs.shards }}": shards_input}
    assert expression in resolved, f"unexpected SHARDS expression in the test step: {expression}"
    return resolved[expression]


class TestCoverageShardSplit:
    @pytest.mark.parametrize("module_count", [3, 18, 51])
    def test_changed_modules_are_split_between_the_legs(self, module_count, tmp_path):
        workflow = _load_workflow()
        test_step = next(step for step in workflow["jobs"]["Coverage"]["steps"] if step.get("id") == "test")
        modules = [f"solt_module_{index:02d}" for index in range(module_count)]
        legs = _plan_legs(workflow, "changed", "1", module_count, tmp_path)
        tested = []
        for leg in legs:
            env = dict(
                os.environ,
                MODULES_CSV=",".join(modules),
                SHARD_INDEX=str(leg),
                SHARDS=_resolve_shards(test_step["env"]["SHARDS"], legs, "1"),
            )
            script = _narrowing_block(test_step) + '\necho "$MODULES_CSV"'
            leg_run = subprocess.run(["bash", "-c", script], env=env, check=True, capture_output=True, text=True)
            tested += leg_run.stdout.strip().splitlines()[-1].split(",")
        assert len(tested) == module_count, f"{len(tested)} module runs on {len(legs)} legs for {module_count} modules"
        assert sorted(tested) == modules


class TestSelfHostedOverflow:
    """Plan sends to runs-on only the shards the self-hosted machine has a free runner for; the rest go to
    runs-on-overflow so they start at once instead of queueing."""

    def test_shards_without_a_free_runner_go_to_the_overflow(self, tmp_path):
        outputs = _plan_outputs(
            _load_workflow(),
            "changed",
            "1",
            40,
            tmp_path,
            RUNS_ON=_SELF_HOSTED,
            RUNNER_ENV="self-hosted",
            PATH=_fake_capacity(tmp_path, 1),
        )
        assert json.loads(outputs["shard-runs-on"]) == [json.loads(_SELF_HOSTED), "ubuntu-latest", "ubuntu-latest"]
        assert (tmp_path / "asked").read_text().split() == ["reserve", "3", "1-1"]
        assert "1 on runs-on, 2 on runs-on-overflow" in (tmp_path / "summary").read_text()

    @pytest.mark.parametrize(
        "overrides",
        [
            pytest.param({"RUNNER_ENV": "github-hosted"}, id="plan-on-github"),
            pytest.param({"RUNS_ON": '"ubuntu-latest"'}, id="runs-on-github"),
            pytest.param({"SHOULD_SKIP": "true"}, id="nothing-to-test"),
        ],
    )
    def test_capacity_is_not_asked_when_it_does_not_apply(self, overrides, tmp_path):
        env = {"RUNS_ON": _SELF_HOSTED, "RUNNER_ENV": "self-hosted", "PATH": _fake_capacity(tmp_path, 0)}
        env.update(overrides)
        outputs = _plan_outputs(_load_workflow(), "changed", "1", 40, tmp_path, **env)
        assert json.loads(outputs["shard-runs-on"]) == [json.loads(env["RUNS_ON"])] * 3
        assert not (tmp_path / "asked").exists()

    def test_without_the_capacity_script_every_shard_stays_on_runs_on(self, tmp_path):
        outputs = _plan_outputs(
            _load_workflow(),
            "changed",
            "1",
            40,
            tmp_path,
            RUNS_ON=_SELF_HOSTED,
            RUNNER_ENV="self-hosted",
        )
        assert json.loads(outputs["shard-runs-on"]) == [json.loads(_SELF_HOSTED)] * 3

    @pytest.mark.parametrize("answer", ["", "oops"])
    def test_a_broken_answer_keeps_every_shard_on_runs_on(self, answer, tmp_path):
        outputs = _plan_outputs(
            _load_workflow(),
            "changed",
            "1",
            40,
            tmp_path,
            RUNS_ON=_SELF_HOSTED,
            RUNNER_ENV="self-hosted",
            PATH=_fake_capacity(tmp_path, answer),
        )
        assert json.loads(outputs["shard-runs-on"]) == [json.loads(_SELF_HOSTED)] * 3


def test_inline_python_holds_no_backtick():
    """Real incident: a comment inside a double-quoted ``python3 -c "..."`` quoted ``solt-test-module --all``
    in backticks, which bash ran as a command substitution. With ``exclude_modules`` set it prints two lines,
    the second landed in the script as code, and Detect and Coverage died with a SyntaxError."""
    lines = _WORKFLOW_PATH.read_text().splitlines()
    blocks, current = [], None
    for number, line in enumerate(lines, 1):
        if current is None and line.rstrip().endswith('python3 -c "'):
            current = []
        elif current is not None and line.lstrip().startswith('"'):
            blocks.append(current)
            current = None
        elif current is not None:
            current.append((number, line))
    assert len(blocks) >= 4, "the workflow no longer has the inline python this test guards"
    assert [number for block in blocks for number, line in block if "`" in line] == []
