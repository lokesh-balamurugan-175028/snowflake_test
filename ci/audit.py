#!/usr/bin/env python3
"""Deployment audit log: creates and updates the audit table, inserts rows,
and reads the last successful deploy.

Commands:
  python3 ci/audit.py log --status STATUS [--selected FILE] [--run-results FILE]
  python3 ci/audit.py last-good --branch BRANCH

Table: <AUDIT_DATABASE>.<AUDIT_SCHEMA>.DEPLOYMENT_LOG, set in ci/environments.yml
  - `log` first makes sure the schema and table exist. It adds any expected
    column that is missing. It never drops or changes an existing column.
  - Table DDL, inserts and reads all run as SNOWFLAKE_ROLE, the environment's role.
    That role needs CREATE SCHEMA on the audit database, and CREATE TABLE, ALTER
    and INSERT on the audit schema.

Event details come from environment variables set by the workflow:
  AUDIT_EVENT, COMMIT_SHA, PR_NUMBER, PR_TITLE, PR_AUTHOR, APPROVER,
  MERGED_BY, FROM_BRANCH, TO_BRANCH, RUN_URL
"""
import argparse
import importlib.metadata
import json
import os
import re

import snowflake.connector

# Audit location comes from the `audit:` block in ci/environments.yml, which the
# workflows pass in as AUDIT_DATABASE and AUDIT_SCHEMA.
AUDIT_DATABASE = os.environ["AUDIT_DATABASE"]
SCHEMA = os.environ["AUDIT_SCHEMA"]
TABLE = "DEPLOYMENT_LOG"
FULL_TABLE = f"{AUDIT_DATABASE}.{SCHEMA}.{TABLE}"

# A model name: letters, digits and underscores only. Anything else (such as
# error text from a failed dbt command) is ignored.
MODEL_NAME = re.compile(r"[A-Za-z0-9_]+")

# Statuses stored in the table. Anything not listed here is stored as "failed".
#   success        the job finished and everything it does is done
#   pending_merge  a revert PR was opened and is waiting for review and merge
#   failed         the job did not finish successfully
SUCCESS = "success"
PENDING_MERGE = "pending_merge"
FAILED = "failed"

# Expected columns, in order. To add a column later, append it here and run
# any command: the table is updated automatically.
COLUMNS = [
    ("event_type", "VARCHAR"),        # ci_check | deploy | revert | revert_requested
    ("status", "VARCHAR"),            # success | pending_merge | failed
    ("commit_sha", "VARCHAR"),
    ("pr_number", "NUMBER"),
    ("pr_title", "VARCHAR"),
    ("author", "VARCHAR"),            # PR author, or the person who ran a revert
    ("approver", "VARCHAR"),
    ("merged_by", "VARCHAR"),
    ("from_branch", "VARCHAR"),
    ("to_branch", "VARCHAR"),
    ("models_selected", "VARIANT"),   # JSON array of model names
    ("models_failed", "VARIANT"),     # JSON array of model unique_ids
    ("error_message", "VARCHAR"),
    ("workflow_run_url", "VARCHAR"),
    ("dbt_version", "VARCHAR"),
    ("logged_at", "TIMESTAMP_NTZ"),
]


def connect(role):
    return snowflake.connector.connect(
        account=os.environ["SNOWFLAKE_ACCOUNT"],
        user=os.environ["SNOWFLAKE_USER"],
        role=role,
        warehouse=os.environ["SNOWFLAKE_WAREHOUSE"],
        database=os.environ["SNOWFLAKE_DATABASE"],
        authenticator="SNOWFLAKE_JWT",
        private_key_file=os.environ["SNOWFLAKE_PRIVATE_KEY_PATH"],
    )


def ensure_table():
    """Create the schema and table if missing, and add any missing columns."""
    column_defs = ", ".join(f"{name} {col_type}" for name, col_type in COLUMNS)
    added = []
    with connect(os.environ["SNOWFLAKE_ROLE"]) as conn:
        cur = conn.cursor()
        cur.execute(f"CREATE SCHEMA IF NOT EXISTS {AUDIT_DATABASE}.{SCHEMA}")
        # ORDER makes log_no increase with insert order. The default (NOORDER)
        # only guarantees unique values.
        cur.execute(
            f"CREATE TABLE IF NOT EXISTS {FULL_TABLE} "
            f"(log_no NUMBER AUTOINCREMENT ORDER, {column_defs})"
        )
        cur.execute(
            f"SELECT column_name FROM {AUDIT_DATABASE}.INFORMATION_SCHEMA.COLUMNS "
            "WHERE table_schema = %s AND table_name = %s",
            (SCHEMA, TABLE),
        )
        existing = {row[0].upper() for row in cur.fetchall()}
        for name, col_type in COLUMNS:
            if name.upper() not in existing:
                cur.execute(f"ALTER TABLE {FULL_TABLE} ADD COLUMN {name} {col_type}")
                added.append(name)
    if added:
        print(f"Audit table updated, added columns: {', '.join(added)}")
    else:
        print("Audit table is up to date")


