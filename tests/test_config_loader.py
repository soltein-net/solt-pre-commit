# -*- coding: utf-8 -*-
# Copyright 2026 Soltein SA. de CV.
# License LGPL-3 or later (http://www.gnu.org/licenses/lgpl.html)

"""Tests for config_loader.py: version detection, base-branch auto-detection
(including the version-branch convention this suite actually uses), and
SoltConfig defaults."""

import pathlib
import subprocess
from unittest import mock

import pytest

from solt_pre_commit.config_loader import (
    ChangedFilesDetector,
    OdooVersionDetector,
    SoltConfig,
)


class TestNormalizeVersion:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("17.0", "17.0"),
            ("17", "17.0"),
            ("v19.0", "19.0"),
            ("V18.0", "18.0"),
            (" 17.0 ", "17.0"),
        ],
    )
    def test_normal_strings(self, raw, expected):
        assert OdooVersionDetector.normalize_version(raw) == expected

    def test_bare_float_from_unquoted_yaml(self):
        # odoo_version: 17.0 in YAML without quotes parses as a Python float,
        # not a string - this used to crash on .lower(). (CHANGELOG 1.1.0 fix)
        assert OdooVersionDetector.normalize_version(17.0) == "17.0"

    def test_future_version_accepted(self):
        assert OdooVersionDetector.normalize_version("22.0") == "22.0"

    def test_unsupported_below_minimum_falls_back_to_default(self):
        assert OdooVersionDetector.normalize_version("9.0") == "17.0"

    def test_garbage_falls_back_to_default(self):
        assert OdooVersionDetector.normalize_version("not-a-version") == "17.0"


class TestFeatureDeprecation:
    def test_deprecated_in_declared_version(self):
        assert OdooVersionDetector.is_feature_deprecated("active_id_context", "17.0") is True

    def test_not_deprecated_before_declared_version(self):
        assert OdooVersionDetector.is_feature_deprecated("active_id_context", "16.0") is False

    def test_unknown_feature_is_never_deprecated(self):
        assert OdooVersionDetector.is_feature_deprecated("not_a_real_feature", "19.0") is False


class TestDetectVersionFromManifest:
    def test_detects_from_manifest_in_current_dir(self, tmp_path):
        manifest = tmp_path / "__manifest__.py"
        manifest.write_text("{'name': 'x', 'version': '17.0.1.0.0'}")
        detector = OdooVersionDetector(tmp_path)
        assert detector.detect_version() == "17.0"

    def test_detects_from_manifest_in_subdirectory(self, tmp_path):
        module_dir = tmp_path / "my_module"
        module_dir.mkdir()
        (module_dir / "__manifest__.py").write_text("{'name': 'x', 'version': '19.0.1.0.0'}")
        detector = OdooVersionDetector(tmp_path)
        assert detector.detect_version() == "19.0"

    def test_falls_back_to_default_when_no_manifest(self, tmp_path):
        detector = OdooVersionDetector(tmp_path)
        assert detector.detect_version() == "17.0"

    def test_an_unreadable_directory_does_not_abort_the_walk(self, tmp_path, monkeypatch):
        """The walk up the tree reaches the filesystem root, and globbing it on
        macOS stats APFS firmlinks such as /.resolve, which fail with EINVAL. That
        used to escape as OSError and abort the hook instead of falling back."""
        module_dir = tmp_path / "my_module"
        module_dir.mkdir()
        (module_dir / "__manifest__.py").write_text("{'name': 'x', 'version': '18.0.1.0.0'}")

        real_glob = pathlib.Path.glob

        def refusing_glob(self, pattern):
            if self == tmp_path:
                raise OSError(22, "Invalid argument")
            return real_glob(self, pattern)

        monkeypatch.setattr(pathlib.Path, "glob", refusing_glob)
        assert OdooVersionDetector(tmp_path).detect_version() == "17.0"

    def test_the_glob_helper_swallows_only_os_errors(self, tmp_path):
        (tmp_path / "mod").mkdir()
        (tmp_path / "mod" / "__manifest__.py").write_text("{}")
        found = OdooVersionDetector._glob_manifests(tmp_path, "__manifest__.py")
        assert [p.name for p in found] == ["__manifest__.py"]
        assert OdooVersionDetector._glob_manifests(pathlib.Path("/"), "__manifest__.py") == []

    def test_caches_detected_version(self, tmp_path):
        manifest = tmp_path / "__manifest__.py"
        manifest.write_text("{'name': 'x', 'version': '18.0.1.0.0'}")
        detector = OdooVersionDetector(tmp_path)
        assert detector.detect_version() == "18.0"
        manifest.unlink()
        # Still cached, doesn't re-scan the (now-empty) directory.
        assert detector.detect_version() == "18.0"


