from pathlib import Path

import pytest

from treepeat.config import LSHSettings, PipelineSettings, RulesSettings, set_settings
from treepeat.models.similarity import SimilarityResult
from treepeat.pipeline.parse import parse_source_code
from treepeat.pipeline.pipeline import run_pipeline
from treepeat.pipeline.region_extraction import extract_regions
from treepeat.pipeline.rules.engine import RuleEngine, build_default_rules
from treepeat.pipeline.shingle import ASTShingler, _word_windows

PROSE_DIR = Path(__file__).parent.parent.parent / "fixtures" / "markdown" / "prose"


def _block(name: str) -> str:
    return (PROSE_DIR / f"{name}.md").read_text()


def _numbered(text: str) -> str:
    return "".join(f"{i}. {line[2:]}\n" for i, line in enumerate(text.splitlines(), 1))


DOCUMENTS: dict[str, list[tuple[str, str]]] = {
    "a.md": [
        ("install", _block("install")),
        ("configuration", _block("configuration")),
        ("weather", _block("weather")),
        ("setup", _block("setup")),
        ("release", _block("release")),
        ("review", _block("review")),
    ],
    "b.md": [
        ("install", _block("install")),
        ("configuration", _block("configuration").replace("precedence", "priority")),
        ("setup", _block("setup")),
        ("release", _numbered(_block("release"))),
        ("review", _block("review").replace("sample", "example")),
        ("groceries", _block("groceries")),
    ],
}


def _write_document(path: Path, sections: list[tuple[str, str]]) -> dict[str, int]:
    lines: list[str] = []
    starts: dict[str, int] = {}
    for name, body in sections:
        lines += [f"## {name.title()}", ""]
        starts[name] = len(lines) + 1
        lines += [*body.splitlines(), ""]
    path.write_text("\n".join(lines))
    return starts


@pytest.fixture(scope="module")
def corpus(tmp_path_factory) -> tuple[Path, dict[str, dict[str, int]]]:
    root = tmp_path_factory.mktemp("markdown_prose")
    starts = {name: _write_document(root / name, sections) for name, sections in DOCUMENTS.items()}
    return root, starts


@pytest.fixture
def detect(corpus):
    root, _ = corpus

    def run(similarity: float) -> SimilarityResult:
        set_settings(
            PipelineSettings(
                rules=RulesSettings(additional_regions={"markdown": {"paragraph", "list"}}),
                lsh=LSHSettings(similarity_percent=similarity),
            )
        )
        return run_pipeline(root)

    yield run
    set_settings(PipelineSettings())


@pytest.fixture
def where(corpus):
    root, starts = corpus

    def locate(section: str, *docs: str) -> dict[Path, int]:
        return {root / doc: starts[doc][section] for doc in docs or tuple(DOCUMENTS)}

    return locate


def _grouped(result: SimilarityResult, region_type: str, starts: dict[Path, int]) -> bool:
    for group in result.similar_groups:
        found = {r.path: r.start_line for r in group.regions if r.region_type == region_type and r.path in starts}
        if found == starts:
            return True
    return False


def _in_any_group(result: SimilarityResult, region_type: str, location: dict[Path, int]) -> bool:
    ((path, start),) = location.items()
    return any(
        r.region_type == region_type and r.path == path and r.start_line == start
        for group in result.similar_groups
        for r in group.regions
    )


def test_identical_paragraphs_detected(detect, where):
    assert _grouped(detect(1.0), "paragraph", where("install"))


def test_identical_lists_detected(detect, where):
    assert _grouped(detect(1.0), "list", where("setup"))


def test_edited_paragraph_not_identical(detect, where):
    assert not _grouped(detect(1.0), "paragraph", where("configuration"))


def test_edited_list_not_identical(detect, where):
    assert not _grouped(detect(1.0), "list", where("review"))


def test_edited_paragraph_detected_at_90(detect, where):
    assert _grouped(detect(0.9), "paragraph", where("configuration"))


def test_edited_list_detected_at_90(detect, where):
    assert _grouped(detect(0.9), "list", where("review"))


def test_ordered_and_unordered_list_with_same_items_detected_at_90(detect, where):
    assert _grouped(detect(0.9), "list", where("release"))


def test_identical_matches_still_reported_at_90(detect, where):
    result = detect(0.9)
    assert _grouped(result, "paragraph", where("install"))
    assert _grouped(result, "list", where("setup"))


def test_unrelated_paragraph_not_matched(detect, where):
    assert not _in_any_group(detect(0.9), "paragraph", where("weather", "a.md"))


def test_unrelated_list_not_matched(detect, where):
    assert not _in_any_group(detect(0.9), "list", where("groceries", "b.md"))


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
