from dataclasses import dataclass
from importlib.metadata import version
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

import pytest
from typer.testing import CliRunner


ROOT = Path(__file__).parents[2]
GROWTH = runpy.run_path(str(ROOT / "scripts/standards_checks/check_baseline_growth.py"))


@dataclass(frozen=True)
class _StandardsProject:
    script: Path
    source: Path
    baseline: Path


def _run(script: Path, *arguments: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(script), *arguments],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


@pytest.fixture
def standards_project(tmp_path: Path) -> _StandardsProject:
    scripts = tmp_path / "repository/scripts/standards_checks"
    scripts.mkdir(parents=True)
    script = scripts / "check_standards.py"
    script.write_bytes((ROOT / "scripts/standards_checks/check_standards.py").read_bytes())
    source = tmp_path / "repository/source"
    source.mkdir()
    (source / "target.py").write_text(
        "def collect(**kwargs: object) -> dict[str, object]:\n    return kwargs\n"
    )
    baseline = scripts.parents[1] / "python-standards-baseline.json"
    baseline.write_text("{}")
    return _StandardsProject(script=script, source=source, baseline=baseline)


def test_standards_cli_uses_native_engine_and_private_exact_baseline(
    standards_project: _StandardsProject,
) -> None:
    script = standards_project.script
    source = standards_project.source
    baseline = standards_project.baseline
    result = _run(script, "target.py", cwd=source)
    assert result.returncode == 1
    assert "SARJ477" in result.stdout
    assert json.loads(baseline.read_text()) == {}

    result = _run(script, "--update-python-baseline", "target.py", cwd=source)
    assert result.returncode == 0
    recorded = json.loads(baseline.read_text())
    assert recorded["target.py"]["SARJ477"] == 1
    assert _run(script, "--verify-python-baseline", "target.py", cwd=source).returncode == 0
    assert _run(script, cwd=source).returncode == 0

    recorded["removed.py"] = {"SARJ477": 1}
    baseline.write_text(json.dumps(recorded))
    result = _run(script, "--verify-python-baseline", "target.py", cwd=source)
    assert result.returncode == 1
    assert "stale or inflated" in result.stderr


def _record_baseline(project: _StandardsProject, *, count: int, linter: str) -> None:
    project.baseline.write_text(json.dumps({"target.py": {"SARJ477": count}}))
    project.baseline.with_name("python-standards-baseline-linter.txt").write_text(f"{linter}\n")


def test_update_records_the_linter_that_counted(standards_project: _StandardsProject) -> None:
    result = _run(
        standards_project.script,
        "--update-python-baseline",
        "target.py",
        cwd=standards_project.source,
    )

    record = standards_project.baseline.with_name("python-standards-baseline-linter.txt")
    assert result.returncode == 0
    assert record.read_text() == f"{version('sarj-python-lint')}\n"


@pytest.mark.parametrize(
    ("count", "linter", "expected", "reported"),
    [
        pytest.param(2, version("sarj-python-lint"), 1, "stale or inflated", id="same-linter"),
        pytest.param(2, "0.0.1", 0, "", id="new-linter-finds-less"),
        pytest.param(1, "0.0.1", 0, "", id="new-linter-finds-the-same"),
        pytest.param(0, "0.0.1", 1, "target.py/SARJ477: 0 -> 1", id="new-linter-finds-more"),
    ],
)
def test_another_linter_may_find_less_but_never_more(
    standards_project: _StandardsProject, count: int, linter: str, expected: int, reported: str
) -> None:
    _record_baseline(standards_project, count=count, linter=linter)

    result = _run(
        standards_project.script,
        "--verify-python-baseline",
        "target.py",
        cwd=standards_project.source,
    )

    assert result.returncode == expected
    assert reported in result.stderr


_FINDING = "def collect(**kwargs: object) -> dict[str, object]:\n    return kwargs\n"
_CLEAN = "LIMIT = 3\n"


@dataclass(frozen=True)
class _FindingsRepository:
    root: Path
    environment: dict[str, str]

    def git(self, *arguments: str) -> None:
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", *arguments],
            cwd=self.root,
            env=self.environment,
            check=True,
            capture_output=True,
        )

    def record_linter(self, linter: str) -> None:
        (self.root / "python-standards-baseline-linter.txt").write_text(f"{linter}\n")

    def check_against_previous_commit(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(self.root / "scripts/check-python-findings-growth.sh"), "HEAD^1"],
            cwd=self.root,
            env=self.environment,
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )


