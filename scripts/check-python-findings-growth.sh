#!/usr/bin/env bash
set -euo pipefail

base_sha=$1
root=$(git rev-parse --show-toplevel)
cd "${root}"

python=(uv run --project "${root}/backend" --locked python)
recorded=$(<python-standards-baseline-linter.txt)
installed=$("${python[@]}" -c 'from importlib.metadata import version; print(version("sarj-python-lint"))')
if [[ "${recorded}" == "${installed}" ]]; then
  exit 0
fi

temp_dir=$(mktemp -d)
trap 'rm -rf "${temp_dir}"' EXIT
mkdir "${temp_dir}/base" "${temp_dir}/head"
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
