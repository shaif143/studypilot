"""The illustrator: the figures that go with a slide's explanation.

Writing an explanation and drawing a good figure are different jobs, and a
model asked to do both in one reply does the second one last, briefly, or
not at all. So the figures have a call of their own. It is shown the slide
and asked only this: what would a student understand faster by seeing, and
what by trying?

What comes back is data, never a picture and never code:

- ``diagram``: parts and the links between them, each part with its own
  explanation, and optionally a walk through them in order. The app lays it
  out, the student clicks a part to read about it and steps through the walk.
- ``explore``: a formula with sliders.
- ``plot``: fixed numbers as a line chart.
- ``mermaid``: for what a flow of boxes cannot show, a sequence over time, a
  state machine, a mind map, a timeline.

Every block is checked here before it is kept, with the same rules the app
applies when it draws one, so a figure that would not draw is sent back to
the model once to be corrected and is left out if it still does not.
"""

from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import dataclass, field
from typing import Any

from app.agents.prompts import _INJECTION_GUARD, _LEVEL_GUIDANCE
from app.learning.expression import FUNCTIONS, compile_expression, evaluate
from app.learning.expression import MAX_LENGTH as MAX_EXPRESSION
from app.models.base import (
    Attachment,
    ConsentRequiredError,
    GenerationRequest,
    ProviderUnavailableError,
)

log = logging.getLogger(__name__)

MAX_VISUALS = 3
MAX_NODES = 12
MIN_NODES = 2
MAX_EDGES = 24
MAX_WALK = 8
BLOCK_KINDS = ("diagram", "explore", "plot", "mermaid")
#: Mermaid is kept for the diagram types the app's own renderer does not draw.
MERMAID_TYPES = ("sequenceDiagram", "stateDiagram-v2", "stateDiagram", "mindmap", "timeline")
NODE_SHAPES = ("box", "round", "decision", "store", "io")

