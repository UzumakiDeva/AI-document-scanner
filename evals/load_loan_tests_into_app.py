"""Load the loan-policy test policies and packs into a running Precheck app so they can be browsed.
Usage: .venv/bin/python evals/load_loan_tests_into_app.py [http://localhost:8000]"""
import sys, time, json
from pathlib import Path
import requests

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
T = Path("loan_tests")
POLICIES = {"home": ("Home loan policy", "home_loan_policy_v1.pdf"),
            "education": ("Education loan policy", "education_loan_policy_v2.pdf"),
            "gold": ("Gold (jewellery) loan policy", "gold_loan_policy_v1.pdf"),
            "business": ("Business loan policy", "business_loan_policy_v1.pdf"),
            "family": ("Family-sponsored education loan policy", "family_loan_policy_v1.pdf")}
existing = {p["name"]: p for p in requests.get(f"{BASE}/api/policies").json()}
ids = {}
for loan, (name, fn) in POLICIES.items():
    if name in existing and existing[name]["status"] == "published":
        ids[loan] = existing[name]["id"]; print("policy exists", name); continue
    r = requests.post(f"{BASE}/api/policies", data={"name": name}, files={"file": (fn, (T / "policies" / fn).read_bytes())}, timeout=600)
    r.raise_for_status(); pid = r.json()["id"]
    requests.post(f"{BASE}/api/policies/{pid}/publish").raise_for_status()
    ids[loan] = pid; print("policy", name, pid)
have = {c["name"] for c in requests.get(f"{BASE}/api/cases").json()}
for loan in POLICIES:
    for pack in sorted((T / "packs" / loan).iterdir()):
        name = f"{loan.title()} {pack.name}"
        if name in have: continue
        files = [("files", (f.name, f.read_bytes())) for f in sorted(pack.iterdir()) if f.is_file()]
        r = requests.post(f"{BASE}/api/cases", data={"name": name, "policy_id": ids[loan]}, files=files)
        print(name, r.status_code, r.json().get("id"))
