"""The checkpoint between a model and a slide's explanation, and the illustrator.

A reply can stop anywhere, and one that stopped inside the table of terms was
kept as the whole explanation. These tests hold the things that must not
happen again: an explanation that stopped or skipped part of the slide is
written again and is never passed off as complete, a figure that would not
draw is corrected or left out, and a model that reaches its limit says so.
"""

from __future__ import annotations

import json
import math

import pytest
from fastapi.testclient import TestClient
from test_slide_guides import FakeWriter, _guide_url, writer  # noqa: F401

from app.learning import guide_check, guide_visuals, slide_guide
from app.learning.expression import compile_expression, evaluate
from app.learning.guide_check import check_guide
from app.learning.slide_guide import GuideCard
from app.models.base import GenerationRequest
from app.models.llm import AnthropicProvider

SENHANCE = """Suturing: Level-1 Autonomy
The Senhance system provides*:
Four separate robot arms – like the Versius from
CMR.
Eye-tracking. Looking at different areas of the
monitor moves the endoscope. Head
movements also control zoom and tracking can
also select options in the interface. It is 3D.
Unlike the Da Vinci, it is not based on
stereoscopic vision but on 3D glasses.
Open views of the operating theatre.
Haptic sensation through the operating
handles. It is also worth noting that the handles
share their shape and operation with typical
laparoscopic tools.
https://www.senhance.com/us/digital-laparoscopy
*Spinelli, A., David, G., Gidaro, S., Carvello, M., Sacchi, M., Montorsi, M. and Montroni,
I., 2018. First experience in colorectal surgery with a new robotic platform with haptic
feedback. Colorectal Disease, 20(3), pp.228-235.
"""

TERMS_CUT_OFF = GuideCard(
    "terms",
    "Terms and symbols",
    "| Term | What it means |\n|---|---|\n"
    "| Suturing | Stitching tissue with a curved needle and thread. |\n"
    "| Haptic sensation | The sense of touch and force. |\n"
    "| Digital laparoscopy | The manufacturer's name for its concept: ordinary laparosc",
)

EXPLAINED = GuideCard(
    "explanation",
    "What the Senhance gives the surgeon",
    "The Senhance system has four separate robot arms, each on its own cart, like the "
    "Versius from CMR. Eye-tracking moves the endoscope: looking at different areas of "
    "the monitor steers the camera, head movements control zoom, and tracking can select "
    "options in the interface. The picture is 3D, but unlike the Da Vinci it does not use "
    "stereoscopic vision through two eyepieces: the surgeon wears 3D glasses. That leaves "
    "open views of the operating theatre. The operating handles give haptic sensation, "
    "and they share their shape and operation with typical laparoscopic tools.",
)


# --- the checkpoint --------------------------------------------------------------
def test_an_explanation_that_stopped_inside_the_terms_table_is_not_complete():
    check = check_guide([TERMS_CUT_OFF], heading="Suturing: Level-1 Autonomy", slide_text=SENHANCE)
    assert not check.complete and check.hard
    assert {problem.code for problem in check.blocking} == {"cut_off", "nothing_explained"}
    assert "stopped part-way" in check.messages()[0]


def test_a_provider_that_hit_its_limit_makes_any_reply_cut_off():
    whole = check_guide([EXPLAINED], heading="", slide_text=SENHANCE)
    assert whole.complete
    cut = check_guide([EXPLAINED], heading="", slide_text=SENHANCE, truncated=True)
    assert not cut.complete and cut.blocking[0].code == "cut_off"
    assert "more compactly" in cut.blocking[0].fix


def test_a_block_left_open_is_a_reply_that_stopped():
    card = GuideCard("explanation", "x", EXPLAINED.markdown + "\n\n```steps\n## One\nBegin")
    check = check_guide([card], heading="", slide_text=SENHANCE)
    assert [problem.code for problem in check.blocking] == ["cut_off"]


def test_a_whole_explanation_passes_and_the_slides_references_are_not_points():
    check = check_guide(
        [
            TERMS_CUT_OFF.__class__(
                "terms", "Terms", "| Term | What it means |\n|---|---|\n| a | b |"
            ),
            EXPLAINED,
        ],
        heading="Suturing: Level-1 Autonomy",
        slide_text=SENHANCE,
    )
    assert check.complete, check.messages()
    assert check.coverage > 0.85
    # The link and the reference at the foot of the slide are not things to explain.
    points = guide_check.slide_points("Suturing: Level-1 Autonomy", SENHANCE)
    assert not any("senhance.com" in point or "Colorectal" in point for point in points)
    # What is left unsaid is said, but does not send it back to be rewritten.
    assert [problem.code for problem in check.problems] == ["no_self_check"]


