"""Draw the median pass time of every factor, on Obscur, from the saved factor runs.

    python tools/render_factor_figure.py --font-dir DIRECTORY
    python tools/render_factor_figure.py --check

The values are the medians and predictions of tools/gpu_factor_run_tables.py for the two
builds that run every condition. The free threaded run has two conditions and stays in the
tables. Drawing needs the packages in requirements-figures.txt. The check needs only the
standard library.
"""
import argparse
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gpu_factor_run_tables import RUNS, load  # noqa: E402
from obscur_figure import FACES, TOKENS_PATH, Measure, digest, font_files, pixels, tokens  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = "docs/gpu-pass-factors-figure.json"
INPUTS = (*(f"docs/evidence/{name}" for _, name, _ in RUNS), "docs/evidence/gpu-factor-predictions.json",
          TOKENS_PATH, "tools/obscur_figure.py", "tools/gpu_factor_run_tables.py",
          "tools/render_factor_figure.py")
OUTPUTS = tuple(f"docs/gpu-pass-factors-obscur{edition}.{extension}"
                for edition in ("", "-wide") for extension in ("png", "svg"))
FILLED, OPEN = "3.11.8 GIL", "3.14.11 GIL"
LOW_MS, HIGH_MS = 2.2, 2.6
TICKS = (2.2, 2.3, 2.4, 2.5, 2.6)
TITLE = "Pass time under one change at a time"
SUBTITLE = ("Median time of one pass (ms), by chunk size and condition. Filled circles are Python 3.11.8. "
            "Open circles are Python 3.14.11. Vertical bars are predicted.")
FOOTER = ("Both builds hold the interpreter lock. 10,000 passes for each point. The axis does not "
          "start at zero. One card, one machine, no latency bound.")


def load_data():
    rows = load()
    panels = []
    for size in sorted({row["chunk_blocks"] for row in rows}):
        points = {}
        for row in rows:
            if row["chunk_blocks"] != size or row["run"] not in (FILLED, OPEN):
                continue
            point = points.setdefault(row["condition"], {"condition": row["condition"],
                                                         "predicted": row["predicted_ms"]})
            point["filled" if row["run"] == FILLED else "open"] = row["host_ms"]["p50"]
        for point in points.values():
            if not all(LOW_MS <= point[key] <= HIGH_MS for key in ("predicted", "filled", "open")):
                raise ValueError("A value is outside the axis")
        panels.append({"chunk_blocks": size, "points": list(points.values())})
    return panels


def semantic_record(panels):
    return {"axis_ms": [LOW_MS, HIGH_MS], "panels": panels, "text": [TITLE, SUBTITLE, FOOTER]}


