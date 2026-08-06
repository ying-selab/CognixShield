from qdrant_client import QdrantClient, models
# Use the embedder bundled with CognixShield (the prior `archieve.*` imports
# pointed to a non-shipped legacy module).
from prepare_data.embedder import Embedder

class QdrantSearcher:
    client: QdrantClient = None

    threshold = 0.3

    def __init__(self, model_name="voyage"):
        QDRANT_URL = "http://localhost:6333"  # http://localhost:6333 for local instance
        QDRANT_API_KEY = "None"  # None for local instance
        self.encoder = Embedder(model_name)

        self.client = QdrantClient(QDRANT_URL, api_key=QDRANT_API_KEY)

    def search(self, project_name, query, query_filter=None, limit=10):
        code_embed = self.encoder.embed_code(query)
        return self.client.query_points(collection_name=project_name,
                                        query=code_embed,
                                        using="code",
                                        query_filter=query_filter,
                                        limit=limit,
                                        with_payload=["type", "code", "line_from", "line_to", "context"],
                                        score_threshold=self.threshold
                                        )

    def search_by_locations(self, project_name, locations, limit_per_site=5):
        """Fetch Qdrant points whose payload covers the given (file, line) locations.

        `locations` is an iterable of dicts with at least 'source_file' (relative
        path) and 'line' (1-based source line). Used to translate Tai-e call-site
        results into Qdrant chunks for downstream grading/reflection.

        Returns a flat list of qdrant `ScoredPoint`s (deduplicated by id) so that
        the caller can treat the result the same as `search().points`.
        """
        seen = {}
        for loc in locations:
            source_file = loc.get("source_file")
            line = loc.get("line")
            if not source_file or line is None:
                continue
            # Qdrant chunks are line-range-bounded; match by file_path suffix and
            # by line range containing the call-site line.
            query_filter = models.Filter(
                must=[
                    models.FieldCondition(key="context.file_path",
                                          match=models.MatchText(text=source_file)),
                    models.FieldCondition(key="line_from",
                                          range=models.Range(lte=line)),
                    models.FieldCondition(key="line_to",
                                          range=models.Range(gte=line)),
                ]
            )
            try:
                resp = self.client.scroll(collection_name=project_name,
                                          scroll_filter=query_filter,
                                          limit=limit_per_site,
                                          with_payload=True,
                                          with_vectors=False)
                points = resp[0] if isinstance(resp, tuple) else resp
                for p in points:
                    if p.id not in seen:
                        seen[p.id] = p
            except Exception as e:
                # Collection may not exist or filter may be unsupported on
                # certain Qdrant versions; skip silently and let the caller
                # fall back to embedding-based search.
                continue
        return list(seen.values())