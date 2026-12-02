"""The house style in ``plotting-style-guide.md``, as code.

Carried over from the pypsa-eskom and pypsa-lesotho style systems so charts
from all three projects sit beside each other without re-reading. The guide is
the reference; this module is section 8.1 of it, and the two are kept identical.

    from src_style import plot_style as ps
    ps.apply()
    fig, ax = plt.subplots()
    ...
    ps.frame(fig, "Monthly generation", note="...",
             legend=ax.get_legend_handles_labels())

What is inherited unchanged: typography (Calibri), white backgrounds, black
axes and text, the Dark-2 title colour, the accent and technology palettes, the
Accent-1 sequential ramp, solid lines only, no dual y-axes, and the frame /
reference helpers.

What this repository adds, because the subject is a hydro cascade in the Mekong
rather than a national thermal system:

* **Cascade plants** (:data:`PLANT`) - a fixed colour per Nam Ngum station, so a
  plant keeps its colour on every chart in a set.
* **Hydrology roles** (:data:`WATER`) - inflow, turbined flow, spill and
  reservoir level, and the rule-curve treatment that goes with them.
* **Utilisation bands** (:data:`BAND`) - an ordered ramp with a neutral grey for
  "off", which sits outside the order.
* **Country map roles** (:data:`MAP`) - focus versus context countries, the
  voltage ramp and the river colours the introductory maps use.
"""

import textwrap

import matplotlib as mpl

# ---- theme colours ---------------------------------------------------------
ACCENTS = ["#4F81BD", "#C0504D", "#9BBB59", "#8064A2", "#4BACC6", "#F79646"]
POSITIVE, NEGATIVE, HIGHLIGHT = "#9BBB59", "#C0504D", "#F79646"
OTHER = "#7F7F7F"
TITLE = REFERENCE = "#1F497D"
GRID = "#EEECE1"
BAND_FILL, CALLOUT = "#FFFFCC", "#F0714E"
HISTORY_FILL = "#D2DBE5"
STATUS = (NEGATIVE, HIGHLIGHT, POSITIVE)          # below / marginal / above

# ---- technology palette, stack order bottom -> top -------------------------
TECHNOLOGY = {
    "Coal": "#96570F", "Nuclear": "#4A3AA7", "Gas": "#EB6834", "Hydro": "#1BAF7A",
    "Bioenergy": "#008300", "Wind": "#2A78D6", "Solar PV": "#EDA100",
    "Rooftop PV": "#FFBB2B", "Solar CSP": "#A16207", "Battery": "#E87BA4",
    "Pumped hydro": "#0B6E99", "OCGT": "#E34948", "Import": "#B9B8B3",
    "Unserved": "#262626", "Other": OTHER,
}
TECHNOLOGY_ALIASES = {
    "CSP": "Solar CSP", "Pumped storage": "Pumped hydro", "Diesel peakers": "OCGT",
    "Solar": "Solar PV", "solar": "Solar PV", "hydro": "Hydro", "wind": "Wind",
    "coal": "Coal", "Biomass": "Bioenergy", "biomass": "Bioenergy",
    "Waste": "Bioenergy", "Oil": "OCGT", "Diesel": "OCGT",
    "TH import": "Import", "Thai import": "Import",
    "Lao slack": "Unserved", "slack": "Unserved", "Load shedding": "Unserved",
}
STACK_ORDER = list(TECHNOLOGY)


def technology_colour(name):
    """The fixed colour of a technology, by its name or alias; grey when unknown."""
    return TECHNOLOGY.get(TECHNOLOGY_ALIASES.get(name, name), OTHER)


def stack_rank(name):
    """A technology's place in the stack, bottom = 0; unknown last."""
    name = TECHNOLOGY_ALIASES.get(name, name)
    return STACK_ORDER.index(name) if name in TECHNOLOGY else len(STACK_ORDER)


