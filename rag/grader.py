import logging

from openai import OpenAI
import config
import json

class Grader:
    def __init__(self):
        self.client = OpenAI(api_key=config.openai_api_key)
        self.logger = logging.getLogger(self.__class__.__name__)

    def system_prompt(self):
        return """
               You are a grader assessing relevance of retrieved code snippets to a given POV or APIs. 
               You need to evaluate each retrieved code snippet individually.
               If the retrieved code snippet uses APIs or semantic similar to the POV, grade it as relevant. 
               It does not need to be a stringent test. The goal is to filter out irrelevant code snippet. 
               Give a binary score 'yes' or 'no' score to indicate whether a code snippet is relevant to the POV or APIs.
               Return the scores in a raw JSON format without markdown format. The key is the index of the code snippet and always be an integer,
               and the value is the score.
               User will provide the APIs, POV, and a list of code snippets.
               """

    def generate_user_prompt(self, context_logger, library_pov, api, points):
        d = {}
        for i, point in enumerate(points):
            d[f"{i}"] = point.payload['code']
        prompt = f"""
        APIs: {api}
        Library POV: {library_pov}
        points: {json.dumps(d)}
        """
        context_logger.log(f"{Grader.__name__}/{Grader.generate_user_prompt.__name__}", f"Grader prompt: {prompt}")

        return prompt


    def parse_response(self, context_logger, response):
        try:
            response = json.loads(response)
            context_logger.log(f"{Grader.__name__}/{Grader.grade.__name__}", f"Grader response: {response}")
        except Exception as e:
            print(e)
            print(response)
            exit(-1)
        return response

    def grade(self, context_logger, library_pov, api, points, query):
        response = self.client.chat.completions.create(
            model="gpt-4o",
            messages=[{"role": "system", "content": self.system_prompt()},
                      {"role": "user", "content": self.generate_user_prompt(context_logger, library_pov, api, points)}],
            temperature=0.0,
            response_format={"type": "json_object"}
        )
        return self.parse_response(context_logger, response.choices[0].message.content)
