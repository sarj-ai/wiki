from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from importlib.metadata import version
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Annotated, ClassVar

from pydantic import ConfigDict, RootModel
from sarj_iac_lint.__main__ import main as iac_main
from sarj_iac_lint.rules import REGISTRY as IAC_RULES
from sarj_python_lint.__main__ import main as python_main
from sarj_python_lint.rules import REGISTRY as PYTHON_RULES
from sarj_sql_lint.__main__ import main as sql_main
from sarj_sql_lint.rules import REGISTRY as SQL_RULES
import typer


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence


_BASELINE = Path(__file__).resolve().parents[2] / "python-standards-baseline.json"
_BASELINE_LINTER = _BASELINE.with_name("python-standards-baseline-linter.txt")
CLI = typer.Typer(add_completion=False, pretty_exceptions_enable=False)
_IGNORED_DIRS = frozenset(
    {
        ".git",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        "dist",
        "node_modules",
        "vendor",
    }
)


class _Counts(RootModel[Mapping[str, Mapping[str, int]]]):
    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True, strict=True)


@dataclass
class _GroupedPaths:
    python: list[str] = field(default_factory=list)
    sql: list[str] = field(default_factory=list)
    iac: list[str] = field(default_factory=list)


def main(paths: list[str]) -> int:
    grouped = group_paths(paths)
    statuses = [
        _run_python(grouped.python),
        _run_sql(grouped.sql),
        _run_iac(grouped.iac),
    ]
    return max(statuses)


def verify_python_baseline(paths: list[str]) -> int:
    with TemporaryDirectory(prefix="wiki-python-baseline-") as directory:
        generated = Path(directory) / "baseline.json"
        status = write_python_findings(paths, generated)
        if status:
            return status
        committed_data = _Counts.model_validate_json(_BASELINE.read_bytes()).root
        generated_data = _Counts.model_validate_json(generated.read_bytes()).root
    if committed_data == generated_data:
        return 0
    if _baseline_linter_changed():
        return _report_findings_above(committed_data, generated_data)
    sys.stderr.write(
        "python-standards-baseline.json is stale or inflated. "
        "Regenerate it from current diagnostics and only shrink existing allowances.\n"
    )
    return 1


def write_python_findings(paths: Sequence[str], destination: Path) -> int:
    return python_main(
        [
            "check",
            *_rule_arguments(PYTHON_RULES),
            "--update-baseline",
            str(destination),
            "--jobs",
            os.environ.get("WIKI_PYTHON_BASELINE_JOBS", "1"),  # ruff: ignore[banned-api] -- standalone CLI forwards the native analysis budget.
            *group_paths(paths).python,
        ]
    )


def _baseline_linter_changed() -> bool:
    return _BASELINE_LINTER.is_file() and _BASELINE_LINTER.read_text(
        encoding="utf-8"
    ).strip() != version("sarj-python-lint")


def _report_findings_above(
    allowed: Mapping[str, Mapping[str, int]], found: Mapping[str, Mapping[str, int]]
) -> int:
    above = [
        f"{filename}/{rule}: {allowed.get(filename, {}).get(rule, 0)} -> {count}"
        for filename, rules in sorted(found.items())
        for rule, count in sorted(rules.items())
        if count > allowed.get(filename, {}).get(rule, 0)
    ]
    if not above:
        return 0
    sys.stderr.write(
        "The installed linter finds more than python-standards-baseline.json allows. "
        "Fix the findings:\n" + "\n".join(above) + "\n"
    )
    return 1


def update_python_baseline(paths: Sequence[str]) -> int:
    status = python_main(
        [
            "check",
            *_rule_arguments(PYTHON_RULES),
            "--update-baseline",
            str(_BASELINE),
            *group_paths(paths).python,
        ]
    )
    if status == 0:
        _BASELINE_LINTER.write_text(version("sarj-python-lint") + "\n", encoding="utf-8")
    return status


def _run_python(paths: list[str]) -> int:
    if not paths:
        return 0
    return python_main(
        [
            "check",
            *_rule_arguments(PYTHON_RULES),
            "--baseline",
            str(_BASELINE),
            *paths,
        ]
    )


def _run_sql(paths: list[str]) -> int:
    if not paths:
        return 0
    return sql_main(["check", *_rule_arguments(SQL_RULES), *paths])


def _run_iac(paths: list[str]) -> int:
    if not paths:
        return 0
    return iac_main(["check", *_rule_arguments(IAC_RULES), *paths])


def _rule_arguments(registry: Iterable[str]) -> list[str]:
    return [part for rule in sorted(registry) for part in ("--rule", rule)]


def group_paths(paths: Sequence[str]) -> _GroupedPaths:
    grouped = _GroupedPaths()
    for raw_path in paths:
        path = Path(raw_path)
        is_directory = path.is_dir()
        candidates = _source_files(path) if is_directory else (path,)
        for candidate in candidates:
            if candidate.is_symlink():
                msg = f"refusing symlink input: {candidate}"
                raise ValueError(msg)
            if not candidate.is_file():
                continue
            suffix = candidate.suffix.lower()
            rendered = str(candidate) if is_directory else raw_path
            if suffix == ".py":
                grouped.python.append(rendered)
            elif suffix == ".sql":
                grouped.sql.append(rendered)
            elif suffix in {".hcl", ".tf", ".tfvars", ".yaml", ".yml"}:
                grouped.iac.append(rendered)
    return grouped


def _source_files(root: Path) -> Iterator[Path]:
    for directory, subdirectories, filenames in root.walk():
        subdirectories[:] = sorted(name for name in subdirectories if name not in _IGNORED_DIRS)
        for name in sorted(filenames):
            if name not in _IGNORED_DIRS:
                yield directory / name


@CLI.command()
def _check_command(
    paths: Annotated[list[str] | None, typer.Argument()] = None,
    *,
    update_baseline: Annotated[bool, typer.Option("--update-python-baseline")] = False,
    verify_baseline: Annotated[bool, typer.Option("--verify-python-baseline")] = False,
    findings_path: Annotated[Path | None, typer.Option("--write-python-findings")] = None,
) -> None:
    if [update_baseline, verify_baseline, findings_path is not None].count(True) > 1:
        message = "Choose one Python baseline operation."
        raise typer.BadParameter(message)
    arguments = paths or ["."]
    if update_baseline:
        raise SystemExit(update_python_baseline(arguments))
    if verify_baseline:
        raise SystemExit(verify_python_baseline(arguments))
    if findings_path is not None:
        raise SystemExit(write_python_findings(arguments, findings_path))
    raise SystemExit(main(arguments))


if __name__ == "__main__":
    CLI()
