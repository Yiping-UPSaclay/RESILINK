"""Visual conventions of the lab (ADR-0009 rule 5), in one place; the React theme will take the same values (P4).

* Systems: Okabe-Ito colours, colour-blind safe - electricity amber, gas blue, telecom reddish purple.
* Hazard: one blue scale, darker for deeper water classes (TRI depth class upper bound); past fires' burnt areas in
  dark brown, the chosen event darker. Results: one sequential scale (light yellow to dark red).
* Territory status on the France map: grey (release built), amber (campaign run), green (scored against an event).
* Numbers: people-hours as k / M; estimates with their 5-95 % band where one exists; tiers as badges.
"""

from __future__ import annotations

import math
import re

SYSTEM_COLORS: dict[str, tuple[int, int, int]] = {"elec": (230, 159, 0), "gas": (0, 114, 178),
                                                  "telecom": (204, 121, 167), "facility": (120, 120, 120)}
SYSTEM_LABELS = {"elec": "Electricity", "gas": "Gas", "telecom": "Mobile telecom", "facility": "Facilities"}
COMMUNE_COLOR = (150, 150, 150)
FLOOD_COLOR = (33, 113, 181)
FIRE_COLOR = (90, 60, 40)  # burnt areas: dark brown, apart from the systems' hues and the results' yellow-to-red scale
# Flood depth classes by the upper bound of the TRI class (``im_max``, metres): light to dark blue
FLOOD_STOPS = [(0.5, (158, 202, 225), "up to 0.5 m"), (1.0, (66, 146, 198), "0.5 to 1 m"),
               (2.0, (33, 113, 181), "1 to 2 m"), (float("inf"), (8, 48, 107), "over 2 m")]
STATUS_COLORS = {"release": (150, 150, 150), "campaign": (230, 159, 0), "scored": (0, 158, 115)}
STATUS_LABELS = {"release": "release built", "campaign": "risk campaign run", "scored": "scored against an observed event"}
# Sequential results scale (5 stops, light to dark): value v in [0, 1]
RESULT_STOPS = [(255, 255, 178), (254, 204, 92), (253, 141, 60), (240, 59, 32), (189, 0, 38)]
TIER_BADGES = {"public": ":green-badge[public]", "internal": ":orange-badge[internal]",
               "restricted": ":red-badge[restricted]"}


def system_color_js(alpha: int = 230) -> str:
    """deck.gl expression colouring a tile feature by its system (property ``layer``). pydeck adds the '@@='."""
    parts = [f"properties.layer === '{k}' ? [{r}, {g}, {b}, {alpha}]" for k, (r, g, b) in SYSTEM_COLORS.items()]
    return " : ".join(parts) + f" : [120, 120, 120, {alpha}]"


def flood_color_js(alpha: int = 120, prop: str = "properties.im_max") -> str:
    """deck.gl expression colouring a flood polygon by its depth class (pydeck adds the '@@=')."""
    expr = f"[{', '.join(map(str, FLOOD_STOPS[-1][1]))}, {alpha}]"
    for hi, (r, g, b), _ in reversed(FLOOD_STOPS[:-1]):
        expr = f"{prop} <= {hi} ? [{r}, {g}, {b}, {alpha}] : {expr}"
    return expr


def flood_legend(scenario: str) -> str:
    rows = "".join(swatch(c, label) for _, c, label in FLOOD_STOPS)
    return f'<div style="font-size:0.85em;margin:4px 0">Flood {scenario}: water depth</div>{rows}'


# Fire danger: EFFIS classes of the FWI (A-FW-03), light green to dark red; Météo des forêts in its own colours
FIRE_CLASS_COLORS: dict[str, tuple[int, int, int]] = {
    "very_low": (161, 217, 155), "low": (217, 239, 139), "moderate": (254, 224, 139), "high": (253, 174, 97),
    "very_high": (244, 109, 67), "extreme": (165, 0, 38)}
FIRE_CLASS_LABELS = {"very_low": "very low (< 5.2)", "low": "low (5.2-11.2)", "moderate": "moderate (11.2-21.3)",
                     "high": "high (21.3-38)", "very_high": "very high (38-50)", "extreme": "extreme (>= 50)"}
MDF_LABELS = {1: "1 · faible", 2: "2 · modéré", 3: "3 · élevé", 4: "4 · très élevé"}
MDF_COLORS = [(0, 158, 115), (240, 228, 66), (230, 159, 0), (213, 94, 0)]  # green, yellow, orange, red


def fire_class_legend(current: str | None) -> str:
    """The six FWI danger classes as a legend; ``current`` in bold."""
    rows = []
    for k, c in FIRE_CLASS_COLORS.items():
        label = FIRE_CLASS_LABELS[k]
        rows.append(swatch(c, f"<b>{label}</b>" if k == current else label))
    return '<div style="font-size:0.85em;margin:4px 0">FWI danger class (EFFIS)</div>' + "".join(rows)


