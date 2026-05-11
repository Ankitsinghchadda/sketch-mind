"""Native Manim mobject library for system-design architecture diagrams.

Each constructor returns a styled VGroup that the agent-generated scene can
treat as one unit — `.move_to`, `.next_to`, `.animate`, `Indicate(...)` etc.
Helpers compose them into a working topology and animate request flow.

The renderer copies this file into each Manim scene's working directory
before invoking the subprocess, so generated scene code can simply do
`from architecture_components import *` and reach all symbols below.

Style is centralised in STYLE so a single edit re-themes every component.
Default scene background is black (Manim default); fills are dark slate
with light strokes so components read as filled tiles, not wireframes.
"""

from manim import (
    BOLD,
    DOWN,
    GREY_B,
    LEFT,
    ORIGIN,
    RIGHT,
    UP,
    YELLOW,
    Arrow,
    Circle,
    DashedVMobject,
    Dot,
    Ellipse,
    Indicate,
    Line,
    Polygon,
    Rectangle,
    RoundedRectangle,
    Text,
    VGroup,
)


__all__ = [
    "STYLE",
    # Components
    "Client",
    "LoadBalancer",
    "AppServer",
    "Database",
    "Cache",
    "Queue",
    "Worker",
    "CDN",
    "ObjectStore",
    "Search",
    "Service",
    "External",
    # Helpers
    "connect",
    "flow_packet",
    "highlight",
    "ChapterTitle",
    "Caption",
]


# ---------------------------------------------------------------------------
# Style guide — one source of truth for colours, sizing, fonts.
# ---------------------------------------------------------------------------

STYLE: dict = {
    "STROKE": "#E6E6E6",          # near-white, default stroke
    "STROKE_WIDTH": 2.5,
    "FILL": "#1F2937",            # slate-800; reads on black bg
    "FILL_OPACITY": 0.85,
    "LABEL_COLOR": "#F9FAFB",
    "LABEL_FONT_SIZE": 22,
    "ARROW_LABEL_FONT_SIZE": 18,
    "WIDTH": 2.0,                 # standard component bounding box
    "HEIGHT": 1.1,
    "CORNER_RADIUS": 0.18,
    "ACCENTS": {
        "client": "#34D399",      # emerald
        "lb": "#A78BFA",          # violet
        "app": "#E6E6E6",         # neutral
        "db": "#60A5FA",          # blue
        "cache": "#F87171",       # red
        "queue": "#FBBF24",       # amber
        "worker": "#FB923C",      # orange
        "cdn": "#67E8F9",         # cyan
        "object_store": "#C084FC", # purple
        "search": "#A3E635",      # lime
        "service": "#E6E6E6",
        "external": "#9CA3AF",    # grey
    },
}


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _label(text: str) -> Text:
    return Text(
        text,
        font_size=STYLE["LABEL_FONT_SIZE"],
        color=STYLE["LABEL_COLOR"],
        weight=BOLD,
    )


def _box(
    accent: str,
    width: float | None = None,
    height: float | None = None,
    corner_radius: float | None = None,
) -> RoundedRectangle:
    """Standard rounded-rectangle shell used by most components."""
    return RoundedRectangle(
        width=width if width is not None else STYLE["WIDTH"],
        height=height if height is not None else STYLE["HEIGHT"],
        corner_radius=corner_radius if corner_radius is not None else STYLE["CORNER_RADIUS"],
        stroke_color=accent,
        stroke_width=STYLE["STROKE_WIDTH"],
        fill_color=STYLE["FILL"],
        fill_opacity=STYLE["FILL_OPACITY"],
    )


def _label_inside(box, text: str) -> Text:
    label = _label(text)
    label.move_to(box.get_center())
    return label


def _label_below(box, text: str) -> Text:
    label = _label(text)
    label.next_to(box, DOWN, buff=0.18)
    return label


# ---------------------------------------------------------------------------
# Components
# ---------------------------------------------------------------------------

