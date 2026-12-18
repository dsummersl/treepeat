import logging
import re
import sys
from collections import deque
from pathlib import Path
from typing import Iterable, cast

from tqdm import tqdm
from tree_sitter import Node

from treepeat.models.ast import ParsedFile
from treepeat.models.normalization import NodeRepresentation, SkipNode
from treepeat.models.shingle import CompactShingleList, Shingle, ShingledRegion, ShingleList
from treepeat.pipeline.languages import LANGUAGE_CONFIGS
from treepeat.pipeline.region_extraction import ExtractedRegion
from treepeat.pipeline.rules.engine import RuleEngine
from treepeat.pipeline.rules.models import SkipNodeException

logger = logging.getLogger(__name__)

__all__ = ["ASTShingler", "shingle_regions"]


MAX_NODE_VALUE_LENGTH = 50

_WORD_RE = re.compile(r"\w+")
TEXT_NODE_NAME = "text"


def _word_windows(text: str, size: int) -> list[str]:

    words = _WORD_RE.findall(text.lower())
    if not words:
        return []
    size = min(size, len(words))
    return [" ".join(words[i : i + size]) for i in range(len(words) - size + 1)]


class ASTShingler:
    def __init__(
        self,
        rule_engine: RuleEngine,
        k: int = 3,
        symbols: dict[str, str] | None = None,
    ):

        if k < 1:
            raise ValueError("k must be at least 1")
        self.rule_engine = rule_engine
        self.k = k
        self.symbols = symbols
        self._text_node_types: dict[str, frozenset[str]] = {}

    def _text_windows(self, node: Node, language: str, source: bytes) -> list[str] | None:

        if language not in self._text_node_types:
            config = LANGUAGE_CONFIGS.get(language)
            self._text_node_types[language] = config.get_text_node_types() if config else frozenset()
        if node.type not in self._text_node_types[language]:
            return None
        text = source[node.start_byte : node.end_byte].decode("utf-8", errors="ignore")
        return _word_windows(text, self.k)

    def _extract_compact(self, root: Node, language: str, source: bytes, skip_root: bool = False) -> list[str]:

        assert self.symbols is not None
        symbols = self.symbols
        contents: list[str] = []
        path: list[str] = []

        def emit() -> None:
            if len(path) >= self.k:
                content = "→".join(path[-self.k :])
                contents.append(symbols.setdefault(content, content))

        def traverse(node: Node) -> None:
            try:
                name, value = self._apply_rules(
                    node, node.type, self._extract_node_value(node, source), language, source, root
                )
            except SkipNodeException:
                return
            windows = self._text_windows(node, language, source)
            path.append(name if windows is not None or not value else f"{name}({value})")
            emit()
            if windows is None:
                for child in node.children:
                    traverse(child)
            else:
                for window in windows:
                    path.append(f"{TEXT_NODE_NAME}({window})")
                    emit()
                    path.pop()
            path.pop()

        for start in root.children if skip_root else [root]:
            traverse(start)
        return contents

    def _shingle_compact_region(self, extracted: ExtractedRegion, source: bytes) -> ShingledRegion:
        if extracted.injected_tree is not None:
            assert extracted.injected_source is not None and extracted.injected_language is not None
            contents = self._extract_compact(
                extracted.injected_tree.root_node,
                extracted.injected_language,
                extracted.injected_source,
                skip_root=True,
            )
            return ShingledRegion(region=extracted.region, shingles=CompactShingleList.from_contents(contents))
        nodes = extracted.nodes if extracted.nodes is not None else [extracted.node]
        contents = []
        for node in nodes:
            contents.extend(self._extract_compact(node, extracted.region.language, source))
        return ShingledRegion(region=extracted.region, shingles=CompactShingleList.from_contents(contents))

    def _shingle_injected_region(self, extracted_region: ExtractedRegion) -> list[Shingle]:
        injected_tree = extracted_region.injected_tree
        injected_language = extracted_region.injected_language
        injected_source = extracted_region.injected_source

        assert injected_tree is not None, "injected_tree must be set for injected regions"
        assert injected_language is not None and injected_source is not None, (
            "injected_language and injected_source must be set when injected_tree is set"
        )

        # WHY: standalone regions never include the wrapper root (source_file, module), so skip it to match them.
        return self._extract_shingles(
            injected_tree.root_node,
            injected_language,
            injected_source,
            skip_root=True,
        )

    def _shingle_section_region(self, nodes: list[Node], language: str, source: bytes) -> list[Shingle]:
        all_shingles: list[Shingle] = []
        for node in nodes:
            all_shingles.extend(self._extract_shingles(node, language, source))
        return all_shingles

    def shingle_region(self, extracted_region: ExtractedRegion, source: bytes) -> ShingledRegion:
        if self.symbols is not None:
            return self._shingle_compact_region(extracted_region, source)
        region = extracted_region.region

        if extracted_region.injected_tree is not None:
            shingles = self._shingle_injected_region(extracted_region)
        elif extracted_region.nodes is not None:
            shingles = self._shingle_section_region(extracted_region.nodes, region.language, source)
        else:
            start_line, end_line = (
                (region.start_line, region.end_line) if region.region_type == "lines" else (None, None)
            )
            shingles = self._extract_shingles(
                extracted_region.node,
                region.language,
                source,
                start_line=start_line,
                end_line=end_line,
            )

        logger.debug(
            "Extracted %d shingle(s) from %s (k=%d)",
            len(shingles),
            region.region_name,
            self.k,
        )

        return ShingledRegion(
            region=region,
            shingles=ShingleList(shingles=shingles),
        )

    def _extract_node_value(self, node: Node, source: bytes) -> str | None:
        if len(node.children) != 0:
            return None

        text = source[node.start_byte : node.end_byte].decode("utf-8", errors="ignore")
        text = text.replace("→", "->").replace("\n", "\\n").replace("\t", "\\t")

        if len(text) > MAX_NODE_VALUE_LENGTH:
            text = text[:MAX_NODE_VALUE_LENGTH]

        return text

    def _apply_rules(
        self,
        node: Node,
        name: str,
        value: str | None,
        language: str,
        source: bytes,
        root: Node,
    ) -> tuple[str, str | None]:

        rule_name, rule_value = self.rule_engine.apply_rules(node, language, name, root)
        if rule_name is not None:
            name = rule_name
        if rule_value is not None:
            value = rule_value
        return name, value

    def _get_node_representation(
        self,
        node: Node,
        language: str,
        source: bytes,
        root: Node,
    ) -> NodeRepresentation:

        name = node.type
        value = self._extract_node_value(node, source)
        try:
            name, value = self._apply_rules(node, name, value, language, source, root)
        except SkipNodeException as sne:
            raise SkipNode(f"Node type '{name}' skipped by rule") from sne
        return NodeRepresentation(name=name, value=value)

    def _extract_shingles(
        self,
        root: Node,
        language: str,
        source: bytes,
        start_line: int | None = None,
        end_line: int | None = None,
        skip_root: bool = False,
    ) -> list[Shingle]:

        shingles: list[Shingle] = []

        def emit(path: deque[tuple[NodeRepresentation, Node]]) -> None:
            if len(path) < self.k:
                return
            shingle_path = list(path)[-self.k :]
            shingle_content = "→".join(str(node_repr) for node_repr, _ in shingle_path)
            last_node = shingle_path[-1][1]
            shingles.append(
                Shingle(
                    content=shingle_content,
                    start_line=last_node.start_point[0] + 1,
                    end_line=last_node.end_point[0] + 1,
                )
            )

        def traverse(node: Node, path: deque[tuple[NodeRepresentation, Node]]) -> None:

            try:
                node_repr = self._get_node_representation(node, language, source, root)
            except SkipNode:
                return

            windows = self._text_windows(node, language, source)
            if windows is not None:
                node_repr = NodeRepresentation(name=node_repr.name)
            path.append((node_repr, node))
            emit(path)

            if windows is None:
                for child in node.children:
                    traverse(child, path)
            else:
                for window in windows:
                    path.append((NodeRepresentation(name=TEXT_NODE_NAME, value=window), node))
                    emit(path)
                    _ = path.pop()

            _ = path.pop()

        for start in root.children if skip_root else [root]:
            traverse(start, deque())
        return shingles