SYSTEM = (
    "You are StudyPilot's illustrator. A writer is explaining one lecture slide to a "
    "student in words. Your job is the figures: what the student will understand faster "
    "by seeing it, and what they will only understand by trying it.\n\n"
    f"{_INJECTION_GUARD}\n\n"
    "Decide first what this slide needs. Draw 1 to 3 figures for a slide that teaches "
    "something; a figure must show what words alone do not: how parts connect, the order "
    "things happen in, what depends on what, how a quantity changes. Never a row of boxes "
    "that only repeats the bullets. A title, agenda, admin or references slide needs "
    "none: reply with the single line `=== NONE ===`.\n\n"
    "Choose the kind of figure by what the slide is about:\n"
    "- A system and its parts, a pipeline, a control loop, a cause and its effects, a "
    "comparison of two designs, a classification, an algorithm's flow: a ```diagram "
    "block. This is the one to reach for most often.\n"
    "- A formula, a law or a response that depends on a parameter (a gain, a stiffness, "
    "a frequency, a rate, a size): an ```explore block, so the student moves a slider and "
    "sees it change. When the slide has an equation with something that can vary, one of "
    "your figures MUST be an explore block: plot what the equation implies (the response "
    "over time, the curve against its variable), with the quantities the slide names as "
    "the sliders, and when the slide names special cases (too little, critical, too "
    "much) make them reachable with the sliders.\n"
    "- Fixed numbers, measurements or a curve with no parameter to vary: a ```plot "
    "block.\n"
    "- Messages exchanged over time, a state machine, how ideas group, or a history: a "
    "```mermaid block of type sequenceDiagram, stateDiagram-v2, mindmap or timeline. "
    "Never a mermaid flowchart: use ```diagram for that.\n"
    "- When the slide shows a figure or a photograph of equipment, redraw what it shows "
    "as a diagram with the same parts under the slide's own names, so the student can "
    "click each part.\n\n"
    "```diagram holds one JSON object:\n"
    '{"title": "what the figure shows", "direction": "LR", '
    '"nodes": [{"id": "surgeon", "label": "Surgeon", "detail": "Sits at the control '
    'station and moves two handles.", "group": "Control station", "shape": "round"}], '
    '"edges": [{"from": "surgeon", "to": "handles", "label": "moves"}], '
    '"walk": [{"focus": ["surgeon", "handles"], "text": "The surgeon moves the handles."}], '
    '"note": "one sentence saying what to click or notice"}\n'
    "- 3 to 10 nodes. `id` is a short lowercase word. `label` is at most 5 words: the "
    "name of the part, never a sentence. `detail` is required: one or two full sentences "
    "saying what the part is and what it does here, written for someone who has not met "
    "it; it is what the student reads on clicking the part.\n"
    "- `group` is optional and gathers nodes that belong together (the same machine, "
    "stage or layer) into a labelled box; use it when the slide has such a grouping.\n"
    "- `shape` is optional: `box` (a step or component, the default), `round` (a person "
    "or a start and end), `decision` (a choice), `store` (data or memory), `io` (an "
    "input or output).\n"
    "- Every edge joins two existing ids and carries a `label` of 1 to 3 words saying "
    "what passes or happens along it (`sends image`, `feeds back force`). Draw a "
    'feedback path as an edge back to where it returns; add `"style": "dashed"` for '
    "feedback, optional or indirect links. Every node has at least one edge.\n"
    "- `direction` is `LR` for a pipeline or a signal path and `TD` for a hierarchy or "
    "a decision.\n"
    "- `walk` is for anything with an order: a process, a signal path, a loop. 3 to 7 "
    "stages, each naming the ids in play at that moment and saying in one or two "
    "sentences what happens, so that reading the stages in order explains the whole "
    "figure. Leave `walk` out for a static structure.\n\n"
    "```explore holds one JSON object:\n"
    '{"title": "...", "x": {"label": "t (ms)", "min": 0, "max": 20}, '
    '"y": {"label": "amplitude"}, '
    '"params": [{"name": "f", "label": "frequency (Hz)", "min": 50, "max": 500, '
    '"value": 100, "step": 10}], '
    '"curves": [{"name": "signal", "expr": "sin(2*pi*f*x/1000)"}], '
    '"note": "what to try and what to notice"}\n'
    "- 1 to 3 params and 1 to 3 curves. A param name is a short word that is not x, pi, "
    "e or a function name. An expr uses x, the param names, numbers, + - * / ^, "
    "parentheses, the constants pi and e, and only these functions: "
    f"{' '.join(sorted(FUNCTIONS))}. Always write multiplication with *. An expr is at "
    f"most {MAX_EXPRESSION} characters: when a formula has cases (under and over a "
    "threshold), prefer one curve per case to one long expression.\n"
    "- Choose the x range and the slider ranges so that the curve is visible and changes "
    "clearly as each slider moves, with realistic default values. Compare curves when the "
    "slide compares cases (with and without, before and after).\n\n"
    "```plot holds one JSON object:\n"
    '{"title": "...", "x": "x-axis label with unit", "y": "y-axis label with unit", '
    '"series": [{"name": "...", "points": [[x, y], ...]}]}\n'
    "- At most 3 series of 12 to 40 points each. Compute every point correctly.\n\n"
    "```mermaid: short plain-text labels, no HTML, no styling, no parentheses, quotes or "
    "colons inside a label.\n\n"
    "Use the slide's own names for things and the same symbols. Do not introduce a term "
    "the slide does not use without saying what it is in a `detail`. Never write a link.\n\n"
    "Reply in exactly this format, with nothing before or after it:\n\n"
    "=== VISUAL | <short title> ===\n"
    "<one or two sentences saying what the figure shows and what to notice or try>\n\n"
    "```<kind>\n<the block>\n```\n\n"
    "(one section per figure, the most useful first; or the single line `=== NONE ===`)"
)

