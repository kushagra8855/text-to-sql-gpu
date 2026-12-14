import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import text_to_sql
import benchmark_shop


class TextToSqlTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.addCleanup(self.connection.close)
        self.connection.executescript("""
            CREATE TABLE items (id INTEGER, name TEXT);
            INSERT INTO items VALUES (1, 'pen'), (2, 'book');
            CREATE VIEW item_names AS SELECT name FROM items;
        """)

    def test_schema_includes_tables_and_views(self):
        schema = text_to_sql.get_schema(self.connection)
        self.assertIn("CREATE TABLE items", schema)
        self.assertIn("CREATE VIEW item_names", schema)

    def test_results_are_limited_and_ctes_work(self):
        columns, rows, truncated = text_to_sql.execute_query(
            self.connection, "WITH selected AS (SELECT * FROM items) SELECT * FROM selected ORDER BY id", 1
        )
        self.assertEqual(columns, ["id", "name"])
        self.assertEqual(rows, [(1, "pen")])
        self.assertTrue(truncated)

    def test_mutation_and_multiple_statements_are_rejected(self):
        for sql in ("DELETE FROM items", "PRAGMA user_version = 1", "SELECT 1; DELETE FROM items"):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.Error):
                text_to_sql.execute_query(self.connection, sql, 10)
        self.assertEqual(self.connection.execute("SELECT count(*) FROM items").fetchone()[0], 2)

    def test_database_must_exist_and_is_read_only(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.db"
            with self.assertRaises(ValueError):
                text_to_sql.open_database(path)
            with closing(sqlite3.connect(path)) as connection, connection:
                connection.execute("CREATE TABLE items (id INTEGER)")
            connection = text_to_sql.open_database(path)
            with closing(connection):
                with self.assertRaises(sqlite3.OperationalError):
                    connection.execute("INSERT INTO items VALUES (1)")

    def test_ollama_request_and_timings(self):
        response = {
            "response": "```sql\nSELECT * FROM items;\n```",
            "eval_count": 20,
            "eval_duration": 2_000_000_000,
        }
        with patch("urllib.request.urlopen") as open_url:
            open_url.return_value.__enter__.return_value = io.BytesIO(json.dumps(response).encode())
            sql, metrics = text_to_sql.generate_sql("List items", "CREATE TABLE items (id INT);", "test", "http://localhost:11434", 2048)
            request = open_url.call_args.args[0]
            payload = json.loads(request.data)
        self.assertEqual(sql, "SELECT * FROM items;")
        self.assertEqual(payload["options"]["num_ctx"], 2048)
        self.assertFalse(payload["stream"])
        output = io.StringIO()
        with redirect_stdout(output):
            text_to_sql.print_timings(metrics, 3)
        self.assertIn("10.00 tokens/s", output.getvalue())

    def test_schema_metadata_and_join_expansion(self):
        self.connection.executescript("""
            CREATE TABLE orders (id INTEGER PRIMARY KEY);
            CREATE TABLE products (id INTEGER PRIMARY KEY);
            CREATE TABLE order_items (
                order_id INTEGER REFERENCES orders(id),
                product_id INTEGER REFERENCES products(id)
            );
            CREATE TABLE reviews (
                order_id INTEGER REFERENCES orders(id),
                product_id INTEGER REFERENCES products(id)
            );
        """)
        definitions, relationships = text_to_sql.get_schema_details(self.connection)
        self.assertIn(("order_items", "order_id", "orders", "id"), relationships)
        selected = text_to_sql.add_join_tables({"orders", "products"}, relationships)
        self.assertEqual(selected, {"orders", "order_items", "products"})
        self.assertEqual(text_to_sql.add_join_tables(selected, relationships), selected)
        self.assertIn("order_items", definitions)

    def test_selection_and_descriptions(self):
        definitions = {"orders": "CREATE TABLE orders (id INTEGER)", "products": "CREATE TABLE products (id INTEGER)", "order_items": "CREATE TABLE order_items (order_id INTEGER, product_id INTEGER)"}
        relationships = [("order_items", "order_id", "orders", "id"), ("order_items", "product_id", "products", "id")]
        descriptions = {name: f"Description of {name}" for name in definitions}
        with patch("text_to_sql.request_ollama", return_value={"response": '{"tables": ["orders", "products"]}'}):
            selected = text_to_sql.select_tables("test", definitions, relationships, "catalog", "model", "url", 2048)
        self.assertEqual(selected, set(definitions))
        schema = text_to_sql.build_selected_schema(definitions, relationships, descriptions, {"orders", "order_items"})
        self.assertIn("Description of orders", schema)
        self.assertIn("order_items.order_id -> orders.id", schema)
        self.assertNotIn("Description of products", schema)

    def test_invalid_selection_falls_back_to_all_tables(self):
        definitions = {"orders": "sql", "products": "sql"}
        for response in ('not json', '{"tables": []}', '{"tables": ["unknown"]}'):
            with self.subTest(response=response), patch("text_to_sql.request_ollama", return_value={"response": response}), patch("sys.stderr", new_callable=io.StringIO):
                selected = text_to_sql.select_tables("test", definitions, [], "catalog", "model", "url", 2048)
                self.assertEqual(selected, set(definitions))
        with patch("text_to_sql.request_ollama", return_value={"response": '{"tables": ["orders"]}', "done_reason": "length"}), patch("sys.stderr", new_callable=io.StringIO):
            self.assertEqual(text_to_sql.select_tables("test", definitions, [], "catalog", "model", "url", 2048), set(definitions))

    def test_description_catalog_must_match_database(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "tables.txt").write_text("orders: Customer orders\n", encoding="utf-8")
            (path / "orders.txt").write_text("Order description", encoding="utf-8")
            catalog, descriptions = text_to_sql.load_descriptions(path, {"orders": "sql"})
            self.assertIn("orders:", catalog)
            self.assertEqual(descriptions["orders"], "Order description")
            with self.assertRaises(ValueError):
                text_to_sql.load_descriptions(path, {"products": "sql"})

    def test_review_and_sqlite_error_retry(self):
        args = SimpleNamespace(model="test", url="url", context=2048, max_rows=10, no_review=False, retries=1)
        responses = [
            ("SELECT id FROM items", {}),
            ("SELECT missing FROM items", {}),
            ("SELECT id FROM items ORDER BY id", {}),
        ]
        with patch("text_to_sql.generate_sql", side_effect=responses) as generate:
            outcome = text_to_sql.answer_question(self.connection, "schema", "List IDs", args)
        self.assertIsNone(outcome["error"])
        self.assertEqual(outcome["rows"], [(1,), (2,)])
        self.assertEqual([attempt["stage"] for attempt in outcome["attempts"]], ["Generating", "Reviewing", "Repairing"])
        self.assertIn("no such column", outcome["attempts"][1]["error"])
        self.assertIn("no such column", generate.call_args.args[-1])

    def test_sqlite_retry_limit_and_read_only_guard(self):
        args = SimpleNamespace(model="test", url="url", context=2048, max_rows=10, no_review=True, retries=1)
        with patch("text_to_sql.generate_sql", return_value=("DELETE FROM items", {})) as generate:
            outcome = text_to_sql.answer_question(self.connection, "schema", "Delete rows", args)
        self.assertIsNotNone(outcome["error"])
        self.assertEqual(generate.call_count, 2)
        self.assertEqual(self.connection.execute("SELECT count(*) FROM items").fetchone()[0], 2)

    def test_benchmark_result_comparison(self):
        expected = [("A", 2, 10.0), ("B", 1, 5.0)]
        columns = ["id", "spend", "name", "orders"]
        actual = [(20, 5.0, "B", 1), (10, 10.0, "A", 2)]
        self.assertTrue(benchmark_shop.matches_reference(actual, expected, columns))
        self.assertFalse(benchmark_shop.matches_reference([(20, 5.0, "B", 1)], expected, columns))
        self.assertFalse(benchmark_shop.matches_reference([(20, 5.0, "B", 1), (10, 99.0, "A", 2)], expected, columns))
        self.assertFalse(benchmark_shop.matches_reference(actual, expected, columns, ordered=True))
        self.assertTrue(benchmark_shop.matches_reference(list(reversed(actual)), expected, columns, ordered=True))
        self.assertFalse(benchmark_shop.matches_reference([(2, 10), (10, 2)], [(2, 10), (2, 10)], ["first", "second"]))


if __name__ == "__main__":
    unittest.main()