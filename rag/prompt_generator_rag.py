import csv
import json
import logging
import os
import re
import traceback
from pprint import pprint

from qdrant_client import models
from tqdm import tqdm

import config
from rag.grader import Grader
from rag.qdrantsearcher import QdrantSearcher
from rag.query_rewriter import QueryRewriter
from rag.reflect_grader import ReflectGrader
from rag.reflector import Reflector
from rag.contextLogger import ContextLogger
from prepare_data.taie_locator import TaieLocator

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler()
    ]
)


def print_points(points):
    for point in points:
        pprint(point)


class ContextRetriever:
    reflector = Reflector()
    rewriter = QueryRewriter()
    def __init__(self, model_name="voyage", repo_csv_path=None):
        """
        Args:
          model_name: embedding model used by the Qdrant searcher.
          repo_csv_path: path to repo.csv (project_name -> local source/bytecode
            path). Required to enable Tai-e-based bytecode-level API location.
            If None or repo.csv is missing, the pipeline falls back to
            embedding-only API search (legacy CognixShield behaviour).
        """
        self.searcher = QdrantSearcher(model_name)
        self.logger = logging.getLogger(self.__class__.__name__)

        # Build project_name -> local_path index from repo.csv if available.
        self.repo_index = {}
        if repo_csv_path and os.path.isfile(repo_csv_path):
            with open(repo_csv_path, "r") as f:
                for row in csv.DictReader(f):
                    name = row.get("project", "").strip()
                    local = row.get("local", "").strip()
                    if name and local:
                        self.repo_index[name] = local

        # Initialize the Tai-e locator if configured. Tai-e provides
        # bytecode-level method-signature matching that handles overloads,
        # inheritance, and lambda/bridge methods correctly --- none of which
        # embedding similarity can disambiguate.
        self.taie_locator = None
        if getattr(config, "taie_jar_path", None):
            try:
                self.taie_locator = TaieLocator(
                    taie_jar_path=config.taie_jar_path,
                    libs_dir=getattr(config, "taie_libs_dir", None),
                )
                self.logger.info(f"TaieLocator enabled: {config.taie_jar_path}")
            except Exception as e:
                self.logger.warning(f"TaieLocator init failed ({e}); "
                                    f"falling back to embedding-only recall.")

    def _resolve_project_local_path(self, project_name):
        """Resolve a Qdrant project_name back to its source/bytecode root.

        The Qdrant collection name is composed as
        '<project>_max_<len>_<embed_model>_tree_sitter', so we strip those
        suffixes when looking up in repo.csv.
        """
        if not self.repo_index:
            return None
        cand = project_name
        for suffix_re in (r"_(openai|voyage)_tree_sitter$", r"_max_\d+$"):
            m = re.search(suffix_re, cand)
            if m:
                cand = cand[: m.start()]
        return self.repo_index.get(cand)

    def _taie_api_points(self, project_name, query_api):
        """Use Tai-e to locate API call sites, then fetch matching Qdrant chunks.

        Returns a list of points (same shape as `search().points`). Returns
        [] on any failure so the caller can fall back to embedding search.
        """
        if self.taie_locator is None:
            return []
        local_path = self._resolve_project_local_path(project_name)
        if not local_path:
            self.logger.info(f"No repo.csv entry for {project_name}; skipping Tai-e.")
            return []
        try:
            result = self.taie_locator.locate(local_path, query_api)
        except FileNotFoundError as e:
            self.logger.info(f"Tai-e skipped for {project_name}: {e}")
            return []
        except Exception as e:
            self.logger.warning(f"Tai-e failed for {project_name}: {e}")
            return []
        sites = result["call_sites"]
        self.logger.info(f"Tai-e located {len(sites)} call site(s) for "
                         f"'{query_api}' in {project_name}")
        if not sites:
            return []
        return self.searcher.search_by_locations(project_name, sites)

    def recall(self, context_logger, project_name, query_api, library_pov, limit=10, query_filter=None, isFirst=True,
               grader=None):
        # Tai-e-first: use bytecode-level resolution to anchor the API search.
        # If Tai-e produces matches, prefer them; otherwise fall back to
        # embedding-based similarity search (the original CognixShield behaviour).
        search_points = []
        if isFirst:
            taie_points = self._taie_api_points(project_name, query_api)
            search_points.extend(taie_points)
            context_logger.log("Tai-e recall",
                               f"located {len(taie_points)} chunk(s) from bytecode")

        if not search_points:
            api_points = self.searcher.search(project_name, query_api, query_filter=query_filter, limit=limit)
            search_points = list(api_points.points)

        if isFirst:
            pov_points = self.searcher.search(project_name, library_pov, query_filter=query_filter, limit=limit)
            search_points += pov_points.points

        if len(search_points) == 0:
            return []

        # Remove duplicate points
        search_points = list({point.id: point for point in search_points}.values())
        context_logger.log(f"recall result: ", "\n".join([str(point) for point in search_points]))
        # Call grader to grade the points, only keep the points that are not graded as false
        graded_points = []
        graded_results = grader.grade(context_logger, library_pov, query_api, search_points, query_api)
        for i, point in enumerate(search_points):
            if graded_results[str(i)] == "yes":
                graded_points.append(point)

        return graded_points

    def search_context(self, project_name, query_api, library_pov, unique_id):
        context_logger = ContextLogger(os.path.join(config.LLM_LOGS_DIR, unique_id))
        query_filter = models.Filter(
            must=[
                models.FieldCondition(key="type", match=models.MatchExcept(
                    **{"except": ["Import_declaration", "Package_declaration", "Line_comment", "FieldDeclaration", "Superclass", "Super_interfaces", "{", "}", "Block_comment", "Identifier"]}))
            ]
        )

        # first recall only get the most relevant point regardless of the score
        points = self.recall(context_logger, project_name, query_api, library_pov, limit=50, query_filter=query_filter, isFirst=True,
                             grader=Grader())

        # if after the first recall the points is empty, we do not need to proceed
        if len(points) == 0:
            context_logger.dump(project_name)
            return {}

        # Group points by the filenames
        group_points = {}
        for point in points:
            if point.payload['context']['file_path'] not in group_points:
                group_points[point.payload['context']['file_path']] = []
            group_points[point.payload['context']['file_path']].append(point)

        # extract the call chain of every point, and save it separately. DFS to get the call chain.
        # Ask the Reflector to check if the information is complete. If not, ask the Reflector to generate the query for the missing information.
        context_threads = {}
        for points_path, sub_points in group_points.items():
            context_threads[points_path] = []
            res = sub_points
            reflector_results = self.reflector.reflect(context_logger, library_pov, query_api, res)
            while reflector_results["answer"] == "no":
                query = reflector_results["query"]["query"]
                rewritten_query = self.rewriter.rewrite(context_logger, query, point.payload['code'])['query']
                query_file_path = reflector_results["query"]["file_path"]
                ids = [point.id for point in res]
                query_filter = models.Filter(
                    must=[
                        models.FieldCondition(key="type", match=models.MatchExcept(
                            **{"except": ["Line_comment", "{", "}", "Block_comment"]})),
                        models.FieldCondition(key="context.file_path", match=models.MatchValue(value=query_file_path)),
                    ],
                    must_not=[
                        models.HasIdCondition(
                            has_id=ids
                        )
                    ]
                )

                retrieve_points = self.recall(context_logger, project_name, rewritten_query, library_pov, limit=10,
                                              query_filter=query_filter, isFirst=False, grader=ReflectGrader())
                # If the recall cannot find any more points, we stop the process
                if len(retrieve_points) == 0:
                    break

                res.extend(retrieve_points)
                reflector_results = self.reflector.reflect(context_logger, library_pov, query_api, res)

            context_threads[points_path] = res
        context_logger.dump(project_name)
        return context_threads