def test_points_of_the_slide_that_were_skipped_are_named():
    half = GuideCard(
        "explanation",
        "The arms",
        "The Senhance system has four separate robot arms, each standing on its own cart "
        "beside the table, an arrangement it shares with the Versius from CMR. Separate "
        "carts can be placed around the patient wherever the operation needs them, which "
        "a single tower holding every arm cannot do. Each arm holds one instrument or the "
        "camera, and the surgeon drives them from a console across the room.",
    )
    check = check_guide([half], heading="", slide_text=SENHANCE)
    assert not check.complete and not check.hard
    problem = check.blocking[0]
    assert problem.code == "points_missed"
    # The student is shown the first few; the model is told every one.
    assert "Looking at different areas of the monitor" in problem.message
    assert "and 2 more" in problem.message
    assert "Haptic sensation through the operating handles." in problem.fix
    # A bullet the slide wrapped over two lines is read as the one point it is.
    assert "Unlike the Da Vinci, it is not based on stereoscopic vision" in problem.fix
    assert "Explain every one of them" in problem.fix


def test_a_title_slide_needs_only_a_line():
    card = GuideCard("overview", "Week 10", "This lecture is about autonomy in surgical robots.")
    assert check_guide(
        [card], heading="Week 10", slide_text="Week 10\nSurgical Robotics\n"
    ).complete


# --- writing again -------------------------------------------------------------------
PAGE_4 = (
    "Padding\nPadding adds a border of extra values, usually zeros, around the input\n"
    "before the kernel is applied.\nPadding is necessary for two reasons. First, without "
    "padding the output\nis smaller than the input, so a deep stack of convolutions "
    "shrinks the\nfeature map until no spatial information remains. Second, pixels at "
    "the\nedge of the image are covered by fewer kernel positions than pixels in\nthe "
    "centre, so edge information is under represented.\n"
)
ONLY_TERMS = (
    "=== SLIDE | terms | Terms and symbols ===\n| Term | What it means |\n|---|---|\n"
    "| Padding | A border of extra values around the input. |\n| Kernel | The small grid of wei"
)


def _write(provider: FakeWriter, **extra):
    return slide_guide.write_guide(
        provider=provider,
        course_title="Deep Learning",
        document_title="Lecture 7",
        page_number=4,
        page_count=9,
        heading="Padding",
        text=PAGE_4,
        **extra,
    )


def test_a_reply_that_was_cut_off_is_written_again_with_more_room():
    provider = FakeWriter(replies=[ONLY_TERMS], cut_off=[ONLY_TERMS])
    draft = _write(provider)

    assert draft.attempts == 2 and draft.check.complete
    assert [card.kind for card in draft.cards] == ["overview", "equation", "example"]
    first, second = provider.requests
    assert first.max_output_tokens == slide_guide.WRITER_TOKENS
    assert second.max_output_tokens == slide_guide.RETRY_TOKENS
    assert "was cut off" in second.user and "Write the whole reply again" in second.user
    assert "was cut off" not in first.user


def test_a_reply_that_never_becomes_whole_is_kept_and_said_to_be_incomplete():
    provider = FakeWriter(text=ONLY_TERMS)
    draft = _write(provider)

    assert len(provider.requests) == slide_guide.MAX_ATTEMPTS == draft.attempts
    # Kept, because half an explanation is more use than none, and never called whole.
    assert draft.written and not draft.check.complete
    assert "stopped part-way" in draft.check.messages()[0]


def test_a_reply_that_only_left_something_out_gets_one_more_attempt():
    partial = (
        "=== SLIDE | overview | What padding is ===\n"
        "Padding adds a border of extra values, usually zeros, around the input before the "
        "kernel is applied. The border is added on every side, so a five by five input "
        "padded by one becomes seven by seven. The kernel then visits the border as it "
        "visits everything else, and the zeros add nothing to the sums it computes there. "
        "That is all padding is: a frame of values that are not part of the picture itself.\n\n"
        "=== VIDEOS ===\n- padding in convolution\n"
    )
    provider = FakeWriter(text=partial)
    draft = _write(provider)
    assert len(provider.requests) == 2
    assert [problem.code for problem in draft.check.blocking] == ["points_missed"]