class TestVersionBranchFromCurrentBranch:
    def _run(self, current_branch, verify_side_effect):
        def fake_run(cmd, **kwargs):
            if cmd[:3] == ["git", "rev-parse", "--abbrev-ref"]:
                return mock.Mock(stdout=current_branch, returncode=0)
            if cmd[:3] == ["git", "rev-parse", "--verify"]:
                if verify_side_effect:
                    raise verify_side_effect
                return mock.Mock(returncode=0)
            raise AssertionError(f"unexpected command: {cmd}")

        with mock.patch("subprocess.run", side_effect=fake_run):
            return ChangedFilesDetector._version_branch_from_current_branch()

    def test_version_embedded_and_branch_exists(self):
        assert self._run("feature/17.0-add-invoice\n", None) == "origin/17.0"

    def test_version_embedded_but_remote_branch_missing(self):
        assert self._run("feature/17.0-add-invoice\n", subprocess.CalledProcessError(1, "git")) is None

    def test_no_version_in_branch_name(self):
        assert self._run("my-random-branch\n", None) is None

    def test_git_command_unavailable(self):
        with mock.patch("subprocess.run", side_effect=FileNotFoundError):
            assert ChangedFilesDetector._version_branch_from_current_branch() is None


class TestDetectBaseBranch:
    def test_solt_base_branch_env_wins_first(self, monkeypatch):
        monkeypatch.setenv("SOLT_BASE_BRANCH", "17.0")
        monkeypatch.delenv("GITHUB_BASE_REF", raising=False)
        detector = ChangedFilesDetector.__new__(ChangedFilesDetector)
        assert detector._detect_base_branch() == "origin/17.0"

    def test_solt_base_branch_env_already_prefixed(self, monkeypatch):
        monkeypatch.setenv("SOLT_BASE_BRANCH", "origin/19.0")
        monkeypatch.delenv("GITHUB_BASE_REF", raising=False)
        detector = ChangedFilesDetector.__new__(ChangedFilesDetector)
        assert detector._detect_base_branch() == "origin/19.0"

    def test_github_base_ref_used_when_no_solt_override(self, monkeypatch):
        monkeypatch.delenv("SOLT_BASE_BRANCH", raising=False)
        monkeypatch.setenv("GITHUB_BASE_REF", "19.0")
        detector = ChangedFilesDetector.__new__(ChangedFilesDetector)
        assert detector._detect_base_branch() == "origin/19.0"

    def test_version_branch_in_current_branch_name_wins_over_main_fallback(self, monkeypatch):
        monkeypatch.delenv("SOLT_BASE_BRANCH", raising=False)
        monkeypatch.delenv("GITHUB_BASE_REF", raising=False)
        detector = ChangedFilesDetector.__new__(ChangedFilesDetector)
        with mock.patch.object(
            ChangedFilesDetector, "_version_branch_from_current_branch", return_value="origin/17.0"
        ):
            assert detector._detect_base_branch() == "origin/17.0"

    def test_falls_back_to_main_master_develop(self, monkeypatch):
        monkeypatch.delenv("SOLT_BASE_BRANCH", raising=False)
        monkeypatch.delenv("GITHUB_BASE_REF", raising=False)
        detector = ChangedFilesDetector.__new__(ChangedFilesDetector)
        with mock.patch.object(ChangedFilesDetector, "_version_branch_from_current_branch", return_value=None):

            def fake_run(cmd, **kwargs):
                if cmd[-1] == "origin/main":
                    return mock.Mock(returncode=0)
                raise subprocess.CalledProcessError(1, cmd)

            with mock.patch("subprocess.run", side_effect=fake_run):
                assert detector._detect_base_branch() == "origin/main"

    def test_ultimate_fallback_is_head_tilde_1(self, monkeypatch):
        monkeypatch.delenv("SOLT_BASE_BRANCH", raising=False)
        monkeypatch.delenv("GITHUB_BASE_REF", raising=False)
        detector = ChangedFilesDetector.__new__(ChangedFilesDetector)
        with mock.patch.object(ChangedFilesDetector, "_version_branch_from_current_branch", return_value=None):
            with mock.patch("subprocess.run", side_effect=subprocess.CalledProcessError(1, "git")):
                assert detector._detect_base_branch() == "HEAD~1"