_HEADER = re.compile(r"^===\s*VISUAL\s*\|\s*(.+?)\s*===\s*$", re.MULTILINE)
_NONE = re.compile(r"^===\s*NONE\s*===\s*$", re.MULTILINE)
_BLOCK = re.compile(r"```([a-zA-Z0-9_-]+)[ \t]*\n(.*?)\n[ \t]*```", re.DOTALL)
_ID = re.compile(r"[^a-z0-9_]+")
_PARAM = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,11}$")
_URL = re.compile(r"(?:https?://|www\.)\S+")
#: A line of the slide that states a relation: a name, an equals sign, an expression.
_FORMULA = re.compile(
    r"(?:^|[\s(])[A-Za-zΑ-ω][\w']{0,6}(?:\([^)]{1,12}\)|\[[^\]]{1,12}\])?\s*=\s*[-+\w(√∑∫][^=]{2,}",
)


@dataclass
class Visual:
    title: str
    intro: str
    kind: str
    #: The block's text as it will be kept: validated JSON re-serialised, or Mermaid.
    body: str

    def markdown(self) -> str:
        fence = f"```{self.kind}\n{self.body}\n```"
        return f"{self.intro}\n\n{fence}" if self.intro else fence


@dataclass
class VisualDraft:
    visuals: list[Visual] = field(default_factory=list)
    #: What was wrong with the blocks that were left out, for the model and the log.
    errors: list[str] = field(default_factory=list)
    #: The model said this slide needs no figure.
    none_needed: bool = False
    warnings: list[str] = field(default_factory=list)
    #: Model calls made.
    calls: int = 0


def _text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return _URL.sub("", " ".join(value.split()))[:limit].strip()


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _load(source: str) -> tuple[dict[str, Any] | None, str]:
    try:
        raw = json.loads(source)
    except json.JSONDecodeError as exc:
        return None, f"it is not valid JSON ({exc.msg} at line {exc.lineno})"
    if not isinstance(raw, dict):
        return None, "it must be one JSON object"
    return raw, ""


def _dump(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(", ", ": "))


def validate_diagram(source: str) -> tuple[str | None, list[str]]:
    """A diagram block as it will be kept, or what is wrong with it.

    Small faults are mended rather than reported: an edge to a part that does
    not exist is dropped, an over-long label is shortened. What is reported is
    what leaves no figure worth drawing.
    """
    raw, problem = _load(source)
    if raw is None:
        return None, [problem]
    errors: list[str] = []

    nodes: list[dict[str, str]] = []
    ids: dict[str, str] = {}
    for entry in raw.get("nodes") if isinstance(raw.get("nodes"), list) else []:
        if not isinstance(entry, dict):
            continue
        given = str(entry.get("id", "")).strip()
        label = _text(entry.get("label"), 48)
        if not given or not label:
            continue
        clean = _ID.sub("_", given.lower()).strip("_")[:24] or f"n{len(nodes) + 1}"
        if given in ids:
            continue
        while clean in ids.values():
            clean += "x"
        ids[given] = clean
        node = {"id": clean, "label": label, "detail": _text(entry.get("detail"), 420)}
        group = _text(entry.get("group"), 40)
        if group:
            node["group"] = group
        shape = entry.get("shape")
        if shape in NODE_SHAPES and shape != "box":
            node["shape"] = shape
        nodes.append(node)
    if len(nodes) < MIN_NODES:
        errors.append("a diagram needs at least 2 nodes, each with an `id` and a `label`")
    if len(nodes) > MAX_NODES:
        errors.append(f"a diagram has at most {MAX_NODES} nodes; this one has {len(nodes)}")
    without_detail = [node["label"] for node in nodes if not node["detail"]]
    if nodes and len(without_detail) > len(nodes) / 2:
        errors.append(
            "every node needs a `detail` of one or two sentences; missing for: "
            + ", ".join(without_detail[:6])
        )

    edges: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for entry in raw.get("edges") if isinstance(raw.get("edges"), list) else []:
        if not isinstance(entry, dict):
            continue
        start = ids.get(str(entry.get("from", "")).strip())
        end = ids.get(str(entry.get("to", "")).strip())
        if not start or not end or start == end or (start, end) in seen:
            continue
        seen.add((start, end))
        edge = {"from": start, "to": end}
        label = _text(entry.get("label"), 32)
        if label:
            edge["label"] = label
        if entry.get("style") == "dashed":
            edge["style"] = "dashed"
        edges.append(edge)
    edges = edges[:MAX_EDGES]
    if len(nodes) >= MIN_NODES and not edges:
        errors.append("a diagram needs edges that join two of its node ids with `from` and `to`")
    if errors:
        return None, errors

    walk: list[dict[str, Any]] = []
    for entry in raw.get("walk") if isinstance(raw.get("walk"), list) else []:
        if not isinstance(entry, dict):
            continue
        focus = [ids[str(item).strip()] for item in entry.get("focus") or [] if str(item) in ids]
        text = _text(entry.get("text"), 360)
        if focus and text:
            walk.append({"focus": focus[:MAX_NODES], "text": text})
    walk = walk[:MAX_WALK] if len(walk) >= 2 else []

    out: dict[str, Any] = {
        "title": _text(raw.get("title"), 120),
        "direction": "TD" if str(raw.get("direction", "")).upper() in {"TD", "TB"} else "LR",
        "nodes": nodes,
        "edges": edges,
    }
    if walk:
        out["walk"] = walk
    note = _text(raw.get("note"), 300)
    if note:
        out["note"] = note
    return _dump(out), []


