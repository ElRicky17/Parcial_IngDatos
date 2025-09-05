import requests
from bs4 import BeautifulSoup
import time
import re
import psycopg2
from urllib.parse import urljoin

BASE = 'https://books.toscrape.com/'
HEADERS = {'User-Agent': 'books-scraper/1.0'}

DB = {
    'host': 'localhost',
    'port': 5432,
    'dbname': 'booksdb',
    'user': 'postgres',
    'password': '12345678'
}


def get_soup(url, retries=3, delay=5):
    for i in range(retries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=30, verify=False)  
            r.raise_for_status()
            return BeautifulSoup(r.text, 'html.parser')
        except (requests.exceptions.RequestException, Exception) as e:
            print(f"[{i+1}/{retries}] Error fetching {url}: {e}")
            if i < retries - 1:
                time.sleep(delay)
            else:
                return None 


def parse_price(text):
    if not text:
        return 0.0
    clean = re.sub(r'[^0-9\.]', '', text)
    return float(clean) if clean else 0.0

def parse_in_stock(text):
    m = re.search(r"\((\d+) available\)", text)
    if m:
        return int(m.group(1))
    return 1 if 'In stock' in text else 0


def connect_db():
    conn = psycopg2.connect(**DB)
    conn.autocommit = True
    return conn

def ensure_category(conn, name, url):
    with conn.cursor() as cur:
        cur.execute("SELECT category_id FROM category WHERE name=%s", (name,))
        row = cur.fetchone()
        if row:
            return row[0]
        cur.execute("INSERT INTO category(name,url) VALUES(%s,%s) RETURNING category_id", (name, url))
        return cur.fetchone()[0]

def upsert_book(conn, title, category_id, detail_url, price, rating, availability_text, in_stock, short_description):
    with conn.cursor() as cur:
        cur.execute("SELECT book_id FROM book WHERE detail_url=%s", (detail_url,))
        r = cur.fetchone()
        if r:
            return r[0]
        cur.execute(
            """INSERT INTO book
               (title, category_id, detail_url, price, rating, availability_text, in_stock, short_description)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING book_id""",
            (title, category_id, detail_url, price, rating, availability_text, in_stock, short_description)
        )
        return cur.fetchone()[0]

def insert_book_detail(conn, book_id, upc, product_type, price_excl_tax, price_incl_tax, tax, num_reviews):
    with conn.cursor() as cur:
        cur.execute("""INSERT INTO book_detail
                       (book_id, upc, product_type, price_excl_tax, price_incl_tax, tax, num_reviews)
                       VALUES(%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (book_id) DO NOTHING""",
                    (book_id, upc, product_type, price_excl_tax, price_incl_tax, tax, num_reviews))

def insert_image(conn, book_id, url, alt):
    with conn.cursor() as cur:
        cur.execute("INSERT INTO image(book_id, url, alt_text) VALUES(%s,%s,%s)", (book_id, url, alt))

# rating mapping: 'One', 'Two'... to ints
RMAP = {'One': 1, 'Two': 2, 'Three': 3, 'Four': 4, 'Five': 5}

def scrape():
    conn = connect_db()
    # categories
    soup = get_soup(urljoin(BASE, 'index.html'))
    cat_menu = soup.select('ul.nav-list > li > ul > li > a')
    categories = []
    for a in cat_menu:
        name = a.get_text(strip=True)
        href = a['href']
        categories.append((name, urljoin(BASE, href)))

    for name, cat_url in categories:
        print('Category:', name)
        cat_id = ensure_category(conn, name, cat_url)
        page_url = cat_url
        while True:
            soup = get_soup(page_url)
            if soup is None:
                print(f"Could not fetch category page: {page_url}")
                break

            # each book in page
            articles = soup.select('article.product_pod')
            for art in articles:
                h3 = art.find('h3')
                a = h3.find('a')
                title = a['title']
                rel_link = a['href']
                detail_url = urljoin(page_url, rel_link)
                price_text = art.select_one('.price_color').get_text()
                price = parse_price(price_text)
                rating_class = art.select_one('p.star-rating')['class']
                rating = None
                for c in rating_class:
                    if c in RMAP:
                        rating = RMAP[c]

                # fetch detail page
                dsoup = get_soup(detail_url)
                if dsoup is None:
                    print(f"Skipping book {title} ({detail_url}) - could not fetch detail page")
                    continue

               
                desc_tag = dsoup.select_one('#product_description ~ p')
                short_description = desc_tag.get_text(strip=True) if desc_tag else None
               
                avail = dsoup.select_one('p.availability').get_text(strip=True)
                in_stock = parse_in_stock(avail)
             
                table = dsoup.select('table.table.table-striped tr')
                tmap = {}
                for tr in table:
                    th = tr.find('th').get_text(strip=True)
                    td = tr.find('td').get_text(strip=True)
                    tmap[th] = td
                upc = tmap.get('UPC')
                product_type = tmap.get('Product Type')
                price_excl_tax = parse_price(tmap.get('Price (excl. tax)', ''))
                price_incl_tax = parse_price(tmap.get('Price (incl. tax)', ''))
                tax = parse_price(tmap.get('Tax', ''))
                num_reviews = int(tmap.get('Number of reviews', '0'))
                
                img_rel = dsoup.select_one('.item.active img')['src']
                img_url = urljoin(detail_url, img_rel)
             
                book_id = upsert_book(conn, title, cat_id, detail_url, price, rating, avail, in_stock, short_description)
                insert_book_detail(conn, book_id, upc, product_type, price_excl_tax, price_incl_tax, tax, num_reviews)
                insert_image(conn, book_id, img_url, title)
                time.sleep(0.1)

            next_link = soup.select_one('li.next > a')
            if next_link:
                next_href = next_link['href']
                page_url = urljoin(page_url, next_href)
            else:
                break
            time.sleep(0.2)

if __name__ == '__main__':
    scrape()
