import logging

from openai import OpenAI
import config
import json


class Reflector:
    def __init__(self):
        self.client = OpenAI(api_key=config.openai_api_key)
        self.logger = logging.getLogger(self.__class__.__name__)
        self.queries = []


    def system_prompt(self):
        return """
You are an expert in Java static analysis. Your task is to determine if the program semantic information for the <APIs> in the <Retrieve code snippets> is complete, 
given the context of <Retrieve code snippets>. If not, you'll generate a query to complement the missing information. Think through this process step by step.

Input:
1. <APIs>: List of relevant Java APIs
2. <Retrieve code snippets>: Previous Retrieved code snippets. Every JSON object containing file_path, line_from, line_to, and code

Task:
1. Determine if the <Retrieve code snippets>, in conjunction with the <History Query Results>, provide complete program semantic information.
2. If the information is incomplete, generate a query to complement the missing semantic information.

Guidelines:
- Focus on the semantic completeness of API in <Retrieve code snippets>.
- Do not consider the implementation details of the <APIs>.
- The database has indexed code snippets and related information.
- The generated query should aim to retrieve the missing semantic information.

Response Format:
{
    "answer": "yes" or "no",
    "query": {
        "query": "Java code query to complement missing information (if needed)",
        "file_path": "Related file path for the query"
    },
    "reason": "Explanation for your decision on semantic completeness and the purpose of the generated query"
}

If the answer is "no", generate a Java code query to complement the missing semantic information. The query should target information such as:
- Missing method definitions or calls
- Undefined variables or their declarations
- Incomplete control flow structures
- Missing class or interface definitions
- Other contextual information necessary for complete semantic understanding

The generated query should be designed to retrieve the specific missing information from the codebase.

Do not wrap your response in markdown format.
        
        """

    def format_code_snippets(self, points):
        context = []
        for point in points:
            try:
                d = {"file_path": point.payload['context']['file_path'],
                     "line_from": point.payload['line_from'],
                     "line_to": point.payload['line_to'],
                     "code": point.payload['code']}
                context.append(d)
            except Exception as e:
                self.logger.error("Error in formatting code snippets")
                self.logger.error(point)
                exit(-1)

        return context

    def generate_user_prompt(self, context_logger, api, points):
        context = self.format_code_snippets(points)
        prompt = f"""
        <APIs>: {api} </APIs>\n
        <Retrieve code snippets>: {json.dumps(context)} </Retrieve code snippets>\n
        """
        context_logger.log(f"{Reflector.__name__}/{Reflector.generate_user_prompt.__name__}",
                           f"Reflector generate_user_prompt: {prompt}")

        return prompt

    def parse_response(self, context_logger, response):
        response = json.loads(response)
        context_logger.log(f"{Reflector.__name__}/{Reflector.parse_response.__name__}",
                           f"Reflector parse_response: {response}")

        return response

    def reflect(self, context_logger, library_pov, api, points):
        response = self.client.chat.completions.create(
            model="gpt-4o",
            messages=[{"role": "system", "content": self.system_prompt()},
                      {"role": "user", "content": self.generate_user_prompt(context_logger, api, points)}],
            temperature=0.0,
            response_format={"type": "json_object"}
        )
        return self.parse_response(context_logger, response.choices[0].message.content)
