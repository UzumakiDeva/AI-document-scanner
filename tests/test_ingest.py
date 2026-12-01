import glob
import json
from pathlib import Path

from precheck.agents.ingest import detect_gap, ingest_pack, ingest_file, render_page_png

PACKS = sorted(glob.glob("starter_kit/practice_packs/PK-*"))


def test_gap_detection():
    assert detect_gap([(1, 2), (2, 2)], 2) == (False, None)
    assert detect_gap([None], 1) == (False, None)
    assert detect_gap([(1, 3), (3, 3)], 2)[0] is True  # page 2 absent
    assert detect_gap([(1, 2)], 1)[0] is True  # trailing page absent
    assert detect_gap([(2, 2)], 1)[0] is True  # first page absent
    assert detect_gap([(1, 2), (2, 3)], 2)[0] is True  # inconsistent totals


def test_packs_ingest_and_scans_match_text_layer():
    assert PACKS
    for pack in PACKS:
        docs = ingest_pack(pack)
        assert len(docs) == len(list(Path(pack).glob("*.pdf")))
        for d in docs:
            assert d.readable and d.pages and not d.pages_missing, d.file
            # scans are exactly the files named scan_*/upload_*/document_* that carry no text
            assert d.is_scan == (not d.text.strip()), d.file
        # answer keys: every doc is complete in the practice set
        key = json.load(open(f"starter_kit/practice_answer_keys/{Path(pack).name}.json"))
        assert {d.file for d in docs} == {k["file"] for k in key["documents"]}


def test_scan_renders_small_grayscale_png():
    scan = ingest_file("starter_kit/practice_packs/PK-01/scan_0101.pdf")
    assert scan.is_scan
    png = render_page_png("starter_kit/practice_packs/PK-01/scan_0101.pdf", 1)
    assert png[:4] == b"\x89PNG" and len(png) < 600_000


def test_unreadable_pdf(tmp_path):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    d = ingest_file(bad)
    assert not d.readable and d.pages == []
