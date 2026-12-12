#!/bin/bash
# One-time setup for the dashboard browser smoke test. Fetches (never commits):
#   smoke/vendor/{react,react-dom,three} UMD bundles + jsdom in smoke/node_modules.
# The pytest skips the smoke test when any of these are absent.
set -e
cd "$(dirname "$0")"
mkdir -p vendor
fetch() {  # url, output, expected sha384 (same pins as index.html)
  curl -sfL --max-time 90 -o "$2" "$1"
  got="sha384-$(openssl dgst -sha384 -binary "$2" | openssl base64 -A)"
  [ "$got" = "$3" ] || { echo "integrity mismatch for $1: $got" >&2; exit 1; }
}
fetch https://unpkg.com/react@18.3.1/umd/react.production.min.js vendor/react.min.js sha384-DGyLxAyjq0f9SPpVevD6IgztCFlnMF6oW/XQGmfe+IsZ8TqEiDrcHkMLKI6fiB/Z
fetch https://unpkg.com/react-dom@18.3.1/umd/react-dom.production.min.js vendor/react-dom.min.js sha384-gTGxhz21lVGYNMcdJOyq01Edg0jhn/c22nsx0kyqP0TxaV5WVdsSH1fSDUf5YJj1
fetch https://unpkg.com/three@0.149.0/build/three.min.js vendor/three.min.js sha384-RRHfJ6w1mTlKUBMYT/hvnRiOzEB/vyRV3DrQOseb6oYfvaZSfdd0byS4bHps0k2R
npm init -y >/dev/null 2>&1 || true
npm install jsdom@24.1.3
node harness.js