def tint(hex_colour, share):
    """A solid tint: `share` of the colour blended with white (0.6 -> 60% tint)."""
    r, g, b = (int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))
    return "#{:02X}{:02X}{:02X}".format(
        *(round(c * share + 255 * (1 - share)) for c in (r, g, b)))


def shade(hex_colour, share):
    """A solid shade: the colour darkened towards black (0.75 -> darkened 25%)."""
    r, g, b = (int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))
    return "#{:02X}{:02X}{:02X}".format(*(round(c * share) for c in (r, g, b)))


SEQUENTIAL = [tint(ACCENTS[0], s) for s in (0.3, 0.6, 1.0)]
SEQUENTIAL_LINES = [tint(ACCENTS[0], 0.6), ACCENTS[0], shade(ACCENTS[0], 0.75)]

SERIES_SHADES = (("tint", 1.0), ("tint", 0.6), ("shade", 0.65), ("tint", 0.35))


def series_colour(colour, index):
    """The `index`-th series drawn in `colour`: the colour, lighter, darker, lightest."""
    if index >= len(SERIES_SHADES):
        raise ValueError(
            f"{index + 1} series share one colour, and only {len(SERIES_SHADES)} "
            f"shades tell them apart - split the chart")
    kind, share = SERIES_SHADES[index]
    return tint(colour, share) if kind == "tint" else shade(colour, share)


def sequential(n, lines=False):
    """`n` steps of the Accent-1 ramp, light to dark."""
    base = SEQUENTIAL_LINES if lines else SEQUENTIAL
    if n <= len(base):
        return base[len(base) - n:] if n < len(base) else list(base)
    lo, hi = (0.5, 1.0) if lines else (0.25, 1.0)
    steps = [lo + (hi - lo) * i / (n - 1) for i in range(n)]
    return [tint(ACCENTS[0], s) for s in steps]


# ---- cascade plants --------------------------------------------------------
#: A fixed colour per Nam Ngum station, from the accents in cascade order
#: (upstream to downstream), so a plant keeps its colour across a chart set.
#: Nam Ngum 3 is not commissioned and takes the grey.
PLANT = {
    "NN5": ACCENTS[0], "NN4": ACCENTS[5], "NN3": OTHER,
    "NN2": ACCENTS[2], "NN1": ACCENTS[3],
}
PLANT_ORDER = ["NN5", "NN4", "NN3", "NN2", "NN1"]


def plant_colour(name):
    return PLANT.get(str(name).upper(), OTHER)


# ---- hydrology -------------------------------------------------------------
#: Water is not a technology, so it has its own roles. Inflow is what arrives,
#: turbined flow is what earns, spill is what is lost - so spill takes the
#: negative colour and turbined flow the technology Hydro colour.
WATER = {
    "inflow": ACCENTS[4],
    "turbine": TECHNOLOGY["Hydro"],
    "spill": NEGATIVE,
    "level": ACCENTS[0],
    "level_smoothed": shade(ACCENTS[0], 0.75),
}
#: Rule curves are thresholds, so they follow the reference treatment: Dark 2,
#: 1.25 pt, solid, labelled. The band between them is the history fill.
RULE_CURVE = {"upper": REFERENCE, "lower": REFERENCE, "band": HISTORY_FILL}

# ---- utilisation bands -----------------------------------------------------
#: An ordered quantity, so one hue light to dark. "Off" is a state rather than
#: a band and sits outside the ramp, in grey.
BAND = dict(zip(["0-25%", "25-50%", "50-75%", "75-100%"], sequential(4)))
BAND["off"] = tint(OTHER, 0.45)
BAND_ORDER = ["off", "0-25%", "25-50%", "50-75%", "75-100%"]


def band_ink(name):
    """Black or white label ink, whichever reads on that band's fill."""
    return "white" if name in ("50-75%", "75-100%") else "black"


