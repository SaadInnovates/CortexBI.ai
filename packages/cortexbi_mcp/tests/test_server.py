"""The MCP server, exercised through a real MCP client session (in-process transport)."""

from __future__ import annotations

from pathlib import Path

import pytest
from mcp import Client

from cortexbi_core.datasets.synthetic import ALL_GENERATORS
from cortexbi_mcp.server import build_server, load_toolkit


@pytest.fixture(scope="module")
def csv_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("mcp") / "marketing.csv"
    ALL_GENERATORS["marketing_spend"]().frame.to_csv(path, index=False)
    return path


async def test_tools_are_listed_read_only(csv_path: Path) -> None:
    async with Client(build_server(load_toolkit(csv_path))) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) == {"describe_dataset", "run_sql", "get_findings", "make_chart"}
    assert all(t.annotations and t.annotations.read_only_hint for t in tools.values())


async def test_describe_query_findings_and_chart(csv_path: Path) -> None:
    async with Client(build_server(load_toolkit(csv_path, run_analysis=True))) as client:
        described = (await client.call_tool("describe_dataset", {})).structured_content
        assert described is not None
        assert {"name": "channel", "type": "VARCHAR"} in described["columns"]
        assert described["row_count"] == 416
        assert described["findings_available"] > 0

        result = await client.call_tool(
            "run_sql", {"sql": "SELECT channel, SUM(spend) AS spend FROM data GROUP BY 1 ORDER BY 2 DESC"}
        )
        assert not result.is_error
        assert result.structured_content is not None
        assert result.structured_content["columns"] == ["channel", "spend"]

        findings = (await client.call_tool("get_findings", {"prefix": "kpi."})).structured_content
        assert findings is not None
        assert findings["findings"]
        assert all(f["id"].startswith("kpi.") for f in findings["findings"])

        chart = await client.call_tool(
            "make_chart",
            {
                "kind": "bar",
                "title": "Spend",
                "sql": "SELECT channel, SUM(spend) AS s FROM data GROUP BY 1",
                "x": "channel",
                "y": ["s"],
            },
        )
        assert chart.structured_content is not None
        assert chart.structured_content["kind"] == "bar"
        assert len(chart.structured_content["data"]) == 4


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE data",
        "SELECT * FROM read_csv('/etc/passwd')",
        "COPY data TO 'out.csv'",
        "ATTACH 'x.db'",
        "SELECT 1; SELECT 2",
    ],
)
async def test_unsafe_sql_is_a_tool_error_not_a_crash(csv_path: Path, sql: str) -> None:
    async with Client(build_server(load_toolkit(csv_path))) as client:
        result = await client.call_tool("run_sql", {"sql": sql})
    assert result.is_error


async def test_bad_chart_columns_and_missing_findings(csv_path: Path) -> None:
    async with Client(build_server(load_toolkit(csv_path))) as client:
        bad = await client.call_tool(
            "make_chart",
            {"kind": "line", "title": "t", "sql": "SELECT channel FROM data", "x": "channel", "y": ["nope"]},
        )
        assert bad.is_error
        empty = (await client.call_tool("get_findings", {})).structured_content
    assert empty is not None
    assert empty["findings"] == []
    assert "--analyze" in empty["note"]


def test_unsupported_file_type(tmp_path: Path) -> None:
    path = tmp_path / "data.xlsx"
    path.write_bytes(b"x")
    with pytest.raises(SystemExit, match="Unsupported"):
        load_toolkit(path)
