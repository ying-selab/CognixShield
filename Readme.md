# CognixShield: LLM-Powered Context-aware Vulnerable API Usage Detection in Large Codebases 
The International Symposium on Empirical Software Engineering and Measurement (ESEM)
Author: Quanzhi Fu*, Lingxiang Wang*, Wenjia Song, Gelei Deng, Yi Liu, Dan Williams and Ying Zhang (/*/make equal contribution)

CognixShield determines whether a Java project is actually exposed to a
specific library-level vulnerability by combining (1) **Tai-e**
bytecode-level identification of vulnerable-API call sites, (2)
embedding-based retrieval of surrounding code context from **Qdrant**,
(3) iterative grading/reflection to expand the context, and (4) final
analysis by an **LLM** (GPT-4o by default; Claude / Gemini / Llama also
supported).

```
repo.csv                            sample.csv
(project -> local source/bytecode)  (project, vulnerable API, library POV)
       |                                    |
       v                                    v
 tree-sitter chunker      +-----------------------------------------+
       |                  |  Tai-e ir-dumper                        |
       v                  |  prepare_data/taie_locator.py           |
   Qdrant DB              |  -> (file, line, caller, callee-sig)    |
       |                  +-----------------------------------------+
       +----------+----------------+
                  v
   +--------------------------------------------------+
   |  ContextRetriever.recall()                       |
   |   1. Tai-e call sites -> Qdrant chunks           |          |
   |   2. Grader filters retrieved chunks             |
   |   3. Reflector iteratively expands context       |
   +--------------------------------------------------+
                  |
                  v
          prompt -> LLM -> verdict
```

## Quick start (~ 5 commands)

This repository is **self-contained**: a bundled `commerce` test
fixture and a one-shot end-to-end script let you reproduce the pipeline
without supplying any external code or dataset. The fixture ships as
source only; `run_end_to_end_test.sh` compiles it with Maven on first
run (Tai-e needs the `.class` files).

```bash
# 1. Python deps
pip install -r requirements.txt

# 2. Download Tai-e jar + java-benchmarks (~25 MB jar + ~600 MB clone)
./setup_taie.sh

# 3. API key (OPENAI_API_KEY alone is enough)
cp .env.example .env
$EDITOR .env                    # fill in OPENAI_API_KEY

# 4. End-to-end smoke test (Tai-e + Qdrant + retrieval + LLM)
./run_end_to_end_test.sh
```

The end-to-end script starts a Qdrant container in the background, runs
all four pipeline stages on the bundled `commerce` project, and prints
the LLM verdict.

## Prerequisites

- **Python >= 3.10** (3.12 also works with the pinned dependencies; the
  code is **not** compatible with Python < 3.10)
- **Java** on `PATH` (for Tai-e)
- **Maven** on `PATH` (to compile the bundled `commerce` fixture and any
  Maven project you analyse; `run_end_to_end_test.sh` builds the fixture
  automatically on first run)
- **Docker** on `PATH` (for the Qdrant container)
- One of:
  - `OPENAI_API_KEY` --- drives embeddings, grader, reflector, query
    rewriter, and the final-analysis LLM. **Single-key path.**
  - or `VOYAGE_API_KEY` + one of `OPENAI/CLAUDE/GEMINI/LLAMA_API_KEY`
    if you change the embedder.

Place key(s) in `.env` (see `.env.example`) or export them in your
shell. `config.py` auto-loads `.env` on import.

## Dataset

The dataset used in the paper is at `prepare_data/dataset.csv` (project,
GitHub link, commit, vulnerable API, POV test). To run the full
evaluation, build each project in the dataset so it has compiled
bytecode, then list them in `prepare_data/repo.csv` with their local
paths.

The bundled `test_data/commerce/` project is provided as source;
`run_end_to_end_test.sh` compiles it with Maven on first run so the
end-to-end script and the offline integration test work out-of-the-box.
(To build it manually: `cd test_data/commerce && mvn -q -DskipTests compile`.)

## Tai-e setup

[Tai-e](https://github.com/pascal-lab/Tai-e) (ISSTA'23) anchors the API
search on **actual bytecode-resolved call sites**. It handles Java-specific resolution rules
that surface-level matchers cannot:

- method overloading (e.g., `JSON.parseObject(String)` vs
  `JSON.parseObject(String, Class)`),
- inheritance / interface static dispatch,
- lambda and method-reference targets,
- bridge methods generated for generics.

`./setup_taie.sh` downloads the Tai-e fat jar (~25 MB) and clones the
`java-benchmarks` submodule that Tai-e needs to find the JDK class path
(~600 MB). Re-running is safe; pass `--force` to re-download.

### What Tai-e requires from analysed projects

Tai-e analyses **JVM bytecode** (`.class` files); it cannot run on raw
`.java` source. Each project listed in `repo.csv` for which you want
the Tai-e precision boost must be built so that one of the following is
present under the project's local path:

| Build system | Path checked |
|--------------|--------------|
| Maven        | `target/classes/` |
| Gradle       | `build/classes/java/main/` or `build/classes/` |
| IntelliJ etc.| `out/production/` or `out/` |
| Generic      | `bin/` |

A minimal compile is enough:

```bash
mvn -q compile -DskipTests               # Maven projects
./gradlew classes -x test                 # Gradle projects
javac -d target/classes $(find src/main/java -name '*.java')   # bare javac
```

### Graceful degradation

If `target/classes` (or any of the directories above) is missing for a
given project, `TaieLocator.locate()` raises `FileNotFoundError`,
`ContextRetriever._taie_api_points()` catches it and returns no points,
and `recall()` falls through to the original embedding-only API
search. The pipeline produces output for every project in `sample.csv`
regardless of whether Tai-e succeeded; check the `output/llm_logs/`
ContextLogger dumps for entries containing `"Tai-e recall"` to see
which projects benefited from the bytecode path.

## Running step-by-step (instead of `run_end_to_end_test.sh`)

```bash
# Start Qdrant once (detached):
./start_qdrant.sh --detach

# 1. Parse the Java source listed in prepare_data/repo.csv into JSON chunks
python prepare_data/tree-sitter-parser.py

# 2. Embed those chunks into a Qdrant collection (AST-enhanced Code Indexing)
python prepare_data/load_to_qdrant_tree_sitter.py 2000 openai

# 3. Run the Tai-e-anchored Inter-procedural Code Context Retrieval
python rag/prompt_generator_rag.py

# 4. Send the resulting prompts to the LLM for Semantic-guided Vulnerable
#    API Usage Detection
python rag/send_prompt.py
```

Artefacts land under `output/` (gitignored).

## Offline validation (no Qdrant / no API key)

A self-contained unit test exercises only the Tai-e locator and the
`ContextRetriever` wiring, mocking out Qdrant:

```bash
python test_taie_integration.py
```

Five tests; pass in under a minute on a machine where `setup_taie.sh`
has been run.

## Adding your own projects

1. Build the project so it has compiled bytecode (see the table above).
2. Append a row to `prepare_data/repo.csv`:

   ```
   my_project,/abs/path/to/my/project
   # or, if you place the project under test_data/, a relative path:
   my_project,test_data/my_project
   ```
3. Append rows to `rag/sample.csv` describing the vulnerabilities to
   analyse:

   ```
   project,API,POV,case
   my_project,Foo.bar,"@Test public void pov() { ... }",insecure
   ```
4. Re-run the pipeline. Re-runs skip projects whose prompts already
   exist under `output/rag_prompts/`.

## Comparative tools (paper baselines)

- [VAScanner](https://github.com/VAScanner/VAScanner)
- [Eclipse Steady](https://github.com/eclipse/steady)
- [DeepDFA](https://github.com/ISU-PAAL/DeepDFA)
- [LineVul](https://github.com/awsm-research/LineVul)

## Repository layout

```
CognixShield-ESEM/
|-- config.py                     # env-driven config (API keys + Tai-e paths)
|-- requirements.txt
|-- setup_taie.sh                 # downloads Tai-e jar + java-benchmarks
|-- start_qdrant.sh               # launches Qdrant; storage in qdrant_storage/
|-- run_end_to_end_test.sh        # one-shot reproducibility script
|-- test_taie_integration.py      # offline unit tests for the Tai-e wiring
|-- .env.example                  # template for API keys
|-- .gitignore
|-- Demo-Prompt&Response/         # example prompt + LLM response for reviewers
|
|-- Tai-e/                        # fat-jar + java-benchmarks after setup_taie.sh
|-- lib/                          # supplementary JARs for Tai-e callee resolution
|-- test_data/
|   `-- commerce/                 # bundled, pre-compiled test fixture
|
|-- prepare_data/
|   |-- dataset.csv               # paper dataset (project, link, commit, API, POV)
|   |-- repo.csv                  # project_name -> local source/bytecode root
|   |-- tree-sitter-parser.py     # source -> JSON chunks
|   |-- load_to_qdrant_tree_sitter.py
|   |-- embedder.py               # OpenAI / Voyage embedding wrappers
|   |-- java.scm                  # tree-sitter query
|   `-- taie_locator.py           # Tai-e ir-dumper wrapper
|
|-- rag/
|   |-- sample.csv                # one row per (project, vulnerable API, POV)
|   |-- prompt_generator_rag.py   # main retrieval pipeline
|   |-- qdrantsearcher.py
|   |-- grader.py
|   |-- reflector.py
|   |-- reflect_grader.py
|   |-- query_rewriter.py
|   |-- contextLogger.py
|   |-- system_prompt.txt         # final-analysis system prompt
|   `-- send_prompt.py            # send prompts to LLM
|
`-- output/                       # runtime artefacts (gitignored)
    |-- repo_tree_sitter/
    |-- rag_prompts/
    |-- llm_responses/
    `-- llm_logs/
```
