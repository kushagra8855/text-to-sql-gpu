import argparse
import csv
import json
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from collections import deque
from contextlib import closing
from pathlib import Path


DEFAULT_MODEL = "qwen2.5-coder:3b"


def open_database(path):
    database_path = Path(path).expanduser().resolve()
    if not database_path.is_file():
        raise ValueError(f"Database file not found: {database_path}")
    return sqlite3.connect(database_path.as_uri() + "?mode=ro", uri=True)


def get_schema(connection):
    definitions = connection.execute(
        "SELECT sql FROM sqlite_master "
        "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' "
        "AND sql IS NOT NULL ORDER BY type, name"
    ).fetchall()
    if not definitions:
        raise ValueError("The database has no tables or views.")
    return ";\n".join(row[0] for row in definitions) + ";"


def get_schema_details(connection):
    definitions = dict(connection.execute(
        "SELECT name, sql FROM sqlite_master "
        "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' "
        "AND sql IS NOT NULL ORDER BY name"
    ).fetchall())
    if not definitions:
        raise ValueError("The database has no tables or views.")
    relationships = []
    for table in definitions:
        for foreign_key in connection.execute("SELECT * FROM pragma_foreign_key_list(?)", (table,)):
            target, source_column, target_column = foreign_key[2:5]
            if target in definitions:
                relationships.append((table, source_column, target, target_column))
    return definitions, relationships


def add_join_tables(selected, relationships):
    selected = set(selected)
    graph = {}
    for source, _, target, _ in relationships:
        graph.setdefault(source, set()).add(target)
        graph.setdefault(target, set()).add(source)
    if not selected:
        return selected
    connected = {min(selected)}
    while True:
        queue = deque((name, [name]) for name in sorted(connected))
        visited = set(connected)
        path = None
        while queue:
            current, current_path = queue.popleft()
            if current in selected - connected:
                path = current_path
                break
            for neighbor in sorted(graph.get(current, ())):
                if neighbor not in visited:
                    visited.add(neighbor)
                    queue.append((neighbor, current_path + [neighbor]))
        if path is None:
            break
        selected.update(path)
        connected.update(path)
    return selected


def load_descriptions(directory, definitions):
    directory = Path(directory)
    try:
        catalog = (directory / "tables.txt").read_text(encoding="utf-8")
        catalog_names = set()
        for line in catalog.splitlines():
            if line.strip():
                name, separator, description = line.partition(":")
                if not separator or not description.strip():
                    raise ValueError(f"Invalid catalog entry: {line}")
                catalog_names.add(name.strip())
        if catalog_names != set(definitions):
            raise ValueError("Table catalog must match the database's tables and views exactly.")
        descriptions = {}
        for name in definitions:
            if Path(name).name != name or name in {".", ".."}:
                raise ValueError(f"Unsupported table name for description file: {name}")
            descriptions[name] = (directory / (name + ".txt")).read_text(encoding="utf-8")
        return catalog, descriptions
    except OSError as error:
        raise ValueError(f"Cannot load table descriptions from {directory}: {error}") from error


def request_ollama(prompt, model, url, context, output_format=None):
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0, "num_ctx": context},
    }
    if output_format is not None:
        payload["format"] = output_format
    request = urllib.request.Request(
        url.rstrip("/") + "/api/generate",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=600) as response:
            result = json.load(response)
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise ValueError(f"Ollama returned HTTP {error.code}: {detail}") from error
    except (urllib.error.URLError, TimeoutError) as error:
        raise ValueError(f"Cannot reach Ollama at {url}: {error}") from error
    return result


def select_tables(question, definitions, relationships, catalog, model, url, context):
    foreign_keys = "\n".join(
        f"{source}.{source_column} -> {target}.{target_column or '<primary key>'}"
        for source, source_column, target, target_column in relationships
    ) or "None"
    prompt = (
        "Choose all database tables needed to answer the question, including tables needed for joins. "
        "Use only table names from the catalog. Return a JSON object with a tables array.\n\n"
        f"Table catalog:\n{catalog}\nForeign keys:\n{foreign_keys}\n\nQuestion: {question}"
    )
    output_format = {
        "type": "object",
        "properties": {"tables": {"type": "array", "items": {"type": "string", "enum": list(definitions)}}},
        "required": ["tables"],
    }
    result = request_ollama(prompt, model, url, context, output_format)
    try:
        if result.get("done_reason") == "length":
            raise ValueError("Truncated table selection")
        selected = json.loads(result.get("response", ""))["tables"]
        if not isinstance(selected, list) or not selected or not all(isinstance(name, str) and name in definitions for name in selected):
            raise ValueError("Invalid table selection")
    except (ValueError, KeyError, TypeError):
        print("Warning: invalid table selection; using all tables.", file=sys.stderr)
        return set(definitions)
    return add_join_tables(selected, relationships)


