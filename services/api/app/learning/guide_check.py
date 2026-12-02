"""Is a slide's explanation whole?

A model's reply can stop anywhere: at its output limit, half-way down the
table of terms, before a single bullet has been explained. Kept as it is, the
student opens the slide and finds a list of definitions and nothing else.
This is the checkpoint between the model and the page. It reads the
explanation against the slide and says what is missing, in words a student
can read and in words the model can act on, and the writer asks again until
the check passes or it has tried enough.

It is code, not another model: the same slide and the same explanation give
the same verdict, it costs nothing, and it can be run again on an explanation
that was kept before the check existed.

It errs towards passing. A false alarm costs a second model call; what it
must never miss is an explanation that stopped, or that skipped part of the
slide.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

#: Kinds that explain the slide itself, as against defining its words or testing them.
TEACHING_KINDS = frozenset(
    {"overview", "explanation", "equation", "visual", "example", "background", "in_class"}
)
#: A slide with fewer distinctive words than this is a title, an agenda or a picture.
THIN_SLIDE_WORDS = 6
#: Words an explanation of a slide with content should at least have.
MIN_TEACHING_WORDS = 60
#: Below this share of the slide's own words, part of the slide was skipped.
MIN_COVERAGE = 0.6
#: A sentence of the slide with this many distinctive words is a point worth explaining.
POINT_WORDS = 3

#: A hyphenated word is its parts: "mass-spring-damper" is explained by "a mass, a spring".
_WORD = re.compile(r"[a-zA-Z][a-zA-Z'’]{3,}")
_URL = re.compile(r"(?:https?://|www\.)\S+|\S+\.(?:com|org|net|edu|ac\.uk|co\.uk)\b\S*")
#: A reference at the foot of a slide: authors with initials, a year, page numbers.
_CITATION = re.compile(
    r"\bet al\b|\bpp?\.?\s*\d+\s*[-–]\s*\d+|\b(?:19|20)\d{2}\b.*\b\d+\(\d+\)|doi:|"
    r"(?:[A-Z][a-z]+,\s+(?:[A-Z]\.\s*)+,?\s*){2,}",
)
_FOOTNOTE = re.compile(r"^[*†‡§]\s*[A-Z][A-Za-z'’-]+,")
_PAGES = re.compile(r"\bpp?\.?\s*\d+\s*[-–]\s*\d+")
_PAGE_MARK = re.compile(r"^(?:slide|page)?\s*\d+(?:\s*(?:/|of)\s*\d+)?$", re.IGNORECASE)
_BULLET = re.compile(r"^[•▪◦»·●○■□➢►✓-]\s+|^\d+[.)]\s+")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")
_FENCE = re.compile(r"^\s*```", re.MULTILINE)

_STOPWORDS = frozenset(
    """
    about above after again against also although always among another because been before
    being below between both cannot could does doing done down during each either else even
    ever every from further have having here hers himself however into itself just like made
    make many might more most much must myself need never none only onto other others ought
    ours over same shall should since some such than that their theirs them then there these
    they this those though through thus together under until upon very were what when where
    whether which while whom whose will with within without would your yours often using
    used uses use based called known given shown show shows note noted worth also unlike
    typical different provides provide slide slides lecture figure example examples
    university
    """.split()  # noqa: SIM905
)


@dataclass
class Problem:
    code: str
    #: For the student, as a sentence.
    message: str
    #: For the model that writes it again.
    fix: str
    #: A blocking problem means the explanation is not whole and is written again.
    blocking: bool = True
    #: A hard problem is worth more than one more attempt: the reply stopped or taught nothing.
    hard: bool = False


@dataclass
class GuideCheck:
    problems: list[Problem] = field(default_factory=list)
    #: The share of the slide's own words that the explanation uses, 0 to 1.
    coverage: float = 1.0

    @property
    def complete(self) -> bool:
        return not any(problem.blocking for problem in self.problems)

    @property
    def hard(self) -> bool:
        return any(problem.hard for problem in self.problems)

    @property
    def blocking(self) -> list[Problem]:
        return [problem for problem in self.problems if problem.blocking]

    def messages(self) -> list[str]:
        return [problem.message for problem in self.blocking]

    def score(self) -> tuple[int, int, float]:
        """Lower is better: hard problems, then blocking ones, then what was left out."""
        return (
            sum(1 for problem in self.problems if problem.hard),
            len(self.blocking),
            -self.coverage,
        )


def _stem(word: str) -> str:
    word = word.lower().replace("’", "'").strip("'-")
    for ending in ("ing", "ies", "es", "ed", "s"):
        if len(word) > len(ending) + 4 and word.endswith(ending):
            word = word[: -len(ending)]
            break
    return word[:7]


def _is_reference(line: str) -> bool:
    return bool(_URL.search(line) or _CITATION.search(line))


def distinctive(text: str) -> list[str]:
    """The words of ``text`` that carry its subject, as stems, in order, once each."""
    seen: dict[str, None] = {}
    for match in _WORD.finditer(text):
        word = match.group(0).lower()
        if word in _STOPWORDS or len(word) < 5:
            continue
        seen.setdefault(_stem(word))
    return list(seen)


def slide_points(heading: str, text: str) -> list[str]:
    """What the slide says, one point at a time.

    Extracted text breaks a bullet wherever the slide wrapped it, so lines are
    joined back into sentences before they are counted: half a bullet has too
    few words to be recognised as a point at all. Links and the reference at
    the foot of a slide, which runs over several lines, are not points.
    """
    kept: list[str] = []
    reference_lines = 0
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if not line or line == heading.strip() or _PAGE_MARK.match(line):
            continue
        if reference_lines:
            # The rest of a reference, up to the full stop that ends it.
            reference_lines = 0 if line.endswith(".") else reference_lines - 1
            continue
        if _URL.search(line):
            continue
        if _CITATION.search(line) or _FOOTNOTE.match(line):
            reference_lines = 0 if line.endswith(".") and _PAGES.search(line) else 3
            continue
        kept.append(line)

    points: list[str] = []
    current = ""

    def flush() -> None:
        nonlocal current
        for sentence in _SENTENCE_END.split(current.strip()):
            if sentence.strip():
                points.append(sentence.strip())
        current = ""

    for kept_line in kept:
        bullet = _BULLET.match(kept_line)
        if bullet:
            flush()
        line = kept_line[bullet.end() :] if bullet else kept_line
        current = f"{current} {line}".strip()
        if line.endswith((".", "!", "?", ";")):
            flush()
    flush()
    return points


def _field(card: Any, name: str) -> str:
    value = card.get(name, "") if isinstance(card, dict) else getattr(card, name, "")
    return value if isinstance(value, str) else ""


def _cut_off_in(markdown: str) -> str | None:
    """Why this text looks as if it stopped part-way, or None."""
    if len(_FENCE.findall(markdown)) % 2:
        return "a block was opened and never closed"
    lines = [line.rstrip() for line in markdown.splitlines() if line.strip()]
    if not lines:
        return None
    last = lines[-1].strip()
    if last.startswith("|") and not last.endswith("|"):
        return "the last row of a table stops in the middle"
    return None


def check_guide(
    cards: list[Any],
    *,
    heading: str,
    slide_text: str,
    truncated: bool = False,
    finished: bool | None = None,
) -> GuideCheck:
    """Read an explanation against its slide.

    ``truncated`` is the provider saying it hit its output limit. ``finished``
    is whether the reply reached its closing section; None when that is not
    known, as for an explanation kept earlier.
    """
    check = GuideCheck()
    kinds = [_field(card, "kind") for card in cards]
    teaching = [card for card in cards if _field(card, "kind") in TEACHING_KINDS]
    points = slide_points(heading, slide_text)
    slide_words = distinctive("\n".join(points))
    thin = len(slide_words) < THIN_SLIDE_WORDS

    # --- it stopped --------------------------------------------------------------
    stopped = "the model reached its length limit" if truncated else None
    if stopped is None:
        for card in cards:
            stopped = _cut_off_in(_field(card, "markdown"))
            if stopped:
                break
    if stopped is None and finished is False and not teaching:
        stopped = "the reply ended before its closing section"
    if stopped:
        check.problems.append(
            Problem(
                "cut_off",
                "The explanation stopped part-way through.",
                f"The reply was cut off ({stopped}). Write it more compactly so that it "
                "fits: one sentence for each definition in the tables, no repetition, and "
                "end with the VIDEOS section.",
                hard=True,
            )
        )

    # --- it defined the words and explained nothing --------------------------------
    teaching_words = sum(len(_field(card, "markdown").split()) for card in teaching)
    unexplained = not teaching or (not thin and teaching_words < MIN_TEACHING_WORDS)
    if unexplained and cards and (not thin or "terms" in kinds):
        check.problems.append(
            Problem(
                "nothing_explained",
                "The slide's points were not explained, only its terms were defined."
                if "terms" in kinds
                else "The slide was barely explained.",
                "The reply did not explain the slide. After the terms table, write the "
                "teaching slides that explain every bullet, figure and equation on it.",
                hard=True,
            )
        )

    # --- it skipped part of the slide ----------------------------------------------
    if not thin and cards:
        everything = set(distinctive("\n".join(_field(card, "markdown") for card in cards)))
        everything |= set(distinctive("\n".join(_field(card, "title") for card in cards)))
        taught = set(distinctive("\n".join(_field(card, "markdown") for card in teaching)))
        taught |= set(distinctive("\n".join(_field(card, "title") for card in teaching)))
        found = [word for word in slide_words if word in everything]
        check.coverage = len(found) / len(slide_words)

        missed: list[str] = []
        missed_words = 0
        for point in points:
            words = distinctive(point)
            if len(words) < POINT_WORDS:
                continue
            hits = sum(1 for word in words if word in taught)
            # Explained in other words still shares some of them; sharing at most a
            # quarter means the point is not there.
            if hits / len(words) <= 0.25:
                missed.append(point)
                missed_words += len(words)
        skipped = (
            check.coverage < MIN_COVERAGE
            or len(missed) >= 2
            or missed_words / len(slide_words) >= 0.25
        )
        if skipped and not any(problem.code == "nothing_explained" for problem in check.problems):
            shown = "; ".join(f"“{point[:110]}”" for point in missed[:3])
            more = f", and {len(missed) - 3} more" if len(missed) > 3 else ""
            every = "; ".join(f"“{point[:160]}”" for point in missed[:10])
            check.problems.append(
                Problem(
                    "points_missed",
                    "Some of the slide's points were not explained"
                    + (f": {shown}{more}." if shown else "."),
                    "These parts of the slide were not explained: "
                    + (every or "several of its bullets")
                    + ". Explain every one of them, in the slide's order.",
                )
            )

    # --- smaller things, said but not acted on ----------------------------------------
    if not thin and teaching and "check" not in kinds:
        check.problems.append(
            Problem(
                "no_self_check",
                "There are no questions to test yourself with.",
                "Finish with a teaching slide of kind `check`.",
                blocking=False,
            )
        )
    return check