@pytest.fixture
def findings_repository(tmp_path: Path) -> _FindingsRepository:
    root, tools = tmp_path / "repository", tmp_path / "tools"
    git_binary = shutil.which("git")
    assert git_binary is not None
    for name in ("check-python-findings-growth.sh", "standards_checks/check_standards.py"):
        (root / "scripts" / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / "scripts" / name, root / "scripts" / name)
    shutil.copy(
        ROOT / "scripts/standards_checks/check_baseline_growth.py",
        root / "scripts/standards_checks",
    )
    tools.mkdir()
    uv = tools / "uv"
    uv.write_text(f'#!/bin/sh\nshift 5\nexec "{sys.executable}" "$@"\n')
    uv.chmod(0o755)
    (root / "python-standards-baseline-linter.txt").write_text("0.0.1\n")
    (root / "target.py").write_text(_FINDING)
    (root / "clean.py").write_text(_CLEAN)
    repository = _FindingsRepository(
        root,
        {
            "HOME": str(tmp_path),
            "GIT_CONFIG_NOSYSTEM": "1",
            "PATH": f"{tools}:{Path(git_binary).parent}:/usr/bin:/bin",
        },
    )
    repository.git("init", "-q")
    repository.git("add", ".")
    repository.git("commit", "-qm", "base")
    return repository


@pytest.mark.parametrize(
    ("changes", "expected", "reported"),
    [
        pytest.param({"target.py": _CLEAN}, 0, "", id="fixed"),
        pytest.param({"clean.py": _FINDING}, 1, "clean.py/SARJ477: 0 -> 1", id="new-finding"),
        pytest.param(
            {"target.py": _CLEAN, "clean.py": _FINDING},
            1,
            "clean.py/SARJ477: 0 -> 1",
            id="moved-to-another-file",
        ),
    ],
)
def test_pull_request_is_compared_with_its_base_under_one_linter(
    findings_repository: _FindingsRepository, changes: dict[str, str], expected: int, reported: str
) -> None:
    for name, source in changes.items():
        (findings_repository.root / name).write_text(source)
    findings_repository.git("commit", "-qam", "change")

    result = findings_repository.check_against_previous_commit()

    assert result.returncode == expected, result.stderr
    assert reported in result.stderr


def test_refreshing_the_baseline_does_not_hide_a_new_finding(
    findings_repository: _FindingsRepository,
) -> None:
    (findings_repository.root / "clean.py").write_text(_FINDING)
    findings_repository.record_linter(version("sarj-python-lint"))
    findings_repository.git("commit", "-qam", "refresh")

    result = findings_repository.check_against_previous_commit()

    assert result.returncode == 1
    assert "clean.py/SARJ477: 0 -> 1" in result.stderr


def test_one_linter_on_both_sides_leaves_the_exact_check_in_charge(
    findings_repository: _FindingsRepository,
) -> None:
    findings_repository.record_linter(version("sarj-python-lint"))
    findings_repository.git("commit", "-qam", "refresh")
    (findings_repository.root / "clean.py").write_text(_FINDING)
    findings_repository.git("commit", "-qam", "change")

    result = findings_repository.check_against_previous_commit()

    assert result.returncode == 0
    assert not result.stdout


def test_a_failing_base_scan_fails_the_check(findings_repository: _FindingsRepository) -> None:
    (findings_repository.root / "link.py").symlink_to("clean.py")
    findings_repository.git("add", ".")
    findings_repository.git("commit", "-qm", "symlink")
    (findings_repository.root / "link.py").unlink()
    findings_repository.git("commit", "-qam", "remove")

    result = findings_repository.check_against_previous_commit()

    assert result.returncode != 0
    assert "refusing symlink input" in result.stderr


def test_renamed_file_keeps_its_findings(findings_repository: _FindingsRepository) -> None:
    findings_repository.git("mv", "target.py", "renamed.py")
    findings_repository.git("commit", "-qm", "rename")

    result = findings_repository.check_against_previous_commit()

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        pytest.param(["--help"], 0, id="help"),
        pytest.param(["--unknown"], 2, id="unknown-option"),
        pytest.param(
            ["--verify-python-baseline", "--update-python-baseline"], 2, id="conflicting-modes"
        ),
    ],
)
def test_standards_help_and_invalid_modes_leave_private_baseline_untouched(
    standards_project: _StandardsProject, arguments: list[str], expected: int
) -> None:
    script = standards_project.script
    source = standards_project.source
    baseline = standards_project.baseline
    baseline.write_text("INVALID BASELINE")
    result = _run(script, *arguments, cwd=source)
    assert result.returncode == expected
    assert "SARJ477" not in result.stdout
    assert "Traceback" not in result.stderr
    assert baseline.read_text() == "INVALID BASELINE"


