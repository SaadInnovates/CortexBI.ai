> **v2 rewrite in progress (branch `v2`).** CortexBI is being rebuilt as a multi-tenant AI analytics platform: FastAPI + Postgres + DuckDB + Arq workers, a Next.js frontend, and a tool-calling agent layer (Claude by default). The original Streamlit app lives in [`legacy/`](legacy/) and still runs (`uv run streamlit run legacy/app.py`) until v2 reaches parity.
>
> Dev quickstart: `make install && make check`, plus `make up` for Postgres, Redis and S3-compatible storage.

# CortexBI

CortexBI is an autonomous business intelligence application built with LangGraph, Streamlit, and Python. It ingests structured business data from CSV files, MongoDB collections, and JSON APIs, then produces decision-ready analytics, anomaly investigations, executive summaries, recommendations, and exportable reports.

The system is intended for analyst, operations, and leadership workflows where teams need more than static dashboards. CortexBI combines data preparation, statistical analysis, anomaly detection, root-cause exploration, KPI tracking, customer segmentation, sensitivity analysis, and conversational follow-up analysis in a single workflow.

## Core Capabilities

### Data ingestion and preparation

- CSV ingestion
- MongoDB ingestion with filters, projections, and document-level analysis
- JSON API ingestion with GET and POST support
- Nested JSON flattening into analyzable tabular columns
- Schema detection, validation, normalization, missing-value handling, and duplicate removal

### Business intelligence outputs

- Headline KPI metrics
- Correlation and trend analysis
- Category and segment breakdowns
- Period-over-period comparison
- Forecast analysis for time-based metrics
- Concentration-risk analysis
- Unit economics
- KPI target tracking with variance-to-target status

### Advanced diagnostic analysis

- Statistical anomaly detection with Isolation Forest and rule-based fallback
- Root cause analysis for anomalous records
- Suggested contributing business drivers behind abnormal behavior
- Sensitivity analysis showing which metrics have the strongest relationship to the primary outcome
- Conversational what-if scenario analysis such as revenue-upside or downside prompts

### Customer and entity intelligence

- RFM segmentation using recency, frequency, and monetary value
- Lifecycle-stage analysis such as New, Active, At-Risk, and Churned
- Cohort-oriented profiling for retention and value concentration review

### Decision support and delivery

- Executive summary generation
- Strategy recommendations and confidence scoring
- Human-review checkpoints before finalization
- Alert webhook dispatch for anomaly or review conditions
- Markdown, HTML, and JSON report exports
- MongoDB-backed analysis history with rerun support
- Chat-style business query assistant with optional chart responses

## Workflow Architecture

CortexBI runs as a stateful LangGraph workflow with these stages:

1. Data ingestion
2. Data processing
3. Statistical analysis
4. Anomaly detection
5. Insight generation
6. Strategy recommendation
7. Human review
8. Report generation
9. Alert dispatch

This workflow allows the application to carry validated data, statistical outputs, anomaly context, recommendations, and report payloads through a single analytical run.

## Dashboard Experience

The Streamlit application includes these primary views:

- Summary: executive summary, key points, and business implications
- Intelligence: forecast, concentration, target tracking, segmentation, lifecycle, and sensitivity outputs
- Data Quality: row counts, duplicate removal, missing-value resolution, and processed preview data
- Visuals: charts for trends and grouped business views
- Anomalies: anomaly tables and root-cause analysis
- Recommendations: strategic narrative, recommended actions, confidence, and review state
- Ask CortexBI: conversational Q&A over the active analysis run
- Report: rendered report output with export actions

## Supported Sources

### CSV

Use a local file upload or file path.

### MongoDB

Analyze either a full collection or a specific document. The UI also supports MongoDB data management actions such as preview, seed, upsert, delete, and collection discovery.

### API JSON

Connect to REST endpoints and configure:

- request method
- headers
- query parameters
- JSON request body
- nested records path such as `data.items`

## Quick Start

### 1. Create and activate a virtual environment

Python 3.11 or newer is required.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 2. Install the project

```powershell
python -m pip install -e .[dev]
```

### 3. Create local configuration

```powershell
Copy-Item .env.example .env
```

### 4. Configure optional integrations

- Set `GROQ_API_KEY` for LLM-backed narratives and fallback answers
- Set `DEFAULT_ALERT_WEBHOOK_URL` if you want a default webhook prefilled in the UI
- Keep the MongoDB defaults if your local database runs on `localhost:27017` and uses `analytics.sales`

