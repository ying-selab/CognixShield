import csv
import gc
import json
import os
import pprint
import uuid
import sys
from qdrant_client import QdrantClient, models
from tqdm import tqdm

# Allow importing CognixShield's top-level `config` regardless of cwd.
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_THIS_DIR))
import config
from prepare_data.embedder import Embedder


QDRANT_URL = "http://localhost:6333"  # http://localhost:6333 for local instance
QDRANT_API_KEY = "None"  # None for local instance
client = QdrantClient(QDRANT_URL, api_key=QDRANT_API_KEY, timeout=60)

def create_qdrant_client(project_name, size):
    # if not client.collection_exists(project_name):
    # print(f"Creating collection {project_name}")
    # assert type of project_name is str
    assert isinstance(project_name, str), f"project_name must be a string, got {type(project_name)}"
    assert isinstance(size, int), f"size must be an integer, got {type(size)}"
    # Create fresh; drop any existing collection first. Only reached when a
    # rebuild is actually wanted -- save_to_qdrant skips populated collections.
    if client.collection_exists(project_name):
        client.delete_collection(project_name)
    client.create_collection(
        project_name,
        vectors_config={
            "code": models.VectorParams(
                size=size,
                distance=models.Distance.COSINE,
            ),
        }
    )
    return client


def save_to_qdrant(json_file_path, project_name, batch_size, embed):
    project_name = project_name + f"_{embed.model_name}_tree_sitter"
    # Reuse an already-embedded collection instead of re-embedding (which costs
    # API calls). Set FORCE_REEMBED=1 to rebuild from scratch.
    force = os.getenv("FORCE_REEMBED", "").lower() in ("1", "true", "yes")
    if not force and client.collection_exists(project_name):
        try:
            existing = client.count(project_name).count
        except Exception:
            existing = 0
        if existing > 0:
            print(f"Collection {project_name} already has {existing} points; "
                  f"skipping embedding (set FORCE_REEMBED=1 to rebuild).")
            return
    try:
        create_qdrant_client(project_name, embed.dim)
        print(f"Creating collection {project_name}")
    except Exception as e:
        print(f"Error creating collection {project_name}: {e}")
        exit(-1)
    with open(json_file_path, 'r') as f:
        data = json.load(f)
        points = []
        codes = []
        types = []
        line_froms = []
        line_tos = []
        contexts = []
        summaries = []
        print(f"Processing {len(data)} data points")
        for d in tqdm(data) :
            code = d['code']

            # ignore the '{' and '}' tokens
            if len(code) < 2: continue
            # If the code is too long, skip it. It means a single statement is too long
            if len(code) > 5000: continue
            codes.append(code)
            types.append(d['type'])
            line_froms.append(d['line_from'])
            line_tos.append(d['line_to'])
            contexts.append(d['context'])

            # Determine if a summary is needed
            ignoreType = ['ImportDeclaration', 'PackageDeclaration']

            # When batch is ready
            if len(codes) == batch_size:
                # Embed codes
                code_embeddings = embed.embed_codes(codes)  # Shape: (batch_size, code_embedding_dim)

                # Prepare points
                for i in range(len(codes)):
                    structure = {
                        'type': types[i],
                        'code': codes[i],
                        'line_from': line_froms[i],
                        'line_to': line_tos[i],
                        'context': contexts[i],
                    }

                    points.append(models.PointStruct(
                        id=uuid.uuid4().hex,
                        vector={
                            "code": code_embeddings[i],
                        },
                        payload=structure,
                    ))

                # Upload points in batches to Qdrant
                try:
                    client.upload_points(project_name, points=points, batch_size=batch_size)
                except Exception as e:
                    print(f"Error uploading points: {e}")
                    print(points)
                    exit(-1)
                

                points = []
                codes = []
                types = []
                line_froms = []
                line_tos = []
                contexts = []
                summaries = []

                gc.collect()

        # Handle remaining data
        if codes:
            code_embeddings = embed.embed_codes(codes)

            for i in range(len(codes)):
                structure = {
                    'type': types[i],
                    'code': codes[i],
                    'line_from': line_froms[i],
                    'line_to': line_tos[i],
                    'context': contexts[i],
                }

                points.append(models.PointStruct(
                    id=uuid.uuid4().hex,
                    vector={
                        "code": code_embeddings[i],
                    },
                    payload=structure,
                ))
            # print(points)
            client.upload_points(project_name, points=points, batch_size=batch_size)


def sanity_check(json_file_path):
    with open(json_file_path, 'r') as f:
        data = json.load(f)
        count = 0
        for d in data:
            code = d['code']
            if d['type'] == 'ClassDeclaration': continue
            try:
                assert(len(code) < 30000)
            except:
                count += 1
                pprint.pprint(d)

    print(f"Number of code blocks with length > 30000: {count}")

if __name__ == "__main__":
    if len(sys.argv) <= 1:
        raise ValueError("Please provide a max_code_length")
    max_code_length = int(sys.argv[1])

    if len(sys.argv) <= 2:
        raise ValueError("Please provide a model_name (openai|voyage)")
    model_name = sys.argv[2]
    print(f"Model name: {model_name}")

    embedder = Embedder(model_name)
    print(f"Starting process for max_code_length = {max_code_length}")

    # Read project list from CognixShield's repo.csv (same file populated for
    # the tree-sitter parser), look up the chunked JSON under the output dir.
    chunks_root = os.path.join(config.CHUNKS_DIR, f"max_{max_code_length}")
    with open(config.REPO_CSV, "r") as f:
        rows = list(csv.DictReader(f))
    for row in tqdm(rows):
        project_name = row['project'].strip()
        json_file_path = os.path.join(chunks_root, f"{project_name}.json")
        save_to_qdrant(json_file_path,
                       f"{project_name}_max_{max_code_length}",
                       batch_size=128, embed=embedder)
    print(f"Finished process for max_code_length = {max_code_length}")
