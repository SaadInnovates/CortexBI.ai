"""The report as a PDF, drawn with fpdf2 (pure Python: no browser or system libraries needed).

Text is set in Noto Sans (SIL Open Font License, bundled in ``fonts/``), which covers Latin, Greek
and Cyrillic scripts.
"""

from __future__ import annotations

from pathlib import Path

from fpdf import FPDF, Align, XPos, YPos
from fpdf.fonts import FontFace

from .charts import geometry
from .markdown import PRIORITY, footer
from .model import Block, Chart, Report, Table

FONTS = Path(__file__).parent / "fonts"
INK = (13, 27, 42)
SOFT = (51, 71, 91)
DIM = (91, 107, 123)
LINE = (213, 221, 229)
ACCENT = (14, 116, 144)
PRIORITY_COLOR = {"high": (240, 113, 122), "medium": (242, 169, 59), "low": LINE}


class _Pdf(FPDF):
    def __init__(self, report: Report) -> None:
        super().__init__(format="A4", unit="mm")
        self.report = report
        self.add_font("Noto", "", str(FONTS / "NotoSans-Regular.ttf"))
        self.add_font("Noto", "B", str(FONTS / "NotoSans-Bold.ttf"))
        self.set_margins(18, 18, 18)
        self.set_auto_page_break(auto=True, margin=18)
        self.set_title(f"{report.dataset}: analysis report")
        self.set_author("CortexBI")
        self.set_creator("CortexBI")

    def footer(self) -> None:
        self.set_y(-12)
        self.set_font("Noto", "", 8)
        self.set_text_color(*DIM)
        self.cell(0, 5, f"{self.report.dataset}, page {self.page_no()} of {{nb}}", align=Align.R)

    # ---------------------------------------------------------------- building blocks

    def para(
        self,
        size: float,
        value: str,
        *,
        bold: bool = False,
        color: tuple[int, int, int] = INK,
        gap: float = 2,
    ) -> None:
        self.set_font("Noto", "B" if bold else "", size)
        self.set_text_color(*color)
        self.multi_cell(0, size * 0.5, value, align=Align.L, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.ln(gap)

    def heading(self, value: str, size: float = 13) -> None:
        if self.will_page_break(30):  # keep a heading with what follows it
            self.add_page()
        self.ln(3)
        self.para(size, value, bold=True, gap=1.5)

    def bullets(self, items: tuple[str, ...]) -> None:
        self.set_font("Noto", "", 10)
        self.set_text_color(*SOFT)
        for item in items:
            self.set_x(self.l_margin)
            self.cell(5, 5, "\u2022")
            self.multi_cell(0, 5, item, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            self.ln(1)
        self.ln(1.5)

    def grid(self, table: Table) -> None:
        if not table.rows:
            return
        count = len(table.columns)
        # Each column as wide as its longest text (within limits), so short values don't wrap.
        widths = tuple(
            min(max(len(table.columns[i]), *(len(r[i]) for r in table.rows), 6), 34) for i in range(count)
        )
        aligns = tuple("RIGHT" if i in table.numeric else "LEFT" for i in range(count))
        self.set_font("Noto", "", 9)
        self.set_text_color(*INK)
        self.set_draw_color(*LINE)
        with self.table(
            col_widths=widths,
            text_align=aligns,
            borders_layout="HORIZONTAL_LINES",
            headings_style=FontFace(emphasis="BOLD", color=DIM),
            line_height=5.2,
            cell_fill_mode="NONE",
            padding=(1.2, 1.5),
            first_row_as_headings=True,
        ) as grid:
            for row in (table.columns, *table.rows):
                cells = grid.row()
                for value in row:
                    cells.cell(value)
        if table.note:
            self.ln(1)
            self.para(8.5, table.note, color=DIM)
        self.ln(2)

    def chart(self, chart: Chart) -> None:
        width, height = self.epw, 42.0
        if self.will_page_break(height + 8):
            self.add_page()
        self.para(9, chart.title, color=DIM, gap=1)
        x0, y0 = self.l_margin, self.get_y()
        g = geometry(chart, width, height, left=16, pad=2, axis=6)
        self.set_draw_color(*LINE)
        self.set_line_width(0.2)
        self.line(x0 + g.left, y0 + g.bottom, x0 + width - 2, y0 + g.bottom)
        self.set_dash_pattern(dash=0.8, gap=0.8)
        self.line(x0 + g.left, y0 + g.top, x0 + width - 2, y0 + g.top)
        self.set_dash_pattern()
        self.set_font("Noto", "", 7.5)
        self.set_text_color(*DIM)
        for value, y in ((g.high, g.top), (g.low, g.bottom)):
            self.set_xy(x0, y0 + y - 2)
            self.cell(g.left - 2, 4, value, align=Align.R)
        self.set_xy(x0 + g.left, y0 + height - 4)
        self.cell(40, 4, g.first)
        self.set_xy(x0 + width - 42, y0 + height - 4)
        self.cell(40, 4, g.last, align=Align.R)
        self.set_draw_color(*ACCENT)
        self.set_line_width(0.6)
        self.polyline([(x0 + x, y0 + y) for x, y in g.points])
        end_x, end_y = g.points[-1]
        self.set_fill_color(*ACCENT)
        self.circle(x=x0 + end_x, y=y0 + end_y, radius=0.9, style="F")
        self.set_fill_color(255, 255, 255)  # tables fill with the current colour
        self.set_line_width(0.2)
        self.set_xy(self.l_margin, y0 + height + 3)

    def block(self, block: Block, size: float = 13) -> None:
        self.heading(block.title, size)
        for paragraph in block.paragraphs:
            self.para(10, paragraph, color=SOFT)
        if block.bullets:
            self.bullets(block.bullets)
        if block.table is not None:
            self.grid(block.table)
        for c in block.charts:
            self.chart(c)


def render_pdf(report: Report) -> bytes:
    pdf = _Pdf(report)
    pdf.add_page()
    when = (report.analysed_at or report.generated_at).strftime("%d %B %Y").lstrip("0")

    pdf.para(9, "CortexBI analysis report", bold=True, color=ACCENT, gap=3)
    pdf.para(22, report.dataset, bold=True, gap=1)
    version = f", dataset version {report.version}" if report.version else ""
    pdf.para(
        9.5,
        f"{report.workspace}, {when}. {report.rows:,} rows, {report.columns} columns{version}.",
        color=DIM,
        gap=0.5,
    )
    pdf.set_font("Noto", "", 9.5)
    pdf.set_text_color(*ACCENT)
    pdf.cell(0, 5, "Open in CortexBI", link=report.link, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(3)
    pdf.set_draw_color(*LINE)
    pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
    pdf.ln(5)

    if report.headline:
        pdf.para(14, report.headline, bold=True, gap=2)
    if report.summary:
        pdf.para(10.5, report.summary, color=SOFT, gap=4)
    if report.kpis:
        pdf.block(Block("Key figures", table=Table(("Measure", "Value"), report.kpis, numeric=(1,))))
    for block in report.findings:
        pdf.block(block)
    if report.recommendations:
        pdf.heading("Recommendations")
        for rec in report.recommendations:
            top = pdf.get_y()
            pdf.set_x(pdf.l_margin + 4)
            pdf.set_font("Noto", "", 8.5)
            pdf.set_text_color(*DIM)
            pdf.cell(
                0,
                4.5,
                f"{PRIORITY.get(rec.priority, rec.priority)} priority",
                new_x=XPos.LMARGIN,
                new_y=YPos.NEXT,
            )
            for value, bold, color in ((rec.action, True, INK), (rec.rationale, False, SOFT)):
                pdf.set_x(pdf.l_margin + 4)
                pdf.set_font("Noto", "B" if bold else "", 10)
                pdf.set_text_color(*color)
                pdf.multi_cell(0, 5, value, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            if pdf.get_y() > top:  # a priority bar beside the recommendation (skipped across a page break)
                pdf.set_draw_color(*PRIORITY_COLOR.get(rec.priority, LINE))
                pdf.set_line_width(0.9)
                pdf.line(pdf.l_margin + 0.5, top + 0.5, pdf.l_margin + 0.5, pdf.get_y() - 0.5)
                pdf.set_line_width(0.2)
            pdf.ln(3)
    if report.analysis:
        pdf.heading("The analysis in detail", 15)
        for block in report.analysis:
            pdf.block(block, 11.5)
    if report.notes:
        pdf.heading("Notes on the data")
        pdf.bullets(report.notes)
    pdf.ln(4)
    pdf.set_draw_color(*LINE)
    pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
    pdf.ln(3)
    pdf.para(8.5, footer(report), color=DIM)
    return bytes(pdf.output())
