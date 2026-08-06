import json
import logging
import os


class ContextLogger:
    context = []
    log_path = ""
    def __init__(self, log_name):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.log_path = log_name

    def log(self, component, message):
        log = {
            "component": component,
            "message": message
        }
        self.context.append(log)
        self.logger.info(f"ContextLogger log: {log}")

    def dump(self, project):
        os.makedirs(self.log_path, exist_ok=True)
        with open(f"{self.log_path}/{project}_context.json", "w") as f:
            f.write(json.dumps(self.context))
        self.context = []
