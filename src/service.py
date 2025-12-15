from typing import Optional 
from psycopg2.extras import execute_values, RealDictCursor
import os
import csv
import json
from init_db import get_connection  # imports centralized database connection
from datetime import datetime, timezone

# valid forms of data that will be accepted
VALID_FORMS = ("structured", "semi-structured", "unstructured")


def add_dataset(
    dset_name: str,
    form: str,
    source_url: Optional[str] = None,
    has_missing: Optional[bool] = None,
    instances: Optional[int] = None,
    features: Optional[int] = None,
):
    """
    Insert or update a row in the datasets table.
    This uses dset_name as the NATURAL KEY with ON CONFLICT because
    dataset names should be unique and we want to update existing records
    rather than fail on duplicates.
    Lastly: return row as tuple.
    """
    # check if the form is not in valid forms
    if form not in VALID_FORMS:
        raise ValueError(f"Invalid form={form}. Must be one of: {', '.join(VALID_FORMS)}") #raise the value error

    conn = get_connection() # get the connection
    # handle the expected operations
    try:
        with conn:
            with conn.cursor() as cur:
                query = """
                    INSERT INTO datasets
                        (dset_name, form, source_url, has_missing, instances, features)
                    VALUES
                        (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (dset_name) DO UPDATE
                    SET
                        form = EXCLUDED.form,
                        source_url = COALESCE(EXCLUDED.source_url, datasets.source_url),
                        has_missing = COALESCE(EXCLUDED.has_missing, datasets.has_missing),
                        instances = COALESCE(EXCLUDED.instances, datasets.instances),
                        features = COALESCE(EXCLUDED.features, datasets.features)
                    RETURNING dataset_id, dset_name, form, source_url,
                              has_missing, instances, features, created_at;
                """
                cur.execute(query, (dset_name, form, source_url, has_missing, instances, features),)
                row = cur.fetchone() #retrieve just a single row
                return row
    finally:
        conn.close() #close the connection

def add_version(dset_name: str, semver: str, changelog: Optional[str] = None):
    """
    This function will create or update a version row for a given dataset name.
    1) Looks up dataset_id by dset_name
    2) Inserts into versions based on (dataset_id, semver)
    3) If there is a  conflict, updates changelog if provided
    """
    conn = get_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                # resolve the dataset_id from datasets
                cur.execute(
                    "SELECT dataset_id FROM datasets WHERE dset_name = %s;",
                    (dset_name,),
                )
                # fetch one row
                row = cur.fetchone()
                # if there is no row
                if row is None:
                    raise ValueError(f"Dataset '{dset_name}' not found. Insert it first with add_dataset().") #raise the value Error

                dataset_id = row[0] #this is extracting the first element of the row and assigning it to dataset_id

                # Step 2: insert/update version
                query = """
                    INSERT INTO versions (dataset_id, semver, changelog)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (dataset_id, semver) DO UPDATE
                    SET changelog = COALESCE(EXCLUDED.changelog, versions.changelog)
                    RETURNING d_version_id, dataset_id, semver, changelog, created_at;
                """
                cur.execute(query, (dataset_id, semver, changelog)) #execute the query
                version_row = cur.fetchone() # a row from the versions
                return version_row #return the version row
    finally:
        # close the connection
        conn.close()

def resolve_version_id(dset_name, semver):
    """
    Given dataset name and semver, return d_version_id.
    Raises ValueError if not found.
    """
    conn = get_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT v.d_version_id
                    FROM versions v
                    JOIN datasets d ON d.dataset_id = v.dataset_id
                    WHERE d.dset_name = %s
                      AND v.semver = %s;
                    """,
                    (dset_name, semver),
                )
                row = cur.fetchone() # fetch one row
                if row is None: #if row is None
                    raise ValueError(f"No version found for dataset={dset_name}, semver={semver}") #raise the value error
                return row[0] #return row
    finally:
        conn.close() #close the connection

def log_ingest_run(dset_name, semver,started_at, ended_at, total_records, success: bool, error_message = None,user_id = None):
    """
    This inserts  a log row into ingest_logs for a given dataset and version, and run.

    - This links to versions via d_version_id
    - This links to users via user_id
    """
    d_version_id = resolve_version_id(dset_name, semver) #resolve the version id

    conn = get_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO ingest_logs
                        (d_version_id, user_id, started_at, ended_at,
                         total_records, success, error_message)
                    VALUES
                        (%s, %s, %s, %s, %s, %s, %s);
                    """,
                    (
                        d_version_id,
                        user_id,
                        started_at,
                        ended_at,
                        total_records,
                        success,
                        error_message,
                    ),
                )#Execute the query
    finally:
        conn.close() #close the connection