def test_a_kept_explanation_is_checked_again_when_it_is_read(
    client: TestClient,
    indexed_document: dict,
    writer: FakeWriter,  # noqa: F811
):
    url = _guide_url(indexed_document)
    written = client.post(url, json={"allow_cloud": True}).json()
    assert written["check"] == {"complete": True, "problems": [], "attempts": 1}
    assert client.get(url).json()["guide"]["check"]["complete"] is True

    # One kept before the check existed, that stopped inside its terms table.
    writer.text = ONLY_TERMS
    again = client.post(url, json={"allow_cloud": True, "regenerate": True}).json()
    assert again["check"]["complete"] is False and again["check"]["attempts"] == 3
    calls = len(writer.requests)
    read = client.get(url).json()["guide"]["check"]
    assert read["complete"] is False and read["attempts"] == 0
    assert any("stopped part-way" in problem for problem in read["problems"])
    assert len(writer.requests) == calls  # reading it checks it without a model


def test_the_slides_own_text_is_not_an_explanation_to_check(
    client: TestClient, indexed_document: dict
):
    assert client.post(_guide_url(indexed_document), json={}).json()["check"] is None


# --- the provider says when it stopped ---------------------------------------------------
@pytest.mark.parametrize(("reason", "truncated"), [("max_tokens", True), ("end_turn", False)])
def test_anthropic_reports_a_reply_that_hit_its_limit(monkeypatch, reason: str, truncated: bool):
    provider = AnthropicProvider(api_key="k")
    monkeypatch.setattr(
        provider,
        "_post",
        lambda body, timeout: {
            "content": [{"type": "text", "text": "Half of an expl"}],
            "stop_reason": reason,
            "usage": {},
        },
    )
    result = provider.generate(GenerationRequest(system="s", user="u"))
    assert result.truncated is truncated


# --- the illustrator ----------------------------------------------------------------------
DIAGRAM = {
    "title": "Who controls what",
    "direction": "LR",
    "nodes": [
        {
            "id": "Surgeon",
            "label": "Surgeon",
            "detail": "Sits at the control station.",
            "shape": "round",
        },
        {
            "id": "handles",
            "label": "Operating handles",
            "detail": "Held by the surgeon.",
            "group": "Control station",
        },
        {"id": "arm", "label": "Robot arm", "detail": "Holds one instrument.", "group": "Bedside"},
    ],
    "edges": [
        {"from": "Surgeon", "to": "handles", "label": "moves"},
        {"from": "handles", "to": "arm", "label": "commands"},
        {"from": "arm", "to": "handles", "label": "force", "style": "dashed"},
        {"from": "arm", "to": "nowhere", "label": "lost"},
    ],
    "walk": [
        {"focus": ["Surgeon", "handles"], "text": "The surgeon moves the handles."},
        {"focus": ["arm", "ghost"], "text": "The arm copies the motion."},
    ],
    "note": "Click a part. See https://example.com/more",
}


def _figures(*blocks: tuple[str, str, str]) -> str:
    return "\n\n".join(
        f"=== VISUAL | {title} ===\nWhat it shows.\n\n```{kind}\n{body}\n```"
        for title, kind, body in blocks
    )


def test_a_diagram_is_kept_as_data_with_small_faults_mended():
    draft = guide_visuals.parse_visuals(_figures(("The loop", "diagram", json.dumps(DIAGRAM))))
    assert draft.errors == [] and len(draft.visuals) == 1
    visual = draft.visuals[0]
    assert (visual.title, visual.kind, visual.intro) == ("The loop", "diagram", "What it shows.")
    kept = json.loads(visual.body)
    assert [node["id"] for node in kept["nodes"]] == ["surgeon", "handles", "arm"]
    assert kept["nodes"][0]["shape"] == "round" and kept["nodes"][1]["group"] == "Control station"
    # An edge to a part that does not exist is dropped; ids are followed through.
    assert [(edge["from"], edge["to"]) for edge in kept["edges"]] == [
        ("surgeon", "handles"),
        ("handles", "arm"),
        ("arm", "handles"),
    ]
    assert kept["edges"][2]["style"] == "dashed"
    assert kept["walk"][1]["focus"] == ["arm"]
    assert "example.com" not in kept["note"]  # never a link
    assert visual.markdown().startswith("What it shows.\n\n```diagram\n")


