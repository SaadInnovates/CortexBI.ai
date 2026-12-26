# 0005. Store every dataset as Parquet and query it with DuckDB

- Status: Accepted
- Date: December 2026

## Context

Data arrives in many shapes: CSV, TSV, Excel, JSON and Parquet uploads, plus imports from PostgreSQL, MongoDB and REST APIs. The legacy app loaded everything into pandas and capped datasets at 50,000 rows to keep memory in check. Analyses, chat and dashboards all need to read the same data repeatedly, and imports need a stable snapshot so that refreshing a source doesn't change an analysis already run on the old rows.

## Decision

- **Normalise once, on ingest.** The worker reads each upload or import, cleans and profiles it, and writes it as a ZSTD-compressed Parquet file to S3-compatible storage, one file per dataset version. Imported sources also keep a snapshot of what was fetched.
- **Query with DuckDB.** The analytics engine opens the Parquet file as a DuckDB view and runs aggregations in SQL. pandas is used for the steps that need it (forecasting, anomaly detection), on the aggregated or sampled data.
- **Version, don't overwrite.** Refreshing a source or re-uploading creates a new dataset version. Old runs keep pointing at the version they analysed.

## Consequences

- One format for everything downstream: analytics, chat SQL (see [0004](0004-chat-reads-data-through-read-only-sql.md)), dashboard refreshes and previews all read Parquet.
- Columnar, compressed files keep storage small, and DuckDB reads only the columns a query needs, so the 50,000-row cap is gone.
- Postgres holds the application's own data (workspaces, runs, dashboards); customer data never sits in the application database.
- Each new version is a full copy. That is simple and safe for the dataset sizes this product targets (uploads up to 100 MB), but very large or fast-changing sources would want incremental loads later.
- Every query downloads or opens a file from storage; a cache of recent files avoids repeating that work within a session.

## Alternatives considered

- **Load customer data into Postgres tables.** Familiar, but it mixes customer data with application data, makes row-level security and schema changes harder, and Postgres is slower than DuckDB for scans and aggregations.
- **Query the source database live on every request.** Always fresh, but slow, puts load on the customer's database, and makes old analyses unrepeatable.
- **pandas everywhere.** The legacy approach; memory-bound and the reason for the old row cap.