def test_initial_growth_cli_preserves_empty_prefix_and_only_checks_changed_files(
    tmp_path: Path,
) -> None:
    baseline, changed = tmp_path / "baseline.json", tmp_path / "changed"
    baseline.write_text('{"existing.py": {"rule": 1}}')
    changed.write_text("other.py\n")
    arguments = ["--initial", str(baseline), str(changed), ""]

    assert CliRunner().invoke(GROWTH["CLI"], arguments).exit_code == 0
    changed.write_text("existing.py\n")
    result = CliRunner().invoke(GROWTH["CLI"], arguments)

    assert result.exit_code == 1
    assert "cannot exempt files changed" in result.stderr


def test_growth_cli_keeps_per_file_shrink_only_behavior(tmp_path: Path) -> None:
    before, after = tmp_path / "before.json", tmp_path / "after.json"
    before.write_text('{"existing.py": {"rule": 2}}')
    after.write_text('{"existing.py": {"rule": 1}}')

    assert CliRunner().invoke(GROWTH["CLI"], [str(before), str(after)]).exit_code == 0
    after.write_text('{"relocated.py": {"rule": 1}}')
    result = CliRunner().invoke(GROWTH["CLI"], [str(before), str(after)])

    assert result.exit_code == 1
    assert "relocated.py/rule: 0 -> 1" in result.stderr


