#!/bin/sh
# Stock curl + portable Python SHA-256, with no Hugging Face SDK/Xet CAS client.
set -eu
if [ "$#" -lt 1 ] || [ "$#" -gt 2 ] || { [ "$#" -eq 2 ] && [ "$2" != "--verify-only" ]; }; then
    echo "Usage: sh scripts/cache_timestral_rehearsal.sh /absolute/path/to/hf-home [--verify-only]" >&2
    exit 2
fi
case "$1" in /*) ;; *) echo "Use an absolute HF_HOME" >&2; exit 2;; esac
revision=73cd6c88ad5ea05c6da29c31bc76a822c89f4cb9
snapshot="$1/hub/models--mistralai--Timestral-5M/snapshots/$revision"
base="https://huggingface.co/mistralai/Timestral-5M/resolve/$revision"

verify_snapshot() {
    "${PYTHON:-python3}" - "$1" <<'PY'
import hashlib
import pathlib
import sys

root = pathlib.Path(sys.argv[1])
for name, expected in {
    "config.json": "b5f27f61513f8fd1a3aa996f3720d3679cb40bce5bcb08eb3dc320ce726e7c2f",
    "model.safetensors": "7ace108c4987e7f2a99a75a445240019d1d31c2117139d1bd05ffdfd25aca738",
}.items():
    try:
        with (root / name).open("rb") as f:
            digest = hashlib.sha256()
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        raise SystemExit(f"Cannot read {name}; cache unchanged") from None
    if digest.hexdigest() != expected:
        raise SystemExit(f"SHA256 mismatch for {name}; cache unchanged")
    print(f"{name}: verified")
PY
}

if [ "${2-}" = "--verify-only" ]; then
    verify_snapshot "$snapshot"
    exit
fi
if [ -f "$snapshot/config.json" ] && [ -f "$snapshot/model.safetensors" ] && verify_snapshot "$snapshot"; then
    echo "Verified pinned Timestral-5M snapshot already cached."
    exit
fi

umask 077
mkdir -p "$snapshot"
tmp=$(mktemp -d "$snapshot/.rehearsal.XXXXXX")
trap 'rm -rf "$tmp"' 0
curl -fsSL --proto '=https' --proto-redir '=https' --max-time 120 "$base/config.json" -o "$tmp/config.json"
curl -fsSL --proto '=https' --proto-redir '=https' --max-time 120 "$base/model.safetensors" -o "$tmp/model.safetensors"
verify_snapshot "$tmp"
mv "$tmp/config.json" "$tmp/model.safetensors" "$snapshot/"
echo "Verified pinned Timestral-5M snapshot ready. Set HF_HOME to the supplied directory."
