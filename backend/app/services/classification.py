"""Deterministic, keyword-based task classification.

Always available: used for manual CRUD, and by the AI pipeline as the fallback when it has no
category from a model. Raises ValueError only if the user has no categories at all.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.models.task import Category

_TOKEN_SPLIT = re.compile(r"\s+")


# The chosen category, its keyword score, and which keywords matched. Score 0 means the fallback.
@dataclass
class ClassificationResult:
    category: Category
    score: float
    matched: list[str] = field(default_factory=list)
    source: str = "rule"


def _keyword_score(text: str, keyword: str) -> float:
    # Points for one keyword. A phrase says more than a single word, so it counts double.
    kw = _TOKEN_SPLIT.sub(" ", keyword.lower().strip())
    if not kw:
        return 0.0
    # Word-boundary match; allow separators inside multi-word phrases to be flexible.
    pattern = r"(?<![a-z0-9])" + r"[\s\-]+".join(re.escape(part) for part in kw.split(" ")) + r"(?![a-z0-9])"
    if not re.search(pattern, text):
        return 0.0
    return 3.0 if " " in kw else 1.5


def classify_text(text: str, categories: list[Category], fallback_slug: str = "other") -> ClassificationResult:
    """Pick the category whose keywords match the text best, or the fallback ("other") if none do."""
    lowered = " " + re.sub(r"\s+", " ", (text or "").lower()) + " "
    best: tuple[float, int, int, Category, list[str]] | None = None
    fallback: Category | None = None

    for cat in categories:
        if cat.slug == fallback_slug:
            fallback = cat
        score = 0.0
        matched: list[str] = []
        keywords = list(cat.keywords or [])
        # The category name itself is a weak signal.
        for word in re.findall(r"[a-z]{3,}", cat.name.lower()):
            if word not in {"and", "the", "other"}:
                keywords.append(word)
        seen: set[str] = set()
        for kw in keywords:
            key = kw.lower().strip()
            if not key or key in seen:
                continue
            seen.add(key)
            s = _keyword_score(lowered, key)
            if s > 0:
                score += s
                matched.append(key)
        if score <= 0:
            continue
        # On an equal score the more important category wins, then the one listed first.
        candidate = (score, int(cat.base_weight or 0), -int(cat.sort_order or 0), cat, matched)
        if best is None or candidate[:3] > best[:3]:
            best = candidate

    if best is None or fallback is None and best[0] < 1.5:
        fb = fallback or next((c for c in categories if c.slug == fallback_slug), categories[0] if categories else None)
        if fb is None:
            raise ValueError("No categories configured for user")
        return ClassificationResult(category=fb, score=0.0, matched=[])
    return ClassificationResult(category=best[3], score=best[0], matched=best[4])


def find_category_by_slug(categories: list[Category], slug: str | None) -> Category | None:
    if not slug:
        return None
    for cat in categories:
        if cat.slug == slug:
            return cat
    return None


def find_category_by_name(categories: list[Category], name: str | None) -> Category | None:
    """Find a category by a name written loosely, ignoring case, spaces and punctuation."""
    if not name:
        return None
    target = re.sub(r"[^a-z0-9]+", "", name.lower())
    for cat in categories:
        if re.sub(r"[^a-z0-9]+", "", cat.name.lower()) == target or cat.slug.replace("-", "") == target:
            return cat
    # Loose containment ("emails" -> "emails-communication")
    for cat in categories:
        if target and (target in cat.name.lower().replace(" ", "") or cat.name.lower().replace(" ", "") in target):
            return cat
    return None
