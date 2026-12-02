"""Upload the practice packs as a LangSmith dataset (idempotent).

One example per pack. Inputs hold only the pack NAME (the PDFs never leave this machine); the reference
output is the answer key. SYNTHETIC DATA ONLY: this refuses anything that is not a practice pack with a key.

Usage:
  python -m evals.langsmith_dataset              # create/update dataset "precheck-practice-packs"
  python -m evals.langsmith_dataset --dry-run    # show what would be uploaded
Needs LANGSMITH_API_KEY (and optionally LANGSMITH_ENDPOINT) in the environment.
"""
import argparse
import json
import re
from pathlib import Path

DATASET = "precheck-practice-packs"
KIT = Path("starter_kit")
PACK_RE = re.compile(r"^PK-\d{2}$")


def build_examples(kit: Path = KIT) -> list[dict]:
    out = []
    for pack in sorted((kit / "practice_packs").glob("PK-*")):
        key = kit / "practice_answer_keys" / f"{pack.name}.json"
        if not PACK_RE.match(pack.name) or not pack.is_dir() or not key.exists():
            raise SystemExit(f"{pack.name}: not a practice pack with an answer key; refusing to upload")
        out.append({"inputs": {"pack": pack.name}, "outputs": json.loads(key.read_text()),
                    "metadata": {"policy": "policy_v1", "synthetic": True}})
    return out


def sync(client, examples: list[dict], name: str = DATASET) -> dict:
    """Create the dataset and any missing example; update an example whose answer key changed."""
    created_ds = not client.has_dataset(dataset_name=name)
    if created_ds:
        client.create_dataset(name, description="Precheck practice packs (synthetic) with answer keys for policy v1")
    have = {} if created_ds else {e.inputs.get("pack"): e for e in client.list_examples(dataset_name=name)}
    new = [e for e in examples if e["inputs"]["pack"] not in have]
    changed = [(have[e["inputs"]["pack"]].id, e) for e in examples
               if e["inputs"]["pack"] in have and have[e["inputs"]["pack"]].outputs != e["outputs"]]
    if new:
        client.create_examples(dataset_name=name, examples=new)
    for example_id, e in changed:
        client.update_example(example_id, outputs=e["outputs"])
    return {"dataset": name, "dataset_created": created_ds, "examples_created": len(new),
            "examples_updated": len(changed), "examples_unchanged": len(examples) - len(new) - len(changed)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--name", default=DATASET)
    a = ap.parse_args(argv)
    examples = build_examples()
    if a.dry_run:
        print(f"would upload {len(examples)} examples to {a.name!r}:", [e["inputs"]["pack"] for e in examples])
        return 0
    from langsmith import Client
    print(sync(Client(), examples, a.name))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
