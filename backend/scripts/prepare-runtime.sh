#!/bin/sh
# Preserve the shared Alpine runtime setup; QA additionally needs PDF tools.
set -eu

# Editing this file busts the cached upgrade layer. Last bump: sqlite-libs
# 3.54.1-r1 for CVE-2026-119586 (Trivy HIGH).
apk upgrade --no-cache
if [ "${1-}" = qa ]; then
  apk add --no-cache poppler-utils=25.12.0-r1
fi
python -m pip uninstall --yes pip
adduser -D -u 1001 app