def _invoke_growth(arguments: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return _run(ROOT / "scripts/standards_checks/check_baseline_growth.py", *arguments, cwd=cwd)


_RENAMED = "R090\0old.py\0moved.py\0"


@pytest.mark.parametrize(
    ("renames", "after", "expected", "reported"),
    [
        pytest.param(
            _RENAMED, {"moved.py": {"rule": 2}, "kept.py": {"rule": 1}}, 0, "", id="rename"
        ),
        pytest.param(
            _RENAMED,
            {"moved.py": {"rule": 3}, "kept.py": {"rule": 1}},
            1,
            "moved.py/rule: 2 -> 3",
            id="rename-plus-finding",
        ),
        pytest.param(
            _RENAMED,
            {"moved.py": {"rule": 2, "other": 1}, "kept.py": {"rule": 1}},
            1,
            "moved.py/other: 0 -> 1",
            id="rename-plus-rule",
        ),
        pytest.param(
            _RENAMED,
            {"moved.py": {"rule": 2}, "kept.py": {"rule": 2}},
            1,
            "kept.py/rule: 1 -> 2",
            id="unmoved-growth",
        ),
        pytest.param(
            _RENAMED,
            {"moved.py": {"rule": 2}, "old.py": {"rule": 1}, "kept.py": {"rule": 1}},
            1,
            "old.py/rule: 0 -> 1",
            id="old-path-reused",
        ),
        pytest.param(
            "R090\0old.py\0kept.py\0",
            {"kept.py": {"rule": 3}},
            1,
            "kept.py/rule: 1 -> 3",
            id="onto-baselined-path",
        ),
        pytest.param(
            "R0x0\0old.py\0moved.py\0",
            {"moved.py": {"rule": 2}, "kept.py": {"rule": 1}},
            1,
            "moved.py/rule: 0 -> 2",
            id="not-a-rename-record",
        ),
        pytest.param(
            "",
            {"moved.py": {"rule": 2}, "kept.py": {"rule": 1}},
            1,
            "moved.py/rule: 0 -> 2",
            id="no-renames",
        ),
    ],
)
def test_growth_cli_carries_counts_across_renames_only(
    tmp_path: Path, renames: str, after: dict[str, dict[str, int]], expected: int, reported: str
) -> None:
    before, current, moves = tmp_path / "before.json", tmp_path / "after.json", tmp_path / "renames"
    before.write_text('{"old.py": {"rule": 2}, "kept.py": {"rule": 1}}')
    current.write_text(json.dumps(after))
    moves.write_text(renames)

    result = _invoke_growth(
        ["--renames", str(moves), "--rename-prefix", "", str(before), str(current)], tmp_path
    )

    assert result.returncode == expected
    assert reported in result.stderr


@pytest.mark.parametrize(("prefix", "expected"), [("frontend/", 0), ("backend/", 1)])
def test_growth_cli_reads_git_renames_under_the_baseline_prefix(
    tmp_path: Path, prefix: str, expected: int
) -> None:
    git_binary = shutil.which("git")
    assert git_binary is not None
    git = [git_binary, "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t"]
    isolated = {"HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1"}
    (tmp_path / "frontend").mkdir()
    (tmp_path / "frontend/old.ts").write_text("".join(f"line {n}\n" for n in range(20)))
    subprocess.run([*git, "init", "-q"], check=True, env=isolated)
    subprocess.run([*git, "add", "."], check=True, env=isolated)
    subprocess.run([*git, "commit", "-qm", "base"], check=True, env=isolated)
    subprocess.run([*git, "mv", "frontend/old.ts", "frontend/new.ts"], check=True, env=isolated)
    diff = [*git, "diff", "--find-renames", "--diff-filter=R", "--name-status", "-z", "HEAD"]
    (tmp_path / "renames").write_bytes(
        subprocess.run(diff, check=True, capture_output=True, env=isolated).stdout
    )
    (tmp_path / "before.json").write_text('{"old.ts": {"rule": 1}}')
    (tmp_path / "after.json").write_text('{"new.ts": {"rule": 1}}')

    result = _invoke_growth(
        [
            *("--renames", str(tmp_path / "renames"), "--rename-prefix", prefix),
            *(str(tmp_path / "before.json"), str(tmp_path / "after.json")),
        ],
        tmp_path,
    )

    assert result.returncode == expected


def test_growth_cli_requires_renames_for_a_rename_prefix(tmp_path: Path) -> None:
    before = tmp_path / "before.json"
    before.write_text('{"old.py": {"rule": 1}}')

    result = _invoke_growth(["--rename-prefix", "", str(before), str(before)], tmp_path)

    assert result.returncode == 2


@pytest.mark.parametrize(
    "count",
    [
        pytest.param(True, id="boolean"),
        pytest.param("1", id="numeric-text"),
        pytest.param(1.5, id="fractional"),
        pytest.param({"count": True}, id="boolean-object"),
        pytest.param({"count": "1"}, id="numeric-text-object"),
    ],
)
def test_growth_cli_rejects_coerced_counts_without_mutating_evidence(
    tmp_path: Path, count: bool | str | float | dict[str, bool | str]
) -> None:
    before, after = tmp_path / "before.json", tmp_path / "after.json"
    before.write_text('{"existing.py": {"rule": 1}}')
    after.write_text(json.dumps({"existing.py": {"rule": count}}))
    evidence = before.read_bytes(), after.read_bytes()

    result = CliRunner().invoke(GROWTH["CLI"], [str(before), str(after)])

    assert result.exit_code == 2
    assert (before.read_bytes(), after.read_bytes()) == evidence


@pytest.mark.parametrize(
    ("version", "rule", "count", "expected"),
    [
        ("1", "new-rule", 1, 1),
        ("2", "new-rule", 1, 0),
        ("2", "configured-rule", 1, 1),
        ("2", "old-rule", 2, 1),
    ],
)
def test_growth_cli_only_adopts_new_rules_at_a_real_bundle_change(
    tmp_path: Path, version: str, rule: str, count: int, expected: int
) -> None:
    before, after = tmp_path / "before.json", tmp_path / "after.json"
    old_pin, new_pin, config = tmp_path / "old.toml", tmp_path / "new.toml", tmp_path / "config"
    before.write_text('{"existing.py": {"old-rule": 1}}')
    after.write_text(json.dumps({"existing.py": {rule: count}}))
    old_pin.write_text('bundle = "1"\n')
    new_pin.write_text(f'bundle = "{version}"\n')
    config.write_text('"old-rule": "error", "configured-rule": "error"')

    result = CliRunner().invoke(
        GROWTH["CLI"],
        [
            "--standards-base",
            str(old_pin),
            "--standards-current",
            str(new_pin),
            "--base-config",
            str(config),
            str(before),
            str(after),
        ],
    )

    assert result.exit_code == expected


@pytest.mark.parametrize(
    "option", ["--standards-base", "--standards-current", "--base-config", "--bootstrap"]
)
def test_growth_cli_rejects_partial_or_retired_modes_before_reading_inputs(option: str) -> None:
    result = CliRunner().invoke(
        GROWTH["CLI"], [option, "missing", "missing-before", "missing-after"]
    )

    assert result.exit_code == 2
    assert not isinstance(result.exception, FileNotFoundError)
