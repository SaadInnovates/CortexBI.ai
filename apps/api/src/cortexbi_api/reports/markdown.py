"""The report as Markdown: for pasting into a wiki, a ticket or a pull request."""

from __future__ import annotations

from .model import Block, Report, Table

PRIORITY = {"high": "High", "medium": "Medium", "low": "Low"}


def _cell(text: str) -> str:
    """Table cells can't hold pipes or line breaks."""
    return " ".join(text.replace("|", "\\|").split())


def _text(text: str) -> str:
    """Data values must not turn into headings, links or HTML when the Markdown is rendered."""
    out = text.replace("\\", "\\\\")
    for char in "<>[]`*_#":
        out = out.replace(char, "\\" + char)
    return " ".join(out.split())


def _table(table: Table) -> list[str]:
    def row(cells: tuple[str, ...]) -> str:
        return "| " + " | ".join(_cell(_text(c)) for c in cells) + " |"

    align = ["---:" if i in table.numeric else "---" for i in range(len(table.columns))]
    lines = [row(table.columns), "| " + " | ".join(align) + " |", *(row(r) for r in table.rows), ""]
    if table.note:
        lines += [f"_{_text(table.note)}_", ""]
    return lines


def _block(block: Block, level: str = "##") -> list[str]:
    lines = [f"{level} {_text(block.title)}", ""]
    for p in block.paragraphs:
        lines += [_text(p), ""]
    if block.bullets:
        lines += [*(f"- {_text(b)}" for b in block.bullets), ""]
    if block.table is not None and block.table.rows:
        lines += _table(block.table)
    for chart in block.charts:
        points = ", ".join(
            f"{label}: {value:,.0f}" for label, value in zip(chart.labels, chart.values, strict=True)
        )
        lines += [f"_{_text(chart.title)}: {_text(points)}_", ""]
    return lines


def render_markdown(report: Report) -> str:
    when = (report.analysed_at or report.generated_at).strftime("%d %B %Y").lstrip("0")
    lines = [
        f"# {_text(report.dataset)}: analysis report",
        "",
        f"{_text(report.workspace)}, {when}. {report.rows:,} rows, {report.columns} columns."
        + (f" Dataset version {report.version}." if report.version else ""),
        "",
        f"[Open in CortexBI]({report.link})",
        "",
    ]
    if report.headline:
        lines += [f"**{_text(report.headline)}**", ""]
    if report.summary:
        lines += [_text(report.summary), ""]
    if report.kpis:
        lines += _block(Block("Key figures", table=Table(("Measure", "Value"), report.kpis, numeric=(1,))))
    for block in report.findings:
        lines += _block(block)
    if report.recommendations:
        lines += ["## Recommendations", ""]
        for r in report.recommendations:
            label = PRIORITY.get(r.priority, r.priority)
            lines += [f"- **{label} priority: {_text(r.action)}** {_text(r.rationale)}"]
        lines += [""]
    if report.analysis:
        lines += ["## The analysis in detail", ""]
        for block in report.analysis:
            lines += _block(block, "###")
    if report.notes:
        lines += ["## Notes on the data", "", *(f"- {_text(n)}" for n in report.notes), ""]
    lines += ["---", "", _text(footer(report)), ""]
    return "\n".join(lines)


def footer(report: Report) -> str:
    made = report.generated_at.strftime("%d %b %Y %H:%M UTC").lstrip("0")
    source = (
        "The summary was written by AI and checked against the computed figures."
        if report.ai_written
        else "The summary was generated from the computed figures."
    )
    review = " A person reviewed and approved it." if report.reviewed else ""
    return f"Made by CortexBI on {made}. Every number comes from the data.{review} {source}"