# ---- maps ------------------------------------------------------------------
#: Focus countries carry a light tint; context countries recede to Background 2,
#: exactly as the national maps in the other projects treat neighbours.
MAP = {
    "focus_fill": {"LA": "#FDF6E6", "KH": "#EEF1FA", "TH": "#EEF6EC", "VN": "#F9EEF0"},
    "focus_edge": "#000000",
    "context_fill": "#EEECE1",
    "context_edge": "#FFFFFF",
    "context_ink": "#7F7F7F",
    "river": ACCENTS[0],
    "river_context": tint(ACCENTS[0], 0.3),
    "reservoir": tint(ACCENTS[0], 0.45),
    "basin": "#DDD9C3",
    "crossing": CALLOUT,
    "substation_face": "#FFFFFF",
    "substation_edge": "#000000",
}
#: Voltage is an ordered quantity: one hue, light to dark, width as a second
#: channel. Untagged voltage is unknown, not low, so it takes the grey.
VOLTAGE_CLASSES = [
    (500.0, "500 kV and above", shade(ACCENTS[0], 0.55), 2.2),
    (220.0, "220 - 330 kV", ACCENTS[0], 1.5),
    (110.0, "110 - 132 kV", tint(ACCENTS[0], 0.62), 1.0),
    (0.1, "below 110 kV", tint(ACCENTS[0], 0.34), 0.7),
]
VOLTAGE_UNKNOWN = ("voltage not tagged", tint(OTHER, 0.5), 0.6)

# ---- sizes -----------------------------------------------------------------
FULL_SLIDE, FULL_SLIDE_TALL = (11.7, 5.2), (11.7, 6.5)
HALF_SLIDE, MAP_SIZE, SHEET = (5.7, 4.5), (9.0, 6.5), (11.7, 9.5)
DPI = 200

#: False leaves the title and subtitle off every chart ``frame`` lays out, for
#: decks whose slide title already says what the chart shows. Tile titles stay.
TITLES = True

#: True puts the legend below the plots, centred, instead of above them.
LEGEND_BELOW = False


def slide_mode(on=True):
    """Drop the chart title and move the legend below, for slide decks.

    Two placements, one rule: whatever already carries the heading keeps it.
    On a slide the slide title does, so the chart drops its own and the legend
    takes the space under the plots. In a notebook or a standalone PNG nothing
    else carries it, so the title stays on and the legend sits under it.

        ps.slide_mode()        # decks
        ps.slide_mode(False)   # notebooks and archival PNGs (the default)

    Tile titles are unaffected either way - they name the panel, not the chart.
    """
    global TITLES, LEGEND_BELOW
    TITLES, LEGEND_BELOW = (not on), bool(on)

RC = {
    "font.family": "sans-serif",
    "font.sans-serif": ["Calibri", "Carlito", "Arial", "DejaVu Sans"],
    "font.size": 11,
    "text.color": "black",
    "figure.facecolor": "white",
    "figure.figsize": FULL_SLIDE,
    # Calibri carries bitmap copies of its letters at small pixel sizes and
    # matplotlib draws those blank, so 9-14 pt text vanishes at 100 dpi. At
    # 200 dpi only text under 8 pt is affected, and nothing here is that small.
    "figure.dpi": DPI,
    "figure.constrained_layout.use": True,
    "axes.facecolor": "white",
    "axes.edgecolor": "black",
    "axes.linewidth": 0.8,
    "axes.labelcolor": "black",
    "axes.labelsize": 12,
    "axes.titlesize": 12,
    "axes.titleweight": "bold",
    "axes.titlecolor": TITLE,
    "axes.titlelocation": "left",
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "axes.grid.axis": "y",
    "axes.axisbelow": True,
    "axes.xmargin": 0,
    "axes.prop_cycle": mpl.cycler(color=ACCENTS[:5]),
    "grid.color": GRID,
    "grid.linestyle": "--",
    "grid.linewidth": 0.6,
    "xtick.color": "black", "ytick.color": "black",
    "xtick.labelsize": 11, "ytick.labelsize": 11,
    "xtick.direction": "out", "ytick.direction": "out",
    "xtick.major.size": 3.5, "ytick.major.size": 3.5,
    "lines.linewidth": 2.0,
    "lines.markersize": 5,
    "legend.frameon": False,
    "legend.fontsize": 11,
    "hatch.color": "white",
    "hatch.linewidth": 0.8,
    "axes.unicode_minus": True,
    "savefig.dpi": DPI,
    "savefig.facecolor": "white",
}