def generate_prompt(points, library_pov, api):
    context = ""
    for point in points:
        context += f"file_path: {point.payload['context']['file_path']}, "
        context += f"Line from: {point.payload['line_from']}, "
        context += f"Line to: {point.payload['line_to']}\n"
        context += f"Code: {point.payload['code']}\n"
        context += "\n---------------------\n"

    # The text BEFORE "=====================" is a placeholder that is
    # discarded by send_prompt.py; the real system prompt (with the full
    # analysis taxonomy, decision rules, and the nested-JSON output schema)
    # lives in rag/system_prompt.txt and is loaded at send time. The divider
    # is kept here only so send_prompt.py can split off the user-facing
    # section.
    return f"""[placeholder system header; real system prompt is loaded from rag/system_prompt.txt at send time]
    =====================
    Vulnerable API: {api}
    Library POV:
    {library_pov}

    Related code snippet:
    ---------------------
    {context}
    """


if __name__ == "__main__":
    error_proj = []
    model_name = "openai"
    max_code_length = 2000

    # All paths derive from CognixShield's config so the script works
    # regardless of cwd and produces output inside the project directory.
    context_retriever = ContextRetriever(model_name, repo_csv_path=config.REPO_CSV)
    output_root = os.path.join(config.RAG_RESULTS_DIR, f"max_{max_code_length}")

    with open(config.SAMPLE_CSV, "r") as f:
        rows = list(csv.DictReader(f))
    for count, row in enumerate(tqdm(rows), start=1):
        project_name = row["project"] + f"_max_{max_code_length}"
        try:
            query_api = row["API"].strip()
            library_pov = row["POV"]
            unique_id = f"{project_name}_{count}"
            case = row["case"]
            proj_path = os.path.join(output_root, case, unique_id)
            if os.path.isdir(proj_path) and any(os.scandir(proj_path)):
                continue
            contexts_thread = context_retriever.search_context(
                project_name + f"_{model_name}_tree_sitter",
                query_api, library_pov, unique_id)
            for i, context in enumerate(contexts_thread.values()):
                points = context
                prompt = generate_prompt(points, library_pov, query_api)
                file_path = os.path.join(proj_path, f"prompt_{i}.txt")
                os.makedirs(os.path.dirname(file_path), exist_ok=True)
                with open(file_path, "w") as prompt_file:
                    prompt_file.write(prompt)
        except Exception:
            error_proj.append({
                "proj": project_name,
                "e": traceback.format_exc(),
            })
            continue
    pprint(error_proj)
