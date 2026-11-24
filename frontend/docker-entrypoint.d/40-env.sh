#!/bin/sh
set -eu

escape_js() {
  printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'
}

CARTO_API_KEY_ESCAPED="$(escape_js "${VITE_CARTO_API_KEY:-}")"

sed \
  -e "s|__VITE_CARTO_API_KEY__|${CARTO_API_KEY_ESCAPED}|g" \
  /usr/share/nginx/html/env.js.template \
  > /usr/share/nginx/html/env.js