def env(name):
    return os.environ.get(name) or None


def read_lines(path):
    """Return the model names in the file, one per line. Other lines are ignored."""
    if not path or not os.path.exists(path):
        return []
    with open(path) as f:
        names = {line.strip() for line in f if MODEL_NAME.fullmatch(line.strip())}
    return sorted(names)


def failed_models(path):
    if not path or not os.path.exists(path):
        return []
    with open(path) as f:
        results = json.load(f).get("results", [])
    return sorted(r["unique_id"] for r in results if r.get("status") in ("error", "fail"))


def dbt_version():
    try:
        return importlib.metadata.version("dbt-core")
    except importlib.metadata.PackageNotFoundError:
        return None


def normalise_status(raw):
    """Keep the statuses the table defines. Anything else counts as failed."""
    if raw in (SUCCESS, PENDING_MERGE):
        return raw
    return FAILED


def build_row(args):
    selected = read_lines(args.selected)
    failed = failed_models(args.run_results)
    status = normalise_status(args.status)
    if status in (SUCCESS, PENDING_MERGE):
        error = None
    elif failed:
        error = f"{len(failed)} model(s) failed"
    else:
        error = "job did not succeed; see workflow run"
    pr_number = env("PR_NUMBER")
    return {
        "event_type": env("AUDIT_EVENT") or "unknown",
        "status": status,
        "commit_sha": env("COMMIT_SHA"),
        "pr_number": int(pr_number) if pr_number else None,
        "pr_title": env("PR_TITLE"),
        "author": env("PR_AUTHOR"),
        "approver": env("APPROVER"),
        "merged_by": env("MERGED_BY"),
        "from_branch": env("FROM_BRANCH"),
        "to_branch": env("TO_BRANCH"),
        "models_selected": json.dumps(selected),
        "models_failed": json.dumps(failed),
        "error_message": error,
        "workflow_run_url": env("RUN_URL"),
        "dbt_version": dbt_version(),
    }, selected


def insert_row(row):
    columns, placeholders, params = [], [], []
    for name, col_type in COLUMNS:
        columns.append(name)
        if name == "logged_at":
            placeholders.append("CURRENT_TIMESTAMP()")
        elif col_type == "VARIANT":
            placeholders.append("PARSE_JSON(%s)")
            params.append(row[name])
        else:
            placeholders.append("%s")
            params.append(row[name])
    sql = (
        f"INSERT INTO {FULL_TABLE} ({', '.join(columns)}) "
        f"SELECT {', '.join(placeholders)}"
    )
    with connect(os.environ["SNOWFLAKE_ROLE"]) as conn:
        conn.cursor().execute(sql, params)


def log(args):
    ensure_table()
    row, selected = build_row(args)
    insert_row(row)
    print(f"Audit row written: event={row['event_type']} status={row['status']} "
          f"models_selected={len(selected)} models_failed={len(json.loads(row['models_failed']))}")


def last_good(args):
    sql = (
        f"SELECT commit_sha FROM {FULL_TABLE} "
        "WHERE event_type = 'deploy' AND status = 'success' AND to_branch = %s "
        "ORDER BY logged_at DESC LIMIT 1"
    )
    with connect(os.environ["SNOWFLAKE_ROLE"]) as conn:
        row = conn.cursor().execute(sql, (args.branch,)).fetchone()
    print(row[0] if row else "")


def main():
    parser = argparse.ArgumentParser(description="Deployment audit log")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_log = sub.add_parser("log", help="create or update the table, then insert one row")
    p_log.add_argument("--status", required=True)
    p_log.add_argument("--selected")
    p_log.add_argument("--run-results")
    p_log.set_defaults(func=log)

    p_good = sub.add_parser("last-good", help="print the last successful deploy commit")
    p_good.add_argument("--branch", required=True)
    p_good.set_defaults(func=last_good)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()