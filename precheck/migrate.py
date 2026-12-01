"""One-off migration of phase 1 cases (out/uploads/<id>/{pack,policy.pdf} + out/cases/<id>/results) into the
library layout: each distinct policy becomes a saved policy, each case gets case.json and its own pack folder.

    .venv/bin/python -m precheck.migrate

No model call is made: a policy is migrated only if its compiled spec is already cached (every policy that
produced a case was compiled at that time). Anything that cannot be migrated is reported and left untouched.
"""
import json
import shutil
import sys
from pathlib import Path

from precheck.agents import policy as policy_agent
from precheck.core import case_store as cs
from precheck.core import policy_library as lib

UPLOADS = Path("out/uploads")


def _no_model(text: str, ledger=None):
    h = policy_agent.policy_hash(text)
    f = policy_agent.CACHE_DIR / f"{h}.json"
    if not f.exists():
        raise RuntimeError("its compiled rules are not cached")
    return policy_agent.compile_policy(text, ledger=ledger)


def _policy_id(pdf: Path, label: str) -> str:
    text = policy_agent.policy_text(pdf)
    h = policy_agent.policy_hash(text)
    for m in lib.list_policies("published"):
        if m.get("sha") == h:
            return m["id"]
    m = lib.create(pdf.read_bytes(), label, _no_model)
    return lib.publish(m["id"])["id"]


def migrate(label: str = "Imported policy") -> tuple[list[str], list[tuple[str, str]]]:
    done, skipped = [], []
    for d in sorted(cs.ROOT.glob("c-*")):
        if not d.is_dir() or (d / "case.json").exists() or not cs.ID_RE.match(d.name):
            continue
        up = UPLOADS / d.name
        try:
            if not (up / "pack").is_dir() or not (up / "policy.pdf").exists():
                raise RuntimeError("the original files are no longer available")
            if (d / "status.json").exists() and json.loads((d / "status.json").read_text())["state"] == "processing":
                raise RuntimeError("it was still processing")
            pid = _policy_id(up / "policy.pdf", label)
            shutil.copytree(up / "pack", d / "pack")
            t = (d / "status.json").stat().st_mtime if (d / "status.json").exists() else d.stat().st_mtime
            cs._write_new(d.name, {"id": d.name, "name": f"Case {d.name[2:]} (imported)", "policy_id": pid,
                                    "created": t, "updated": t, "results_stale": False})
            done.append(d.name)
        except Exception as e:
            skipped.append((d.name, str(e)))
    return done, skipped


if __name__ == "__main__":
    ok, bad = migrate(sys.argv[1] if len(sys.argv) > 1 else "Imported policy")
    print(f"migrated {len(ok)} case(s)")
    for name, why in bad:
        print(f"skipped {name}: {why}")