def Client(label: str = "Users") -> VGroup:
    """End-user / client. Rounded box with a small dot-cluster icon."""
    accent = STYLE["ACCENTS"]["client"]
    box = _box(accent)
    # Tiny dot-cluster as the "user" hint, top-right inside the box
    icon = VGroup(
        Dot(radius=0.07, color=accent),
        Dot(radius=0.07, color=accent),
        Dot(radius=0.07, color=accent),
    ).arrange(RIGHT, buff=0.06)
    icon.scale(0.85).next_to(box.get_top(), DOWN, buff=0.18)
    txt = _label_inside(box, label)
    txt.shift(DOWN * 0.12)
    return VGroup(box, icon, txt)


def LoadBalancer(label: str = "LB") -> VGroup:
    """Hexagonal silhouette — signals routing/dispatch."""
    accent = STYLE["ACCENTS"]["lb"]
    w = STYLE["WIDTH"]
    h = STYLE["HEIGHT"]
    pts = [
        [-w / 2, 0, 0],
        [-w / 2 + 0.35, h / 2, 0],
        [w / 2 - 0.35, h / 2, 0],
        [w / 2, 0, 0],
        [w / 2 - 0.35, -h / 2, 0],
        [-w / 2 + 0.35, -h / 2, 0],
    ]
    shape = Polygon(
        *pts,
        stroke_color=accent,
        stroke_width=STYLE["STROKE_WIDTH"],
        fill_color=STYLE["FILL"],
        fill_opacity=STYLE["FILL_OPACITY"],
    )
    txt = _label_inside(shape, label)
    return VGroup(shape, txt)


def AppServer(label: str = "App") -> VGroup:
    """Stateless application server — plain rounded box, neutral accent."""
    accent = STYLE["ACCENTS"]["app"]
    box = _box(accent)
    txt = _label_inside(box, label)
    return VGroup(box, txt)


def Database(label: str = "DB") -> VGroup:
    """2D cylinder via top ellipse cap + body box. Distinctive DB silhouette."""
    accent = STYLE["ACCENTS"]["db"]
    body = _box(accent, height=STYLE["HEIGHT"])
    cap = Ellipse(
        width=STYLE["WIDTH"],
        height=0.32,
        stroke_color=accent,
        stroke_width=STYLE["STROKE_WIDTH"],
        fill_color=STYLE["FILL"],
        fill_opacity=1.0,
    )
    cap.move_to(body.get_top())
    txt = _label_inside(body, label)
    return VGroup(body, cap, txt)


def Cache(label: str = "Cache") -> VGroup:
    """In-memory store — rounded box with horizontal striations."""
    accent = STYLE["ACCENTS"]["cache"]
    box = _box(accent)
    bars = VGroup(*[
        Line(
            box.get_left() + RIGHT * 0.25 + UP * y,
            box.get_right() + LEFT * 0.25 + UP * y,
            color=accent,
            stroke_width=1.5,
        )
        for y in (0.28, 0.0, -0.28)
    ])
    txt = _label(label)
    txt.next_to(box, DOWN, buff=0.12)  # bars occupy interior, label outside
    txt = _label_below(box, label)
    return VGroup(box, bars, txt)


def Queue(label: str = "Kafka") -> VGroup:
    """Message broker — slot-divider rectangle."""
    accent = STYLE["ACCENTS"]["queue"]
    box = Rectangle(
        width=STYLE["WIDTH"],
        height=STYLE["HEIGHT"],
        stroke_color=accent,
        stroke_width=STYLE["STROKE_WIDTH"],
        fill_color=STYLE["FILL"],
        fill_opacity=STYLE["FILL_OPACITY"],
    )
    # Three vertical slot dividers
    dividers = VGroup(*[
        Line(
            box.get_top() + RIGHT * x + DOWN * 0.05,
            box.get_bottom() + RIGHT * x + UP * 0.05,
            color=accent,
            stroke_width=1.5,
        )
        for x in (-0.5, 0.0, 0.5)
    ])
    txt = _label_below(box, label)
    return VGroup(box, dividers, txt)