def draw(panels, wide, files, output, stem, description):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import rc_context
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from matplotlib.font_manager import FontProperties
    from matplotlib.lines import Line2D
    from matplotlib.patches import Circle

    rules = tokens()
    colors, space = rules["colors"], rules["space"]
    name = "wide" if wide else "narrow"
    edition, points = space[name], rules["type"]["points"][name]
    width, margin = edition["width"], edition["margin"]
    inner = width - 2 * margin
    measure = Measure(files)
    body = pixels(points["body"])
    pitch = body * rules["type"]["line_spacing"]
    labels, lines, marks = [], [], []

    def put(x, y, text, role, face, color, limit, align="left"):
        size = pixels(points[role])
        wrapped = measure.wrap(text, face, size, limit)
        for index, line in enumerate(wrapped):
            labels.append((x, y + index * size * rules["type"]["line_spacing"], line, face,
                           points[role], color, align))
        return len(wrapped) * size * rules["type"]["line_spacing"]

    def line(x0, y0, x1, y1, color, stroke):
        lines.append((x0, y0, x1, y1, color, stroke))

    y = margin
    y += put(margin, y, TITLE, "title", "Bold", colors["text"], inner) + 14
    y += put(margin, y, SUBTITLE, "subtitle", "Regular", colors["muted"], inner) + 44
    columns = 2 if wide else 1
    gap = space["wide"]["gap"] if wide else 48
    panel_width = (inner - gap * (columns - 1)) / columns
    row_height = 66
    name_room = 160
    plot_height = row_height * len(panels[0]["points"])
    panel_height = pitch + 24 + plot_height + 14 + pitch
    for number, panel in enumerate(panels):
        left = margin + (number % columns) * (panel_width + gap)
        top = y + (number // columns) * (panel_height + 56)
        size = panel["chunk_blocks"]
        put(left, top, f"{size} block{'s' if size > 1 else ''} per chunk", "card_title", "SemiBold",
            colors["text"], panel_width)
        plot_top = top + pitch + 24
        base = plot_top + plot_height
        plot_left = left + name_room
        plot_width = panel_width - name_room - 36

        def across(value):
            return plot_left + (value - LOW_MS) / (HIGH_MS - LOW_MS) * plot_width

        for tick in TICKS:
            line(across(tick), plot_top, across(tick), base, colors["divider"], 1)
            put(across(tick), base + 14, f"{tick:.1f}", "body", "Regular", colors["text"], 110, "center")
        line(plot_left, plot_top, plot_left, base, colors["border"], 2)
        line(plot_left, base, across(HIGH_MS), base, colors["border"], 2)
        for index, point in enumerate(panel["points"]):
            centre = plot_top + row_height * (index + 0.5)
            put(left, centre - body * 0.6, point["condition"], "body", "Regular", colors["text"], name_room)
            x = across(point["predicted"])
            line(x, centre - 26, x, centre + 26, colors["text"], 4)
            marks.append((across(point["filled"]), centre - 12, True))
            marks.append((across(point["open"]), centre + 12, False))
    rows_used = (len(panels) + columns - 1) // columns
    y += rows_used * panel_height + (rows_used - 1) * 56 + 48
    y += put(margin, y, FOOTER, "footer", "SemiBold", colors["muted"], inner)
    figure_height = int(-(-(y + space["footer_bottom"]) // 1))

    fonts = {face: FontProperties(fname=str(path)) for face, path in files.items()}
    to_points = 72 / 100
    with rc_context({"svg.fonttype": "path", "svg.hashsalt": "timing-pass-factors-obscur-v1"}):
        fig = Figure(figsize=((width + 0.01) / 100, (figure_height + 0.01) / 100), dpi=100,
                     facecolor=colors["canvas"])
        ax = fig.add_axes([0, 0, 1, 1])
        ax.set_xlim(0, width)
        ax.set_ylim(figure_height, 0)
        ax.axis("off")
        for x0, y0, x1, y1, color, stroke in lines:
            ax.add_line(Line2D([x0, x1], [y0, y1], color=color, linewidth=stroke * to_points,
                               solid_capstyle="butt"))
        for x, centre_y, filled in marks:
            ax.add_patch(Circle((x, centre_y), 10, facecolor=colors["text" if filled else "canvas"],
                                edgecolor=colors["text"], linewidth=3 * to_points, zorder=3))
        painted = []
        for x, label_y, text, face, size, color, align in labels:
            painted.append(ax.text(x, label_y, text, va="top", ha=align, fontproperties=fonts[face],
                                   fontsize=size, color=color, zorder=4))
        canvas = FigureCanvasAgg(fig)
        canvas.draw()
        renderer = canvas.get_renderer()
        inverse = ax.transData.inverted()
        boxes = []
        for label in painted:
            box = inverse.transform_bbox(label.get_window_extent(renderer))
            top, bottom = sorted((box.y0, box.y1))
            if box.x0 < 0 or top < 0 or box.x1 > width or bottom > figure_height:
                raise ValueError("A figure label extends outside the canvas: " + label.get_text())
            for other, x0, other_top, x1, other_bottom in boxes:
                if box.x0 < x1 and x0 < box.x1 and top < other_bottom - 4 and other_top < bottom - 4:
                    raise ValueError(f"Two figure labels overlap: {other} and {label.get_text()}")
            boxes.append((label.get_text(), box.x0, top, box.x1, bottom))
        for extension in ("png", "svg"):
            metadata = {"Description": description}
            if extension == "svg":
                metadata["Date"] = None
            path = output / f"{stem}.{extension}"
            fig.savefig(path, dpi=100, metadata=metadata)
            if extension == "svg":
                path.write_text("\n".join(row.rstrip() for row in path.read_text().splitlines()) + "\n",
                                encoding="utf-8", newline="\n")
        fig.clear()
    return {"width": width, "height": figure_height, "labels_within_canvas": len(labels),
            "minimum_font_points": min(item[4] for item in labels)}


def check_outputs():
    """Check the committed files with only the standard library."""
    record = json.loads((ROOT / MANIFEST).read_text(encoding="utf-8"))
    if record["evidence"] != semantic_record(load_data()):
        raise ValueError("Pass factor figure evidence is stale")
    for name in INPUTS:
        if record["inputs_sha256_lf"][name] != digest(ROOT / name, text=True):
            raise ValueError(f"Pass factor figure input changed: {name}")
    if set(record["outputs_sha256"]) != set(OUTPUTS):
        raise ValueError("Both PNG and SVG editions are required")
    for name, checksum in record["outputs_sha256"].items():
        if digest(ROOT / name) != checksum:
            raise ValueError(f"Pass factor figure output changed: {name}")
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--font-dir", type=Path, help="Directory of the three official static Inter TTFs")
    parser.add_argument("--check", action="store_true", help="Verify committed files without fonts or rendering")
    args = parser.parse_args()
    if args.check:
        check_outputs()
        print("Both pass factor editions match the saved runs and renderer")
        return
    if args.font_dir is None:
        parser.error("--font-dir is required for authoring; no font download is performed")
    panels = load_data()
    files, font_evidence = font_files(args.font_dir)
    description = json.dumps(semantic_record(panels), sort_keys=True)
    with tempfile.TemporaryDirectory() as temporary:
        output = Path(temporary)
        layout = {}
        for edition, wide in (("narrow", False), ("wide", True)):
            stem = "gpu-pass-factors-obscur" + ("-wide" if wide else "")
            layout[edition] = draw(panels, wide, files, output, stem, description)
        import PIL
        import matplotlib

        record = {
            "schema_version": 1,
            "evidence": semantic_record(panels),
            "rules": tokens()["basis"],
            "renderer": {"matplotlib": matplotlib.__version__, "Pillow": PIL.__version__, "backend": "Agg"},
            "layout": layout,
            "typography": {"release": "Inter 4.1", "files": font_evidence, "painted_faces": list(FACES)},
            "inputs_sha256_lf": {name: digest(ROOT / name, text=True) for name in INPUTS},
            "outputs_sha256": {"docs/" + path.name: digest(path) for path in sorted(output.iterdir())},
        }
        for path in output.iterdir():
            (ROOT / "docs" / path.name).write_bytes(path.read_bytes())
        (ROOT / MANIFEST).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")
    check_outputs()
    print("Rendered both pass factor editions from the saved runs with verified Inter files")


if __name__ == "__main__":
    main()
