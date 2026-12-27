"""Dashboards: pinning from chat, layout, refresh, roles, tenancy and public share links."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx

from cortexbi_core.agents.fake import ScriptedProvider
from cortexbi_core.agents.llm import ToolCall

from .test_ai import _ready_dataset

SQL = "SELECT region, SUM(revenue) AS revenue FROM data GROUP BY region ORDER BY region"


async def _answer_with_chart(client: httpx.AsyncClient, queue: Any, llm: ScriptedProvider, ws: str) -> int:
    """One saved answer holding a query (index 0) and a chart (index 0); returns its message id."""
    dataset_id = await _ready_dataset(client, queue, ws)
    conversation = (
        await client.post(f"/api/v1/workspaces/{ws}/conversations", json={"dataset_id": dataset_id})
    ).json()
    url = f"/api/v1/workspaces/{ws}/conversations/{conversation['id']}"
    llm.script = [
        [ToolCall("q1", "run_sql", {"sql": SQL, "purpose": "revenue by region"})],
        [
            ToolCall(
                "c1",
                "make_chart",
                {"kind": "bar", "title": "Revenue by region", "sql": SQL, "x": "region", "y": ["revenue"]},
            )
        ],
        "North leads.",
    ]
    await client.post(f"{url}/messages", json={"question": "Revenue by region?"})
    messages = (await client.get(url)).json()["messages"]
    return int(messages[1]["id"])


async def test_pin_arrange_refresh_and_share(  # noqa: PLR0915 - one end-to-end journey
    client: httpx.AsyncClient,
    make_client: Callable[[], httpx.AsyncClient],
    queue: Any,
    llm: ScriptedProvider,
    register: Any,
    first_workspace: Any,
) -> None:
    await register(client, "dash@example.com")
    ws = await first_workspace(client)
    message_id = await _answer_with_chart(client, queue, llm, ws)
    base = f"/api/v1/workspaces/{ws}/dashboards"

    dashboard = (await client.post(base, json={"name": "Weekly revenue"})).json()
    url = f"{base}/{dashboard['id']}"
    chart = (
        await client.post(
            f"{url}/widgets", json={"source": {"message_id": message_id, "kind": "chart", "index": 0}}
        )
    ).json()
    table = (
        await client.post(
            f"{url}/widgets",
            json={"source": {"message_id": message_id, "kind": "query", "index": 0}, "size": "full"},
        )
    ).json()
    note = (await client.post(f"{url}/widgets", json={"text": "Targets reset in Q1."})).json()

    assert chart["kind"] == "chart"
    assert chart["title"] == "Revenue by region"
    assert chart["spec"]["x"] == "region"
    assert len(chart["spec"]["data"]) > 0
    assert table["kind"] == "table"
    assert table["title"] == "Revenue by region"  # from the query's purpose
    assert table["size"] == "full"
    assert note["spec"] == {"text": "Targets reset in Q1."}

    missing = await client.post(
        f"{url}/widgets", json={"source": {"message_id": message_id, "kind": "chart", "index": 5}}
    )
    assert missing.status_code == 404
    neither = await client.post(f"{url}/widgets", json={"title": "Empty"})
    assert neither.status_code == 422

    # Reorder: the note first.
    layout = (
        await client.put(f"{url}/layout", json={"widget_ids": [note["id"], chart["id"], table["id"]]})
    ).json()
    assert [w["id"] for w in layout["widgets"]] == [note["id"], chart["id"], table["id"]]
    partial = await client.put(f"{url}/layout", json={"widget_ids": [note["id"]]})
    assert partial.status_code == 409

    renamed = (
        await client.patch(f"{url}/widgets/{chart['id']}", json={"title": "Regions", "size": "full"})
    ).json()
    assert renamed["title"] == "Regions"
    assert renamed["size"] == "full"

    refreshed = (await client.post(f"{url}/refresh")).json()
    assert refreshed == {"refreshed": 2, "failed": []}

    listed = (await client.get(base)).json()
    assert listed[0]["widget_count"] == 3
    assert listed[0]["shared"] is False

    # Share: anyone with the link can read it, without the SQL behind the widgets.
    share = (await client.post(f"{url}/share")).json()
    assert share["path"] == f"/share/{share['token']}"
    visitor = make_client()
    public = await visitor.get(f"/api/v1/shared/{share['token']}")
    assert public.status_code == 200
    assert public.headers["cache-control"] == "no-store"
    body = public.json()
    assert body["name"] == "Weekly revenue"
    assert [w["kind"] for w in body["widgets"]] == ["note", "chart", "table"]
    assert all("sql" not in w["spec"] for w in body["widgets"])
    assert (await client.get(base)).json()[0]["shared"] is True

    # A new link replaces the old one; turning sharing off kills it.
    second = (await client.post(f"{url}/share")).json()
    assert (await visitor.get(f"/api/v1/shared/{share['token']}")).status_code == 404
    assert (await visitor.get(f"/api/v1/shared/{second['token']}")).status_code == 200
    assert (await client.delete(f"{url}/share")).status_code == 204
    assert (await visitor.get(f"/api/v1/shared/{second['token']}")).status_code == 404
    assert (await visitor.get("/api/v1/shared/not-a-real-token")).status_code == 404

    assert (await client.delete(f"{url}/widgets/{note['id']}")).status_code == 204
    assert (await client.delete(url)).status_code == 204
    assert (await client.get(url)).status_code == 404


async def test_roles_and_tenancy(
    client: httpx.AsyncClient,
    make_client: Callable[[], httpx.AsyncClient],
    queue: Any,
    llm: ScriptedProvider,
    register: Any,
    first_workspace: Any,
) -> None:
    await register(client, "owner-d@example.com")
    ws = await first_workspace(client)
    message_id = await _answer_with_chart(client, queue, llm, ws)
    base = f"/api/v1/workspaces/{ws}/dashboards"
    dashboard = (await client.post(base, json={"name": "Board"})).json()
    url = f"{base}/{dashboard['id']}"

    # A viewer can look but not change or share.
    viewer = make_client()
    await register(viewer, "viewer-d@example.com")
    await client.post(f"/api/v1/workspaces/{ws}/members", json={"email": "viewer-d@example.com"})
    assert (await viewer.get(url)).status_code == 200
    assert (await viewer.post(base, json={"name": "Mine"})).status_code == 403
    assert (await viewer.post(f"{url}/share")).status_code == 403

    # An editor can build dashboards but not publish them.
    editor = make_client()
    await register(editor, "editor-d@example.com")
    await client.post(
        f"/api/v1/workspaces/{ws}/members", json={"email": "editor-d@example.com", "role": "editor"}
    )
    pin = {"source": {"message_id": message_id, "kind": "chart", "index": 0}}
    assert (await editor.post(f"{url}/widgets", json=pin)).status_code == 201
    assert (await editor.post(f"{url}/share")).status_code == 403

    # Another workspace sees nothing, and can't pin this workspace's answers into its own dashboard.
    outsider = make_client()
    await register(outsider, "outsider-d@example.com")
    other_ws = await first_workspace(outsider)
    assert (await outsider.get(url)).status_code == 404
    theirs = (
        await outsider.post(f"/api/v1/workspaces/{other_ws}/dashboards", json={"name": "Theirs"})
    ).json()
    stolen = await outsider.post(f"/api/v1/workspaces/{other_ws}/dashboards/{theirs['id']}/widgets", json=pin)
    assert stolen.status_code == 404


async def test_a_grouped_chart_keeps_its_groups_when_pinned_and_refreshed(
    client: httpx.AsyncClient, queue: Any, llm: ScriptedProvider, register: Any, first_workspace: Any
) -> None:
    await register(client, "grouped@example.com")
    ws = await first_workspace(client)
    dataset_id = await _ready_dataset(client, queue, ws)
    conversation = (
        await client.post(f"/api/v1/workspaces/{ws}/conversations", json={"dataset_id": dataset_id})
    ).json()
    url = f"/api/v1/workspaces/{ws}/conversations/{conversation['id']}"
    sql = "SELECT region, channel, SUM(revenue) AS revenue FROM data GROUP BY 1, 2 ORDER BY 1"
    chart_call = {
        "kind": "bar",
        "title": "Revenue by region and channel",
        "sql": sql,
        "x": "region",
        "y": ["revenue"],
        "series": "channel",
    }
    llm.script = [[ToolCall("c1", "make_chart", chart_call)], "Shown by channel."]
    await client.post(f"{url}/messages", json={"question": "Revenue by region and channel?"})
    message_id = int((await client.get(url)).json()["messages"][1]["id"])

    base = f"/api/v1/workspaces/{ws}/dashboards"
    dashboard = (await client.post(base, json={"name": "Channels"})).json()
    widget = (
        await client.post(
            f"{base}/{dashboard['id']}/widgets",
            json={"source": {"message_id": message_id, "kind": "chart", "index": 0}},
        )
    ).json()
    groups = widget["spec"]["y"]
    assert len(groups) == 3  # one bar set per channel, not one series through all of them
    assert len(widget["spec"]["data"]) == 4  # one row per region

    assert (await client.post(f"{base}/{dashboard['id']}/refresh")).json() == {"refreshed": 1, "failed": []}
    fresh = (await client.get(f"{base}/{dashboard['id']}")).json()["widgets"][0]["spec"]
    assert fresh["y"] == groups
    assert len(fresh["data"]) == 4
