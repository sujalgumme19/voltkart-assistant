"""Build browser and PDF charts from the same SQLite results."""

import math

from reportlab.graphics import renderSVG
from reportlab.graphics.charts.barcharts import VerticalBarChart
from reportlab.graphics.charts.lineplots import LinePlot
from reportlab.graphics.charts.piecharts import Pie
from reportlab.graphics.shapes import Drawing, Group, String
from reportlab.lib.colors import HexColor


COLORS = [
    HexColor("#1D593D"),
    HexColor("#307B83"),
    HexColor("#B47830"),
    HexColor("#725C9C"),
    HexColor("#AC5555"),
]


def chart_drawing(chart):
    labels = chart["labels"]
    values = chart["values"]
    kind = chart["type"]
    drawing = Drawing(440, 285)
    drawing.add(String(
        220, 262, chart["title"][:75], fontSize=13, textAnchor="middle"
    ))

    if kind == "pie":
        pie = Pie()
        pie.x, pie.y, pie.width, pie.height = 24, 30, 195, 195
        pie.data = values
        pie.labels = [""] * len(values)
        for i in range(len(values)):
            pie.slices[i].fillColor = COLORS[i % len(COLORS)]
        drawing.add(pie)

        for i, (label, value) in enumerate(zip(labels, values)):
            drawing.add(String(
                235, 241 - i * 17, f"{label[:22]}: {value:,}",
                fontSize=9, fillColor=COLORS[i % len(COLORS)],
            ))
        return drawing

    stride = max(1, math.ceil(len(labels) / 8))
    if kind == "bar":
        plot = VerticalBarChart()
        plot.data = [values]
        plot.categoryAxis.categoryNames = [
            label[:14] if i % stride == 0 else "" for i, label in enumerate(labels)
        ]
        plot.categoryAxis.labels.fontSize = 8
        plot.bars[0].fillColor = COLORS[0]
    else:
        plot = LinePlot()
        plot.data = [list(enumerate(values))]
        plot.lines[0].strokeColor = COLORS[0]
        plot.lines[0].strokeWidth = 2
        plot.xValueAxis.valueMin = 0
        plot.xValueAxis.valueMax = max(1, len(labels) - 1)
        plot.xValueAxis.valueSteps = list(range(0, len(labels), stride))
        plot.xValueAxis.labelTextFormat = lambda value: labels[int(value)][:14]
        plot.xValueAxis.labels.fontSize = 8

    plot.x, plot.y, plot.width, plot.height = 88, 63, 328, 172
    drawing.add(plot)
    drawing.add(String(
        252, 20, chart["x_label"][:55], fontSize=10, textAnchor="middle"
    ))

    vertical = Group()
    vertical.add(String(
        0, 0, chart["y_label"][:40], fontSize=10, textAnchor="middle"
    ))
    vertical.translate(17, 149)
    vertical.rotate(90)
    drawing.add(vertical)
    return drawing


def make_chart(spec, results):
    kind = spec.get("type")
    if kind not in ("bar", "line", "pie"):
        raise ValueError("Choose a bar, line, or pie chart.")

    columns = results["columns"]
    rows = results["rows"]
    if len(columns) != 2 or not rows:
        raise ValueError("A chart needs one label column and one numeric column.")

    limit = 13 if kind == "pie" else 30
    if len(rows) > limit:
        raise ValueError(f"Please narrow this chart to {limit} or fewer data points.")

    labels = [str(row[0]) for row in rows]
    values = [row[1] for row in rows]
    if not all(isinstance(value, (int, float)) and math.isfinite(value) for value in values):
        raise ValueError("The chart values must be numbers.")
    if kind == "pie" and (any(value < 0 for value in values) or not any(values)):
        raise ValueError("A pie chart needs nonnegative values and a positive total.")

    chart = {
        "title": str(spec.get("title") or f"{columns[1]} by {columns[0]}")[:100],
        "type": kind,
        "x_label": str(spec.get("x_label") or columns[0])[:70],
        "y_label": str(spec.get("y_label") or columns[1])[:70],
        "labels": labels,
        "values": values,
    }
    chart["svg"] = renderSVG.drawToString(chart_drawing(chart))
    return chart