@pytest.mark.parametrize(
    ("kind", "body", "complaint"),
    [
        ("diagram", "{not json", "not valid JSON"),
        ("diagram", json.dumps({"nodes": [{"id": "a", "label": "A"}]}), "at least 2 nodes"),
        (
            "diagram",
            json.dumps(
                {
                    "nodes": [
                        {"id": "a", "label": "A", "detail": "x"},
                        {"id": "b", "label": "B", "detail": "y"},
                    ]
                }
            ),
            "needs edges",
        ),
        (
            "diagram",
            json.dumps(
                {
                    "nodes": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
                    "edges": [{"from": "a", "to": "b"}],
                }
            ),
            "needs a `detail`",
        ),
        (
            "explore",
            json.dumps({"x": {"min": 0, "max": 1}, "curves": [{"expr": "2x + os.system(1)"}]}),
            "is not valid",
        ),
        (
            "explore",
            json.dumps({"x": {"min": -9, "max": -1}, "curves": [{"expr": "sqrt(x)"}]}),
            "has no value over most",
        ),
        ("plot", json.dumps({"series": [{"points": [[0, 1]]}]}), "at least 2 points"),
        ("mermaid", "flowchart LR\n a --> b\n b --> c", "use a ```diagram block"),
    ],
)
def test_a_figure_that_would_not_draw_is_refused_with_the_reason(kind, body, complaint):
    draft = guide_visuals.parse_visuals(_figures(("Broken", kind, body)))
    assert draft.visuals == []
    assert complaint in draft.errors[0] and "Broken" in draft.errors[0]


def test_the_other_kinds_of_figure_are_kept_when_they_are_sound():
    explore = {
        "x": {"label": "t", "min": 0, "max": 20},
        "params": [{"name": "f", "min": 50, "max": 500, "value": 100}],
        "curves": [{"name": "signal", "expr": "sin(2*pi*f*x/1000)"}],
    }
    plot = {"title": "W", "series": [{"name": "k", "points": [[0, 3], [1, 5], [2, 7]]}]}
    sequence = "sequenceDiagram\n  Surgeon->>Arm: move\n  Arm-->>Surgeon: force"
    draft = guide_visuals.parse_visuals(
        _figures(
            ("Try it", "explore", json.dumps(explore)),
            ("Numbers", "plot", json.dumps(plot)),
            ("Over time", "mermaid", sequence),
            ("A fourth", "plot", json.dumps(plot)),
        )
    )
    assert draft.errors == []
    assert [visual.kind for visual in draft.visuals] == [
        "explore",
        "plot",
        "mermaid",
    ]  # three at most


def test_no_figure_is_an_answer_too():
    assert guide_visuals.parse_visuals("=== NONE ===").none_needed
    draft = guide_visuals.parse_visuals("This slide needs no figure.")
    assert draft.none_needed and draft.visuals == [] and draft.errors == []


def test_figures_are_drawn_beside_the_writer_and_placed_after_the_explanation():
    provider = FakeWriter(figures=_figures(("The loop", "diagram", json.dumps(DIAGRAM))))
    draft = _write(provider, slide_image=b"\x89PNG fake")

    assert [card.kind for card in draft.cards] == ["overview", "equation", "visual", "example"]
    assert draft.cards[2].title == "The loop" and "```diagram" in draft.cards[2].markdown
    assert len(provider.figure_requests) == 1 and len(provider.requests) == 1
    request = provider.figure_requests[0]
    # The illustrator sees the slide itself, and is not the writer.
    assert [a.media_type for a in request.attachments] == ["image/png"]
    assert "Draw the figures for this slide." in request.user
    # The writer is told to leave the drawing to it.
    assert "Do not write ```mermaid" in provider.requests[0].system


def test_a_figure_that_would_not_draw_is_sent_back_once():
    broken = _figures(("The loop", "diagram", "{oops"))
    good = _figures(("The loop", "diagram", json.dumps(DIAGRAM)))

    class Illustrator(FakeWriter):
        def generate(self, request):
            if request.system is guide_visuals.SYSTEM:
                self.figures = good if self.figure_requests else broken
            return super().generate(request)

    provider = Illustrator()
    draft = _write(provider)
    assert len(provider.figure_requests) == 2
    assert "A first attempt had these problems" in provider.figure_requests[1].user
    assert "not valid JSON" in provider.figure_requests[1].user
    assert [card.kind for card in draft.cards].count("visual") == 1

    # Still broken the second time: the explanation is kept, without the figure, and says so.
    stuck = FakeWriter(figures=broken)
    draft = _write(stuck)
    assert len(stuck.figure_requests) == 2
    assert "visual" not in [card.kind for card in draft.cards]
    assert draft.check.complete
    assert any("figures for this slide could not be drawn" in warning for warning in draft.warnings)


EXPLORE = {
    "title": "Output width against padding",
    "x": {"label": "padding p", "min": 0, "max": 4},
    "params": [{"name": "n", "label": "input width", "min": 3, "max": 32, "value": 5}],
    "curves": [{"name": "width", "expr": "(n + 2*x - 3) + 1"}],
}


