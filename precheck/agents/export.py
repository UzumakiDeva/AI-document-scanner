"""Export agent (M7): CaseResults -> answer-key-format JSON, validated against result_schema.json."""
import json
from pathlib import Path

import jsonschema

SCHEMA = Path(__file__).resolve().parents[2] / "starter_kit" / "result_schema.json"


def _schema_types() -> set:
    return set(json.loads(SCHEMA.read_text())["properties"]["documents"]["items"]["properties"]["type"]["enum"])


def to_dict(case) -> dict:
    d = json.loads(case.model_dump_json())
    known = _schema_types()
    for x in d["documents"]:   # a document type the policy declared that the results format does not list is `other`
        if x["type"] not in known:
            x["type"] = "other"
    if not d.get("additional_fields"):
        d.pop("additional_fields", None)  # no amendments: the file is exactly what it always was
    if not d.get("additional_documents"):
        d.pop("additional_documents", None)
    return d


def validate(d: dict) -> None:
    jsonschema.validate(d, json.loads(SCHEMA.read_text()))


def write(case, path: str | Path) -> Path:
    d = to_dict(case)
    validate(d)  # never export a file that would not score
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d, indent=2, ensure_ascii=False))
    return p


def run(case, path):
    return write(case, path)
