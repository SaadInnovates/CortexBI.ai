from __future__ import annotations

from pathlib import Path
import sys
import json

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


from abia.service import (
    answer_business_question,
    clear_analysis_history_entries,
    delete_mongodb_document,
    get_mongodb_collection_stats,
    list_mongodb_collections,
    list_mongodb_databases,
    list_mongodb_documents,
    list_analysis_history_entries,
    run_abia_analysis,
    save_analysis_history_entry,
    seed_sample_sales_collection,
    upsert_mongodb_document,
)
from abia.config import AppConfig


def test_pipeline_generates_report_from_api(monkeypatch) -> None:
    import abia.graph as graph_module

    class FakeResponse:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self) -> bytes:
            payload = {
                "data": {
                    "items": [
                        {
                            "order_date": "2025-01-01",
                            "revenue": 10000,
                            "cost": 7000,
                            "customer": {"segment": "Enterprise", "region": "North"},
                        },
                        {
                            "order_date": "2025-02-01",
                            "revenue": 14000,
                            "cost": 9000,
                            "customer": {"segment": "SMB", "region": "South"},
                        },
                        {
                            "order_date": "2025-03-01",
                            "revenue": 18000,
                            "cost": 11000,
                            "customer": {"segment": "Enterprise", "region": "West"},
                        },
                    ]
                }
            }
            return json.dumps(payload).encode("utf-8")

    monkeypatch.setattr(graph_module, "urlopen", lambda request, timeout=0: FakeResponse())

    result = run_abia_analysis(
        source_type="api",
        source_config={
            "url": "https://example.test/api/sales",
            "method": "GET",
            "headers": {},
            "query_params": {"limit": 3},
            "data_path": "data.items",
        },
    )

    assert result["validation"]["is_valid"] is True
    assert result["statistics"]["row_count"] == 3
    assert "customer__segment" in result["raw_data"].columns


def test_pipeline_handles_human_review_and_alert_dispatch(monkeypatch, tmp_path: Path) -> None:
    import abia.graph as graph_module

    sent_requests: list[dict[str, object]] = []

    class FakeResponse:
        status = 202

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self) -> bytes:
            return b"{}"

    def fake_urlopen(request, timeout=0):
        sent_requests.append(
            {
                "url": request.full_url,
                "body": request.data.decode("utf-8") if request.data else "",
                "method": request.get_method(),
            }
        )
        return FakeResponse()

    monkeypatch.setattr(graph_module, "urlopen", fake_urlopen)

    frame = pd.DataFrame(
        {
            "order_date": ["2025-01-01", "2025-01-10", "2025-02-01", "2025-02-15", "2025-03-01", "2025-03-20"],
            "region": ["North", "South", "North", "East", "West", "South"],
            "revenue": [10000, 12500, 13100, 9800, 15800, 30000],
            "cost": [7000, 8100, 8600, 6500, 9900, 12000],
            "units": [8, 10, 11, 7, 13, 25],
        }
    )
    csv_path = tmp_path / "sales.csv"
    frame.to_csv(csv_path, index=False)

    result = run_abia_analysis(
        source_type="csv",
        source_config={
            "file_path": str(csv_path),
            "filename": csv_path.name,
            "human_review": {
                "required": True,
                "reviewer": "Finance Lead",
                "decision": "pending",
                "notes": "Confirm whether March revenue includes one-off enterprise deals.",
            },
            "alerting": {
                "webhook_url": "https://alerts.example.test/abia",
                "send_on_anomalies": True,
                "send_on_human_review": True,
            },
        },
    )

    assert result["human_review"]["status"] == "pending"
    assert result["recommendations"]["finalized"] is False
    assert result["alert_dispatch"]["status"] == "delivered"
    assert sent_requests[0]["url"] == "https://alerts.example.test/abia"
    assert "pending" in sent_requests[0]["body"]
    assert "Human Review" in result["report"]["markdown"]
    assert '"alert_dispatch"' in result["report"]["json"]