def build_selected_schema(definitions, relationships, descriptions, selected):
    sections = []
    for name in sorted(selected):
        sections.append(f"{definitions[name]};\n{descriptions[name].strip()}")
    foreign_keys = [
        f"{source}.{source_column} -> {target}.{target_column or '<primary key>'}"
        for source, source_column, target, target_column in relationships
        if source in selected and target in selected
    ]
    return "\n\n".join(sections) + "\n\nForeign keys between selected tables:\n" + ("\n".join(foreign_keys) or "None")


def generate_sql(question, schema, model, url, context, previous_sql=None, feedback=None):
    prompt = (
        "Write one SQLite SELECT query that answers the question using the schema. "
        "Return only SQL, without markdown or explanations. Do not modify the database. "
        "Answer every part of the question. Qualify columns with table aliases in joins. "
        "When counting parent records joined to multiple child rows, count distinct parent IDs. "
        "Use the correct table and column for every measure, filter, and join. "
        "Apply all requested status and date filters. When including unmatched rows, use a LEFT JOIN "
        "and avoid filters that remove those rows. Sum quantities times historical unit prices for revenue "
        "when the schema identifies those fields. For highest totals per group, aggregate first and preserve ties.\n\n"
        "Generic example for counting parents after joining children: "
        "SELECT COUNT(DISTINCT parent.id) FROM parent JOIN child ON child.parent_id = parent.id. "
        "This is only an example; use the actual schema below.\n\n"
        f"Schema:\n{schema}\n\nQuestion: {question}\nSQL:"
    )
    if previous_sql is not None:
        prompt += f"\nPrevious SQL:\n{previous_sql}\n\nFeedback: {feedback}\nReturn the corrected SQLite SQL only:\n"
    result = request_ollama(prompt, model, url, context)
    if result.get("done_reason") == "length":
        raise ValueError("Ollama stopped before completing the SQL response; increase --context.")
    sql = result.get("response", "").strip()
    sql = re.sub(r"^```(?:sql)?\s*|\s*```$", "", sql, flags=re.IGNORECASE).strip()
    if not sql:
        raise ValueError("Ollama returned an empty SQL response.")
    return sql, result


def execute_query(connection, sql, max_rows):
    allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
    if hasattr(sqlite3, "SQLITE_RECURSIVE"):
        allowed.add(sqlite3.SQLITE_RECURSIVE)

    def authorize(action, first, second, database, source):
        if action == sqlite3.SQLITE_FUNCTION and (second or "").lower() == "load_extension":
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY

    deadline = time.monotonic() + 10
    connection.set_authorizer(authorize)
    connection.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
    try:
        cursor = connection.execute(sql)
        if cursor.description is None:
            raise ValueError("The generated statement did not return rows.")
        columns = [column[0] for column in cursor.description]
        rows = cursor.fetchmany(max_rows + 1)
        return columns, rows[:max_rows], len(rows) > max_rows
    finally:
        connection.set_progress_handler(None, 0)
        connection.set_authorizer(None)


def print_timings(result, elapsed):
    print(f"\nWall time: {elapsed:.2f} s")
    for label, key in (("Model load", "load_duration"), ("Prompt evaluation", "prompt_eval_duration"), ("Generation", "eval_duration")):
        if isinstance(result.get(key), (int, float)):
            print(f"{label}: {result[key] / 1e9:.2f} s")
    count = result.get("eval_count")
    duration = result.get("eval_duration")
    if isinstance(count, (int, float)) and isinstance(duration, (int, float)) and duration > 0:
        print(f"Generation speed: {count / (duration / 1e9):.2f} tokens/s ({count} tokens)")


