"""Dependency direction and legacy CLI compatibility inventory."""
import ast
from pathlib import Path
import hashlib

LEGACY=(
    "src/citations/citation_treatment.py","src/citations/citation_resolver.py",
    "src/citations/commercial_citations.py","src/citations/commercial_temporal_ops.py",
    "src/citations/commercial_treatment_ops.py",
    "src/statutes/statute_parser.py","src/statutes/commercial_statute_ops.py",
    "src/statutes/commercial_statute_history_ops.py","src/processing/process_corpus.py",
    "src/ingestion/commercial_intake.py","src/processing/commercial_phase2_gate.py",
)
ALLOWED={"domain":set(),"ports":{"domain"},"application":{"domain","ports"}}

def check_layers(package):
    failures=[]
    for module, allowed in ALLOWED.items():
        tree=ast.parse((package/(module+".py")).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node,ast.Import):
                for a in node.names:
                    if a.name.split(".")[0] not in {"dataclasses","re","typing","__future__"}:
                        failures.append(f"{module}: disallowed import {a.name}")
            elif isinstance(node,ast.ImportFrom):
                if node.level:
                    if node.level!=1 or node.module not in allowed:
                        failures.append(f"{module}: disallowed relative import {node.module}")
                elif (node.module or "").split(".")[0] not in {"dataclasses","re","typing","__future__"}:
                    failures.append(f"{module}: disallowed absolute import {node.module}")
    return failures

def inventory(root):
    entry=[]
    for rel in LEGACY:
        p=root/rel
        entry.append({"path":rel,"exists":p.is_file(),
                      "sha256":hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None})
    failures=check_layers(Path(__file__).parent)
    return {"dependency_violations":failures,"legacy_modules":entry,
            "missing_legacy_modules":[r["path"] for r in entry if not r["exists"]],
            "status":"COMPATIBILITY_REVIEW_REQUIRED" if failures or any(not r["exists"] for r in entry) else "STATIC_CONTRACTS_OK",
            "note":"Presence and static layer audit only. Actual regression and CLI QA are Day 060 evidence."}