### 5. Start the app

```powershell
streamlit run app.py
```

## Environment Variables

```env
LLM_PROVIDER=groq
GROQ_API_KEY=your_groq_api_key
GROQ_MODEL=llama-3.3-70b-versatile
ANOMALY_CONTAMINATION=0.05
MAX_ROWS=50000
DEFAULT_API_TIMEOUT=30

DEFAULT_MONGODB_URI=mongodb://localhost:27017/
DEFAULT_MONGODB_HOST=localhost
DEFAULT_MONGODB_PORT=27017
DEFAULT_MONGODB_USER=
DEFAULT_MONGODB_PASSWORD=
DEFAULT_MONGODB_DATABASE=analytics
DEFAULT_MONGODB_COLLECTION=sales
DEFAULT_MONGODB_HISTORY_COLLECTION=analysis_history

DEFAULT_ALERT_WEBHOOK_URL=
```

## Typical Usage Flow

1. Select a source: CSV, MongoDB, or API JSON.
2. Optionally add KPI targets in JSON form such as `{"revenue": 120000, "units": 100}`.
3. Optionally require analyst review before finalization.
4. Optionally configure an alert webhook URL.
5. Run the analysis.
6. Review summary, intelligence, anomalies, recommendations, and exported report outputs.
7. Use Ask CortexBI for follow-up business questions.

## Example Questions for Ask CortexBI

- What is total revenue?
- Top 3 regions by revenue
- What changed versus the previous period?
- What is the forecast for revenue?
- Are we on target for revenue?
- Why did anomalies happen?
- What are the customer segments?
- Which metrics drive highest profit?
- What if revenue increases 10%?
- Plot revenue by region

## MongoDB Defaults and Examples

Default local setup:

- URI: `mongodb://localhost:27017/`
- Database: `analytics`
- Collection: `sales`

Example filter:

```json
{ "region": "North" }
```

Example projection:

```json
{ "_id": 0, "revenue": 1, "region": 1 }
```

Sample `mongosh` seed data:

```javascript
use analytics
db.sales.insertMany([
  { order_date: "2025-01-05", region: "North", product: "Analytics Suite", customer_segment: "Enterprise", revenue: 42000, cost: 26000, units: 32 },
  { order_date: "2025-02-16", region: "East", product: "Analytics Suite", customer_segment: "Enterprise", revenue: 45000, cost: 27500, units: 35 },
  { order_date: "2025-05-08", region: "North", product: "Analytics Suite", customer_segment: "Enterprise", revenue: 112000, cost: 70500, units: 82 },
  { order_date: "2025-06-20", region: "South", product: "Reporting Hub", customer_segment: "SMB", revenue: 21500, cost: 14300, units: 16 }
])
```

## API Examples

### DummyJSON carts

```text
Endpoint URL: https://dummyjson.com/carts?limit=30
Method: GET
Headers JSON: {}
Query Params JSON: {}
Request Body JSON: {}
Records Path: carts
```

### DummyJSON products

```text
Endpoint URL: https://dummyjson.com/products?limit=50
Method: GET
Headers JSON: {}
Query Params JSON: {}
Request Body JSON: {}
Records Path: products
```

## Alert Webhooks

A webhook URL allows CortexBI to POST a JSON payload to another system when alert conditions are met, such as anomaly findings or required human review.

For testing, you can use:

```text
https://httpbin.org/post
```

## Project Structure

- `app.py`: Streamlit entry point
- `src/abia/analysis.py`: analytical computations, anomaly logic, segmentation, lifecycle, and sensitivity analysis
- `src/abia/graph.py`: LangGraph workflow and orchestration
- `src/abia/service.py`: service layer and conversational BI logic
- `src/abia/reporting.py`: Markdown, HTML, and JSON report generation
- `src/abia/llm.py`: LLM-backed narrative layer with deterministic fallback
- `src/abia/config.py`: environment-backed configuration
- `tests/test_pipeline.py`: regression coverage for end-to-end workflow behavior

## Testing

Run the regression suite with:

```powershell
pytest
```

## Operational Notes

- CortexBI works without external LLM credentials. In that mode it falls back to deterministic narratives and rule-based question answering where possible.
- MongoDB imports are lazy so CSV workflows and test runs still work when MongoDB is not available at startup.
- Analysis history can be persisted in MongoDB for cross-session rerun support.
- Nested MongoDB and API payloads are flattened before statistical processing.

## Package Metadata

The installable Python package name is `abia`, while the application and UI are presented as CortexBI.