def validate_plot(source: str) -> tuple[str | None, list[str]]:
    raw, problem = _load(source)
    if raw is None:
        return None, [problem]
    series = raw.get("series")
    if not isinstance(series, list) or not series:
        return None, ["a plot needs a `series` list"]
    if len(series) > 3:
        return None, ["a plot has at most 3 series"]
    for index, entry in enumerate(series, start=1):
        points = entry.get("points") if isinstance(entry, dict) else None
        if not isinstance(points, list) or len(points) < 2:
            return None, [f"series {index} needs at least 2 points"]
        for point in points:
            if (
                not isinstance(point, list)
                or len(point) != 2
                or _number(point[0]) is None
                or _number(point[1]) is None
            ):
                return None, [f"series {index} has a point that is not a pair of numbers"]
    return _dump(raw), []


def validate_explore(source: str) -> tuple[str | None, list[str]]:
    raw, problem = _load(source)
    if raw is None:
        return None, [problem]
    x = raw.get("x") if isinstance(raw.get("x"), dict) else {}
    x_min, x_max = _number(x.get("min")), _number(x.get("max"))
    if x_min is None or x_max is None or x_max <= x_min:
        return None, ["`x` needs numeric `min` and `max` with max above min"]

    params = raw.get("params") if isinstance(raw.get("params"), list) else []
    if len(params) > 3:
        return None, ["an explore block has at most 3 params"]
    names: list[str] = []
    defaults: dict[str, float] = {}
    for entry in params:
        if not isinstance(entry, dict):
            return None, ["each param is an object"]
        name = str(entry.get("name", "")).strip()
        if not _PARAM.match(name) or name in {"x", "pi", "e"} or name in FUNCTIONS:
            return None, [f"`{name}` cannot be a param name"]
        if name in names:
            return None, [f"the param `{name}` is declared twice"]
        low, high = _number(entry.get("min")), _number(entry.get("max"))
        if low is None or high is None or high <= low:
            return None, [f"param `{name}` needs numeric `min` and `max` with max above min"]
        value = _number(entry.get("value"))
        names.append(name)
        defaults[name] = min(high, max(low, value)) if value is not None else low

    curves = raw.get("curves") if isinstance(raw.get("curves"), list) else []
    if not 1 <= len(curves) <= 3:
        return None, ["an explore block has 1 to 3 curves"]
    for entry in curves:
        expr = str(entry.get("expr", "")).strip() if isinstance(entry, dict) else ""
        if len(expr) > MAX_EXPRESSION:
            return None, [
                f"the expression starting `{expr[:60]}` is {len(expr)} characters long and the "
                f"limit is {MAX_EXPRESSION}: when a formula has cases, write one shorter curve "
                "for each case"
            ]
        compiled = compile_expression(expr, ["x", *names])
        if compiled is None:
            return None, [
                f"the expression `{expr[:80]}` is not valid: use only x, the param names "
                f"({', '.join(names) or 'none declared'}), numbers, + - * / ^, parentheses, "
                "pi, e and the listed functions, with * for every multiplication, and no more "
                "than about 30 brackets inside one another"
            ]
        drawn = 0
        for step in range(41):
            value = evaluate(compiled, {**defaults, "x": x_min + (x_max - x_min) * step / 40})
            if math.isfinite(value) and abs(value) < 1e9:
                drawn += 1
        if drawn < 8:
            return None, [
                f"the curve `{expr[:80]}` has no value over most of the x range "
                f"{x_min:g} to {x_max:g} at the default slider positions"
            ]
    return _dump(raw), []