def answer_question(connection, schema, question, args, metadata=None, progress=None):
    start = time.perf_counter()
    notify = progress if progress is not None else lambda message: None
    outcome = {"selected_tables": [], "attempts": [], "error": None, "rows": [], "columns": [], "truncated": False}
    if metadata is not None:
        definitions, relationships, catalog, descriptions = metadata
        notify("Selecting relevant tables...")
        selected = select_tables(question, definitions, relationships, catalog, args.model, args.url, args.context)
        outcome["selected_tables"] = sorted(selected)
        notify(f"Tables: {', '.join(sorted(selected))}")
        schema = build_selected_schema(definitions, relationships, descriptions, selected)
    def generate(stage, previous_sql=None, feedback=None):
        notify(f"{stage} SQL...")
        stage_start = time.perf_counter()
        sql, metrics = generate_sql(question, schema, args.model, args.url, args.context, previous_sql, feedback)
        outcome["attempts"].append({"stage": stage, "sql": sql, "metrics": metrics, "seconds": time.perf_counter() - stage_start})
        return sql

    sql = generate("Generating")
    if not getattr(args, "no_review", False):
        sql = generate(
            "Reviewing", sql,
            "Check every requested output, filter, join, grouping, and ranking. Correct any errors; otherwise return the original SQL."
        )
    for attempt in range(getattr(args, "retries", 1) + 1):
        try:
            outcome["columns"], outcome["rows"], outcome["truncated"] = execute_query(connection, sql, args.max_rows)
            outcome["error"] = None
            break
        except (sqlite3.Error, ValueError) as error:
            outcome["error"] = str(error)
            outcome["attempts"][-1]["error"] = str(error)
            if attempt >= getattr(args, "retries", 1):
                break
            notify(f"Query failed: {error}. Retrying...")
            if metadata is not None:
                schema = build_selected_schema(definitions, relationships, descriptions, set(definitions))
            sql = generate("Repairing", sql, f"SQLite rejected the query with this error: {error}. Fix the query.")
    outcome["sql"] = sql
    outcome["total_seconds"] = time.perf_counter() - start
    return outcome


def run_question(connection, schema, question, args, metadata=None):
    outcome = answer_question(connection, schema, question, args, metadata, progress=lambda message: print(message, flush=True))
    print(f"\nSQL:\n{outcome['sql']}")
    final_attempt = outcome["attempts"][-1]
    print_timings(final_attempt["metrics"], final_attempt["seconds"])
    print(f"Total including selection, review, retries, and execution: {outcome['total_seconds']:.2f} s")
    if outcome["error"] is not None:
        print(f"\nQuery failed: {outcome['error']}", file=sys.stderr)
        return False
    print("\nResults (tab-separated):")
    writer = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    writer.writerow(outcome["columns"])
    writer.writerows(outcome["rows"])
    print(f"\n{len(outcome['rows'])} row(s) shown" + (" (more available)" if outcome["truncated"] else ""))
    return True


def positive_integer(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def nonnegative_integer(value):
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("must be a non-negative integer")
    return number


def main(argv=None):
    parser = argparse.ArgumentParser(description="Ask questions about a SQLite database using a local Ollama model.")
    parser.add_argument("database", help="Path to an existing SQLite database")
    parser.add_argument("question", nargs="?", help="Question to ask; omit for interactive mode")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"Ollama model (default: {DEFAULT_MODEL})")
    parser.add_argument("--url", default="http://localhost:11434", help="Ollama server URL")
    parser.add_argument("--context", type=positive_integer, default=2048, help="Model context size (default: 2048)")
    parser.add_argument("--max-rows", type=positive_integer, default=100, help="Maximum displayed rows (default: 100)")
    parser.add_argument("--descriptions", help="Directory containing tables.txt and a description file for each table")
    parser.add_argument("--no-review", action="store_true", help="Skip the model's SQL review step")
    parser.add_argument("--retries", type=nonnegative_integer, default=1, help="Maximum retries after SQLite errors (default: 1)")
    args = parser.parse_args(argv)
    try:
        with closing(open_database(args.database)) as connection:
            schema = get_schema(connection)
            descriptions_dir = args.descriptions
            default_shop = Path(__file__).resolve().parent / "shop.db"
            if descriptions_dir is None and Path(args.database).expanduser().resolve() == default_shop:
                descriptions_dir = Path(__file__).resolve().parent / "table_descriptions"
            metadata = None
            if descriptions_dir is not None:
                definitions, relationships = get_schema_details(connection)
                catalog, descriptions = load_descriptions(descriptions_dir, definitions)
                metadata = definitions, relationships, catalog, descriptions
            if args.question is not None:
                return 0 if run_question(connection, schema, args.question, args, metadata) else 1
            print(f"Database: {args.database} | Model: {args.model}")
            print("Enter a question, or type quit to exit.")
            while True:
                try:
                    question = input("\nQuestion> ").strip()
                except EOFError:
                    print()
                    break
                if question.lower() in {"quit", "exit"}:
                    break
                if question:
                    try:
                        run_question(connection, schema, question, args, metadata)
                    except ValueError as error:
                        print(f"Error: {error}", file=sys.stderr)
        return 0
    except (sqlite3.Error, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())