def write_audit_log(action, target_table, target_id = None, details = None, user_id = None):
    """
    Insert a row into audit_log.

    - user_id: who did it (FK to users.user_id, can be NULL)
    - action: short verb like 'INGEST_CSV', 'INGEST_CSV_FAILED', 'EXPORT_CSV'
    - target_table: e.g. 'samples', 'ingest_logs'
    - target_id: PK of affected row (if there is a single clear one)
    - details: JSON payload with extra info
    """
    conn = get_connection() #get the connection
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO audit_log
                        (user_id, action, target_table, target_id, details)
                    VALUES
                        (%s, %s, %s, %s, %s);
                    """,
                    (
                        user_id,
                        action,
                        target_table,
                        target_id,
                        json.dumps(details) if details is not None else None,
                    ),
                )
    finally:
        conn.close() #close connection

def ingest_csv(dset_name, semver, csv_path, batch_size = 1000, has_header = True):
    """
    Ingest a CSV file into the samples table for a given dataset+version.

    - If has_header=True: use the first row as header (DictReader normal behavior)
    - If has_header=False: infer column count from first line and generate
      generic names col_1, col_2, ..., col_N so this works for ANY dataset.
    """
    d_version_id = resolve_version_id(dset_name, semver)

    conn = get_connection()
    total_inserted = 0

    try:
        with conn:
            with conn.cursor() as cur:
                with open(csv_path, newline="", encoding="utf-8") as f:
                    if has_header:
                        reader = csv.DictReader(f)
                    else:
                        # Peek at the first data line to determine column count
                        first_line = f.readline().rstrip("\n")
                        columns = first_line.split(",") if first_line else []
                        col_count = len(columns)

                        if col_count == 0:
                            raise ValueError(f"No columns detected in file: {csv_path}")

                        # Generate generic fieldnames
                        fieldnames = [f"col_{i+1}" for i in range(col_count)]

                        # Rewind so we include the first row as data
                        f.seek(0)
                        reader = csv.DictReader(f, fieldnames=fieldnames)

                    batch = [] #array batch

                    for record in reader:
                        row_json_str = json.dumps(record)
                        batch.append((d_version_id, row_json_str))

                        if len(batch) >= batch_size:
                            execute_values(
                                cur,
                                "INSERT INTO samples (d_version_id, row_json) VALUES %s",
                                batch,
                            )
                            total_inserted += len(batch)
                            batch.clear()

                    if batch:
                        execute_values(
                            cur,
                            "INSERT INTO samples (d_version_id, row_json) VALUES %s",
                            batch,
                        )
                        total_inserted += len(batch)

        return total_inserted

    finally:
        conn.close()

def ingest_csv_with_logging(dset_name, semver, csv_path, batch_size = 1000, has_header = True, user_id = None):
    """
    Wrap ingest_csv with:
      - timing
      - write to ingest_logs
      - write to audit_log (success OR failure)

    user_id links this run to users.user_id (1 -> many logs).
    """
    
    started_at = datetime.now(timezone.utc)
    total_inserted = 0
    success = False
    error_message: Optional[str] = None

    try:
        total_inserted = ingest_csv(
            dset_name=dset_name,
            semver=semver,
            csv_path=csv_path,
            batch_size=batch_size,
            has_header=has_header,
        )
        success = True

        # Audit log: successful CSV ingest
        write_audit_log(
            action="INGEST_CSV",
            target_table="samples",
            target_id=None,
            details={
                "dataset": dset_name,
                "semver": semver,
                "csv_path": csv_path,
                "batch_size": batch_size,
                "has_header": has_header,
                "total_inserted": total_inserted,
            },
            user_id=user_id,
        )

        return total_inserted

    except Exception as e:
        error_message = str(e)

        # Audit log: failed ingest attempt
        write_audit_log(
            action="INGEST_CSV_FAILED",
            target_table="samples",
            target_id=None,
            details={
                "dataset": dset_name,
                "semver": semver,
                "csv_path": csv_path,
                "batch_size": batch_size,
                "has_header": has_header,
                "error": error_message,
                "total_inserted": total_inserted,
            },
            user_id=user_id,
        )

        raise

    finally:
        ended_at = datetime.now(timezone.utc)
        try:
            log_ingest_run(
                dset_name=dset_name,
                semver=semver,
                started_at=started_at,
                ended_at=ended_at,
                total_records=total_inserted,
                success=success,
                error_message=error_message,
                user_id=user_id,
            )
        except Exception as log_err:
            # log error
            print("WARNING: Failed to write ingest_logs entry:", log_err)

def _build_filter_clause(filters):
    """
    Builds a SQL snippet and parameter list from a simple filters dict.

    Supported patterns:
      - key: value           -> exact match on row_json->>'key'
      - key_gte: value       -> numeric >=
      - key_lte: value       -> numeric <=

    Returns:
      (sql_snippet, params_list)
    """
    conditions = []
    params: list = []

    for key, value in filters.items():
        if key.endswith("_gte"):
            field = key[:-4]
            op = ">="
            numeric = True
        elif key.endswith("_lte"):
            field = key[:-4]
            op = "<="
            numeric = True
        else:
            field = key
            op = "="
            numeric = False

        # Very simple safety check: only allow alphanumeric + underscore field names
        if not field.replace("_", "").isalnum():
            raise ValueError(f"Invalid field name in filter: {field!r}")

        if numeric:
            # Example: (row_json->>'col_1')::numeric >= %s
            conditions.append(f"((row_json->>'{field}')::numeric {op} %s)")
            params.append(value)
        else:
            # Example: (row_json->>'col_5') = %s
            conditions.append(f"(row_json->>'{field}') = %s")
            params.append(str(value))

    if not conditions:
        return "", []

    where_snippet = " AND " + " AND ".join(conditions)
    return where_snippet, params

def query_samples(dset_name, semver, filters = None, limit = 50):
    """
    Query samples for a given dataset and version with simple filters.

    Returns a list of dicts representing the JSON row content.
    """
    filters = filters or {}
    where_filters_sql, filter_params = _build_filter_clause(filters) #build the filter clause

    conn = get_connection() #get connection
    try:
        with conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                base_query = f"""
                    SELECT s.row_json
                    FROM samples s
                    JOIN versions v ON v.d_version_id = s.d_version_id
                    JOIN datasets d ON d.dataset_id = v.dataset_id
                    WHERE d.dset_name = %s
                      AND v.semver = %s
                      {where_filters_sql}
                    LIMIT %s;
                """
                # parameters for the query
                params = [dset_name, semver] + filter_params + [limit]
                # execute the query
                cur.execute(base_query, params)

                # fetch all rows
                rows = cur.fetchall()
                results: list[dict] = []

                # parse each row's JSON content
                for row in rows:
                    raw = row["row_json"]
                    if isinstance(raw, dict):
                        results.append(raw)
                    else:
                        results.append(json.loads(raw))

                # Return the list of result dicts
                return results
    finally:
        conn.close() #close the connection

def list_sample_columns(dset_name, semver, sample_limit=10):
    """
    Inspect up to sample_limit rows and return the set of JSON keys
    present in row_json. This helps you see which generic columns
    (e.g. col_1, col_2, ...) exist for ANY dataset/version.
    """
    conn = get_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT s.row_json
                    FROM samples s
                    JOIN versions v ON v.d_version_id = s.d_version_id
                    JOIN datasets d ON d.dataset_id = v.dataset_id
                    WHERE d.dset_name = %s
                      AND v.semver = %s
                    LIMIT %s;
                    """,
                    (dset_name, semver, sample_limit),
                )
                rows = cur.fetchall()

                keys = set()
                for (row_json_str,) in rows:
                    if isinstance(row_json_str, dict):
                        rec = row_json_str
                    else:
                        rec = json.loads(row_json_str)
                    keys.update(rec.keys())

                return keys #return keys
    finally:
        conn.close() #close connection