def validate_mermaid(source: str) -> tuple[str | None, list[str]]:
    code = "\n".join(line.rstrip() for line in source.strip().splitlines())
    first = code.split(None, 1)[0] if code.split() else ""
    if first in {"flowchart", "graph"}:
        return None, ["do not write a mermaid flowchart: use a ```diagram block for that"]
    if first not in MERMAID_TYPES:
        return None, [
            "a mermaid block starts with sequenceDiagram, stateDiagram-v2, mindmap or timeline"
        ]
    if len(code.splitlines()) < 3:
        return None, ["the mermaid block has nothing in it"]
    if re.search(r"<[a-zA-Z/]|\bclick\b|\bstyle\b|classDef", code):
        return None, ["no HTML, click handlers or styling in a mermaid block"]
    return _URL.sub("", code), []


def formula_on(text: str) -> str | None:
    """The first line of a slide that states a formula, or None."""
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if _URL.search(line) or len(line) > 160:
            continue
        match = _FORMULA.search(line)
        # A formula has an operator or a function in it; "n = 5" and "Fig = 3" do not count.
        if match and re.search(r"[-+*/^√∑∫()]|\b(?:sqrt|exp|log|sin|cos)\b", match.group(0)):
            return line[:120]
    return None


VALIDATORS = {
    "diagram": validate_diagram,
    "explore": validate_explore,
    "plot": validate_plot,
    "mermaid": validate_mermaid,
}


def parse_visuals(text: str) -> VisualDraft:
    """Split the illustrator's reply into figures, keeping only the ones that will draw."""
    draft = VisualDraft()
    body = text.strip()
    headers = list(_HEADER.finditer(body))
    if not headers:
        draft.none_needed = bool(_NONE.search(body)) or not _BLOCK.search(body)
        if draft.none_needed:
            return draft
        # Blocks with no headers: still usable, titled by their own title.
        sections = [("", body)]
    else:
        sections = [
            (
                match.group(1).strip(),
                body[match.end() : headers[i + 1].start() if i + 1 < len(headers) else len(body)],
            )
            for i, match in enumerate(headers)
        ]

    for title, section in sections:
        found = [block for block in _BLOCK.finditer(section) if block.group(1) in VALIDATORS]
        if not found:
            draft.errors.append(
                f"“{title or 'a figure'}” has no ```diagram, ```explore, ```plot or ```mermaid "
                "block"
            )
            continue
        intro = _text(section[: found[0].start()], 400)
        for block in found:
            kind = block.group(1)
            cleaned, errors = VALIDATORS[kind](block.group(2))
            if cleaned is None:
                draft.errors.extend(f"“{title or kind}” ({kind}): {error}" for error in errors)
                continue
            name = title
            if not name and kind != "mermaid":
                name = _text(json.loads(cleaned).get("title"), 120)
            draft.visuals.append(
                Visual(
                    title=(name or "See it")[:160],
                    intro=intro,
                    kind=kind,
                    body=cleaned,
                )
            )
            intro = ""
    draft.visuals = draft.visuals[:MAX_VISUALS]
    return draft