class TestIsPathExcluded:
    # fnmatch has no globstar semantics: "**" behaves like a single "*", which
    # still requires the pattern's literal "/" before "tests" to be present in
    # the string. Every module's own tests/ dir sits at the module root, so the
    # path handed to is_path_excluded (relative to the addon path) is exactly
    # "tests/test_foo.py" - no leading segment for "**/tests/**" to match against.
    def test_excludes_tests_dir_at_the_module_root(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        config = SoltConfig()
        assert config.is_path_excluded("tests/test_foo.py") is True

    def test_excludes_tests_dir_nested_under_a_package(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        config = SoltConfig()
        assert config.is_path_excluded("llm_assistant/tests/test_foo.py") is True

    def test_excludes_migrations_dir_at_the_module_root(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        config = SoltConfig()
        assert config.is_path_excluded("migrations/1.0/pre-migration.py") is True

    def test_does_not_exclude_an_unrelated_root_level_file(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        config = SoltConfig()
        assert config.is_path_excluded("models/res_partner.py") is False


class TestSoltConfigDefaults:
    def test_defaults_with_no_config_file(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        config = SoltConfig()
        assert config.validation_scope == "changed"
        assert config.test_odoo_bin == "odoo/odoo-bin"
        assert config.test_odoo_conf is None
        assert config.test_require_open_pr is True
        assert config.test_harness_script is None
        assert config.disabled_checks == set()

    def test_test_require_open_pr_overridable_to_false(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / ".solt-hooks.yaml").write_text("test_require_open_pr: false\n")
        config = SoltConfig()
        assert config.test_require_open_pr is False

    def test_db_settings_fall_back_to_env_vars(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("DB_HOST", "postgres")
        monkeypatch.setenv("DB_PORT", "5433")
        config = SoltConfig()
        assert config.test_db_host == "postgres"
        assert config.test_db_port == "5433"

    def test_explicit_config_value_wins_over_env_var(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("DB_HOST", "postgres")
        (tmp_path / ".solt-hooks.yaml").write_text("test_db_host: localhost\n")
        config = SoltConfig()
        assert config.test_db_host == "localhost"


def _git(cwd, *args):
    """Run git in `cwd` with a fixed identity and return its stdout."""
    return subprocess.run(
        ["git", "-c", "user.name=ci", "-c", "user.email=ci@example.com", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def _commit(repo, relative_path, text, message):
    """Write `text` to `relative_path` in `repo` and commit it; return the commit."""
    path = repo / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    _git(repo, "add", relative_path)
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


class TestCiChangedFiles:
    """The files of a pull request as CI sees them: GitHub's merge commit, checked out at depth 1."""

    def _pull_request_checkout(self, tmp_path):
        """An upstream where `main` moved on after GitHub built the PR's merge commit, and the
        depth-1 checkout of that merge commit actions/checkout makes; returns the checkout."""
        upstream = tmp_path / "upstream"
        upstream.mkdir()
        _git(upstream, "init", "-q", "-b", "main")
        _git(upstream, "config", "uploadpack.allowAnySHA1InWant", "true")
        _commit(upstream, "module_base/models.py", "base\n", "base")
        _commit(upstream, "module_other/models.py", "other\n", "another module")
        _git(upstream, "checkout", "-q", "-b", "feature")
        _commit(upstream, "module_pr/models.py", "pr\n", "the pull request")
        _git(upstream, "checkout", "-q", "main")
        _git(upstream, "checkout", "-q", "-b", "merge-ref")
        _git(upstream, "merge", "-q", "--no-ff", "-m", "Merge feature into main", "feature")
        _git(upstream, "update-ref", "refs/pull/1/merge", "HEAD")
        _git(upstream, "checkout", "-q", "main")
        _commit(upstream, "module_other/models.py", "merged meanwhile\n", "another PR merged into main")
        merge_commit = _git(upstream, "rev-parse", "refs/pull/1/merge")

        checkout = tmp_path / "checkout"
        checkout.mkdir()
        _git(checkout, "init", "-q")
        _git(checkout, "remote", "add", "origin", upstream.as_uri())
        _git(checkout, "fetch", "-q", "--depth=1", "origin", f"+{merge_commit}:refs/remotes/pull/1/merge")
        _git(checkout, "checkout", "-q", "refs/remotes/pull/1/merge")
        return checkout

    def test_a_pull_request_counts_only_its_own_files_when_the_base_moved_on(self, tmp_path, monkeypatch):
        checkout = self._pull_request_checkout(tmp_path)
        monkeypatch.chdir(checkout)
        monkeypatch.setenv("GITHUB_ACTIONS", "true")
        monkeypatch.setenv("GITHUB_BASE_REF", "main")
        monkeypatch.setenv("GITHUB_REF", "refs/pull/1/merge")
        monkeypatch.delenv("SOLT_BASE_BRANCH", raising=False)

        changed = ChangedFilesDetector().get_changed_files()

        assert changed == {str((checkout / "module_pr" / "models.py").resolve())}


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
