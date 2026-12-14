import sqlite3
import sys
from contextlib import closing
from pathlib import Path


def main():
    path = Path("shop.db")
    try:
        with path.open("xb"):
            pass
    except FileExistsError:
        print("shop.db already exists; it was not changed.", file=sys.stderr)
        return 1

    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript("""
            CREATE TABLE customers (
                customer_id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                city TEXT NOT NULL,
                signup_date TEXT NOT NULL
            );
            CREATE TABLE categories (
                category_id INTEGER PRIMARY KEY,
                name TEXT NOT NULL UNIQUE
            );
            CREATE TABLE products (
                product_id INTEGER PRIMARY KEY,
                category_id INTEGER NOT NULL REFERENCES categories(category_id),
                name TEXT NOT NULL,
                list_price REAL NOT NULL,
                stock_quantity INTEGER NOT NULL
            );
            CREATE TABLE orders (
                order_id INTEGER PRIMARY KEY,
                customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
                order_date TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('delivered', 'shipped', 'pending', 'cancelled'))
            );
            CREATE TABLE order_items (
                order_id INTEGER NOT NULL REFERENCES orders(order_id),
                product_id INTEGER NOT NULL REFERENCES products(product_id),
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                unit_price REAL NOT NULL,
                PRIMARY KEY (order_id, product_id)
            );
            CREATE TABLE payments (
                payment_id INTEGER PRIMARY KEY,
                order_id INTEGER NOT NULL REFERENCES orders(order_id),
                payment_date TEXT NOT NULL,
                amount REAL NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('completed', 'failed', 'refunded'))
            );
            CREATE TABLE reviews (
                review_id INTEGER PRIMARY KEY,
                customer_id INTEGER NOT NULL REFERENCES customers(customer_id),
                product_id INTEGER NOT NULL REFERENCES products(product_id),
                rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
                review_date TEXT NOT NULL,
                UNIQUE (customer_id, product_id)
            );

            INSERT INTO customers VALUES
                (1, 'Asha Patel', 'Mumbai', '2025-11-02'),
                (2, 'Daniel Chen', 'London', '2025-12-10'),
                (3, 'Mei Tan', 'Singapore', '2026-01-03'),
                (4, 'Luis Garcia', 'London', '2026-01-20'),
                (5, 'Nadia Khan', 'Mumbai', '2026-02-01'),
                (6, 'Sam Wilson', 'New York', '2026-02-12'),
                (7, 'Priya Shah', 'Mumbai', '2026-03-04'),
                (8, 'Alex Martin', 'New York', '2026-04-10');
            INSERT INTO categories VALUES
                (1, 'Electronics'), (2, 'Home Office'), (3, 'Books'), (4, 'Accessories');
            INSERT INTO products VALUES
                (1, 1, 'Laptop', 900.00, 8),
                (2, 1, 'Monitor', 240.00, 12),
                (3, 1, 'Webcam', 70.00, 3),
                (4, 2, 'Desk', 300.00, 6),
                (5, 2, 'Desk Lamp', 40.00, 20),
                (6, 2, 'Office Chair', 180.00, 2),
                (7, 3, 'SQL Handbook', 35.00, 30),
                (8, 3, 'Python Patterns', 45.00, 15),
                (9, 4, 'Mouse', 25.00, 25),
                (10, 4, 'Keyboard', 60.00, 10),
                (11, 4, 'USB Hub', 30.00, 4),
                (12, 3, 'Data Modeling', 50.00, 5);
            INSERT INTO orders VALUES
                (101, 1, '2026-01-05', 'delivered'),
                (102, 2, '2026-01-18', 'delivered'),
                (103, 1, '2026-02-03', 'delivered'),
                (104, 3, '2026-02-11', 'delivered'),
                (105, 4, '2026-02-25', 'cancelled'),
                (106, 2, '2026-03-02', 'delivered'),
                (107, 5, '2026-03-10', 'delivered'),
                (108, 6, '2026-03-18', 'shipped'),
                (109, 3, '2026-04-01', 'delivered'),
                (110, 1, '2026-04-09', 'pending'),
                (111, 4, '2026-04-14', 'delivered'),
                (112, 5, '2026-04-20', 'delivered');
            INSERT INTO order_items VALUES
                (101, 1, 1, 850.00), (101, 9, 2, 25.00),
                (102, 2, 1, 220.00), (102, 10, 1, 60.00),
                (103, 7, 2, 35.00), (103, 8, 1, 45.00),
                (104, 4, 1, 300.00), (104, 5, 2, 40.00),
                (105, 1, 1, 900.00),
                (106, 6, 1, 175.00), (106, 5, 1, 40.00),
                (107, 2, 2, 230.00), (107, 11, 1, 30.00),
                (108, 3, 1, 70.00), (108, 9, 1, 25.00),
                (109, 10, 2, 55.00), (109, 7, 1, 35.00),
                (110, 4, 1, 300.00), (110, 6, 1, 180.00),
                (111, 8, 2, 45.00), (111, 9, 3, 25.00),
                (112, 5, 2, 38.00), (112, 7, 1, 35.00);
            INSERT INTO payments VALUES
                (1, 101, '2026-01-05', 900.00, 'completed'),
                (2, 102, '2026-01-18', 280.00, 'completed'),
                (3, 103, '2026-02-03', 115.00, 'completed'),
                (4, 104, '2026-02-11', 380.00, 'completed'),
                (5, 105, '2026-02-25', 900.00, 'refunded'),
                (6, 106, '2026-03-02', 215.00, 'completed'),
                (7, 107, '2026-03-10', 490.00, 'completed'),
                (8, 108, '2026-03-18', 95.00, 'completed'),
                (9, 109, '2026-04-01', 145.00, 'completed'),
                (10, 110, '2026-04-09', 480.00, 'failed'),
                (11, 111, '2026-04-14', 165.00, 'completed'),
                (12, 112, '2026-04-20', 111.00, 'completed');
            INSERT INTO reviews VALUES
                (1, 1, 1, 5, '2026-01-15'),
                (2, 1, 7, 4, '2026-02-15'),
                (3, 2, 2, 4, '2026-01-30'),
                (4, 2, 6, 5, '2026-03-12'),
                (5, 3, 4, 3, '2026-02-22'),
                (6, 3, 10, 5, '2026-04-10'),
                (7, 5, 2, 5, '2026-03-25'),
                (8, 5, 5, 4, '2026-04-29'),
                (9, 4, 8, 5, '2026-04-25');
        """)
    print("Created shop.db")
    return 0


if __name__ == "__main__":
    sys.exit(main())