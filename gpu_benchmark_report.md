# Local Text-to-SQL GPU Benchmark

Run: 2026-12-15T01:44:03+05:30

## Executive Summary

- Correct results: **6/10** on ten synthetic shop questions.
- End-to-end latency: median **14.12 s**, mean **14.60 s**; includes table selection, SQL generation, review, retries, and SQLite execution.
- Output generation: **43.78 tokens/s**, weighted by generated tokens and generation time across SQL generation, review, and repair calls; table-selection tokens are excluded.
- This is a small, single-run functional test, not a production accuracy estimate or a CPU-versus-GPU speedup measurement.

## Environment And Method

- GPU, memory (MiB), driver: NVIDIA GeForce GTX 1650, 4096, 610.62
- Ollama model: qwen2.5-coder:3b (f72c60cabf6237b07f6e632b2c48d533cef25eda2efbd34bed21c5e9c01e6225); context: 2048 tokens; temperature: 0.
- Ollama version: 0.40.22; Python: 3.12.10; OS: Windows-11-10.0.26300-SP0.
- Database: synthetic shop data, SHA-256 `b2d3854aca5a54b83ae163224c35e7739ae701b6fdfaa56836d1b955a80a7919`. No office data was used.
- Ollama VRAM placement after warm-up: 100.0% (2,085,974,179 / 2,085,974,179 bytes); after the ten questions: 100.0% (2,085,974,179 / 2,085,974,179 bytes) of model-reported size in VRAM.
- A warm-up request preceded measurement. Each question was run once; cold-start time, a CPU baseline, and other models were not measured.
- Workflow: table selection, SQL generation, model self-review, up to one SQLite-error repair, then read-only execution. SQL model call counts exclude table selection.
- Each output was compared with a hand-written reference query on the same database. The recorded queries were subsequently rechecked using stricter scoring: row order is checked for question 1, which requests a sort; otherwise it is ignored. A consistent column permutation and extra columns are allowed, and numbers are rounded to two decimals. All pass/fail results were unchanged. A match on this small dataset does not prove SQL is generally correct.
- Results may vary with hardware, model, input, and database. Review SQL and results before relying on them.

The earlier interactive tests reported generation time separately from request wall time and table-selection time. For example, the low-stock question showed 1.48 s of generation, 4.63 s for the SQL request, and 7.55 s including table selection. This report's rerun used a different workflow that also reviews the SQL, and took 14.16 s end-to-end for that question. These timings measure different stages and the model generated different SQL, so they are not directly comparable as a speedup or slowdown.

## Results

| # | Result | End-to-end seconds | SQL model calls |
| --- | --- | ---: | ---: |
| 1 | FAIL | 25.34 | 3 |
| 2 | FAIL | 15.94 | 2 |
| 3 | PASS | 16.04 | 2 |
| 4 | PASS | 12.40 | 2 |
| 5 | PASS | 9.53 | 2 |
| 6 | FAIL | 14.16 | 2 |
| 7 | FAIL | 14.07 | 2 |
| 8 | PASS | 11.36 | 2 |
| 9 | PASS | 12.43 | 2 |
| 10 | PASS | 14.73 | 2 |

## Question Details

### 1. FAIL

**Question:** For each month in 2026 with delivered orders, show the month, number of delivered orders, and total revenue. Sort by month.

**Selected tables:** order_items, orders, payments, products

**Time:** 25.34 s end-to-end. Generating: 7.80 s; Reviewing: 5.51 s; Repairing: 9.26 s.

**Generated SQL:**

```sql
SELECT 
    DATE_TRUNC('month', o.order_date) AS month,
    COUNT(DISTINCT o.order_id) AS num_delivered_orders,
    SUM(i.quantity * i.unit_price) AS total_revenue
FROM 
    orders o
JOIN 
    order_items i ON o.order_id = i.order_id
WHERE 
    o.status = 'delivered' AND 
    STRFTIME('%Y', o.order_date) = '2026'
GROUP BY 
    DATE_TRUNC('month', o.order_date)
ORDER BY 
    month;
```

**SQLite error:** no such function: DATE_TRUNC

