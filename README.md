# Books Scraper & Data Warehouse

A full data engineering pipeline built on [books.toscrape.com](https://books.toscrape.com): web scraping with BeautifulSoup, storage in a normalized PostgreSQL schema, ETL into a star schema, and analytical SQL queries answered from the dimensional model.

---

## Pipeline Overview

```
books.toscrape.com
        │
        ▼
  scraper.py
  (requests + BeautifulSoup)
        │
        ▼
PostgreSQL — Normalized Model (3NF)
  category, book, book_detail, image
        │
        ▼
  etl_to_star.py
  (Python / SQL transform)
        │
        ▼
PostgreSQL — Star Schema
  fact_books + dim_category + dim_rating + dim_availability
        │
        ▼
  analytical_queries.sql
  (7 business questions answered)
```

---

## Part 1 — Normalized Data Model

Designed to capture all available information from the site without redundancy.

```
┌──────────────┐        ┌──────────────────────┐
│   category   │        │       book           │
│─────────────│        │─────────────────────│
│ category_id  │◄───────│ book_id              │
│ name         │        │ title                │
│ url          │        │ category_id (FK)     │
└──────────────┘        │ detail_url           │
                        │ price                │
                        │ rating               │
                        │ availability_text    │
                        │ in_stock             │
                        │ short_description    │
                        └──────────┬───────────┘
                                   │
                  ┌────────────────┼────────────────┐
                  ▼                                  ▼
     ┌────────────────────┐             ┌───────────────────┐
     │    book_detail     │             │      image        │
     │───────────────────│             │──────────────────│
     │ book_id (FK, PK)  │             │ image_id          │
     │ upc               │             │ book_id (FK)      │
     │ product_type      │             │ url               │
     │ price_excl_tax    │             │ alt_text          │
     │ price_incl_tax    │             └───────────────────┘
     │ tax               │
     │ num_reviews       │
     └────────────────────┘
```

---

## Part 2 — Web Scraper

`scraper.py` crawls the full site, following category and pagination links, and visits each book's detail page to extract all available fields.

**Data extracted per book:**
- Title, price, star rating, availability / stock count
- Short description
- UPC, product type, price excl. tax, price incl. tax, tax, number of reviews
- Cover image URL

**Features:**
- Retry logic with configurable delay (default 3 retries, 5s delay)
- Upserts by `detail_url` to avoid duplicates on re-runs
- Polite crawling with `time.sleep(0.1)` between book requests

```bash
python scraper.py
```

**Environment variables** (set in `.env`):

```env
DB_HOST=localhost
DB_PORT=5432
DB_NAME=booksdb
DB_USER=postgres
DB_PASSWORD=your_password
```

---

## Part 3 — Star Schema

Designed for fast analytical queries on book pricing, stock, and ratings.

```
                    ┌─────────────────┐
                    │  dim_category   │
                    │────────────────│
                    │ category_key   │
                    │ name           │
                    │ url            │
                    └────────┬────────┘
                             │
┌──────────────────┐  ┌──────┴───────────┐  ┌──────────────────┐
│   dim_rating     │  │   fact_books     │  │ dim_availability │
│─────────────────│  │─────────────────│  │─────────────────│
│ rating_key      ├──┤ book_key         ├──┤ availability_key │
│ stars (1–5)     │  │ category_key(FK) │  │ in_stock         │
│ label           │  │ rating_key (FK)  │  │ availability_text│
└──────────────────┘  │ availability_key │  └──────────────────┘
                      │ title            │
                      │ price            │
                      │ price_excl_tax   │
                      │ price_incl_tax   │
                      │ tax              │
                      │ in_stock         │
                      │ num_reviews      │
                      │ upc              │
                      └──────────────────┘
```

---

## Part 4 — ETL: Normalized → Star

`etl_to_star.py` reads from the normalized tables and populates the star schema.

```bash
python etl_to_star.py
```

Steps:
1. Populate `dim_category` from the `category` table
2. Populate `dim_rating` with values 1–5
3. Populate `dim_availability` from distinct availability texts
4. Populate `fact_books` joining `book` + `book_detail`

---

## Part 5 — Analytical Queries

All queries run against the star schema.

### a. How many book categories are there?

```sql
SELECT COUNT(*) AS total_categories
FROM dim_category;
```

### b. How many books per category?

```sql
SELECT dc.name AS category, COUNT(*) AS total_books
FROM fact_books fb
JOIN dim_category dc ON fb.category_key = dc.category_key
GROUP BY dc.name
ORDER BY total_books DESC;
```

### c. What is the most expensive book?

```sql
SELECT title, price
FROM fact_books
ORDER BY price DESC
LIMIT 1;
```

### d. Is there any book that appears in more than one category?

```sql
SELECT title, COUNT(DISTINCT category_key) AS num_categories
FROM fact_books
GROUP BY title
HAVING COUNT(DISTINCT category_key) > 1;
```

*(On this site each book belongs to exactly one category, so this query returns no rows — but the model supports many-to-many if needed.)*

### e. Cheapest book per category (ties included)

```sql
SELECT dc.name AS category, fb.title, fb.price
FROM fact_books fb
JOIN dim_category dc ON fb.category_key = dc.category_key
WHERE (fb.category_key, fb.price) IN (
    SELECT category_key, MIN(price)
    FROM fact_books
    GROUP BY category_key
)
ORDER BY dc.name;
```

### f. How much more or less expensive is each book vs its category average?

```sql
SELECT
    dc.name AS category,
    fb.title,
    fb.price,
    ROUND(AVG(fb.price) OVER (PARTITION BY fb.category_key), 2) AS category_avg,
    ROUND(fb.price - AVG(fb.price) OVER (PARTITION BY fb.category_key), 2) AS diff_from_avg
FROM fact_books fb
JOIN dim_category dc ON fb.category_key = dc.category_key
ORDER BY dc.name, diff_from_avg DESC;
```

### g. Which book would generate the most revenue per category if all in-stock copies sold?

```sql
SELECT dc.name AS category, fb.title, fb.price, fb.in_stock,
       ROUND(fb.price * fb.in_stock, 2) AS potential_revenue
FROM fact_books fb
JOIN dim_category dc ON fb.category_key = dc.category_key
WHERE (fb.category_key, fb.price * fb.in_stock) IN (
    SELECT category_key, MAX(price * in_stock)
    FROM fact_books
    GROUP BY category_key
)
ORDER BY dc.name;
```

---

## Setup

### Requirements

```bash
pip install requests beautifulsoup4 psycopg2-binary python-dotenv
```

### Database

```bash
# Start PostgreSQL (Docker)
docker run --name booksdb \
  -e POSTGRES_PASSWORD=your_password \
  -e POSTGRES_DB=booksdb \
  -p 5432:5432 \
  -d postgres:15

# Create normalized schema
psql -U postgres -d booksdb -f schema_normalized.sql

# Create star schema
psql -U postgres -d booksdb -f schema_star.sql
```

### Run in Order

```bash
# 1. Scrape and load into normalized model
python scraper.py

# 2. Transform to star schema
python etl_to_star.py

# 3. Run analytical queries
psql -U postgres -d booksdb -f analytical_queries.sql
```

### Environment Variables

```env
DB_HOST=localhost
DB_PORT=5432
DB_NAME=booksdb
DB_USER=postgres
DB_PASSWORD=your_password
```

---

## Notes

- `verify=False` is used in the scraper due to SSL issues on the target site. This is acceptable for a sandboxed scraping target.
- The scraper upserts by `detail_url`, so it is safe to re-run without creating duplicates.
- `time.sleep(0.1)` between requests keeps the crawler polite and avoids overwhelming the server.