def fire_color_js(selected: str | None = None, alpha: int = 150) -> str:
    """deck.gl expression for burnt areas: the selected event (property ``scenario_id``) dark, the others faint."""
    r, g, b = FIRE_COLOR
    if not selected or not re.fullmatch(r"[\w.-]+", selected):
        return f"[{r}, {g}, {b}, {alpha}]"
    return f"properties.scenario_id === '{selected}' ? [{r}, {g}, {b}, {alpha}] : [{r}, {g}, {b}, 35]"


def fire_legend(selected: str | None = None) -> str:
    label = f"Burnt area of {selected}" if selected else "Burnt areas of past fires"
    return swatch(FIRE_COLOR, f"{label} (EFFIS)")


# Wildfire hazard map (DDTM 13 aléa subi): six classes, pale yellow to deep purple-red (property ``class_code``)
ZONE_STOPS: list[tuple[int, tuple[int, int, int], str]] = [
    (1, (255, 245, 204), "very low"), (2, (254, 217, 118), "low"), (3, (253, 141, 60), "moderate"),
    (4, (227, 26, 28), "high"), (5, (177, 0, 38), "very high"), (6, (103, 0, 77), "exceptional")]


def zone_color_js(alpha: int = 110, prop: str = "properties.class_code") -> str:
    """deck.gl expression colouring a hazard zone by its class (1 very low to 6 exceptional)."""
    expr = f"[{', '.join(map(str, ZONE_STOPS[-1][1]))}, {alpha}]"
    for code, (r, g, b), _ in reversed(ZONE_STOPS[:-1]):
        expr = f"{prop} <= {code} ? [{r}, {g}, {b}, {alpha}] : {expr}"
    return expr


def zone_legend() -> str:
    rows = "".join(swatch(c, label) for _, c, label in ZONE_STOPS)
    return f'<div style="font-size:0.85em;margin:4px 0">Wildfire hazard (DDTM 13, 2014)</div>{rows}'


def result_color(v: float) -> tuple[int, int, int]:
    v = min(max(float(v), 0.0), 1.0) * (len(RESULT_STOPS) - 1)
    i = min(int(v), len(RESULT_STOPS) - 2)
    t = v - i
    a, b = RESULT_STOPS[i], RESULT_STOPS[i + 1]
    return (round(a[0] + (b[0] - a[0]) * t), round(a[1] + (b[1] - a[1]) * t), round(a[2] + (b[2] - a[2]) * t))


def result_color_js(alpha: int = 200) -> str:
    """deck.gl expression for a row with ``v`` in [0, 1] (piecewise linear over RESULT_STOPS)."""
    n = len(RESULT_STOPS) - 1
    seg = []
    for i in range(n):
        a, b = RESULT_STOPS[i], RESULT_STOPS[i + 1]
        lo, hi = i / n, (i + 1) / n
        t = f"((v - {lo:.4f}) / {hi - lo:.4f})"
        rgb = ", ".join(f"{a[c]} + ({b[c] - a[c]}) * {t}" for c in range(3))
        seg.append((hi, f"[{rgb}, {alpha}]"))
    expr = seg[-1][1]
    for hi, colour in reversed(seg[:-1]):
        expr = f"v <= {hi:.4f} ? {colour} : {expr}"
    return expr


def rgb_hex(c: tuple[int, int, int]) -> str:
    return "#{:02x}{:02x}{:02x}".format(*c)


def swatch(c: tuple[int, int, int], label: str, shape: str = "square") -> str:
    """One legend entry as HTML (a coloured square or line, then the label)."""
    css = "height:4px;margin-top:6px" if shape == "line" else "height:12px"
    return (f'<div style="display:flex;gap:6px;align-items:flex-start;margin:2px 0">'
            f'<span style="display:inline-block;width:14px;{css};background:{rgb_hex(c)};border-radius:2px"></span>'
            f'<span style="font-size:0.85em">{label}</span></div>')


def ramp_legend(lo: float, hi: float, label: str) -> str:
    stops = ", ".join(rgb_hex(c) for c in RESULT_STOPS)
    return (f'<div style="font-size:0.85em;margin:4px 0">{label}</div>'
            f'<div style="height:10px;border-radius:2px;background:linear-gradient(to right, {stops})"></div>'
            f'<div style="display:flex;justify-content:space-between;font-size:0.8em">'
            f'<span>{fmt_number(lo)}</span><span>{fmt_number(hi)}</span></div>')


def fmt_number(x: float | None) -> str:
    """1.67 M, 223 k, 41.2, 0.031; '-' when missing."""
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "-"
    a = abs(x)
    if a >= 1e6:
        return f"{x / 1e6:.2f} M"
    if a >= 1e4:
        return f"{x / 1e3:.0f} k"
    if a >= 1e3:
        return f"{x / 1e3:.1f} k"
    if a >= 10:
        return f"{x:.1f}"
    return f"{x:.3g}"


def fmt_band(value: float | None, lo: float | None, hi: float | None) -> str:
    """'1.67 M (1.61 M - 1.75 M)': a value with its 5-95 % band."""
    if lo is None or hi is None or (isinstance(lo, float) and math.isnan(lo)):
        return fmt_number(value)
    return f"{fmt_number(value)} ({fmt_number(lo)} - {fmt_number(hi)})"
