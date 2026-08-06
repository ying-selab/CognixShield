import csv
import json
import os
import sys
from tree_sitter import Language, Parser
import tree_sitter_java as java
from tqdm import tqdm

# Allow importing CognixShield's top-level `config` regardless of cwd.
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_THIS_DIR))
import config

MAX_CODE_LENGTH = 2000

def get_node_code(node, code_bytes):
    return code_bytes[node.start_byte:node.end_byte].decode('utf-8')

def extract_method_details(node, code_bytes):
    method_name = ""
    return_type = ""
    parameters = []
    modifiers = []

    for child in node.children:
        if child.type == 'modifiers':
            for modifier in child.children:
                if modifier.type != ',':
                    modifiers.append(get_node_code(modifier, code_bytes))
        elif child.type == 'type_parameters':
            continue
        elif child.type == 'type':
            return_type = get_node_code(child, code_bytes)
        elif child.type == 'identifier':
            method_name = get_node_code(child, code_bytes)
        elif child.type == 'formal_parameters':
            for param in child.children:
                if param.type == 'formal_parameter':
                    param_type = ""
                    param_name = ""
                    for param_child in param.children:
                        if param_child.type == 'type':
                            param_type = get_node_code(param_child, code_bytes)
                        elif param_child.type == 'variable_declarator_id':
                            param_name = get_node_code(param_child, code_bytes)
                    if param_type and param_name:
                        parameters.append({
                            "type": param_type,
                            "name": param_name
                        })

    modifiers_str = ' '.join(modifiers)
    parameters_str = ', '.join([f"{param['type']} {param['name']}" for param in parameters])
    method_signature = f"{modifiers_str} {return_type} {method_name}({parameters_str})".strip()

    return {
        "method_name": method_name,
        "return_type": return_type,
        "parameters": parameters,
        "signature": method_signature
    }

def extract_field_details(node, code_bytes):
    field_type = ""
    field_names = []
    modifiers = []

    for child in node.children:
        if child.type == 'modifiers':
            for modifier in child.children:
                if modifier.type != ',':
                    modifiers.append(get_node_code(modifier, code_bytes))
        elif child.type == 'type':
            field_type = get_node_code(child, code_bytes)
        elif child.type == 'variable_declarator':
            for var_child in child.children:
                if var_child.type == 'identifier':
                    field_names.append(get_node_code(var_child, code_bytes))
    modifiers_str = ' '.join(modifiers)
    field_signature = f"{modifiers_str} {field_type} {' , '.join(field_names)}".strip()

    return {
        "field_type": field_type,
        "field_names": field_names,
        "signature": field_signature
    }

def extract_comments(node, code_bytes):
    comments = []
    current = node.prev_sibling
    while current and current.type in ['line_comment', 'block_comment']:
        comments.insert(0, get_node_code(current, code_bytes).strip())
        current = current.prev_sibling
    if comments:
        return "\n".join(comments)
    return None

def traverse_with_comments(node, code_bytes, context, results):
    node_code = get_node_code(node, code_bytes)
    node_length = len(node_code)

    if node.type == 'method_declaration':
        method_details = extract_method_details(node, code_bytes)

        docstring = extract_comments(node, code_bytes)

        node_dict = {
            "type": "MethodDeclaration",
            "code": node_code,
            "line_from": node.start_point[0] + 1,
            "line_to": node.end_point[0] + 1,
            "docstring": docstring,
            "context": context.copy(),
        }
        node_dict["context"]["method_details"] = method_details

        results.append(node_dict)

        return

    if node.type == 'field_declaration':
        field_details = extract_field_details(node, code_bytes)

        docstring = extract_comments(node, code_bytes)

        node_dict = {
            "type": "FieldDeclaration",
            "code": node_code,
            "line_from": node.start_point[0] + 1,
            "line_to": node.end_point[0] + 1,
            "docstring": docstring,
            "context": context.copy(),
        }
        node_dict["context"]["field_details"] = field_details
        node_dict["context"]["module"] = context.get("class_name", "")

        results.append(node_dict)

        return

    if node_length > MAX_CODE_LENGTH:
        for child in node.children:
            traverse_with_comments(child, code_bytes, context, results)
    else:
        docstring = extract_comments(node, code_bytes)

        node_dict = {
            "type": node.type.capitalize(), 
            "code": node_code,
            "line_from": node.start_point[0] + 1, 
            "line_to": node.end_point[0] + 1,
            "docstring": docstring,
            "context": context.copy()
        }

        if node.type == 'class_declaration':
            class_name = None
            for child in node.children:
                if child.type == 'identifier':
                    class_name = get_node_code(child, code_bytes)
                    break
            if class_name:
                node_dict["context"]["class_name"] = class_name

        results.append(node_dict)

        return

def parse_java(java_file_path, parsed_results):
    language = Language(java.language())
    parser = Parser(language)
    # java.scm lives next to this script.
    with open(os.path.join(_THIS_DIR, "java.scm")) as _scm_f:
        scm = _scm_f.read()
    query = language.query(scm)

    with open(java_file_path, 'r', encoding='utf8', errors='replace') as f:
        code = f.read()

    tree = parser.parse(bytes(code, "utf8"))
    root_node = tree.root_node
    captures = query.captures(tree.root_node)

    file_info = {
        "file_path": java_file_path,
        "file_name": os.path.basename(java_file_path),
    }

    code_bytes = bytes(code, "utf8")

    traverse_with_comments(root_node, code_bytes, file_info, parsed_results)

def parse_project(path):
    parsed_results = []
    for root, dirs, files in os.walk(path):
        for file in files:
            if file.endswith(".java"):
                java_file_path = os.path.join(root, file)
                if "/src/test/" in java_file_path or "tests/" in java_file_path or "evosuite" in java_file_path: continue
                parse_java(java_file_path, parsed_results)
    return parsed_results


if __name__ == "__main__":
    # Read the project list from CognixShield's repo.csv (path absolute,
    # resolved via config.REPO_CSV) and write JSON chunks under the
    # project's output dir.
    out_root = os.path.join(config.CHUNKS_DIR, f"max_{MAX_CODE_LENGTH}")
    os.makedirs(out_root, exist_ok=True)

    with open(config.REPO_CSV, "r") as f:
        rows = list(csv.DictReader(f))
    for row in tqdm(rows):
        project_name = row["project"].strip()
        # Relative paths in repo.csv are interpreted relative to the
        # CognixShield root, so the bundled `test_data/commerce` entry
        # works on any machine.
        path = config.resolve_project_path(row["local"].strip())

        parsed_results = parse_project(path)
        json_output = json.dumps(parsed_results, indent=4, ensure_ascii=False)

        output_file_path = os.path.join(out_root, f"{project_name}.json")
        with open(output_file_path, "w", encoding='utf-8') as f:
            f.write(json_output)
        print(f"  wrote {output_file_path}")