def apply():
    """Make the house style matplotlib's default for everything drawn after."""
    mpl.rcParams.update(RC)


# Office's cloud fonts (Aptos) are not in C:\Windows\Fonts, so matplotlib never finds them.
_CLOUD_FONTS = r"~\AppData\Local\Microsoft\FontCache\4\CloudFonts"


def use_font(name="Aptos"):
    """Opt in to another typeface (e.g. Aptos) on top of the house style.

    Registers the font's files if matplotlib cannot see them - Office cloud fonts
    live under a per-user cache with numbered file names - then puts it first in
    the sans-serif list. Falls back to the house default if it is not installed.
    Returns True if the font is available.
    """
    import glob
    import os

    from matplotlib import font_manager as fm
    if not any(f.name == name for f in fm.fontManager.ttflist):
        for path in glob.glob(os.path.join(os.path.expanduser(_CLOUD_FONTS), name, "*.ttf")):
            fm.fontManager.addfont(path)
    if not any(f.name == name for f in fm.fontManager.ttflist):
        return False
    mpl.rcParams["font.family"] = "sans-serif"
    mpl.rcParams["font.sans-serif"] = [name] + [f for f in RC["font.sans-serif"] if f != name]
    return True


#: False leaves the heading off every *map* and moves its text into the fine
#: print at the bottom, so the slide title can carry it instead. Charts keep
#: their headings (``TITLES`` above governs those).
MAP_HEADINGS = False


def heading_line(title, subtitle=None):
    """A map's heading as one fine-print sentence: 'Title. Subtitle.'"""
    parts = [str(t).strip().rstrip(".") for t in (title, subtitle) if t and str(t).strip()]
    return ". ".join(parts) + "." if parts else ""


