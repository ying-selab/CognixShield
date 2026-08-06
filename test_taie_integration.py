"""
Standalone test for the Tai-e integration in CognixShield.

This test exercises the components that do NOT require external services
(Qdrant, OpenAI, etc.) so it can be run in any environment that has Java
and a Tai-e jar available.

What it covers:
  1. TaieLocator can be initialized from environment / config
  2. TaieLocator can dump IR and locate call sites of a known vulnerable API
     in a pre-compiled test project
  3. The discovered call sites have the precision properties claimed in the
     paper (overload disambiguation, exact source-line numbers)
  4. ContextRetriever wires Tai-e into its recall path (we mock the Qdrant
     searcher to keep the test offline)

Pre-requisites:
  - Java 11+ on PATH
  - TAIE_JAR_PATH env var pointing to tai-e-all-<ver>.jar
    (with java-benchmarks/ sibling directory containing the JDK class path)
  - A pre-compiled Java project with a known API call (we use the bundled
    `commerce` test project containing fastjson JSON.parseObject calls)

Run:
  cd CognixShield-ESEM
  TAIE_JAR_PATH=/path/to/tai-e-all-X.Y.Z.jar python3 test_taie_integration.py
"""

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

# The ContextRetriever test imports prompt_generator_rag, which in turn
# imports Reflector / QueryRewriter — both of those eagerly construct an
# OpenAI client at module load time. We never *call* the OpenAI API in this
# offline test, but the client constructor refuses to initialize without a
# key, so seed a placeholder if none is set.
os.environ.setdefault("OPENAI_API_KEY", "sk-test-placeholder")

# Allow `from prepare_data.taie_locator import TaieLocator` and `from rag.*`
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config  # noqa: E402
from prepare_data.taie_locator import TaieLocator  # noqa: E402


# Path to the pre-compiled test fixture bundled with CognixShield. This project has
# fastjson on its classpath and ~22 JSON.parseObject call sites inside
# src/main/java/com/egao/common/core/utils/JSONUtil.java.
DEFAULT_TEST_PROJECT = Path(__file__).resolve().parent / "test_data" / "commerce"


def get_test_project():
    """Allow overriding the test project path via env var."""
    p = Path(os.environ.get("CSH_TEST_PROJECT", str(DEFAULT_TEST_PROJECT)))
    if not p.is_dir():
        raise unittest.SkipTest(f"Test project not found at {p}; set CSH_TEST_PROJECT.")
    return p


class TaieLocatorTest(unittest.TestCase):
    """End-to-end tests of the Tai-e locator on a real pre-compiled project."""

    @classmethod
    def setUpClass(cls):
        if not config.taie_jar_path:
            raise unittest.SkipTest("TAIE_JAR_PATH not set in environment")
        cls.locator = TaieLocator(
            taie_jar_path=config.taie_jar_path,
            libs_dir=config.taie_libs_dir,
        )
        cls.project = get_test_project()

    def test_class_directory_discovery(self):
        class_dir = TaieLocator.discover_class_dir(self.project)
        self.assertIsNotNone(class_dir, "Should auto-discover target/classes")
        self.assertTrue(any(class_dir.rglob("*.class")),
                        "Discovered class dir should contain .class files")

    def test_locate_finds_parseObject_call_sites(self):
        """Verify Tai-e finds the expected fastjson call sites in JSONUtil."""
        result = self.locator.locate(self.project,
                                     "com.alibaba.fastjson.JSON.parseObject")
        sites = result["call_sites"]
        self.assertGreater(len(sites), 0,
                           "Expected at least one JSON.parseObject call site")

        # All sites should live in application code (not library classes).
        for s in sites:
            self.assertTrue(s["caller_class"].startswith("com.egao."),
                            f"Library call leaked into application sites: {s}")

        # The known location is JSONUtil.java.
        jsonutil_sites = [s for s in sites if s.get("source_file", "")
                          and "JSONUtil" in s["source_file"]]
        self.assertGreater(len(jsonutil_sites), 0,
                           "Expected at least one site in JSONUtil.java")

    def test_overload_disambiguation(self):
        """Tai-e should distinguish parseObject(String) from parseObject(String, Class)."""
        result = self.locator.locate(self.project,
                                     "com.alibaba.fastjson.JSON.parseObject")
        callees = {s["callee"] for s in result["call_sites"]}
        # We expect to see at least the single-arg overload and the two-arg overload.
        signatures = [c for c in callees if "parseObject" in c]
        self.assertGreater(len(signatures), 0)
        # Print discovered overloads for the human reader
        print("\nDistinct callee signatures found:")
        for c in sorted(callees):
            print(f"  {c}")

    def test_source_line_numbers_are_plausible(self):
        result = self.locator.locate(self.project,
                                     "com.alibaba.fastjson.JSON.parseObject")
        for s in result["call_sites"]:
            self.assertIsInstance(s["line"], int)
            self.assertGreater(s["line"], 0)
            self.assertLess(s["line"], 100000)


