# CognixShield configuration. All paths default to project-internal locations so the
# project is self-contained; environment variables override on a per-key basis.
import os

# Absolute path to the CognixShield directory (the parent of this file). Use this
# everywhere instead of `os.getcwd()` so that scripts work regardless of where
# they are invoked from.
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))

# --- LLM / embedding API keys ----------------------------------------------
# Set whichever of these your chosen models require. The default code path
# uses OPENAI_API_KEY for all of {embeddings, grader, reflector, query
# rewriter, final analysis}, so OPENAI_API_KEY alone is enough to run the
# end-to-end pipeline. Try-load from a project-local `.env` file if present.
def _load_dotenv():
    env_path = os.path.join(PROJECT_ROOT, ".env")
    if not os.path.isfile(env_path):
        return
    with open(env_path, "r") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            os.environ.setdefault(key, value)

_load_dotenv()

openai_api_key = os.getenv('OPENAI_API_KEY')
voyage_api_key = os.getenv('VOYAGE_API_KEY')
claude_api_key = os.getenv('CLAUDE_API_KEY')
gemini_api_key = os.getenv('GEMINI_API_KEY')
llama_key      = os.getenv('LLAMA_API_KEY')

# --- Tai-e (bytecode-level API call-site resolution) -----------------------
# Defaults point inside the CognixShield directory so no external setup is required
# beyond running `./setup_taie.sh` once (which fetches java-benchmarks).
taie_jar_path = os.getenv('TAIE_JAR_PATH') or os.path.join(PROJECT_ROOT, "Tai-e", "tai-e-all.jar")
taie_libs_dir = os.getenv('TAIE_LIBS_DIR') or os.path.join(PROJECT_ROOT, "lib")

# --- Runtime / output directories ------------------------------------------
# All scripts read & write under these directories so output stays inside
# CognixShield and no symlinks are needed.
OUTPUT_DIR        = os.path.join(PROJECT_ROOT, "output")
CHUNKS_DIR        = os.path.join(OUTPUT_DIR, "repo_tree_sitter")  # tree-sitter chunks (JSON per project)
RAG_RESULTS_DIR   = os.path.join(OUTPUT_DIR, "rag_prompts")       # generated retrieval prompts
LLM_RESPONSES_DIR = os.path.join(OUTPUT_DIR, "llm_responses")     # final LLM verdicts
LLM_LOGS_DIR      = os.path.join(OUTPUT_DIR, "llm_logs")          # per-call ContextLogger dumps

# --- Project paths ---------------------------------------------------------
REPO_CSV   = os.path.join(PROJECT_ROOT, "prepare_data", "repo.csv")
SAMPLE_CSV = os.path.join(PROJECT_ROOT, "rag", "sample.csv")

def resolve_project_path(local):
    """Resolve a `local` path from repo.csv. Relative paths are interpreted
    relative to the project root, so the bundled `test_data/commerce` entry
    works on any machine without editing the CSV."""
    if not local:
        return local
    return local if os.path.isabs(local) else os.path.join(PROJECT_ROOT, local)
