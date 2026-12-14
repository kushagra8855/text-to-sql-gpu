import argparse
import hashlib
import itertools
import json
import platform
import sqlite3
import statistics
import subprocess
import sys
import time
import urllib.request
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import text_to_sql


CASES = [
    (
        "For each month in 2026 with delivered orders, show the month, number of delivered orders, and total revenue. Sort by month.",
        "SELECT strftime('%Y-%m', o.order_date), COUNT(DISTINCT o.order_id), SUM(i.quantity * i.unit_price) "
        "FROM orders o JOIN order_items i ON i.order_id = o.order_id "
        "WHERE o.status = 'delivered' AND o.order_date >= '2026-01-01' AND o.order_date < '2027-01-01' GROUP BY 1 ORDER BY 1",
    ),
    (
        "Show the top 3 customers by spending on delivered orders, including their cities and order counts.",
        "SELECT c.name, c.city, COUNT(DISTINCT o.order_id), SUM(i.quantity * i.unit_price) "
        "FROM customers c JOIN orders o ON o.customer_id = c.customer_id JOIN order_items i ON i.order_id = o.order_id "
        "WHERE o.status = 'delivered' GROUP BY c.customer_id ORDER BY SUM(i.quantity * i.unit_price) DESC LIMIT 3",
    ),
    (
        "For each category, show units sold and revenue from delivered orders.",
        "SELECT c.name, SUM(i.quantity), SUM(i.quantity * i.unit_price) FROM categories c "
        "JOIN products p ON p.category_id = c.category_id JOIN order_items i ON i.product_id = p.product_id "
        "JOIN orders o ON o.order_id = i.order_id WHERE o.status = 'delivered' GROUP BY c.category_id",
    ),
    (
        "List every customer with their order count and most recent order date, including customers with no orders.",
        "SELECT c.name, COUNT(o.order_id), MAX(o.order_date) FROM customers c "
        "LEFT JOIN orders o ON o.customer_id = c.customer_id GROUP BY c.customer_id",
    ),
    (
        "Find customers who have never placed an order.",
        "SELECT c.name FROM customers c WHERE NOT EXISTS (SELECT 1 FROM orders o WHERE o.customer_id = c.customer_id)",
    ),
    (
        "List products with fewer than 5 units in stock and their delivered sales quantities, including products with no sales.",
        "SELECT p.name, COALESCE(SUM(CASE WHEN o.status = 'delivered' THEN i.quantity ELSE 0 END), 0) "
        "FROM products p LEFT JOIN order_items i ON i.product_id = p.product_id "
        "LEFT JOIN orders o ON o.order_id = i.order_id WHERE p.stock_quantity < 5 GROUP BY p.product_id",
    ),
    (
        "For each category, find the product with the highest delivered-order revenue, including ties.",
        "WITH totals AS (SELECT c.name AS category, p.name AS product, SUM(i.quantity * i.unit_price) AS revenue "
        "FROM categories c JOIN products p ON p.category_id = c.category_id JOIN order_items i ON i.product_id = p.product_id "
        "JOIN orders o ON o.order_id = i.order_id WHERE o.status = 'delivered' GROUP BY c.category_id, p.product_id) "
        "SELECT category, product FROM totals t WHERE revenue = (SELECT MAX(revenue) FROM totals WHERE category = t.category)",
    ),
    (
        "For each payment status, show the number of payments and total amount.",
        "SELECT status, COUNT(*), SUM(amount) FROM payments GROUP BY status",
    ),
    (
        "List every product with its review count and average rating, including products without reviews.",
        "SELECT p.name, COUNT(r.review_id), AVG(r.rating) FROM products p "
        "LEFT JOIN reviews r ON r.product_id = p.product_id GROUP BY p.product_id",
    ),
    (
        "Find customers with delivered orders in at least two different months of 2026.",
        "SELECT c.name FROM customers c JOIN orders o ON o.customer_id = c.customer_id "
        "WHERE o.status = 'delivered' AND o.order_date >= '2026-01-01' AND o.order_date < '2027-01-01' "
        "GROUP BY c.customer_id HAVING COUNT(DISTINCT strftime('%Y-%m', o.order_date)) >= 2",
    ),
]


def normalize(value):
    if isinstance(value, (int, float)):
        return ("number", round(value, 2))
    return ("null", "") if value is None else ("text", str(value))