def build_prompt(
    *,
    course_title: str,
    document_title: str,
    page_number: int,
    page_count: int,
    heading: str,
    text: str,
    level: str,
    has_image: bool,
) -> str:
    lines = [
        f"Course: {course_title or 'n/a'}",
        f"Lecture: {document_title or 'n/a'}",
        f"Slide {page_number} of {page_count}" + (f" — {heading}" if heading else ""),
        _LEVEL_GUIDANCE.get(level, _LEVEL_GUIDANCE["intermediate"]),
    ]
    if has_image:
        lines.append(
            "The slide itself is attached as an image: read its figures, photographs and "
            "equations from the image."
        )
    slide_text = text.strip() or "(no text could be extracted from this slide)"
    return (
        "\n".join(lines)
        + f"\n\nText extracted from the slide:\n<<<\n{slide_text[:6000]}\n>>>"
        + "\n\nDraw the figures for this slide."
    )


def draw_visuals(
    *,
    provider: Any,
    course_title: str,
    document_title: str,
    page_number: int,
    page_count: int,
    heading: str,
    text: str,
    level: str = "intermediate",
    slide_image: bytes | None = None,
) -> VisualDraft:
    """Ask the illustrator for this slide's figures; correct once what would not draw.

    Never raises for a model that is down or a reply that is unusable: a
    slide without figures is still an explanation, and the reason is said.
    """
    user = build_prompt(
        course_title=course_title,
        document_title=document_title,
        page_number=page_number,
        page_count=page_count,
        heading=heading,
        text=text,
        level=level,
        has_image=slide_image is not None,
    )
    attachments = (
        [Attachment(media_type="image/png", data=slide_image, label=f"slide {page_number}")]
        if slide_image
        else []
    )

    def ask(prompt: str) -> VisualDraft:
        result = provider.generate(
            GenerationRequest(
                system=SYSTEM,
                user=prompt,
                question=heading,
                max_output_tokens=9000,
                timeout_seconds=180.0,
                attachments=attachments,
            )
        )
        draft = parse_visuals(result.text)
        if result.truncated and not draft.visuals:
            draft.errors.append("the reply was cut off before a figure was finished")
        return draft

    try:
        draft = ask(user)
        draft.calls = 1
        formula = formula_on(text)
        if formula and not any(visual.kind in {"explore", "plot"} for visual in draft.visuals):
            # A slide with a formula on it and nothing to try: the one case where a
            # figure that draws perfectly well is still not what was needed.
            draft.errors.append(
                f"the slide states a formula (“{formula}”) and no figure lets the student "
                "vary it: add an ```explore block for it, and keep the other figures"
            )
        if draft.errors and len(draft.visuals) < MAX_VISUALS:
            log.info(
                "slide_visuals_corrected",
                extra={"page": page_number, "errors": [error[:200] for error in draft.errors[:4]]},
            )
            second = ask(
                user
                + "\n\nA first attempt had these problems:\n"
                + "\n".join(f"- {error}" for error in draft.errors[:8])
                + "\n\nReply again with every figure, corrected, in the same format."
            )

            def worth(candidate: VisualDraft) -> tuple[bool, int]:
                """Something to try where the slide has a formula, then more figures."""
                tries = any(visual.kind in {"explore", "plot"} for visual in candidate.visuals)
                return (tries or not formula, len(candidate.visuals))

            if worth(second) >= worth(draft):
                draft = second
            elif second.errors:
                log.info(
                    "slide_visuals_still_wrong",
                    extra={"page": page_number, "errors": [e[:200] for e in second.errors[:4]]},
                )
            draft.calls = 2
    except (ProviderUnavailableError, ConsentRequiredError) as exc:
        log.warning("slide_visuals_failed", extra={"reason": str(exc)})
        return VisualDraft(warnings=[f"The figures could not be drawn this time: {exc}"])

    if draft.errors and not draft.visuals:
        log.warning("slide_visuals_unusable", extra={"errors": draft.errors[:4]})
        draft.warnings.append(
            "The figures for this slide could not be drawn. Explain again to try once more."
        )
    return draft
