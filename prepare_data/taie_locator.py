"""
Bytecode-level Java API call-site locator powered by Tai-e (ISSTA'23).

Used as the first step of CognixShield's RAG recall to anchor the API search on
*actual* bytecode-resolved call sites rather than on surface-level
embedding similarity. This is the component that makes CognixShield
Java-specific: it relies on the Soot/Tai-e bytecode IR to correctly
handle Java-language-specific resolution rules that text-level matchers
cannot:

  - Method overloading (parseObject(String) vs parseObject(String, Class))
  - Inheritance / interface static dispatch
  - Lambda / method-reference targets
  - Bridge methods generated for generics

This locator does NOT build a call graph, run pointer analysis, or do
reachability analysis. It only uses Tai-e's `ir-dumper` analysis to dump
the IR of every application class, then scans the dumped IR for `invoke*`
statements matching the target API signature.

Requires:
  - Java 11+ on PATH
  - Tai-e fat-jar (configure via TAIE_JAR_PATH env var or constructor arg)
  - java-benchmarks submodule in Tai-e's working directory (for JDK class path)
  - The analyzed project must have compiled .class files
"""

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)


# `invoke*` statement format in Tai-e IR (`*.tir`):
#   [<stmt-idx>@L<source-line>] <opt-result> = invokeXxx [<base>.]<<callee-sig>>(args);
INVOKE_RE = re.compile(
    r"\[(?P<idx>\d+)@L(?P<line>\d+)\]"  # statement index + source line
    r".*?invoke\w+"                        # invoke kind
    r"\s+(?:\$?\w+\.)?"                    # optional base var
    r"<(?P<callee>[^>]+)>"                 # callee signature
)
METHOD_HEADER_RE = re.compile(
    r"^\s{4}(?:public|private|protected|static|final|abstract|synchronized|\s)+.*\(.*\)\s*\{?"
)