def test_pipeline_generates_report_from_mongodb(monkeypatch) -> None:
    import abia.graph as graph_module

    documents = [
        {"_id": "doc-1", "order_date": "2025-01-01", "region": "North", "revenue": 10000, "cost": 7000, "units": 8, "customer": {"segment": "Enterprise"}},
        {"_id": "doc-2", "order_date": "2025-01-10", "region": "South", "revenue": 12500, "cost": 8100, "units": 10, "customer": {"segment": "SMB"}},
        {"_id": "doc-3", "order_date": "2025-02-01", "region": "North", "revenue": 13100, "cost": 8600, "units": 11, "customer": {"segment": "Enterprise"}},
        {"_id": "doc-4", "order_date": "2025-02-15", "region": "East", "revenue": 9800, "cost": 6500, "units": 7, "customer": {"segment": "MidMarket"}},
        {"_id": "doc-5", "order_date": "2025-03-01", "region": "West", "revenue": 15800, "cost": 9900, "units": 13, "customer": {"segment": "Enterprise"}},
        {"_id": "doc-6", "order_date": "2025-03-20", "region": "South", "revenue": 30000, "cost": 12000, "units": 25, "customer": {"segment": "SMB"}},
    ]
    captured: dict[str, object] = {}

    class FakeCollection:
        def find(self, filter_document, projection_document):
            captured["filter"] = filter_document
            captured["projection"] = projection_document
            filtered_rows = documents
            for key, value in filter_document.items():
                filtered_rows = [row for row in filtered_rows if row.get(key) == value]
            return FakeCursor(filtered_rows)

    class FakeDatabase:
        def __getitem__(self, name: str):
            captured["collection"] = name
            return FakeCollection()

    class FakeCursor:
        def __init__(self, rows):
            self.rows = rows

        def limit(self, count: int):
            return self.rows[:count]

    class FakeMongoClient:
        def __init__(self, uri: str):
            captured["uri"] = uri

        def __getitem__(self, name: str):
            captured["database"] = name
            return FakeDatabase()

        def close(self) -> None:
            captured["closed"] = True

    monkeypatch.setattr(graph_module, "MongoClient", FakeMongoClient)

    result = run_abia_analysis(
        source_type="mongodb",
        source_config={
            "uri": "mongodb://localhost:27017/",
            "database": "analytics",
            "collection": "sales",
            "filter": {"region": "North"},
            "projection": {"_id": 1, "order_date": 1, "region": 1, "revenue": 1, "cost": 1, "units": 1},
        },
    )

    assert captured["uri"] == "mongodb://localhost:27017/"
    assert captured["database"] == "analytics"
    assert captured["collection"] == "sales"
    assert captured["filter"] == {"region": "North"}
    assert result["validation"]["is_valid"] is True
    assert result["statistics"]["row_count"] == 2
    assert result["raw_data"].iloc[0]["_id"] == "doc-1"
    assert "customer__segment" in result["raw_data"].columns
    assert captured["closed"] is True


def test_pipeline_can_target_specific_mongodb_document(monkeypatch) -> None:
    import abia.graph as graph_module

    documents = [
        {"_id": "doc-1", "order_date": "2025-01-01", "revenue": 10000, "cost": 7000, "units": 8},
        {"_id": "doc-2", "order_date": "2025-01-10", "revenue": 12500, "cost": 8100, "units": 10},
    ]
    captured: dict[str, object] = {}

    class FakeCollection:
        def find(self, filter_document, projection_document):
            captured["filter"] = filter_document
            rows = [row for row in documents if row.get("_id") == filter_document.get("_id")]
            return FakeCursor(rows)

    class FakeDatabase:
        def __getitem__(self, name: str):
            return FakeCollection()

    class FakeCursor:
        def __init__(self, rows):
            self.rows = rows

        def limit(self, count: int):
            return self.rows[:count]

    class FakeMongoClient:
        def __init__(self, uri: str):
            captured["uri"] = uri

        def __getitem__(self, name: str):
            return FakeDatabase()

        def close(self) -> None:
            pass

    monkeypatch.setattr(graph_module, "MongoClient", FakeMongoClient)

    result = run_abia_analysis(
        source_type="mongodb",
        source_config={
            "uri": "mongodb://localhost:27017/",
            "database": "analytics",
            "collection": "sales",
            "document_id": "doc-2",
        },
    )

    assert captured["filter"] == {"_id": "doc-2"}
    assert result["statistics"]["row_count"] == 1
    assert result["metadata"]["selected_document_id"] == "doc-2"


