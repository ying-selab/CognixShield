import os
import sys
import time

# Allow importing CognixShield's top-level `config` regardless of cwd.
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_THIS_DIR))

from anthropic import Anthropic
from openai import OpenAI
import google.generativeai as genai

import config
from tqdm import tqdm

# The system prompt that drives the final vulnerability analysis. The file
# system_prompt.txt next to this module contains the full instruction set ---
# i.e., the vulnerability-class taxonomy, the analysis steps, the output JSON
# schema (with the nested `is_vulnerable` + `analysis` structure), and the
# critical reminders that were iterated for the paper. The `generate_prompt`
# function in prompt_generator_rag.py writes a small placeholder system
# header into each prompt file purely as a delimiter for the
# `=====================` split; we discard that placeholder here and use the
# file-based system prompt instead, so the model always sees the full
# analysis instructions regardless of who edited prompt_generator_rag.py.
SYSTEM_PROMPT_PATH = os.path.join(_THIS_DIR, "system_prompt.txt")

def _load_system_prompt():
    with open(SYSTEM_PROMPT_PATH, "r") as f:
        return f.read()

def _split_user_prompt(prompt):
    """Drop the placeholder system header that prompt_generator_rag wrote,
    keeping only the user-facing API + POV + code snippets section."""
    parts = prompt.split("    =====================", 1)
    return parts[1] if len(parts) > 1 else prompt


def send_4o_prompt(prompt):
    client = OpenAI(api_key=config.openai_api_key)
    system_prompt = _load_system_prompt()
    user_prompt = _split_user_prompt(prompt)
    response = client.chat.completions.create(
        model="gpt-4o",
        messages=[{"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}],
        response_format={"type": "json_object"},
        temperature=0,
        top_p=1,
    )
    return response.choices[0].message.content


def send_o1_prompt(prompt):
    client = OpenAI(api_key=config.openai_api_key)
    system_prompt = _load_system_prompt()
    user_prompt = _split_user_prompt(prompt)
    prompt = f"{system_prompt}\n{user_prompt}"
    response = client.chat.completions.create(
        model="o1-mini",
        messages=[{"role": "user", "content": prompt}],
    )
    return response.choices[0].message.content


def claude_prompt(prompt):
    client = Anthropic(api_key=config.claude_api_key)
    system_prompt = _load_system_prompt()
    user_prompt = _split_user_prompt(prompt)
    response = client.messages.create(
        max_tokens=4096,
        model="claude-3-5-sonnet-20241022",
        system=system_prompt,
        temperature=0.0,
        messages=[{"role": "user", "content": user_prompt}],
    )
    return response.content[0].text


def gemini_prompt(prompt):
    genai.configure(api_key=config.gemini_api_key)
    system_prompt = _load_system_prompt()
    user_prompt = _split_user_prompt(prompt)
    model = genai.GenerativeModel(model_name="gemini-2.0-flash-exp", system_instruction=system_prompt)
    retry_count = 0
    while retry_count < 10:
        try:
            response = model.generate_content(user_prompt)
            return response.text
        except Exception as e:
            retry_count += 1
            print(f"Error: {e}")
            print(f"Retrying... ({retry_count}/10)")
            time.sleep(30)
    raise Exception("Failed to get response")


def send_llama_prompt(prompt):
    client = OpenAI(
        api_key=config.llama_key,
        base_url="https://api.sambanova.ai/v1",
    )
    system_prompt = _load_system_prompt()
    user_prompt = _split_user_prompt(prompt)
    response = client.chat.completions.create(
        model="Meta-Llama-3.1-405B-Instruct",
        messages=[{"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}],
        temperature=0
    )
    return response.choices[0].message.content


if __name__ == "__main__":
    cases = ["insecure", "secure"]
    model = "4o"
    print("model: ", model)
    if model == "4o":
        send_prompt = send_4o_prompt
    elif model == "o1":
        send_prompt = send_o1_prompt
    elif model == "claude":
        send_prompt = claude_prompt
    elif model == "llama":
        send_prompt = send_llama_prompt
    elif model == "gemini":
        send_prompt = gemini_prompt

    max_code_length = 2000

    # Read the prompts produced by prompt_generator_rag.py from CognixShield's
    # output directory, and write responses alongside them.
    prompts_root = os.path.join(config.RAG_RESULTS_DIR, f"max_{max_code_length}")
    responses_root = os.path.join(config.LLM_RESPONSES_DIR,
                                  f"max_{max_code_length}", f"prompt_{model}_responses")

    for case in cases:
        case_dir = os.path.join(prompts_root, case)
        if not os.path.isdir(case_dir):
            print(f"  (skip) no prompts produced for case={case} at {case_dir}")
            continue
        projects = sorted(os.listdir(case_dir))
        for project in tqdm(projects):
            project_path = os.path.join(case_dir, project)
            prompts = [p for p in os.listdir(project_path)
                       if p.endswith(".txt") and "response" not in p]
            for prompt in prompts:
                prompt_path = os.path.join(project_path, prompt)
                with open(prompt_path, "r") as f:
                    prompt_text = f.read()
                resp_dir = os.path.join(responses_root, case, project)
                os.makedirs(resp_dir, exist_ok=True)
                resp_path = os.path.join(resp_dir, f"{prompt}_response.txt")
                if os.path.exists(resp_path):
                    continue
                print(f"Sending prompt for {project}/{prompt}")
                response = send_prompt(prompt_text)
                with open(resp_path, "w") as f:
                    f.write(response)
                time.sleep(2)
