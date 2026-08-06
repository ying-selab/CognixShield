#!/usr/bin/env bash
# Start a Qdrant container on the standard ports, persisting data inside
# SAVANT/qdrant_storage/ regardless of the directory this script is invoked
# from. Pass `--detach` to run in the background.
set -euo pipefail

SAVANT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STORAGE_DIR="${SAVANT_DIR}/qdrant_storage"
CONTAINER_NAME="savant-qdrant"
mkdir -p "$STORAGE_DIR"

DOCKER_FLAGS=()
if [ "${1:-}" = "--detach" ] || [ "${1:-}" = "-d" ]; then
    DOCKER_FLAGS+=(--detach)
    shift || true
fi

# Best-effort cleanup of any prior container with the same name.
docker rm -f "$CONTAINER_NAME" >/dev/null 2>&1 || true

exec docker run --rm "${DOCKER_FLAGS[@]}" \
    --name "$CONTAINER_NAME" \
    -p 6333:6333 -p 6334:6334 \
    --security-opt seccomp=unconfined \
    -v "${STORAGE_DIR}:/qdrant/storage:z" \
    qdrant/qdrant
