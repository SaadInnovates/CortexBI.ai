"""The report as a standalone HTML page: opens offline, prints cleanly, carries no scripts."""

from __future__ import annotations

from functools import cache

from jinja2 import Environment, PackageLoader, StrictUndefined, select_autoescape
from markupsafe import Markup

from .charts import svg
from .markdown import footer
from .model import Chart, Report


@cache
def _env() -> Environment:
    env = Environment(
        loader=PackageLoader("cortexbi_api.reports", "templates"),
        autoescape=select_autoescape(default=True, default_for_string=True),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )

    def chart(c: Chart) -> Markup:
        return Markup(svg(c))  # noqa: S704 - built by charts.svg, which escapes every text it holds

    env.globals["chart"] = chart
    return env


def render_html(report: Report) -> str:
    when = (report.analysed_at or report.generated_at).strftime("%d %B %Y").lstrip("0")
    return _env().get_template("report.html.j2").render(r=report, when=when, footer=footer(report))