def test_service_manages_mongodb_documents(monkeypatch, tmp_path: Path) -> None:
    import abia.graph as graph_module

    documents = [{"_id": "doc-1", "order_date": "2025-01-01", "revenue": 10000}]

    class FakeInsertOneResult:
        def __init__(self, inserted_id):
            self.inserted_id = inserted_id

    class FakeReplaceOneResult:
        def __init__(self, matched_count, upserted_id=None):
            self.matched_count = matched_count
            self.upserted_id = upserted_id

    class FakeDeleteOneResult:
        def __init__(self, deleted_count):
            self.deleted_count = deleted_count

    class FakeDeleteManyResult:
        def __init__(self, deleted_count):
            self.deleted_count = deleted_count

    class FakeInsertManyResult:
        def __init__(self, inserted_ids):
            self.inserted_ids = inserted_ids

    class FakeCursor:
        def __init__(self, rows):
            self.rows = rows

        def limit(self, count: int):
            return self.rows[:count]

    class FakeCollection:
        def find(self, filter_document, projection_document):
            rows = documents
            for key, value in filter_document.items():
                rows = [row for row in rows if row.get(key) == value]
            return FakeCursor(rows)

        def insert_one(self, document):
            inserted = dict(document)
            inserted.setdefault("_id", f"doc-{len(documents) + 1}")
            documents.append(inserted)
            return FakeInsertOneResult(inserted["_id"])

        def replace_one(self, filter_document, document, upsert=False):
            for index, current in enumerate(documents):
                if current.get("_id") == filter_document.get("_id"):
                    documents[index] = dict(document)
                    return FakeReplaceOneResult(matched_count=1)
            documents.append(dict(document))
            return FakeReplaceOneResult(matched_count=0, upserted_id=document.get("_id"))

        def delete_one(self, filter_document):
            for index, current in enumerate(documents):
                if current.get("_id") == filter_document.get("_id"):
                    documents.pop(index)
                    return FakeDeleteOneResult(1)
            return FakeDeleteOneResult(0)

        def delete_many(self, filter_document):
            deleted = len(documents)
            documents.clear()
            return FakeDeleteManyResult(deleted)

        def insert_many(self, rows):
            inserted_ids = []
            for row in rows:
                inserted = dict(row)
                inserted.setdefault("_id", f"doc-{len(documents) + 1}")
                documents.append(inserted)
                inserted_ids.append(inserted["_id"])
            return FakeInsertManyResult(inserted_ids)

    class FakeDatabase:
        name = "analytics"

        def __getitem__(self, name: str):
            return FakeCollection()

        def list_collection_names(self):
            return ["sales", "archive"]

    class FakeMongoClient:
        def __init__(self, uri: str):
            self.uri = uri

        def __getitem__(self, name: str):
            return FakeDatabase()

        def list_database_names(self):
            return ["admin", "analytics"]

        def close(self) -> None:
            pass

    monkeypatch.setattr(graph_module, "MongoClient", FakeMongoClient)

    source_config = {
        "uri": "mongodb://localhost:27017/",
        "database": "analytics",
        "collection": "sales",
    }

    databases = list_mongodb_databases(source_config)
    assert databases == ["admin", "analytics"]

    collections = list_mongodb_collections(source_config)
    assert collections == ["sales", "archive"]

    preview = list_mongodb_documents(source_config, limit=10)
    assert preview[0]["_id"] == "doc-1"

    stats = get_mongodb_collection_stats(source_config)
    assert stats["document_count"] == 1
    assert "revenue" in stats["sample_fields"]

    upsert_result = upsert_mongodb_document(source_config, {"_id": "doc-2", "order_date": "2025-01-10", "revenue": 12000})
    assert upsert_result["status"] == "inserted"

    delete_result = delete_mongodb_document(source_config, "doc-1")
    assert delete_result["deleted_count"] == 1

    sample_csv_path = tmp_path / "sample.csv"
    pd.DataFrame(
        [
            {"order_date": "2025-02-01", "region": "North", "revenue": 15000, "cost": 9000, "units": 11},
            {"order_date": "2025-02-15", "region": "West", "revenue": 17000, "cost": 10200, "units": 12},
        ]
    ).to_csv(sample_csv_path, index=False)

    seed_result = seed_sample_sales_collection(
        source_config,
        sample_csv_path=str(sample_csv_path),
        replace_existing=True,
    )
    assert seed_result["inserted_count"] == 2
    assert seed_result["deleted_count"] >= 1