def frame(fig, title, subtitle=None, note=None, legend=None, legend_cols=6,
          legend_below=None, is_map=False):
    """Title, subtitle, a legend row and the note, plots laid out in the rest.

    Call once, after drawing. Heights are in inches, so the frame looks the
    same at every figure size.
    """
    if fig.get_layout_engine() is None:
        fig.set_layout_engine("constrained")
    if legend_below is None:
        legend_below = LEGEND_BELOW
    width, height = fig.get_size_inches()
    top = 1 - 0.10 / height
    if is_map and not MAP_HEADINGS:                    # heading goes to the fine print
        note = heading_line(title, subtitle) + (" " + note if note else "")
        title = None
    if title and TITLES:
        fig.text(0.01, top, title, ha="left", va="top", fontsize=16,
                 fontweight="bold", color=TITLE)
        top -= 0.36 / height
        if subtitle:
            fig.text(0.01, top, subtitle, ha="left", va="top", fontsize=12)
            top -= 0.28 / height
    rows = cols = 0
    handles = labels = None
    if legend and legend[1]:
        handles, labels = legend
        entry_in = [0.65 + 0.08 * len(str(lab)) for lab in labels]
        for cols in range(min(legend_cols, len(labels)), 0, -1):
            rows = -(-len(labels) // cols)
            if sum(max(entry_in[k * rows:(k + 1) * rows], default=0)
                   for k in range(cols)) <= width - 0.2:
                break
        rows = -(-len(labels) // cols)
        if not legend_below:
            cols = -(-len(labels) // rows)
            fig.legend(handles, labels, loc="upper left",
                       bbox_to_anchor=(0.005, top), ncols=cols, borderaxespad=0)
            top -= (0.27 * rows + 0.08) / height
    bottom = 0.0
    if note:
        note = textwrap.fill(note, width=int(width * 14))
        lines = note.count("\n") + 1
        fig.text(0.01, 0.08 / height, note, ha="left", va="bottom",
                 fontsize=10, linespacing=1.3)
        bottom = (0.14 + 0.19 * lines) / height
    if rows and legend_below:
        fig.legend(handles, labels, loc="lower center",
                   bbox_to_anchor=(0.5, bottom + 0.04 / height), ncols=cols,
                   borderaxespad=0)
        bottom += (0.27 * rows + 0.12) / height
    fig.get_layout_engine().set(rect=(0, bottom, 1, top - bottom))


def reference(ax, y, label, axis="y"):
    """A labelled threshold: Dark 2, 1.25 pt, solid, labelled at its end."""
    if axis == "y":
        ax.axhline(y, color=REFERENCE, linewidth=1.25, zorder=3)
        ax.annotate(label, xy=(1, y), xycoords=("axes fraction", "data"),
                    xytext=(-2, 3), textcoords="offset points", ha="right",
                    va="bottom", fontsize=10, color=REFERENCE)
    else:
        ax.axvline(y, color=REFERENCE, linewidth=1.25, zorder=3)
        ax.annotate(label, xy=(y, 1), xycoords=("data", "axes fraction"),
                    xytext=(3, -2), textcoords="offset points", ha="left",
                    va="top", fontsize=10, color=REFERENCE)


def rule_curve(ax, upper, lower, label_upper="Upper rule curve",
               label_lower="Lower rule curve"):
    """The operating band between two rule curves, with both edges labelled.

    Rule curves are thresholds rather than data, so they take the reference
    treatment - solid Dark 2, 1.25 pt - and the band between them the history
    fill. Solid, not dashed: the house style has no dashed data lines.
    """
    ax.fill_between(upper.index, lower.values, upper.values,
                    color=RULE_CURVE["band"], zorder=1, label="Operating range")
    ax.plot(upper.index, upper.values, color=RULE_CURVE["upper"],
            linewidth=1.25, zorder=3, label=label_upper)
    ax.plot(lower.index, lower.values, color=RULE_CURVE["lower"],
            linewidth=1.25, zorder=3, label=label_lower)


def map_axes(ax):
    """Strip a map of its axes, ticks and grid - the house map frame."""
    ax.set_xticks([])
    ax.set_yticks([])
    ax.grid(False)
    ax.set_facecolor("white")
    for spine in ax.spines.values():
        spine.set_visible(False)
    return ax


def size_key(ax, values, scale, unit="MW", loc="lower right", title="Capacity"):
    """Nested proportional circles, tangent at the bottom - the size legend.

    Area is what the reader compares, so the key shows areas, not a row of
    separate dots. Used by the plant maps and by any bubble chart.
    """
    import math
    import matplotlib.patches as mpatches
    from matplotlib.offsetbox import AnchoredOffsetbox, DrawingArea

    values = sorted(values, reverse=True)
    radii = [math.sqrt(scale(v) / math.pi) for v in values]
    rmax = radii[0]
    da = DrawingArea(2 * rmax + 74, 2 * rmax + 16, 0, 0)
    for r, v in zip(radii, values):
        da.add_artist(mpatches.Circle((rmax, r), r, facecolor="none",
                                      edgecolor="black", linewidth=0.8))
        da.add_artist(mpl.lines.Line2D([rmax, 2 * rmax + 8], [2 * r, 2 * r],
                                       color=GRID, linewidth=0.8))
        da.add_artist(mpl.text.Text(2 * rmax + 12, 2 * r, f"{v:,.0f} {unit}",
                                    va="center", fontsize=10, color="black"))
    box = AnchoredOffsetbox(loc=loc, child=da, frameon=False, borderpad=0.4)
    ax.add_artist(box)
    return box
