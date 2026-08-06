import re
from openai import OpenAI
import config


class Embedder:
    max_tokens = 3000
    def __init__(self, model_name):
        self.model_name = model_name
        if model_name == "openai":
            self.client = OpenAI(api_key=config.openai_api_key)
            self.dim = 1536
        elif model_name == "voyage":
            import voyageai  # optional dependency; only needed for the voyage embedder
            self.client = voyageai.Client(api_key=config.voyage_api_key)
            self.dim = 1024
        else:
            raise ValueError(f"Invalid model name: {model_name}")
        
    def embed_code(self, code):
        compressed_code = self._compress_code(code)
        if self.model_name == "openai":
            response = self.client.embeddings.create(input=compressed_code, model="text-embedding-3-small")
            return response.data[0].embedding
        elif self.model_name == "voyage":
            response = self.client.embed(texts=compressed_code, model="voyage-code-3", input_type="document")
            return response.embeddings[0]
        else:
            raise ValueError(f"Invalid model name: {self.model_name}")


    def _embed_code(self, code):
        compressed_code = code
        if self.model_name == "openai":
            response = self.client.embeddings.create(input=compressed_code, model="text-embedding-3-small")
        elif self.model_name == "voyage":
            response = self.client.embed(texts=compressed_code, model="voyage-code-3", input_type="document")
        return response

    def embed_codes(self, codes):
        points = []
        # compressed_codes = [self._compress_code(code) for code in codes]
        # Split the input into batches based on token length
        try:
            for batch in self._split_into_batches(codes):

                response = self._embed_code(batch)
                # check if the response contains data attribute
                if self.model_name == "openai":
                    for embedding in response.data:
                        points.append(embedding.embedding)
                elif self.model_name == "voyage":
                    for embedding in response.embeddings:
                        points.append(embedding)
                else:
                    raise ValueError(f"Invalid model name: {self.model_name}")
        except Exception as e:
            print(e)
            # print(compressed_codes)
            exit(-1)
        return points


    def embed_strings(self, sentences):
        return self.embed_codes(sentences)

    def batch_code_summary(self, contexts, padding_value=0):
        return self.embed_codes(contexts)


    def _split_into_batches(self, codes):
        batches = []
        batch = []
        token_count = 0
        for code in codes:
            tokens = len(code.split())
            if token_count + tokens > self.max_tokens:
                batches.append(batch)
                batch = []
                token_count = 0
            batch.append(code)
            token_count += tokens
        if batch:
            batches.append(batch)
        return batches

    def _compress_code(self, code):
        code = re.sub(r'/\*.*?\*/', '', code, flags=re.DOTALL)
        code = re.sub(r'//.*', '', code)
        code = '\n'.join([line.strip() for line in code.splitlines() if line.strip()])
        return code