def Worker(label: str = "Worker") -> VGroup:
    """Async processor — rounded box with a small gear-hint circle."""
    accent = STYLE["ACCENTS"]["worker"]
    box = _box(accent)
    gear = Circle(
        radius=0.16,
        stroke_color=accent,
        stroke_width=2,
        fill_opacity=0,
    )
    gear.move_to(box.get_corner(UP + RIGHT) + DOWN * 0.22 + LEFT * 0.22)
    # Cross-bars hint at gear teeth
    teeth = VGroup(
        Line(gear.get_top() + UP * 0.06, gear.get_top() + DOWN * 0.06,
             color=accent, stroke_width=1.5),
        Line(gear.get_bottom() + UP * 0.06, gear.get_bottom() + DOWN * 0.06,
             color=accent, stroke_width=1.5),
        Line(gear.get_left() + LEFT * 0.06, gear.get_left() + RIGHT * 0.06,
             color=accent, stroke_width=1.5),
        Line(gear.get_right() + LEFT * 0.06, gear.get_right() + RIGHT * 0.06,
             color=accent, stroke_width=1.5),
    )
    txt = _label_inside(box, label)
    txt.shift(DOWN * 0.05)
    return VGroup(box, gear, teeth, txt)


def CDN(label: str = "CDN") -> VGroup:
    """Edge layer — wide pill (high corner radius) with cyan accent."""
    accent = STYLE["ACCENTS"]["cdn"]
    box = _box(accent, width=STYLE["WIDTH"] + 0.1, height=STYLE["HEIGHT"] - 0.1,
               corner_radius=0.45)
    txt = _label_inside(box, label)
    return VGroup(box, txt)


def ObjectStore(label: str = "S3") -> VGroup:
    """Bucket / blob storage — rounded box with small ellipse cap."""
    accent = STYLE["ACCENTS"]["object_store"]
    box = _box(accent)
    cap = Ellipse(
        width=STYLE["WIDTH"] - 0.4,
        height=0.18,
        stroke_color=accent,
        stroke_width=2,
        fill_color=STYLE["FILL"],
        fill_opacity=1.0,
    )
    cap.move_to(box.get_top() + DOWN * 0.18)
    txt = _label_inside(box, label)
    txt.shift(DOWN * 0.08)
    return VGroup(box, cap, txt)


def Search(label: str = "Search") -> VGroup:
    """Search index — rounded box with magnifier glyph."""
    accent = STYLE["ACCENTS"]["search"]
    box = _box(accent)
    lens = Circle(radius=0.16, stroke_color=accent, stroke_width=2.2,
                  fill_opacity=0)
    handle = Line(
        ORIGIN + RIGHT * 0.11 + DOWN * 0.11,
        ORIGIN + RIGHT * 0.24 + DOWN * 0.24,
        color=accent,
        stroke_width=2.2,
    )
    glyph = VGroup(lens, handle).move_to(
        box.get_corner(UP + RIGHT) + DOWN * 0.22 + LEFT * 0.22,
    )
    txt = _label_inside(box, label)
    txt.shift(DOWN * 0.05)
    return VGroup(box, glyph, txt)


def Service(label: str = "svc") -> VGroup:
    """Generic microservice — neutral rounded box."""
    accent = STYLE["ACCENTS"]["service"]
    box = _box(accent)
    txt = _label_inside(box, label)
    return VGroup(box, txt)


def External(label: str = "3rd-party") -> VGroup:
    """System-boundary marker — dashed rounded box, grey accent."""
    accent = STYLE["ACCENTS"]["external"]
    base = RoundedRectangle(
        width=STYLE["WIDTH"],
        height=STYLE["HEIGHT"],
        corner_radius=STYLE["CORNER_RADIUS"],
        stroke_color=accent,
        stroke_width=STYLE["STROKE_WIDTH"],
        fill_color=STYLE["FILL"],
        fill_opacity=STYLE["FILL_OPACITY"],
    )
    dashed = DashedVMobject(base, num_dashes=24, dashed_ratio=0.6)
    txt = _label_inside(base, label)
    return VGroup(dashed, txt)


# ---------------------------------------------------------------------------
# Helpers — connections, data flow, highlights
# ---------------------------------------------------------------------------

