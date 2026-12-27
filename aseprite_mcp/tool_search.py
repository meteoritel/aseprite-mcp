"""Rank the static catalog independently of pagination and contract rendering."""

from dataclasses import dataclass
from difflib import SequenceMatcher
from operator import attrgetter
import re
from typing import Literal

from .tool_catalog import ToolSpec

type MatchKind = Literal["exact", "intent", "ambiguous", "fallback", "not_found", "browse"]

_TOOL_NAME_QUERY = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)+$")

_STOP_WORDS = frozenset({
    "a", "an", "and", "at", "by", "for", "from", "in", "into", "is", "of",
    "on", "or", "the", "to", "with", "tool", "tools", "aseprite", "my", "please",
})
_SCRIPT_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[\u3400-\u9fff])|(?<=[\u3400-\u9fff])(?=[a-z0-9])")
_READ_INTENT = re.compile(
    r"检查|体检|查看|读取|审阅|预览|接缝|诊断|审计|检测|"
    r"\b(inspect|check|read|audit|preview|review|seams?|diagnose|examine|view)\b"
)
_EXPORT_INTENT = re.compile(r"导出|\b(export|exports|exported|exporting|deliver|delivers)\b")


def _tokens(text: str) -> set[str]:
    tokens = set()
    for word in re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", text.casefold()):
        if word in _STOP_WORDS:
            continue
        if word.isascii():
            if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
                word = word[:-1]
            tokens.add(word)
        elif len(word) <= 2:
            tokens.add(word)
        else:
            tokens.update(word[i:i + 2] for i in range(len(word) - 1))
    return tokens


def _normalize(text: str) -> str:
    text = re.sub(r"第[一二三四五六七八九十百零两\d]+帧", "帧", text.casefold().strip())
    spaced = _SCRIPT_BOUNDARY.sub(" ", text.replace("_", " "))
    return " ".join(spaced.split())


@dataclass(frozen=True, slots=True)
class SearchEntry:
    spec: ToolSpec
    phrases: set[str]
    keywords: set[str]
    context: set[str]

    @classmethod
    def index(cls, spec: ToolSpec, description: str, parameters: dict) -> "SearchEntry":
        phrases = {_normalize(term) for term in (*spec.terms, spec.name)}
        keywords = _tokens(" ".join(phrases))
        context = _tokens(" ".join((spec.category, description.partition("\n")[0], *parameters["properties"])))
        return cls(spec, phrases, keywords, context)


@dataclass(frozen=True, slots=True)
class _Match:
    spec: ToolSpec
    score: int
    covered: int
    phrases: set[str]


def _phrase_in(phrase: str, query: str) -> bool:
    if phrase.isascii():
        return f" {phrase} " in f" {query} "
    return phrase in query


def _fallback(entries: list[SearchEntry], query: str, tokens: set[str], read: bool, export: bool) -> list[ToolSpec]:
    query_words = [word for word in re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", query) if word not in _STOP_WORDS]
    lead = _tokens(query_words[0]) if query_words else set()

    def similarity(entry: SearchEntry) -> float:
        overlap = len(tokens & entry.keywords)
        lead_bonus = 1.0 if lead & entry.keywords else 0.0
        intent_bonus = 1.0 if (export and entry.spec.effect == "write_artifact") else 0.0
        closest = max(SequenceMatcher(None, query, phrase).ratio() for phrase in entry.phrases)
        return overlap * 2.0 + lead_bonus + intent_bonus + closest

    candidates = [entry for entry in entries if not read or entry.spec.effect == "read"]
    return [entry.spec for entry in sorted(candidates, key=similarity, reverse=True)[:3]]


def rank_tools(index: list[SearchEntry], query: str, category: str) -> tuple[MatchKind, list[ToolSpec]]:
    entries = [entry for entry in index if not category or category == entry.spec.category]
    name = query.casefold().strip()
    if not name:
        return "browse", [entry.spec for entry in entries]
    for entry in entries:
        if name == entry.spec.name:
            return "exact", [entry.spec]

    is_tool_name_query = bool(_TOOL_NAME_QUERY.fullmatch(name))
    if is_tool_name_query and category:
        for entry in index:
            if name == entry.spec.name:
                return "not_found", [entry.spec]

    normalized = _normalize(name)
    tokens = _tokens(normalized)
    export = bool(_EXPORT_INTENT.search(normalized)) and not _READ_INTENT.search(normalized)
    read = bool(_READ_INTENT.search(normalized)) or ("半透明" in normalized and not export)
    scored = []
    for entry in entries:
        hits = tokens & entry.keywords
        phrases = {term for term in entry.phrases if _phrase_in(term, normalized)}
        if not hits and not phrases and name != entry.spec.category:
            continue

        # Count residual words and Chinese bigrams even when a shorter phrase matches.
        context = (tokens - hits) & entry.context
        score = 4 * len(hits) + len(context)
        if phrases:
            score += 6 + max(len(_tokens(term)) for term in phrases)
        # In an action-object phrase the last noun can extend a shorter object
        # already matched by the prefix (e.g. 图层组 extends 图层).
        if any(not term.isascii() and normalized.endswith(term) for term in phrases):
            score += 2
        if normalized in phrases:
            score += 8
        if name == entry.spec.category:
            score += 8
        if read and entry.spec.effect == "read":
            score += 4
        if export and entry.spec.effect == "write_artifact":
            score += 4
        scored.append(_Match(entry.spec, score, len(hits | context), phrases))

    if is_tool_name_query:
        if scored:
            scored.sort(key=attrgetter("score"), reverse=True)
            top_score = scored[0].score
            candidates = [match.spec for match in scored if match.score * 3 >= top_score][:5]
        else:
            candidates = _fallback(entries, normalized, tokens, read, export)
        return "not_found", candidates

    if not scored:
        return "fallback", _fallback(entries, normalized, tokens, read, export)
    scored.sort(key=attrgetter("score"), reverse=True)
    top = scored[0]
    if read and top.spec.effect != "read" and normalized not in top.phrases:
        return "fallback", _fallback(entries, normalized, tokens, read, export)
    if export and top.spec.effect != "write_artifact" and normalized not in top.phrases:
        return "fallback", _fallback(entries, normalized, tokens, read, export)
    if not top.phrases and top.covered * 2 <= len(tokens) and name != top.spec.category:
        return "fallback", _fallback(entries, normalized, tokens, read, export)

    # A shared phrase can identify a family without settling the operation within it.
    matches = [top.spec]
    ambiguous = False
    for candidate in scored[1:]:
        if candidate.score * 3 < top.score:
            break
        if not candidate.phrases and top.phrases and candidate.score * 2 < top.score:
            continue
        matches.append(candidate.spec)
        shared_intent = (
            candidate.spec.intent_group == top.spec.intent_group
            and bool(top.phrases) and candidate.phrases == top.phrases
        )
        if candidate.score >= top.score * 0.8 or shared_intent:
            ambiguous = True
    if ambiguous:
        return "ambiguous", matches
    if not top.phrases and (top.covered < len(tokens) or len(tokens) == 1):
        return "fallback", matches
    return "intent", matches
