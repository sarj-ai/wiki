#!/bin/sh
set -eu

# Frontend-only CI jobs keep their existing installer without requiring UV.
# Lefthook is consumed here from the frontend toolchain, outside its Knip scope.
if [ "${CI:-}" = true ] || [ "${CI:-}" = 1 ]; then
  exec npm --prefix frontend exec -- lefthook install
fi

repository_root="$(git rev-parse --show-toplevel)"
cd "$repository_root"
pinned_uv="$(sed -n 's/^uv = "\(.*\)"$/\1/p' .mise.toml)"

if command -v mise >/dev/null 2>&1; then
  exec mise exec "uv@${pinned_uv}" -- uvx --no-config --isolated --python 3.14 --from sarj-standards-bootstrap code-standards maintain hooks install
fi

found_uv_version="$(uvx --version)"
found_uv="$(echo "$found_uv_version" | cut -d ' ' -f 2)"
if [ "$found_uv" != "$pinned_uv" ]; then
  echo "install-hooks: the hooks keep the uvx found now on PATH (uv ${found_uv}), but .mise.toml pins uv ${pinned_uv}." >&2
  echo "install-hooks: install mise, or put uv ${pinned_uv} first on PATH, and retry." >&2
  exit 1
fi
exec uvx --no-config --isolated --python 3.14 --from sarj-standards-bootstrap code-standards maintain hooks install