**Reviewing execution error:** no such function: DATE_TRUNC

**Repairing execution error:** no such function: DATE_TRUNC

**Actual output:**

(no rows)

**Reference output:**

| strftime('%Y-%m', o.order_date) | COUNT(DISTINCT o.order_id) | SUM(i.quantity * i.unit_price) |
| --- | --- | --- |
| 2026-01 | 2 | 1180.0 |
| 2026-02 | 2 | 495.0 |
| 2026-03 | 2 | 705.0 |
| 2026-04 | 3 | 421.0 |

### 2. FAIL

**Question:** Show the top 3 customers by spending on delivered orders, including their cities and order counts.

**Selected tables:** customers, order_items, orders, payments

**Time:** 15.94 s end-to-end. Generating: 7.65 s; Reviewing: 5.23 s.

**Generated SQL:**

```sql
SELECT 
    c.city,
    COUNT(DISTINCT o.order_id) AS order_count,
    SUM(oi.quantity * oi.unit_price) AS total_spent
FROM 
    customers c
JOIN 
    orders o ON c.customer_id = o.customer_id
JOIN 
    order_items oi ON o.order_id = oi.order_id
WHERE 
    o.status = 'delivered'
GROUP BY 
    c.city
ORDER BY 
    total_spent DESC
LIMIT 3;
```

**Actual output:**

| city | order_count | total_spent |
| --- | --- | --- |
| Mumbai | 4 | 1616.0 |
| London | 3 | 660.0 |
| Singapore | 2 | 525.0 |

**Reference output:**

| name | city | COUNT(DISTINCT o.order_id) | SUM(i.quantity * i.unit_price) |
| --- | --- | --- | --- |
| Asha Patel | Mumbai | 2 | 1015.0 |
| Nadia Khan | Mumbai | 2 | 601.0 |
| Mei Tan | Singapore | 2 | 525.0 |

### 3. PASS

**Question:** For each category, show units sold and revenue from delivered orders.

**Selected tables:** categories, order_items, orders, products

**Time:** 16.04 s end-to-end. Generating: 7.61 s; Reviewing: 5.56 s.

**Generated SQL:**

```sql
SELECT 
    c.name AS category_name,
    SUM(oi.quantity) AS units_sold,
    SUM(oi.quantity * oi.unit_price) AS revenue
FROM 
    categories c
LEFT JOIN 
    products p ON c.category_id = p.category_id
LEFT JOIN 
    order_items oi ON p.product_id = oi.product_id
LEFT JOIN 
    orders o ON oi.order_id = o.order_id
WHERE 
    o.status = 'delivered'
GROUP BY 
    c.category_id
ORDER BY 
    units_sold DESC, revenue DESC;
```

**Actual output:**

| category_name | units_sold | revenue |
| --- | --- | --- |
| Accessories | 9 | 325.0 |
| Home Office | 7 | 671.0 |
| Books | 7 | 275.0 |
| Electronics | 4 | 1530.0 |

**Reference output:**

| name | SUM(i.quantity) | SUM(i.quantity * i.unit_price) |
| --- | --- | --- |
| Electronics | 4 | 1530.0 |
| Home Office | 7 | 671.0 |
| Books | 7 | 275.0 |
| Accessories | 9 | 325.0 |

### 4. PASS

**Question:** List every customer with their order count and most recent order date, including customers with no orders.

**Selected tables:** customers, orders

**Time:** 12.40 s end-to-end. Generating: 4.97 s; Reviewing: 4.66 s.

**Generated SQL:**

```sql
SELECT 
    c.customer_id,
    c.name,
    COUNT(o.order_id) AS order_count,
    MAX(o.order_date) AS most_recent_order_date
FROM 
    customers c
LEFT JOIN 
    orders o ON c.customer_id = o.customer_id
GROUP BY 
    c.customer_id, c.name
ORDER BY 
    order_count DESC, most_recent_order_date DESC;
```

**Actual output:**

