#!/usr/bin/env bash
set -euo pipefail

base_sha=$1
root=$(git rev-parse --show-toplevel)
cd "${root}"

python=(uv run --project "${root}/backend" --locked python)
record="python-standards-baseline-linter.txt"
recorded=$(<"${record}")
base_recorded=${recorded}
if git cat-file -e "${base_sha}:${record}" 2>/dev/null; then
  base_recorded=$(git show "${base_sha}:${record}")
fi
installed=$("${python[@]}" -c 'from importlib.metadata import version; print(version("sarj-python-lint"))')
if [[ "${recorded}" == "${installed}" && "${base_recorded}" == "${installed}" ]]; then
  exit 0
fi

temp_dir=$(mktemp -d)
trap 'rm -rf "${temp_dir}"' EXIT
mkdir -p "${temp_dir}/base/.git" "${temp_dir}/head/.git"
git archive "${base_sha}" | tar -x -C "${temp_dir}/base"
git archive HEAD | tar -x -C "${temp_dir}/head"
git diff --find-renames --diff-filter=R --name-status -z "${base_sha}" HEAD >"${temp_dir}/renames"

write_findings() (
  cd "${temp_dir}/${1}"
  "${python[@]}" "${root}/scripts/standards_checks/check_standards.py" \
    --write-python-findings "${temp_dir}/${1}.json" .
)
write_findings base &
base_scan=$!
write_findings head
wait "${base_scan}"

"${python[@]}" scripts/standards_checks/check_baseline_growth.py \
  --renames "${temp_dir}/renames" --rename-prefix "" "${temp_dir}/base.json" "${temp_dir}/head.json"