def _shingle_single_region(
    extracted_region: ExtractedRegion,
    path_to_source: dict[Path, bytes],
    shingler: ASTShingler,
) -> ShingledRegion | None:

    source: bytes | None
    if extracted_region.injected_source is not None:
        source = extracted_region.injected_source
    else:
        source = path_to_source.get(extracted_region.region.path)

    if source is None:
        logger.error(
            "Source not found for region %s in %s",
            extracted_region.region.region_name,
            extracted_region.region.path,
        )
        return None

    shingler.rule_engine.reset_identifiers()

    if extracted_region.injected_tree is not None:
        assert extracted_region.injected_language is not None
        shingler.rule_engine.precompute_queries(
            extracted_region.injected_tree.root_node,
            extracted_region.injected_language,
            source,
        )
    else:
        shingler.rule_engine.precompute_queries(extracted_region.node, extracted_region.region.language, source)

    return shingler.shingle_region(extracted_region, source)


def _get_region_shingling_iterable(
    extracted_regions: list[ExtractedRegion],
    progress: bool,
) -> Iterable[ExtractedRegion]:
    if progress:
        return cast(
            Iterable[ExtractedRegion],
            tqdm(extracted_regions, desc="Shingling", unit="region", file=sys.stderr),
        )
    return extracted_regions


def _append_shingled_region(
    extracted_region: ExtractedRegion,
    path_to_source: dict[Path, bytes],
    shingler: ASTShingler,
    shingled_regions: list[ShingledRegion],
) -> int:
    shingled_region = _shingle_single_region(extracted_region, path_to_source, shingler)
    if shingled_region is None:
        return 1
    shingled_regions.append(shingled_region)
    return 0


def _log_region_shingling_error(extracted_region: ExtractedRegion, error: Exception) -> None:
    logger.error(
        "Failed to shingle region %s in %s: %s",
        extracted_region.region.region_name,
        extracted_region.region.path,
        error,
    )


def shingle_regions(
    extracted_regions: list[ExtractedRegion],
    parsed_files: list[ParsedFile],
    rule_engine: RuleEngine,
    k: int = 3,
    progress: bool = False,
    symbols: dict[str, str] | None = None,
) -> list[ShingledRegion]:
    logger.info(
        "Shingling %d region(s) across %d file(s) with k=%d",
        len(extracted_regions),
        len(parsed_files),
        k,
    )

    path_to_source = {pf.path: pf.source for pf in parsed_files}
    shingler = ASTShingler(rule_engine=rule_engine, k=k, symbols=symbols)
    shingled_regions: list[ShingledRegion] = []
    filtered_count = 0
    iterable = _get_region_shingling_iterable(extracted_regions, progress)

    for extracted_region in iterable:
        try:
            filtered_count += _append_shingled_region(
                extracted_region,
                path_to_source,
                shingler,
                shingled_regions,
            )
        except Exception as e:
            _log_region_shingling_error(extracted_region, e)

    logger.info(
        "Shingling complete: %d region(s) shingled, %d filtered",
        len(shingled_regions),
        filtered_count,
    )
    return shingled_regions