class TaieLocator:
    """Locate call sites of a target Java API in compiled bytecode using Tai-e."""

    def __init__(self, taie_jar_path=None, taie_work_dir=None,
                 libs_dir=None, java_version="8", timeout_seconds=600):
        """
        Args:
          taie_jar_path: path to tai-e-all-<version>.jar. Defaults to env
                         TAIE_JAR_PATH, then a sibling Tai-e/ directory.
          taie_work_dir: directory containing java-benchmarks/ submodule.
                         Defaults to the parent dir of taie_jar_path.
          libs_dir:      optional directory of supplementary .jar files
                         (helps Tai-e resolve callee signatures); defaults
                         to env TAIE_LIBS_DIR if set, else None.
          java_version:  Java version of the analyzed program (string,
                         passed to `-java`).
          timeout_seconds: subprocess wall-clock timeout for Tai-e.
        """
        # Defer to CognixShield's config for default paths so a user who just runs
        # `pip install -r requirements.txt && ./setup_taie.sh` does not have to
        # set any environment variable. Each fallback is independent so any
        # combination of (env, config, explicit arg) works.
        if taie_jar_path is None:
            taie_jar_path = os.environ.get("TAIE_JAR_PATH")
        if taie_jar_path is None:
            try:
                import config as _cfg
                taie_jar_path = _cfg.taie_jar_path
            except Exception:
                pass
        if not taie_jar_path:
            raise ValueError("TaieLocator: no taie_jar_path configured "
                             "(set TAIE_JAR_PATH or config.taie_jar_path).")
        self.taie_jar = Path(taie_jar_path).resolve()
        if not self.taie_jar.is_file():
            raise FileNotFoundError(
                f"Tai-e jar not found: {self.taie_jar}. "
                f"Run `./setup_taie.sh` from the project root to fetch it."
            )

        self.taie_work_dir = Path(taie_work_dir).resolve() if taie_work_dir else self.taie_jar.parent
        if not (self.taie_work_dir / "java-benchmarks").is_dir():
            raise FileNotFoundError(
                f"java-benchmarks/ submodule missing under {self.taie_work_dir}. "
                f"Run `./setup_taie.sh` from the project root to fetch it, or: "
                f"cd {self.taie_work_dir} && "
                f"git clone https://github.com/pascal-lab/java-benchmarks"
            )

        if libs_dir is None:
            libs_dir = os.environ.get("TAIE_LIBS_DIR")
        if libs_dir is None:
            try:
                import config as _cfg
                libs_dir = _cfg.taie_libs_dir
            except Exception:
                pass
        self.libs_dir = Path(libs_dir).resolve() if libs_dir and Path(libs_dir).is_dir() else None

        self.java_version = str(java_version)
        self.timeout_seconds = int(timeout_seconds)

    # ---------- target API spec parsing ----------

    @staticmethod
    def _parse_target(api_spec):
        """Parse a target API spec (possibly comma-separated) into match rules.

        Accepted forms per piece:
          - 'pkg.Class.method'    → match by class + method name
          - 'Class.method'        → match by class suffix + method name
          - 'method'              → match by method name only
          - '<full Soot sig>'     → exact match
        """
        targets = []
        for piece in api_spec.split(","):
            p = piece.strip()
            if not p:
                continue
            if p.startswith("<") and p.endswith(">"):
                targets.append({"kind": "exact", "sig": p[1:-1]})
            elif "." in p:
                cls, method = p.rsplit(".", 1)
                targets.append({"kind": "class_method", "cls": cls, "method": method})
            else:
                targets.append({"kind": "method_only", "method": p})
        return targets

    @staticmethod
    def _callee_matches(callee_sig, targets):
        """Check if a Tai-e callee signature matches any target rule."""
        try:
            cls_part, rest = callee_sig.split(": ", 1)
            paren_idx = rest.index("(")
            before_paren = rest[:paren_idx].strip()
            method_name = before_paren.split()[-1]
        except (ValueError, IndexError):
            return False
        for t in targets:
            if t["kind"] == "exact":
                if callee_sig == t["sig"]:
                    return True
            elif t["kind"] == "class_method":
                if method_name == t["method"] and (cls_part == t["cls"] or cls_part.endswith("." + t["cls"])):
                    return True
            elif t["kind"] == "method_only":
                if method_name == t["method"]:
                    return True
        return False

    # ---------- classpath discovery ----------

    @staticmethod
    def discover_class_dir(project_path):
        """Best-effort discovery of a directory containing the project's compiled .class files."""
        project_path = Path(project_path)
        candidates = [
            project_path / "target" / "classes",
            project_path / "build" / "classes" / "java" / "main",
            project_path / "build" / "classes",
            project_path / "out" / "production",
            project_path / "out",
            project_path / "bin",
        ]
        for cand in candidates:
            if cand.is_dir() and any(cand.rglob("*.class")):
                return cand
        # Fallback: shallowest dir containing any .class file (excluding tests)
        class_dirs = {p.parent for p in project_path.rglob("*.class") if "test-classes" not in str(p)}
        if class_dirs:
            return sorted(class_dirs, key=lambda d: len(str(d)))[0]
        return None

    # ---------- Tai-e invocation ----------

    def _dump_ir(self, class_path, output_dir):
        """Run Tai-e's ir-dumper on the given class path."""
        cp_entries = [str(class_path)]
        if self.libs_dir and self.libs_dir.is_dir():
            for jar in sorted(self.libs_dir.glob("*.jar")):
                cp_entries.append(str(jar))
        cp = ":".join(cp_entries)

        cmd = [
            "java", "-jar", str(self.taie_jar),
            "-cp", cp,
            "-acp", str(class_path),
            "--allow-phantom",
            "-a", "ir-dumper",
            "-scope", "APP",
            "--output-dir", str(output_dir),
            "-java", self.java_version,
        ]
        proc = subprocess.run(
            cmd, cwd=str(self.taie_work_dir),
            capture_output=True, text=True, timeout=self.timeout_seconds,
        )
        return proc

    # ---------- IR scanning ----------

    @staticmethod
    def _scan_tir_file(tir_file, targets, class_dir):
        """Yield call-site dicts for one .tir file (skips library-internal classes)."""
        class_name = tir_file.stem
        outer = class_name.split("$")[0]
        # Filter out classes that are not in the application class dir.
        if not (class_dir / (outer.replace(".", "/") + ".class")).exists():
            return

        current_method = None
        with open(tir_file, "r", encoding="utf-8", errors="replace") as f:
            for raw_line in f:
                stripped = raw_line.rstrip()
                if METHOD_HEADER_RE.match(stripped) and "(" in stripped and "invoke" not in stripped:
                    sig = stripped.strip()
                    if sig.endswith("{"):
                        sig = sig[:-1].rstrip()
                    current_method = sig
                    continue
                m = INVOKE_RE.search(stripped)
                if m and TaieLocator._callee_matches(m.group("callee"), targets):
                    yield {
                        "class": class_name,
                        "caller_method": current_method,
                        "line": int(m.group("line")),
                        "stmt_idx": int(m.group("idx")),
                        "callee": m.group("callee"),
                    }

    # ---------- source-file mapping (best effort) ----------

    @staticmethod
    def _resolve_source_path(class_name, project_path):
        """Best-effort: map a fully-qualified class name to a .java file under the project."""
        outer = class_name.split("$")[0]
        parts = outer.split(".")
        file_name = parts[-1] + ".java"
        candidates = list(project_path.rglob(file_name))
        if len(parts) > 1:
            pkg_path = "/".join(parts[:-1])
            preferred = [p for p in candidates if pkg_path in str(p)]
            if preferred:
                return preferred[0]
        return candidates[0] if candidates else None

    # ---------- public API ----------

    def locate(self, project_path, target_api, class_path=None):
        """Find all call sites of `target_api` in the project's compiled bytecode.

        Args:
          project_path: filesystem path to the project root (used for source-file mapping)
          target_api:   API spec — see `_parse_target` for accepted forms
          class_path:   directory of compiled .class files; auto-discovered if None

        Returns:
          {
            "project_path": str,
            "class_path": str,
            "target_api": str,
            "num_classes_scanned": int,
            "num_call_sites": int,
            "call_sites": [
              {"source_file": str|None, "line": int,
               "caller_class": str, "caller_method": str|None,
               "callee": str},
              ...
            ]
          }
        Raises FileNotFoundError if no compiled classes are found.
        """
        project_path = Path(project_path).resolve()
        if not project_path.is_dir():
            raise FileNotFoundError(f"Project path not a directory: {project_path}")

        if class_path is None:
            class_path = self.discover_class_dir(project_path)
            if class_path is None:
                raise FileNotFoundError(
                    f"No compiled .class files found under {project_path}. "
                    "Build the project first (e.g., `mvn compile`) or pass class_path explicitly."
                )
        class_path = Path(class_path)

        targets = self._parse_target(target_api)
        out_dir = Path(tempfile.mkdtemp(prefix="cognixshield-taie-"))
        try:
            proc = self._dump_ir(class_path, out_dir)
            tir_dir = out_dir / "tir"
            if not tir_dir.is_dir():
                log_file = out_dir / "tai-e.log"
                tail = log_file.read_text()[-2000:] if log_file.exists() else proc.stderr[-2000:]
                raise RuntimeError(f"Tai-e produced no IR dump (exit={proc.returncode}). Tail:\n{tail}")

            sites = []
            for tir_file in sorted(tir_dir.glob("*.tir")):
                for site in self._scan_tir_file(tir_file, targets, class_path):
                    site["caller_class"] = site.pop("class")
                    src = self._resolve_source_path(site["caller_class"], project_path)
                    site["source_file"] = str(src.relative_to(project_path)) if src else None
                    sites.append(site)

            return {
                "project_path": str(project_path),
                "class_path": str(class_path),
                "target_api": target_api,
                "num_classes_scanned": len(list(tir_dir.glob("*.tir"))),
                "num_call_sites": len(sites),
                "call_sites": sites,
            }
        finally:
            shutil.rmtree(out_dir, ignore_errors=True)