def test_service_persists_analysis_history(monkeypatch) -> None:
    import abia.graph as graph_module

    collections: dict[str, list[dict[str, object]]] = {
        "analysis_history": [],
    }

    class FakeInsertOneResult:
        def __init__(self, inserted_id):
            self.inserted_id = inserted_id

    class FakeDeleteManyResult:
        def __init__(self, deleted_count):
            self.deleted_count = deleted_count

    class FakeCursor:
        def __init__(self, rows):
            self.rows = list(rows)

        def sort(self, field_name: str, direction: int):
            self.rows = sorted(
                self.rows,
                key=lambda row: str(row.get(field_name, "")),
                reverse=direction == -1,
            )
            return self

        def limit(self, count: int):
            return self.rows[:count]

        def __iter__(self):
            return iter(self.rows)

    class FakeCollection:
        def __init__(self, name: str):
            self.name = name

        def find(self, filter_document, projection_document):
            rows = list(collections.setdefault(self.name, []))
            if filter_document:
                for key, value in filter_document.items():
                    rows = [row for row in rows if row.get(key) == value]
            return FakeCursor(rows)

        def insert_one(self, document):
            record = dict(document)
            record.setdefault("_id", f"history-{len(collections[self.name]) + 1}")
            collections[self.name].append(record)
            return FakeInsertOneResult(record["_id"])

        def delete_many(self, filter_document):
            deleted_count = len(collections[self.name])
            collections[self.name] = []
            return FakeDeleteManyResult(deleted_count)

    class FakeDatabase:
        def __getitem__(self, name: str):
            return FakeCollection(name)

    class FakeMongoClient:
        def __init__(self, uri: str):
            self.uri = uri

        def __getitem__(self, name: str):
            return FakeDatabase()

        def close(self) -> None:
            pass

    monkeypatch.setattr(graph_module, "MongoClient", FakeMongoClient)

    config = AppConfig(
        default_mongodb_uri="mongodb://localhost:27017/",
        default_mongodb_database="analytics",
        default_mongodb_history_collection="analysis_history",
    )

    save_analysis_history_entry(
        {
            "timestamp": "2026-03-12 10:00:00 UTC",
            "created_at": "2026-03-12T10:00:00+00:00",
            "source_type": "csv",
            "source_payload": {"filename": "older.csv", "file_bytes": b"order_date,revenue\n2025-01-01,10000\n"},
            "result": {"insights": {"executive_summary": "Older run"}},
            "summary": "Older run",
        },
        app_config=config,
    )
    save_analysis_history_entry(
        {
            "timestamp": "2026-03-12 11:00:00 UTC",
            "created_at": "2026-03-12T11:00:00+00:00",
            "source_type": "api",
            "source_payload": {"url": "https://example.test/api"},
            "result": {"insights": {"executive_summary": "Newest run"}},
            "summary": "Newest run",
        },
        app_config=config,
    )

    history_entries = list_analysis_history_entries(limit=10, app_config=config)

    assert [entry["summary"] for entry in history_entries] == ["Newest run", "Older run"]
    assert history_entries[1]["source_payload"]["file_bytes"] == b"order_date,revenue\n2025-01-01,10000\n"

    clear_result = clear_analysis_history_entries(app_config=config)
    assert clear_result["deleted_count"] == 2
    assert list_analysis_history_entries(limit=10, app_config=config) == []


