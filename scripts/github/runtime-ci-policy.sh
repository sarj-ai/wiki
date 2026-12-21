#!/usr/bin/env bash
# Classify a complete NUL-delimited diff; static/security gates stay unconditional.
set -euo pipefail

verified_pr_merge() {
  local pr_head merge_parents tested_merge tested_base tested_head extra_parent
  [[ "${GITHUB_EVENT_NAME:-}" == pull_request ]] || return 1
  pr_head=$(jq -er '.pull_request.head.sha | strings' "${GITHUB_EVENT_PATH:-}") || return 1
  merge_parents=$(git rev-list --parents -n 1 HEAD) || return 1
  read -r tested_merge tested_base tested_head extra_parent <<<"$merge_parents" || return 1
  [[ "$tested_merge" == "${GITHUB_SHA:-}" && "$tested_base" == "$1" &&
    -n "$tested_head" && "$tested_head" == "$2" &&
    "$tested_head" == "$pr_head" && -z "$extra_parent" ]] || return 1
  printf '%s\n' "$tested_merge"
}

if (($# != 0)); then
  if (($# != 3)) || [[ "$1" != --diff ]]; then
    echo 'usage: runtime-ci-policy.sh [--diff BASE_SHA HEAD_SHA]' >&2
    exit 2
  fi
  diff_head=$3
  if [[ "${GITHUB_JOB:-}" == changes ]]; then
    diff_head=$(verified_pr_merge "$2" "$3") || diff_head=
  fi
  # Disable rename detection so both sides of a move select their domains.
  if [[ -n "$2" && -n "$diff_head" ]] &&
    git diff --no-ext-diff --no-textconv --no-renames --name-only -z "$2" "$diff_head" -- >"$RUNNER_TEMP/changed-paths"; then
    exec <"$RUNNER_TEMP/changed-paths"
    exec >>"$GITHUB_OUTPUT"
  else
    echo '::warning::Change detection failed; running full runtime qualification'
    printf 'backend=true\nfrontend=true\n' >>"$GITHUB_OUTPUT"
    exit 0
  fi
fi

backend=false
frontend=false
while IFS= read -r -d '' path; do
  case "$path" in
    backend/app/document_transform/schemas.py)
      backend=true
      frontend=true
      ;;
    backend/app/document_transform/*) backend=true ;;
    backend/app/* | backend/pyproject.toml | backend/uv.lock | backend/uv.toml | backend/.python-version | \
      frontend/openapi.json | frontend/openapi-ts.config.ts | frontend/scripts/patch-generated.ts | frontend/scripts/patch-generated.mjs | frontend/src/lib/generated/*)
      backend=true
      frontend=true
      ;;
    backend/*) backend=true ;;
    frontend/*) frontend=true ;;
    terraform/* | docs/*.md | README.md | LICENSE) ;;
    *)
      # Shared tooling and unknown paths cannot prove either domain irrelevant.
      backend=true
      frontend=true
      break
      ;;
  esac
done
printf 'backend=%s\nfrontend=%s\n' "$backend" "$frontend"
