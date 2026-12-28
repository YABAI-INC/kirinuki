#!/usr/bin/env bash
# Start Kirinuki at http://localhost:8765 (builds the web page first if it is missing or out of date)
set -e
cd "$(dirname "$0")"
export PATH="$PWD/.node/bin:$PATH"
if [ ! -f web/dist/index.html ] || [ -n "$(find web/src web/index.html -newer web/dist/index.html -print -quit)" ]; then
  (cd web && { [ node_modules -nt package-lock.json ] || npm install --no-audit --no-fund; } && npm run build)
fi
# Settings such as KIRINUKI_SMTP: one NAME=value per line in data/env, the same file the service reads. See docs/HOSTING.md.
while IFS='=' read -r name value || [ -n "$name" ]; do
  if [[ $name =~ ^KIRINUKI_[A-Z_]+$ && -z ${!name+set} ]]; then value=${value%$'\r'}; export "$name=$value"; fi
done < <(cat data/env 2>/dev/null)
exec ./python.sh -m kirinuki serve "$@"