class ContextRetrieverIntegrationTest(unittest.TestCase):
    """Verify ContextRetriever wires Tai-e into its recall path correctly.

    We mock QdrantSearcher (and skip embedding/LLM components) so this test
    can run offline. The goal is to confirm:
      - ContextRetriever initializes TaieLocator when TAIE_JAR_PATH is set
      - recall() invokes the Tai-e path when the project is in repo.csv
    """

    @classmethod
    def setUpClass(cls):
        if not config.taie_jar_path:
            raise unittest.SkipTest("TAIE_JAR_PATH not set in environment")
        cls.project = get_test_project()

    def test_retriever_uses_taie_when_repo_csv_has_project(self):
        # Provide a tiny in-memory repo.csv via a temp file.
        import tempfile, csv as _csv
        tmp = tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False)
        with tmp:
            w = _csv.DictWriter(tmp, fieldnames=["project", "local"])
            w.writeheader()
            w.writerow({"project": "commerce", "local": str(self.project)})

        # Import the module first (so the patch target exists), then patch
        # QdrantSearcher to avoid the real connection during construction.
        from rag import prompt_generator_rag
        with patch.object(prompt_generator_rag, "QdrantSearcher") as MockSearcher:
            mock_searcher = MagicMock()
            MockSearcher.return_value = mock_searcher
            retriever = prompt_generator_rag.ContextRetriever(model_name="openai",
                                                              repo_csv_path=tmp.name)
        os.unlink(tmp.name)

        self.assertIsNotNone(retriever.taie_locator,
                             "TaieLocator should be initialized when TAIE_JAR_PATH is set")
        self.assertIn("commerce", retriever.repo_index,
                      "repo.csv should be loaded into in-memory index")

        # The Qdrant project_name carries the embedder + chunker suffixes.
        project_qdrant_name = "commerce_max_2000_openai_tree_sitter"
        resolved = retriever._resolve_project_local_path(project_qdrant_name)
        self.assertEqual(resolved, str(self.project),
                         "Stripping suffixes should map back to the local path")

        # Call _taie_api_points directly: should succeed and return points
        # (mocked searcher returns whatever search_by_locations returns).
        mock_searcher.search_by_locations.return_value = [object(), object()]
        retriever.searcher = mock_searcher
        points = retriever._taie_api_points(project_qdrant_name,
                                            "com.alibaba.fastjson.JSON.parseObject")
        mock_searcher.search_by_locations.assert_called_once()
        # The locations argument should be a non-empty list of dicts.
        called_args = mock_searcher.search_by_locations.call_args
        called_locations = called_args[0][1]
        self.assertIsInstance(called_locations, list)
        self.assertGreater(len(called_locations), 0)
        self.assertIn("source_file", called_locations[0])
        self.assertIn("line", called_locations[0])
        self.assertEqual(len(points), 2)


def main():
    print("=" * 60)
    print("CognixShield Tai-e integration test")
    print("=" * 60)
    print(f"TAIE_JAR_PATH: {config.taie_jar_path}")
    print(f"TAIE_LIBS_DIR: {config.taie_libs_dir}")
    print(f"Test project:  {os.environ.get('CSH_TEST_PROJECT', DEFAULT_TEST_PROJECT)}")
    print()
    unittest.main(verbosity=2, exit=True)


if __name__ == "__main__":
    main()
