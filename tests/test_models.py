import glob, json
import jsonschema
from precheck.core.models import CaseResults

KIT = "starter_kit"


def test_answer_keys_parse_and_match_schema():
    schema = json.load(open(f"{KIT}/result_schema.json"))
    files = glob.glob(f"{KIT}/practice_answer_keys/*.json") + [f"{KIT}/sample_response.json"]
    assert files
    for f in files:
        d = json.load(open(f))
        jsonschema.validate(d, schema)
        CaseResults.model_validate({k: v for k, v in d.items() if k != "also_acceptable"})
