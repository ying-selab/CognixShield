import json
import logging

from openai import OpenAI

import config


class QueryRewriter:
    def __init__(self):
        self.client = OpenAI(api_key=config.openai_api_key)
        self.logger = logging.getLogger(self.__class__.__name__)

    def system_prompt(self):
        # Inline system prompt specific to query rewriting.
        # (The shared rag/system_prompt.txt is for the final vulnerability
        # analysis step in send_prompt.py, not for query rewriting.)
        return """
               You are a query rewriter to rewrite the queries for a given project.
               The target database is qdrant and it is a vector db that stores the Java code snippets.
               Since the embedding is used, the query should be in the form of Java code snippets.
               The goal is to rewrite a query that can retrieve code snippets that are relevant to the project.
               Your response should be in a raw JSON format without markdown format.
               {
                     "query": "the rewritten query",
                     "reason": "The reason why you rewrite the query."
                }
               """

    def generate_user_prompt(self, context_logger, query, code_snippet):
        prompt = f"""
        query: {query}
        """
        context_logger.log(f"{QueryRewriter.__name__}/{QueryRewriter.generate_user_prompt.__name__}", f"QueryRewriter prompt: {prompt}")
        return prompt

    def parse_response(self, context_logger, response):
        try:
            response = json.loads(response)
            context_logger.log(f"{QueryRewriter.__name__}/{QueryRewriter.parse_response.__name__}", f"QueryRewriter response: {response}")
        except Exception as e:
            # try to remove the markdown format and parse it again
            try:
                response = response.replace("```json", "")
                response = response.replace("```", "")
                response = json.loads(response)
                context_logger.log(f"{QueryRewriter.__name__}/{QueryRewriter.parse_response.__name__}", f"QueryRewriter response: {response}")
            except Exception as e:
                print(response)
                context_logger.error(f"Error in parsing response: {response}")
                exit(-1)
        return response

    def rewrite(self, context_logger, query, code_snippet):
        response = self.client.chat.completions.create(
            model="gpt-4o",
            messages=[{"role": "system", "content": self.system_prompt()},
                      {"role": "user", "content": self.generate_user_prompt(context_logger, query, code_snippet)}],
            temperature=0.0,
            response_format={ "type": "json_object" },
        )
        return self.parse_response(context_logger, response.choices[0].message.content)