def export_to_csv(dset_name, semver, filters, out_path, limit = 10000, user_id = None):
    """
    Export queried samples to a CSV file.

    - Uses query_samples() under the hood
    - Writes CSV with headers based on JSON keys
    - Returns the number of rows written
    """
    filters = filters or {}

    # 1) Query data
    rows = query_samples(
        dset_name=dset_name,
        semver=semver,
        filters=filters,
        limit=limit,
    )

    if not rows:
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        print("No rows matched filters; nothing exported.")
        return 0

    # 2) Ensure folder exists
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    # 3) Determine CSV headers from keys of first row
    fieldnames = sorted(rows[0].keys())

    # 4) Write CSV
    with open(out_path, mode="w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)

    print(f"Exported {len(rows)} rows to {out_path}")
    
    # Audit log: CSV export
    write_audit_log(
        action="EXPORT_CSV",
        target_table="samples",
        target_id=None,
        details={
            "dataset": dset_name,
            "semver": semver,
            "filters": filters,
            "out_path": out_path,
            "limit": limit,
            "exported_rows": len(rows),
        },
        user_id=user_id,
    )
    return len(rows)

if __name__ == "__main__":
    current_user_id = None  # or set to an existing users.user_id

    row = add_dataset(
        dset_name="Iris",
        form="structured",
        source_url="https://archive.ics.uci.edu/ml/datasets/iris",
        has_missing=False,
        instances=150,
        features=4,
    )

    print("Inserted/updated dataset row: ")
    print(row)

    v_row = add_version(
        dset_name="Iris",
        semver="1.0.0",
        changelog="Initial version loaded from original CSV",
    )
    print("Upserted version row:")
    print(v_row)

    # 2) Ingest CSV data 
    # If you want to run a raw ingest without logging, call ingest_csv(...) WITHOUT user_id.
    # The previous raw ingest call included a user_id argument which does not exist on ingest_csv
    # so it was commented out to avoid a runtime error.
   
    inserted = ingest_csv(
        dset_name="Iris",
        semver="1.0.0",
        csv_path="./data/iris.csv",
        batch_size=50,
        has_header=False,   # <-- IMPORTANT: treat file as having NO header
    )
    print(f"Ingested {inserted} rows into samples.")

    # 3) Query a subset using generic column names
    # For a headerless file, col_1..col_N correspond to the CSV columns.
    # Example assumption for Iris: col_1=sepal_length, col_5=species
    filters = {"col_5": "Iris-setosa", "col_1_gte": 5.0}
    results = query_samples(
        dset_name="Iris",
        semver="1.0.0",
        filters=filters,
        limit=20,
    )
    print("Query returned", len(results), "rows.")
    for r in results:
        print(r)

    # 4) Optionally export that subset to CSV
    out_path = "./exports/iris_setosa_ge5.csv"
    exported = export_to_csv(
        dset_name="Iris",
        semver="1.0.0",
        filters=filters,
        out_path=out_path,
        limit=20,
    )
    print(f"Exported {exported} rows.")
    
    # 2) Ingest CSV data with logging (headerless example)
    inserted = ingest_csv_with_logging(
        dset_name="Iris",
        semver="1.0.0",
        csv_path="./data/iris.csv",
        batch_size=50,
        has_header=False,   # headerless CSV → col_1, col_2, ...
        user_id=None,       # or some real user_id later
    )
    print(f"Ingested {inserted} rows into samples.")

    # 3) See what columns exist for this dataset/version
    cols = list_sample_columns("Iris", "1.0.0")
    print("Observed columns for Iris 1.0.0:", cols)

    # 4) Query a subset using generic column names (example: col_5 is label)
    filters = {"col_5": "Iris-setosa", "col_1_gte": 5.0}
    results = query_samples(
        dset_name="Iris",
        semver="1.0.0",
        filters=filters,
        limit=20,
    )
    print("Query returned", len(results), "rows.")
    for r in results:
        print(r)