def connect(
    a,
    b,
    label: str | None = None,
    color: str = GREY_B,
    dashed: bool = False,
    buff: float = 0.15,
) -> VGroup:
    """Auto-orienting arrow between two components.

    Picks the closest edges based on relative position (horizontal vs.
    vertical dominance). Optional midpoint label.
    """
    a_c = a.get_center()
    b_c = b.get_center()
    dx = b_c[0] - a_c[0]
    dy = b_c[1] - a_c[1]
    if abs(dx) >= abs(dy):
        start = a.get_right() if dx > 0 else a.get_left()
        end = b.get_left() if dx > 0 else b.get_right()
        label_dir = UP
    else:
        start = a.get_top() if dy > 0 else a.get_bottom()
        end = b.get_bottom() if dy > 0 else b.get_top()
        label_dir = RIGHT

    arrow = Arrow(
        start=start,
        end=end,
        buff=buff,
        color=color,
        stroke_width=3,
        max_tip_length_to_length_ratio=0.12,
        max_stroke_width_to_length_ratio=8,
    )
    if dashed:
        arrow = DashedVMobject(arrow, num_dashes=14, dashed_ratio=0.55)

    if label:
        text = Text(
            label,
            font_size=STYLE["ARROW_LABEL_FONT_SIZE"],
            color=STYLE["LABEL_COLOR"],
        )
        text.next_to(arrow, label_dir, buff=0.08)
        return VGroup(arrow, text)
    return VGroup(arrow)


def flow_packet(start, end, color: str = YELLOW, radius: float = 0.09):
    """Animate a request 'packet' (Dot) traveling from start to end.

    Returns (Dot, Animation): use `self.play(animation)` to run it.
    Chain hops with `Succession` for multi-stop request lifecycles.

    Example:
        packet, hop1 = flow_packet(client, lb)
        _, hop2 = flow_packet(lb, app)
        _, hop3 = flow_packet(app, db)
        self.add(packet)
        self.play(Succession(hop1, hop2, hop3))
    """
    dot = Dot(point=start.get_center(), radius=radius, color=color)
    animation = dot.animate.move_to(end.get_center())
    return dot, animation


def highlight(component, color: str = YELLOW):
    """Pulse-highlight a component to draw attention. Returns an Animation."""
    return Indicate(component, scale_factor=1.15, color=color)


def ChapterTitle(text: str) -> Text:
    """Standard chapter title — top edge, large, bold.

    Use this exactly once per scene (if at all) to avoid two big titles
    competing on screen. Most middle chapters should NOT use a title — they
    pick up from the previous chapter's transition.
    """
    return Text(
        text,
        font_size=40,
        color=STYLE["LABEL_COLOR"],
        weight=BOLD,
    ).to_edge(UP, buff=0.35)


def Caption(text: str, position: str = "below", anchor=None, font_size: int = 26) -> Text:
    """Standard explanatory caption — small, placed in a non-overlapping zone.

    Args:
        text: short caption (≤10 words ideally).
        position: "below" / "right" / "above" / "left" — where to anchor
            relative to `anchor` (or to the frame if `anchor` is None).
        anchor: a mobject to position relative to; if None, snaps to the
            corresponding frame edge.
        font_size: defaults to 26. Always smaller than ChapterTitle.

    Use Caption for explanatory text that sits BESIDE a diagram. Never
    place a caption on top of a diagram — the diagram's visual integrity
    must be preserved.
    """
    cap = Text(text, font_size=font_size, color=STYLE["LABEL_COLOR"])
    direction_map = {
        "below": DOWN,
        "above": UP,
        "right": RIGHT,
        "left": LEFT,
    }
    direction = direction_map.get(position, DOWN)
    if anchor is not None:
        cap.next_to(anchor, direction, buff=0.35)
    else:
        # No anchor — snap to the corresponding frame edge.
        edge_map = {
            "below": DOWN,
            "above": UP,
            "right": RIGHT,
            "left": LEFT,
        }
        cap.to_edge(edge_map.get(position, DOWN), buff=0.55)
    return cap
