# Text-to-SQL on a 4 GB GPU

An experiment in translating natural-language questions into SQLite queries with a local Ollama model. It includes a command-line client, a synthetic shop database, a reproducible ten-question benchmark, and the full results from an NVIDIA GTX 1650.

**Recorded result:** `qwen2.5-coder:3b` answered 6 of 10 questions correctly at 43.78 generated tokens/second, with a 14.12-second median end-to-end response. The run included table selection, SQL generation, model review, and query execution. See the [full benchmark report](gpu_benchmark_report.md) for all queries, results, errors, and methodology.

This is one warm run on a small synthetic dataset, not a production accuracy estimate or a CPU-versus-GPU comparison. A query that executes successfully can still be wrong.

## Requirements

- Python 3.9 or newer. The client uses only the Python standard library.
- [Ollama](https://ollama.com/) installed and running locally.
- A compatible GPU and driver for GPU acceleration; CPU-only execution also works. See [Ollama hardware support](https://docs.ollama.com/gpu).

The default model is the quantized `qwen2.5-coder:3b` (about 1.9 GB on disk). It ran fully in the tested 4 GB GPU, but runtime memory depends on available VRAM and context size. A smaller alternative is `qwen2.5-coder:1.5b`.

## Quick Start

From a terminal in the repository directory, start Ollama and run:

```bash
ollama pull qwen2.5-coder:3b
python create_shop.py
python text_to_sql.py shop.db "Which category generated the most revenue from delivered orders?"
```

For interactive questions, omit the question:

```bash
python text_to_sql.py shop.db
```

Type `quit` or `exit` to leave. Database creators do not overwrite existing files. On systems where `python` points to Python 2 or is unavailable, use `python3` instead.

## How It Works

1. Read the database schema and, when available, the table catalog and column descriptions.
2. Ask Ollama to select relevant tables and add connecting tables using SQLite foreign keys.
3. Generate and review SQL, then execute it against a read-only database. SQLite errors trigger one repair attempt by default.
4. Display the SQL, results, and inference timings. The query result itself is not sent to Ollama.

Review the generated SQL and results before relying on them. Model review and successful execution do not guarantee correctness.

## Databases

For a minimal two-table example:

```bash
python create_demo.py
python text_to_sql.py demo.db "Which customer spent the most?"
```

The demo creator will not overwrite an existing `demo.db`.

## Multi-table test database

Create the shop database and start an interactive session:

```powershell
python create_shop.py
python text_to_sql.py shop.db
```

If `shop.db` already exists, the creator leaves it unchanged. It contains customers, categories, products, orders, order items, payments, and reviews. Dates and amounts are synthetic. For delivered-order revenue below, use `order_items.quantity * order_items.unit_price`; do not use current list prices or include other order statuses.

For the workspace's `shop.db`, the CLI automatically uses `table_descriptions/tables.txt` as a table catalog and the matching per-table files for column meanings, categorical values, and keys. For each question, Ollama first selects relevant tables using the catalog and a foreign-key map discovered from SQLite. The CLI adds tables needed to connect the selection, then sends their definitions and descriptions for SQL generation. Invalid selections fall back to all tables; a valid selection can still miss a table, so review the displayed table list and generated SQL.

For another database, pass `--descriptions path/to/folder` to use your own catalog. The folder must contain `tables.txt` with one `table_name: description` line per table or view, and a `table_name.txt` file for each. The catalog must match the database. Without this option, other databases use the original full-schema prompt. Keep descriptions and categorical values up to date when the database changes.

1. For each month in 2026 with delivered orders, show the month, number of delivered orders, and total revenue. Sort by month.
2. Show the top 3 customers by total spending on delivered orders, including their names, cities, number of delivered orders, and total spending.
3. For each product category, show the number of units sold and total revenue from delivered orders, sorted by revenue descending.
4. List every customer with their total number of orders and most recent order date, including customers with no orders.
5. Find customers who have never placed an order; show their names, cities, and signup dates.
6. List products with fewer than 5 units in stock, their categories, and the number of units sold in delivered orders, including products with no delivered sales.
7. For each category, find the product or products with the highest revenue from delivered orders; show category, product, and revenue, including ties.
8. For each payment status, show the number of payments and total payment amount, sorted by status.
9. List every product with its review count and average rating, including products without reviews. Sort by review count descending, then product name.
10. Find customers who placed delivered orders in at least two different months of 2026; show their names, number of distinct months, and delivered-order count.

Review results as well as timings: successful SQL execution does not guarantee that the model answered correctly. In particular, order statuses, historical item prices, multiple order items, and missing related rows matter for these questions.

## Usage

```powershell
python text_to_sql.py demo.db
python text_to_sql.py demo.db "List all orders over 100"
python text_to_sql.py demo.db "How many customers are there?" --model qwen2.5-coder:1.5b
python text_to_sql.py "C:\path\to\database.db" "Show the latest orders" --max-rows 50
python text_to_sql.py --help
```

Omit the question for interactive mode; type `quit` or `exit` to leave. The database must already exist. Schema definitions and any configured descriptions are sent to the configured Ollama server; database rows are not automatically sent, but descriptions may contain example or categorical values. A 2048-token context may be too small for large schemas; use `--context` to increase it, at the cost of more memory. Use `--url` to select a different Ollama server.

The CLI opens SQLite read-only and restricts generated statements to reads. It displays at most 100 rows by default and interrupts long-running SQLite queries after about 10 seconds. Review generated SQL and results: small models can produce incorrect queries. This is not a security sandbox for untrusted SQLite files or extensions.

The model reviews its SQL before execution. If SQLite rejects the query, the CLI sends the error back for one repair attempt using the full described schema when available. Use `--no-review` to skip review or `--retries 0` to disable repairs. Neither review nor successful execution guarantees correctness; both extra model requests and retries increase latency.

## Check GPU use and compare speeds

After running a question, check the still-loaded model in another PowerShell window:

```powershell
ollama ps
nvidia-smi
```

In `ollama ps`, `100% GPU` indicates full GPU placement; a CPU/GPU split means partial offload, and `100% CPU` means no GPU offload. Models normally remain loaded for a short time after a request, so check promptly. Run `nvidia-smi -l 1` in another terminal during a request to observe utilization; stop it with Ctrl+C. GPU availability depends on the Ollama server and available VRAM, not on this Python client. Your NVIDIA driver must meet Ollama's current requirements: [hardware support](https://docs.ollama.com/gpu).

The CLI prints the final SQL request's wall time, model load time, prompt evaluation time, generation time, and output tokens per second where Ollama provides them. Total time includes table selection, SQL generation, review, retries, and SQLite execution. The first request may include loading; repeat the same question several times and compare warm runs separately from cold starts. For a meaningful CPU-versus-GPU comparison, use the same model, question, database, context size, descriptions, and Ollama version; note any differences in hardware and model placement. Tokens/s measures generation only, not database execution or overall response latency.

Run the ten-question benchmark with `python benchmark_shop.py --output my_report.md`. It warms the model, checks outputs against hand-written reference queries, and records the actual SQL, outputs, and timings in a Markdown report. It will not overwrite an existing report. This is a small synthetic dataset, not a production accuracy or CPU-versus-GPU comparison.

On a CPU-only office machine, install Ollama and pull the same model, then run the same commands and compare warm results. Check your organization's policies and the [model license](https://ollama.com/library/qwen2.5-coder:3b) before using office data or using the model commercially. Local inference does not by itself guarantee compliance.

## Tests

```powershell
python -m unittest -v
```

Tests mock Ollama; they do not measure real model quality, speed, or GPU placement.

## License

This project is available under the [MIT License](LICENSE). Model weights are separate and subject to their own licenses.