def matches_reference(rows, expected, actual_columns, ordered=False):
    if len(rows) != len(expected):
        return False
    if not expected:
        return not rows
    width = len(expected[0])
    if len(actual_columns) < width or len(actual_columns) > 20:
        return False
    target = [tuple(normalize(value) for value in row) for row in expected]
    for indexes in itertools.permutations(range(len(actual_columns)), width):
        projected = [tuple(normalize(row[index]) for index in indexes) for row in rows]
        if (projected == target if ordered else Counter(projected) == Counter(target)):
            return True
    return False


def api_get(url, path):
    try:
        with urllib.request.urlopen(url.rstrip("/") + path, timeout=10) as response:
            return json.load(response)
    except (OSError, ValueError):
        return None


def gpu_info():
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, check=True,
        )
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "Unavailable"


def table_text(columns, rows):
    if not rows:
        return "(no rows)"
    def cell(value):
        return str(value if value is not None else "NULL").replace("|", "\\|").replace("\n", " ")
    lines = ["| " + " | ".join(map(cell, columns)) + " |", "| " + " | ".join("---" for _ in columns) + " |"]
    lines.extend("| " + " | ".join(map(cell, row)) + " |" for row in rows)
    return "\n".join(lines)


def placement(url, model):
    status = api_get(url, "/api/ps")
    if status is None:
        return "unavailable"
    for entry in status.get("models", []):
        if entry.get("name") == model or entry.get("model") == model:
            size, vram = entry.get("size"), entry.get("size_vram")
            if isinstance(size, (int, float)) and size > 0 and isinstance(vram, (int, float)):
                return f"{vram / size * 100:.1f}% ({vram:,} / {size:,} bytes)"
    return "model not found in loaded models"


