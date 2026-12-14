import sqlite3
import sys
from contextlib import closing
from pathlib import Path


def main():
    path = Path("demo.db")
    try:
        with path.open("xb"):
            pass
    except FileExistsError:
        print("demo.db already exists; it was not changed.", file=sys.stderr)
        return 1

    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executescript("""
            CREATE TABLE customers (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                city TEXT NOT NULL
            );
            CREATE TABLE orders (
                id INTEGER PRIMARY KEY,
                customer_id INTEGER NOT NULL REFERENCES customers(id),
                order_date TEXT NOT NULL,
                total REAL NOT NULL
            );
            INSERT INTO customers VALUES
                (1, 'Asha', 'Mumbai'),
                (2, 'Daniel', 'London'),
                (3, 'Mei', 'Singapore');
            INSERT INTO orders VALUES
                (1, 1, '2026-01-05', 125.50),
                (2, 1, '2026-02-10', 80.00),
                (3, 2, '2026-02-15', 210.00),
                (4, 3, '2026-03-01', 65.00);
        """)
    print("Created demo.db")
    return 0


if __name__ == "__main__":
    sys.exit(main())