def test_a_slide_with_a_formula_gets_something_to_try():
    assert guide_visuals.formula_on("Critical damping is reached when B = 2 sqrt(K M).")
    assert guide_visuals.formula_on("y[i,j] = sum_m sum_n x[i+m, j+n] w[m,n] + b")
    assert guide_visuals.formula_on("o = (n + 2p - k)/s + 1") == "o = (n + 2p - k)/s + 1"
    # A setting, a caption and a sentence are not formulas.
    for line in ("n = 5 samples", "It is 3D.", "The Senhance system provides*:", "Slide 4"):
        assert guide_visuals.formula_on(line) is None, line

    only_diagram = _figures(("The loop", "diagram", json.dumps(DIAGRAM)))
    both = _figures(
        ("Try it", "explore", json.dumps(EXPLORE)), ("The loop", "diagram", json.dumps(DIAGRAM))
    )

    class Illustrator(FakeWriter):
        def generate(self, request):
            if request.system is guide_visuals.SYSTEM:
                self.figures = both if self.figure_requests else only_diagram
            return super().generate(request)

    provider = Illustrator()
    draft = slide_guide.write_guide(
        provider=provider,
        course_title="c",
        document_title="d",
        page_number=4,
        page_count=9,
        heading="Padding",
        text=PAGE_4 + "The output width is o = (n + 2p - k)/s + 1.\n",
    )
    # A diagram alone drew perfectly well, and was still not what the slide needed.
    assert len(provider.figure_requests) == 2
    assert "states a formula" in provider.figure_requests[1].user
    assert "add an ```explore block" in provider.figure_requests[1].user
    kinds = [
        card.markdown.split("```")[1].split("\n")[0]
        for card in draft.cards
        if card.kind == "visual"
    ]
    assert kinds == ["explore", "diagram"]


def test_a_formula_may_be_long_but_not_endless():
    long_expr = " + ".join(["sin(x)"] * 60)  # a few hundred characters: cases written out
    block = {"x": {"min": 0, "max": 1}, "curves": [{"expr": long_expr}]}
    assert guide_visuals.validate_explore(json.dumps(block))[1] == []
    block["curves"][0]["expr"] = " + ".join(["sin(x)"] * 200)
    cleaned, errors = guide_visuals.validate_explore(json.dumps(block))
    assert cleaned is None and "one shorter curve for each case" in errors[0]


def test_a_title_slide_is_not_sent_to_the_illustrator():
    provider = FakeWriter(
        text="=== SLIDE | overview | Week 10 ===\nThe title slide.\n\n=== VIDEOS ===\n- x\n"
    )
    slide_guide.write_guide(
        provider=provider,
        course_title="c",
        document_title="d",
        page_number=1,
        page_count=9,
        heading="Week 10",
        text="Week 10\nSurgical Robotics\n",
    )
    assert provider.figure_requests == [] and len(provider.requests) == 1


# --- the expression language, as the app reads it -------------------------------------------
@pytest.mark.parametrize(
    ("source", "scope", "expected"),
    [
        ("sin(2*pi*f*x/1000)", {"x": 2.5, "f": 100}, 1.0),
        ("-x^2", {"x": 3}, -9.0),
        ("2^3^2", {"x": 0}, 512.0),
        ("max(x, 2, 7) + mod(-1, 3)", {"x": 1}, 9.0),
        ("sinc(0) + rect(0.2) + step(-1) + round(2.5)", {"x": 0}, 5.0),
        ("1e3*e^0 + .5", {"x": 0}, 1000.5),
    ],
)
def test_an_expression_means_what_it_means_in_the_app(source, scope, expected):
    compiled = compile_expression(source, list(scope))
    assert compiled is not None
    assert evaluate(compiled, scope) == pytest.approx(expected)


@pytest.mark.parametrize(
    "source",
    [
        "",
        "2x",
        "x +",
        "foo(x)",
        "y",
        "__import__('os')",
        "x.real",
        "sin(x, 2)",
        "x; 1",
        "(" * 60 + "x",
    ],
)
def test_what_is_not_in_the_language_is_refused(source):
    assert compile_expression(source, ["x"]) is None


def test_a_pole_is_a_gap_and_not_an_error():
    compiled = compile_expression("1/x + ln(x) + sqrt(x - 5)", ["x"])
    assert compiled is not None
    assert math.isnan(evaluate(compiled, {"x": 0.0}))
    assert math.isnan(evaluate(compiled, {"x": 1.0}))
