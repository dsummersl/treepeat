from pathlib import Path

import pytest

from treepeat.config import LSHSettings, PipelineSettings, RulesSettings, set_settings
from treepeat.models.similarity import SimilarityResult
from treepeat.pipeline.parse import parse_source_code
from treepeat.pipeline.pipeline import run_pipeline
from treepeat.pipeline.region_extraction import extract_regions
from treepeat.pipeline.rules.engine import RuleEngine, build_default_rules
from treepeat.pipeline.shingle import ASTShingler, _word_windows

MARKDOWN_DIR = Path(__file__).parent.parent.parent / "fixtures" / "markdown"
PARAGRAPHS_A = MARKDOWN_DIR / "paragraphs_a.md"
PARAGRAPHS_B = MARKDOWN_DIR / "paragraphs_b.md"
LISTS_A = MARKDOWN_DIR / "lists_a.md"
LISTS_B = MARKDOWN_DIR / "lists_b.md"


IDENTICAL_PARAGRAPH = {PARAGRAPHS_A: 3, PARAGRAPHS_B: 3}
EDITED_PARAGRAPH = {PARAGRAPHS_A: 12, PARAGRAPHS_B: 12}
UNRELATED_PARAGRAPH = (PARAGRAPHS_A, 21)
IDENTICAL_LIST = {LISTS_A: 3, LISTS_B: 3}
ORDERED_VS_UNORDERED_LIST = {LISTS_A: 13, LISTS_B: 13}
EDITED_LIST = {LISTS_A: 22, LISTS_B: 22}
UNRELATED_LIST = (LISTS_B, 33)


def _detect(similarity: float) -> SimilarityResult:
    set_settings(
        PipelineSettings(
            rules=RulesSettings(additional_regions={"markdown": {"paragraph", "list"}}),
            lsh=LSHSettings(similarity_percent=similarity),
        )
    )
    return run_pipeline(MARKDOWN_DIR)


@pytest.fixture(autouse=True)
def _reset_settings():
    yield
    set_settings(PipelineSettings())


def _grouped(result: SimilarityResult, region_type: str, starts: dict[Path, int]) -> bool:
    for group in result.similar_groups:
        found = {r.path: r.start_line for r in group.regions if r.region_type == region_type and r.path in starts}
        if found == starts:
            return True
    return False


def _in_any_group(result: SimilarityResult, region_type: str, location: tuple[Path, int]) -> bool:
    path, start = location
    return any(
        r.region_type == region_type and r.path == path and r.start_line == start
        for group in result.similar_groups
        for r in group.regions
    )


def test_identical_paragraphs_detected():
    assert _grouped(_detect(1.0), "paragraph", IDENTICAL_PARAGRAPH)


def test_identical_lists_detected():
    assert _grouped(_detect(1.0), "list", IDENTICAL_LIST)


def test_edited_paragraph_not_identical():

    assert not _grouped(_detect(1.0), "paragraph", EDITED_PARAGRAPH)


def test_edited_list_not_identical():
    assert not _grouped(_detect(1.0), "list", EDITED_LIST)


def test_edited_paragraph_detected_at_90():
    assert _grouped(_detect(0.9), "paragraph", EDITED_PARAGRAPH)


def test_edited_list_detected_at_90():
    assert _grouped(_detect(0.9), "list", EDITED_LIST)


def test_ordered_and_unordered_list_with_same_items_detected_at_90():
    assert _grouped(_detect(0.9), "list", ORDERED_VS_UNORDERED_LIST)


def test_identical_matches_still_reported_at_90():
    result = _detect(0.9)
    assert _grouped(result, "paragraph", IDENTICAL_PARAGRAPH)
    assert _grouped(result, "list", IDENTICAL_LIST)


def test_unrelated_paragraph_not_matched():

    assert not _in_any_group(_detect(0.9), "paragraph", UNRELATED_PARAGRAPH)


def test_unrelated_list_not_matched():
    assert not _in_any_group(_detect(0.9), "list", UNRELATED_LIST)


@pytest.mark.parametrize(
    "first,second",
    [
        ("Alpha beta, gamma. Delta epsilon.\n", "Red green, blue. Cyan magenta.\n"),
        ("- one thing here\n- two things here\n", "- red fish swims\n- blue fish swims\n"),
    ],
)
def test_different_text_with_same_structure_has_different_shingles(first, second):
    def shingles(text: str) -> set[str]:
        parsed = parse_source_code(text.encode(), "markdown", Path("x.md"))
        engine = RuleEngine([r for r, _ in build_default_rules()])
        shingler = ASTShingler(rule_engine=engine, k=3)
        contents: set[str] = set()
        for region in extract_regions(parsed, engine):
            engine.reset_identifiers()
            engine.precompute_queries(region.node, "markdown", parsed.source)
            contents.update(s.content for s in shingler.shingle_region(region, parsed.source).shingles.shingles)
        return contents

    assert shingles(first) != shingles(second)


@pytest.mark.parametrize(
    "text,size,expected",
    [
        ("", 3, []),
        ("...", 3, []),
        ("Hello", 3, ["hello"]),
        ("Hello, World", 3, ["hello world"]),
        ("The **quick** brown [fox](url)", 3, ["the quick brown", "quick brown fox", "brown fox url"]),
    ],
)
def test_word_windows(text, size, expected):
    assert _word_windows(text, size) == expected
