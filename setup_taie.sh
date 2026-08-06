#!/usr/bin/env bash
# Fetch the Tai-e fat-jar and the java-benchmarks submodule it needs to find
# the JDK classpath. Both are placed inside the SAVANT directory so no
# external setup is required:
#
#     SAVANT/Tai-e/tai-e-all.jar
#     SAVANT/Tai-e/java-benchmarks/        (~600 MB after clone)
#
# Re-running this script is safe: existing artefacts are kept unless --force
# is passed.
#
# Usage:
#     ./setup_taie.sh            # download anything missing
#     ./setup_taie.sh --force    # re-download even if files exist
set -euo pipefail

SAVANT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TAIE_DIR="${SAVANT_DIR}/Tai-e"
TAIE_JAR="${TAIE_DIR}/tai-e-all.jar"
JAVA_BENCH_DIR="${TAIE_DIR}/java-benchmarks"

TAIE_VERSION="0.5.2"
TAIE_URL="https://github.com/pascal-lab/Tai-e/releases/download/v${TAIE_VERSION}/tai-e-all-${TAIE_VERSION}.jar"
JAVA_BENCH_URL="https://github.com/pascal-lab/java-benchmarks.git"

FORCE=0
for arg in "$@"; do
    case "$arg" in
        --force|-f) FORCE=1 ;;
        *) echo "Unknown argument: $arg" >&2; exit 2 ;;
    esac
done

mkdir -p "$TAIE_DIR"

# 1) Tai-e fat-jar.
if [ -f "$TAIE_JAR" ] && [ "$FORCE" -eq 0 ]; then
    echo "[setup_taie] tai-e-all.jar already present at $TAIE_JAR (use --force to re-download)"
else
    echo "[setup_taie] downloading Tai-e ${TAIE_VERSION} ..."
    curl -fL --progress-bar -o "$TAIE_JAR" "$TAIE_URL"
fi

# 2) java-benchmarks (JDK classpath provider for Tai-e).
if [ -d "$JAVA_BENCH_DIR" ] && [ "$FORCE" -eq 0 ]; then
    echo "[setup_taie] java-benchmarks already present at $JAVA_BENCH_DIR (use --force to re-clone)"
elif command -v git >/dev/null 2>&1; then
    rm -rf "$JAVA_BENCH_DIR"
    echo "[setup_taie] cloning java-benchmarks (this is ~600 MB; please be patient) ..."
    git clone --depth 1 "$JAVA_BENCH_URL" "$JAVA_BENCH_DIR"
else
    echo "[setup_taie] ERROR: git not found and java-benchmarks missing." >&2
    echo "Either install git or download the repo manually to: $JAVA_BENCH_DIR" >&2
    exit 1
fi

echo "[setup_taie] done."
echo "  Tai-e jar:        $TAIE_JAR"
echo "  java-benchmarks:  $JAVA_BENCH_DIR"
