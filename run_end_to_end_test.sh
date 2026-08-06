#!/usr/bin/env bash
# End-to-end smoke test: parses the bundled `commerce` test fixture, embeds
# it into a fresh Qdrant collection, runs the Tai-e-anchored RAG retrieval,
# sends the resulting prompts to the LLM, and prints the verdict.
#
# Requirements (verified before any work starts):
#   - Java 11+ on PATH                          (for Tai-e)
#   - Docker on PATH                            (for Qdrant)
#   - Python with SAVANT's requirements installed
#   - SAVANT/.env (or env vars) with OPENAI_API_KEY
#   - ./setup_taie.sh has been run at least once
set -euo pipefail

SAVANT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SAVANT_DIR"

PYTHON="${PYTHON:-python3}"
MAX_CODE_LEN="${MAX_CODE_LEN:-2000}"
EMBED_MODEL="${EMBED_MODEL:-openai}"

echo "==> 1/5  Checking prerequisites"
command -v java >/dev/null    || { echo "ERROR: java not found on PATH";   exit 1; }
command -v docker >/dev/null  || { echo "ERROR: docker not found on PATH"; exit 1; }
[ -f "${SAVANT_DIR}/Tai-e/tai-e-all.jar" ]                    || { echo "ERROR: Tai-e jar missing; run ./setup_taie.sh";       exit 1; }
[ -d "${SAVANT_DIR}/Tai-e/java-benchmarks" ]                  || { echo "ERROR: java-benchmarks missing; run ./setup_taie.sh"; exit 1; }
if [ ! -d "${SAVANT_DIR}/test_data/commerce/target/classes" ]; then
    echo "  Bundled test fixture not compiled; building it with Maven"
    command -v mvn >/dev/null || { echo "ERROR: test_data/commerce/target/classes missing and 'mvn' not found on PATH; install Maven or pre-compile the fixture"; exit 1; }
    ( cd "${SAVANT_DIR}/test_data/commerce" && mvn -q -DskipTests compile ) || { echo "ERROR: failed to compile bundled test fixture"; exit 1; }
fi
[ -f "${SAVANT_DIR}/.env" ] || [ -n "${OPENAI_API_KEY:-}" ]   || { echo "ERROR: set OPENAI_API_KEY or copy .env.example to .env"; exit 1; }

# Make `import config` work from any subdirectory.
export PYTHONPATH="${SAVANT_DIR}${PYTHONPATH:+:${PYTHONPATH}}"

echo "==> 2/5  Starting Qdrant (detached)"
QDRANT_WAS_RUNNING=0
if curl -fs http://localhost:6333/healthz >/dev/null 2>&1; then
    echo "  Qdrant already running at :6333"
    QDRANT_WAS_RUNNING=1
else
    ./start_qdrant.sh --detach
    # First start pulls the image and may recover a persisted collection,
    # which can take well over 30s; wait up to 90s for readiness.
    for i in $(seq 1 90); do
        if curl -fs http://localhost:6333/healthz >/dev/null 2>&1; then
            echo "  Qdrant is ready"
            break
        fi
        sleep 1
    done
    curl -fs http://localhost:6333/healthz >/dev/null || { echo "ERROR: Qdrant did not become ready"; exit 1; }
fi

# Clean up Qdrant if we started it ourselves.
cleanup() {
    if [ "$QDRANT_WAS_RUNNING" -eq 0 ]; then
        docker rm -f savant-qdrant >/dev/null 2>&1 || true
    fi
}
trap cleanup EXIT

echo "==> 3/5  Parsing the bundled project with tree-sitter"
"$PYTHON" prepare_data/tree-sitter-parser.py

echo "==> 4/5  Embedding chunks into Qdrant"
"$PYTHON" prepare_data/load_to_qdrant_tree_sitter.py "$MAX_CODE_LEN" "$EMBED_MODEL"

echo "==> 5/5  Running Tai-e-anchored RAG retrieval + LLM verdict"
"$PYTHON" rag/prompt_generator_rag.py
"$PYTHON" rag/send_prompt.py

echo
echo "==> Done. Results:"
RESULT_DIR="${SAVANT_DIR}/output/llm_responses/max_${MAX_CODE_LEN}"
find "$RESULT_DIR" -name "*_response.txt" -print -exec echo --- \; -exec cat {} \; -exec echo \;