| customer_id | name | order_count | most_recent_order_date |
| --- | --- | --- | --- |
| 1 | Asha Patel | 3 | 2026-04-09 |
| 5 | Nadia Khan | 2 | 2026-04-20 |
| 4 | Luis Garcia | 2 | 2026-04-14 |
| 3 | Mei Tan | 2 | 2026-04-01 |
| 2 | Daniel Chen | 2 | 2026-03-02 |
| 6 | Sam Wilson | 1 | 2026-03-18 |
| 7 | Priya Shah | 0 | NULL |
| 8 | Alex Martin | 0 | NULL |

**Reference output:**

| name | COUNT(o.order_id) | MAX(o.order_date) |
| --- | --- | --- |
| Asha Patel | 3 | 2026-04-09 |
| Daniel Chen | 2 | 2026-03-02 |
| Mei Tan | 2 | 2026-04-01 |
| Luis Garcia | 2 | 2026-04-14 |
| Nadia Khan | 2 | 2026-04-20 |
| Sam Wilson | 1 | 2026-03-18 |
| Priya Shah | 0 | NULL |
| Alex Martin | 0 | NULL |

### 5. PASS

**Question:** Find customers who have never placed an order.

**Selected tables:** customers, orders

**Time:** 9.53 s end-to-end. Generating: 3.27 s; Reviewing: 3.56 s.

**Generated SQL:**

```sql
SELECT DISTINCT c.customer_id, c.name, c.city
FROM customers c
LEFT JOIN orders o ON c.customer_id = o.customer_id
WHERE o.order_id IS NULL;
```

**Actual output:**

| customer_id | name | city |
| --- | --- | --- |
| 7 | Priya Shah | Mumbai |
| 8 | Alex Martin | New York |

**Reference output:**

| name |
| --- |
| Priya Shah |
| Alex Martin |

### 6. FAIL

**Question:** List products with fewer than 5 units in stock and their delivered sales quantities, including products with no sales.

**Selected tables:** order_items, orders, products

**Time:** 14.16 s end-to-end. Generating: 5.45 s; Reviewing: 5.63 s.

**Generated SQL:**

```sql
SELECT 
    p.name AS product_name,
    COALESCE(SUM(oi.quantity * oi.unit_price), 0) AS revenue,
    COUNT(DISTINCT oi.order_id) AS delivered_sales_quantity
FROM 
    products p
LEFT JOIN 
    order_items oi ON p.product_id = oi.product_id
LEFT JOIN 
    orders o ON oi.order_id = o.order_id
WHERE 
    p.stock_quantity < 5
    AND o.status = 'delivered'
GROUP BY 
    p.product_id, p.name
ORDER BY 
    revenue DESC;
```

**Actual output:**

| product_name | revenue | delivered_sales_quantity |
| --- | --- | --- |
| Office Chair | 175.0 | 1 |
| USB Hub | 30.0 | 1 |

**Reference output:**

| name | COALESCE(SUM(CASE WHEN o.status = 'delivered' THEN i.quantity ELSE 0 END), 0) |
| --- | --- |
| Webcam | 0 |
| Office Chair | 1 |
| USB Hub | 1 |

### 7. FAIL

**Question:** For each category, find the product with the highest delivered-order revenue, including ties.

**Selected tables:** categories, order_items, orders, products

**Time:** 14.07 s end-to-end. Generating: 5.24 s; Reviewing: 5.89 s.

**Generated SQL:**

```sql
SELECT 
    c.name AS category_name,
    p.name AS product_name,
    SUM(oi.quantity * oi.unit_price) AS total_revenue
FROM 
    categories c
JOIN 
    products p ON c.category_id = p.category_id
JOIN 
    order_items oi ON p.product_id = oi.product_id
JOIN 
    orders o ON oi.order_id = o.order_id
WHERE 
    o.status = 'delivered'
GROUP BY 
    c.category_id, p.product_id
ORDER BY 
    total_revenue DESC, p.name ASC
LIMIT 1;
```

**Actual output:**

| category_name | product_name | total_revenue |
| --- | --- | --- |
| Electronics | Laptop | 850.0 |

**Reference output:**

