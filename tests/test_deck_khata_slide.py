"""Regression tests: the analysis deck previously had no khata/credit
slide at all. Confirms the slide exists and shows real outstanding
balances. Reads the generated .pptx back with python-pptx directly (a
project dependency already in requirements.txt) rather than shelling out
to external tools like markitdown or a sandbox-only validation script —
this must run correctly on a plain clone of the repo, not just here."""
from datetime import date

from pptx import Presentation


def _all_text(path: str) -> str:
    prs = Presentation(path)
    chunks = []
    for slide in prs.slides:
        for shape in slide.shapes:
            if shape.has_text_frame:
                chunks.append(shape.text_frame.text)
            if shape.has_table:
                for row in shape.table.rows:
                    for cell in row.cells:
                        chunks.append(cell.text)
    return "\n".join(chunks)


def test_deck_includes_khata_slide_with_real_data(isolated_db, tmp_path):
    khata = isolated_db["khata"]
    khata.charge_khata("Sharma", 1000)
    khata.charge_khata("Kumar", 500)
    khata.settle_khata("Sharma", 200)

    from src.tools.documents_deck import generate_analysis_deck
    path = generate_analysis_deck(date.today(), date.today(), output_dir=str(tmp_path))
    text = _all_text(path)

    assert "Customer Credit (Khata)" in text
    assert "Sharma" in text and "Rs. 800.00" in text
    assert "Kumar" in text and "Rs. 500.00" in text
    assert "Total outstanding: Rs. 1,300.00" in text


def test_deck_khata_slide_handles_no_accounts(isolated_db, tmp_path):
    from src.tools.documents_deck import generate_analysis_deck
    path = generate_analysis_deck(date.today(), date.today(), output_dir=str(tmp_path))
    text = _all_text(path)

    assert "Customer Credit (Khata)" in text
    assert "No customers currently have an outstanding khata balance." in text


def test_deck_opens_cleanly_and_has_seven_slides(isolated_db, tmp_path):
    """A basic structural sanity check that doesn't need any external
    tooling: the file must at least open as valid OOXML via python-pptx
    and contain the expected slide count (title, overview, top items,
    payment mode, individual purchases, khata, stock health)."""
    from src.tools.documents_deck import generate_analysis_deck
    path = generate_analysis_deck(date.today(), date.today(), output_dir=str(tmp_path))

    prs = Presentation(path)
    assert len(prs.slides) == 7