def write_report(path, results, metadata):
    correct = sum(result["correct"] for result in results)
    elapsed = [result["total_seconds"] for result in results]
    attempts = [attempt for result in results for attempt in result["attempts"]]
    tokens = sum(attempt["metrics"].get("eval_count", 0) for attempt in attempts)
    generation_ns = sum(attempt["metrics"].get("eval_duration", 0) for attempt in attempts)
    speed = f"{tokens / (generation_ns / 1e9):.2f}" if generation_ns else "Unavailable"
    lines = [
        "# Local Text-to-SQL GPU Benchmark", "",
        f"Run: {metadata['timestamp']}", "",
        "## Executive Summary", "",
        f"- Correct results: **{correct}/{len(results)}** on ten synthetic shop questions.",
        f"- End-to-end latency: median **{statistics.median(elapsed):.2f} s**, mean **{statistics.mean(elapsed):.2f} s**; includes table selection, SQL generation, review, retries, and SQLite execution.",
        f"- Output generation: **{speed} tokens/s**, weighted by generated tokens and generation time across SQL generation, review, and repair calls; table-selection tokens are excluded.",
        "- This is a small, single-run functional test, not a production accuracy estimate or a CPU-versus-GPU speedup measurement.", "",
        "## Environment And Method", "",
        f"- GPU, memory (MiB), driver: {metadata['gpu']}",
        f"- Ollama model: {metadata['model']} ({metadata['digest']}); context: {metadata['context']} tokens; temperature: 0.",
        f"- Ollama version: {metadata['version']}; Python: {metadata['python']}; OS: {metadata['os']}.",
        f"- Database: synthetic shop data, SHA-256 `{metadata['database_hash']}`. No office data was used.",
        f"- Ollama VRAM placement after warm-up: {metadata['warm_placement']}; after the ten questions: {metadata['end_placement']} of model-reported size in VRAM.",
        "- A warm-up request preceded measurement. Each question was run once; cold-start time, a CPU baseline, and other models were not measured.",
        "- Workflow: table selection, SQL generation, model self-review, up to one SQLite-error repair, then read-only execution. SQL model call counts exclude table selection.",
        "- Each output was compared with a hand-written reference query on the same database. Row order is checked for question 1, which requests a sort; otherwise it is ignored. A consistent column permutation and extra columns are allowed, and numbers are rounded to two decimals. A match on this small dataset does not prove SQL is generally correct.",
        "- Results may vary with hardware, model, input, and database. Review SQL and results before relying on them.", "",
        "## Results", "",
        "| # | Result | End-to-end seconds | SQL model calls |", "| --- | --- | ---: | ---: |",
    ]
    for index, result in enumerate(results, 1):
        lines.append(f"| {index} | {'PASS' if result['correct'] else 'FAIL'} | {result['total_seconds']:.2f} | {len(result['attempts'])} |")
    lines.extend(["", "## Question Details", ""])
    for index, result in enumerate(results, 1):
        lines.extend([
            f"### {index}. {'PASS' if result['correct'] else 'FAIL'}", "",
            f"**Question:** {result['question']}", "",
            f"**Selected tables:** {', '.join(result['selected_tables']) or 'none'}", "",
            f"**Time:** {result['total_seconds']:.2f} s end-to-end. " + "; ".join(f"{attempt['stage']}: {attempt['seconds']:.2f} s" for attempt in result['attempts']) + ".", "",
            "**Generated SQL:**", "", "```sql", result["sql"], "```", "",
        ])
        if result["error"]:
            lines.extend([f"**SQLite error:** {result['error']}", ""])
        for attempt in result["attempts"]:
            if attempt.get("error"):
                lines.extend([f"**{attempt['stage']} execution error:** {attempt['error']}", ""])
        lines.extend([
            "**Actual output:**", "", table_text(result["columns"], result["rows"]), "",
            "**Reference output:**", "", table_text(result["expected_columns"], result["expected"]), "",
        ])
    with path.open("x", encoding="utf-8") as report:
        report.write("\n".join(lines))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Benchmark ten shop questions against reference SQLite queries.")
    parser.add_argument("--database", default="shop.db")
    parser.add_argument("--descriptions", default="table_descriptions")
    parser.add_argument("--model", default=text_to_sql.DEFAULT_MODEL)
    parser.add_argument("--url", default="http://localhost:11434")
    parser.add_argument("--context", type=text_to_sql.positive_integer, default=2048)
    parser.add_argument("--output", default="gpu_benchmark_report.md")
    args = parser.parse_args(argv)
    output = Path(args.output)
    if output.exists():
        parser.error(f"Report already exists: {output}; choose another --output")
    database = Path(args.database).expanduser().resolve()
    with closing(text_to_sql.open_database(database)) as connection:
        definitions, relationships = text_to_sql.get_schema_details(connection)
        catalog, descriptions = text_to_sql.load_descriptions(args.descriptions, definitions)
        metadata = definitions, relationships, catalog, descriptions
        schema = text_to_sql.get_schema(connection)
        settings = SimpleNamespace(model=args.model, url=args.url, context=args.context, max_rows=1000, no_review=False, retries=1)
        print("Warming up model...", flush=True)
        text_to_sql.request_ollama("Reply OK.", args.model, args.url, args.context)
        tags = api_get(args.url, "/api/tags") or {}
        matching = next((entry for entry in tags.get("models", []) if entry.get("name") == args.model or entry.get("model") == args.model), {})
        version = api_get(args.url, "/api/version") or {}
        details = {
            "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
            "gpu": gpu_info(), "model": args.model, "digest": matching.get("digest", "unknown"),
            "context": args.context, "version": version.get("version", "unknown"),
            "python": platform.python_version(), "os": platform.platform(),
            "database_hash": hashlib.sha256(database.read_bytes()).hexdigest(),
            "warm_placement": placement(args.url, args.model),
        }
        results = []
        for index, (question, reference_sql) in enumerate(CASES, 1):
            print(f"Question {index}/{len(CASES)}...", flush=True)
            expected_cursor = connection.execute(reference_sql)
            expected_columns = [column[0] for column in expected_cursor.description]
            expected = expected_cursor.fetchall()
            question_start = time.perf_counter()
            try:
                outcome = text_to_sql.answer_question(connection, schema, question, settings, metadata)
            except (ValueError, sqlite3.Error) as error:
                outcome = {"error": str(error), "sql": "", "selected_tables": [], "attempts": [], "rows": [], "columns": [], "truncated": False, "total_seconds": time.perf_counter() - question_start}
            outcome.update({"question": question, "expected": expected, "expected_columns": expected_columns})
            outcome["correct"] = not outcome["error"] and not outcome["truncated"] and matches_reference(outcome["rows"], expected, outcome["columns"], ordered=index == 1)
            results.append(outcome)
            print(f"  {'PASS' if outcome['correct'] else 'FAIL'} ({outcome['total_seconds']:.2f} s)", flush=True)
        details["end_placement"] = placement(args.url, args.model)
        write_report(output, results, details)
    print(f"Report written: {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())