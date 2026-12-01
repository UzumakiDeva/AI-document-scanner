"""Eval harness: score an exported results file against a practice answer key.

Usage:
  python -m evals.score RESULT.json KEY.json
  python -m evals.score RESULTS_DIR KEYS_DIR      # files matched by name (PK-01.json ...)

Matching rules:
- Items are keyed: documents by file, form fields by id, required docs by id, rules by rule_id.
- A field is correct if equal to the key value or listed in the item's `also_acceptable[field]`.
- required_documents.satisfied_by is compared as a set.
- Policy results also check that each key value source (file, page) is cited (traceability).
- "Confident wrong" = a rule/required-doc answered definitively but incorrectly. Per the ground rules
  this costs more than needs_review, so it is reported separately.
"""
import json
import sys
from pathlib import Path

SECTIONS = {
    "documents": ("file", ["type", "belongs_to", "relevant", "date_or_period", "issuer",
                           "legible", "complete", "duplicate_of"]),
    "form_fields": ("id", ["status", "value"]),
    "required_documents": ("id", ["status", "satisfied_by"]),
    "policy_results": ("rule_id", ["result"]),
}
DEFINITIVE_RULE = {"satisfied", "not_satisfied"}


def _norm(field, v):
    if field == "satisfied_by":
        return sorted(v or [])
    if isinstance(v, float) and v == int(v):
        return int(v)
    return v


def _ok(field, got, item):
    want = _norm(field, item.get(field))
    alts = [_norm(field, a) for a in (item.get("also_acceptable") or {}).get(field, [])]
    return _norm(field, got) == want or _norm(field, got) in alts


def _index(case, section):
    if section == "form_fields":
        items = case.get("application_form", {}).get("fields", [])
    else:
        items = case.get(section, [])
    return {i[SECTIONS[section][0]]: i for i in items}


def _src(v):
    s = v.get("source") or {}
    return (s.get("file"), s.get("page"))


def score_case(result, key):
    out = {"sections": {}, "errors": [], "confident_wrong": 0, "sources": [0, 0]}
    for sec, (_, fields) in SECTIONS.items():
        got_i, key_i = _index(result, sec), _index(key, sec)
        ok = total = 0
        for kid, kitem in key_i.items():
            ritem = got_i.get(kid)
            for f in fields:
                total += 1
                if ritem is None:
                    out["errors"].append(f"{sec}[{kid}]: missing item")
                    break
                if _ok(f, ritem.get(f), kitem):
                    ok += 1
                else:
                    out["errors"].append(
                        f"{sec}[{kid}].{f}: got {ritem.get(f)!r}, want {kitem.get(f)!r}")
                    if (sec == "policy_results" and ritem.get(f) in DEFINITIVE_RULE) or \
                       (sec == "required_documents" and f == "status" and ritem.get(f) != "not_required"):
                        out["confident_wrong"] += 1
        for rid in set(got_i) - set(key_i):
            out["errors"].append(f"{sec}[{rid}]: unexpected item")
            total += 1
        out["sections"][sec] = (ok, total)
    if "form_complete" in key.get("summary", {}):
        pass
    # traceability: key value sources must be cited by the result
    for rid, kitem in _index(key, "policy_results").items():
        got = {_src(v) for v in (_index(result, "policy_results").get(rid) or {}).get("values", [])}
        for v in kitem.get("values", []):
            out["sources"][1] += 1
            out["sources"][0] += _src(v) in got
    # summary counts
    ks, rs = key.get("summary", {}), result.get("summary", {})
    out["sections"]["summary"] = (sum(rs.get(k) == v for k, v in ks.items()), len(ks))
    return out


def fmt(case_id, r):
    parts = [f"{s}={a}/{b}" for s, (a, b) in r["sections"].items()]
    sa, sb = r["sources"]
    return f"{case_id}: " + " ".join(parts) + f" sources={sa}/{sb} confident_wrong={r['confident_wrong']}"


def main(argv):
    if len(argv) != 3:
        print(__doc__)
        return 2
    res, key = Path(argv[1]), Path(argv[2])
    pairs = ([(p, key / p.name) for p in sorted(res.glob("*.json"))] if res.is_dir() else [(res, key)])
    tot = {}
    for rp, kp in pairs:
        r = score_case(json.load(open(rp)), json.load(open(kp)))
        print(fmt(kp.stem, r))
        for e in r["errors"]:
            print("   -", e)
        for s, (a, b) in r["sections"].items():
            t = tot.setdefault(s, [0, 0]); t[0] += a; t[1] += b
    print("TOTAL " + " ".join(f"{s}={a}/{b}" for s, (a, b) in tot.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