| category | product |
| --- | --- |
| Electronics | Laptop |
| Home Office | Desk |
| Books | SQL Handbook |
| Accessories | Keyboard |

### 8. PASS

**Question:** For each payment status, show the number of payments and total amount.

**Selected tables:** payments

**Time:** 11.36 s end-to-end. Generating: 4.32 s; Reviewing: 4.29 s.

**Generated SQL:**

```sql
SELECT 
    p.status AS payment_status,
    COUNT(DISTINCT p.payment_id) AS payment_count,
    SUM(p.amount) AS total_amount
FROM 
    payments p
WHERE 
    p.status IN ('completed', 'failed', 'refunded')
GROUP BY 
    p.status
ORDER BY 
    payment_count DESC;
```

**Actual output:**

| payment_status | payment_count | total_amount |
| --- | --- | --- |
| completed | 10 | 2896.0 |
| refunded | 1 | 900.0 |
| failed | 1 | 480.0 |

**Reference output:**

| status | COUNT(*) | SUM(amount) |
| --- | --- | --- |
| completed | 10 | 2896.0 |
| failed | 1 | 480.0 |
| refunded | 1 | 900.0 |

### 9. PASS

**Question:** List every product with its review count and average rating, including products without reviews.

**Selected tables:** products, reviews

**Time:** 12.43 s end-to-end. Generating: 5.11 s; Reviewing: 4.59 s.

**Generated SQL:**

```sql
SELECT p.product_id, p.name, COUNT(r.review_id) AS review_count, AVG(r.rating) AS average_rating
FROM products p
LEFT JOIN reviews r ON p.product_id = r.product_id
GROUP BY p.product_id, p.name
ORDER BY review_count DESC, average_rating DESC;
```

**Actual output:**

| product_id | name | review_count | average_rating |
| --- | --- | --- | --- |
| 2 | Monitor | 2 | 4.5 |
| 1 | Laptop | 1 | 5.0 |
| 6 | Office Chair | 1 | 5.0 |
| 8 | Python Patterns | 1 | 5.0 |
| 10 | Keyboard | 1 | 5.0 |
| 5 | Desk Lamp | 1 | 4.0 |
| 7 | SQL Handbook | 1 | 4.0 |
| 4 | Desk | 1 | 3.0 |
| 3 | Webcam | 0 | NULL |
| 9 | Mouse | 0 | NULL |
| 11 | USB Hub | 0 | NULL |
| 12 | Data Modeling | 0 | NULL |

**Reference output:**

| name | COUNT(r.review_id) | AVG(r.rating) |
| --- | --- | --- |
| Laptop | 1 | 5.0 |
| Monitor | 2 | 4.5 |
| Webcam | 0 | NULL |
| Desk | 1 | 3.0 |
| Desk Lamp | 1 | 4.0 |
| Office Chair | 1 | 5.0 |
| SQL Handbook | 1 | 4.0 |
| Python Patterns | 1 | 5.0 |
| Mouse | 0 | NULL |
| Keyboard | 1 | 5.0 |
| USB Hub | 0 | NULL |
| Data Modeling | 0 | NULL |

### 10. PASS

**Question:** Find customers with delivered orders in at least two different months of 2026.

**Selected tables:** customers, orders, payments

**Time:** 14.73 s end-to-end. Generating: 6.56 s; Reviewing: 5.37 s.

**Generated SQL:**

```sql
SELECT DISTINCT c.customer_id, c.name, c.city
FROM customers c
JOIN orders o ON c.customer_id = o.customer_id
WHERE o.status = 'delivered' AND o.order_date LIKE '2026-%'
GROUP BY c.customer_id, c.name, c.city
HAVING COUNT(DISTINCT SUBSTR(o.order_date, 1, 7)) >= 2;
```

**Actual output:**

| customer_id | name | city |
| --- | --- | --- |
| 1 | Asha Patel | Mumbai |
| 2 | Daniel Chen | London |
| 3 | Mei Tan | Singapore |
| 5 | Nadia Khan | Mumbai |

**Reference output:**

| name |
| --- |
| Asha Patel |
| Daniel Chen |
| Mei Tan |
| Nadia Khan |