def test_pipeline_generates_report_from_csv(tmp_path: Path) -> None:
    frame = pd.DataFrame(
        {
            "order_date": [
                "2025-01-01", "2025-01-05", "2025-01-10", "2025-01-15",
                "2025-02-01", "2025-02-05", "2025-02-10", "2025-02-15",
                "2025-03-01", "2025-03-05", "2025-03-10", "2025-03-20",
            ],
            "customer_id": ["C-001", "C-002", "C-001", "C-003", "C-004", "C-002", "C-001", "C-005", "C-004", "C-002", "C-006", "C-002"],
            "region": ["North", "South", "North", "East", "West", "South", "North", "East", "West", "South", "North", "South"],
            "revenue": [10000, 12500, 13100, 9800, 15800, 14000, 12000, 11000, 15000, 14500, 16000, 90000],
            "cost": [7000, 8100, 8600, 6500, 9900, 9200, 7800, 7300, 9400, 9100, 10000, 25000],
            "profit": [3000, 4400, 4500, 3300, 5900, 4800, 4200, 3700, 5600, 5400, 6000, 65000],
            "units": [8, 10, 11, 7, 13, 12, 9, 8, 12, 11, 14, 45],
        }
    )
    csv_path = tmp_path / "sales.csv"
    frame.to_csv(csv_path, index=False)

    result = run_abia_analysis(
        source_type="csv",
        source_config={
            "file_path": str(csv_path),
            "filename": csv_path.name,
            "kpi_targets": {"revenue": 100000, "units": 80},
        },
    )

    assert result["validation"]["is_valid"] is True
    assert result["statistics"]["row_count"] == 12
    assert result["statistics"]["period_comparison"]
    assert result["statistics"]["forecast_analysis"]
    assert result["statistics"]["concentration_analysis"]
    assert result["statistics"]["unit_economics"]
    assert result["statistics"]["target_tracking"]
    assert result["statistics"]["rfm_segmentation"]["segments"]
    assert result["statistics"]["lifecycle_stages"]["stages"]
    assert result["statistics"]["sensitivity_analysis"]["metrics"]
    assert "report" in result
    assert "Executive Summary" in result["report"]["markdown"]
    assert "Root Cause Analysis" in result["report"]["markdown"]
    assert result.get("root_causes")

    forecast_answer = answer_business_question("What is the forecast for revenue?", result)
    assert "forecast" in forecast_answer["answer"].lower() or "projected" in forecast_answer["answer"].lower()

    top_region_answer = answer_business_question("Top 2 regions by revenue", result)
    assert top_region_answer["matched"] is True
    assert len(top_region_answer["table"]) == 2

    target_answer = answer_business_question("Are we on target for revenue?", result)
    assert target_answer["matched"] is True
    assert target_answer["table"]

    chart_answer = answer_business_question("Plot revenue by region", result)
    assert chart_answer["matched"] is True
    assert chart_answer["chart"]["kind"] == "bar"
    assert chart_answer["chart"]["x"] == "region"

    root_cause_answer = answer_business_question("Why did anomalies happen?", result)
    assert root_cause_answer["matched"] is True
    assert root_cause_answer["table"]

    segment_answer = answer_business_question("What are the customer segments?", result)
    assert segment_answer["matched"] is True
    assert segment_answer["table"]

    driver_answer = answer_business_question("Which metrics drive highest profit?", result)
    assert driver_answer["matched"] is True
    assert driver_answer["table"]

    scenario_answer = answer_business_question("What if revenue increases 10%?", result)
    assert scenario_answer["matched"] is True
    assert "10.0%" in scenario_answer["answer"]
    assert scenario_answer["table"]