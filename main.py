#!/usr/bin/env python3
"""
crawl_and_check.py

Crawls coupons-greatclips.com for coupon pages (e.g. /5-99, /5-off),
extracts every unique offers.greatclips.com link, fetches each offer page,
extracts the "Valid at ..." / terms text and stores results in SQLite + CSV.

Requirements:
    pip install requests beautifulsoup4 tqdm

Usage:
    python crawl_and_check.py
"""

import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import os
from datetime import datetime
from tqdm import tqdm

# CONFIG
ROOT = "https://coupons-greatclips.com"
MAX_PAGES = 1000
CRAWL_TIMEOUT = 10
OFFER_DOMAIN_PATTERN = re.compile(r"offers\.greatclips\.com", re.IGNORECASE)
PAGE_MATCH_PATTERN = re.compile(r"/\d+-(?:\w+)?|/\d+-off", re.IGNORECASE)
USER_AGENT = "coupon-checker-bot/1.0"
MAX_WORKERS = 6
REQUESTS_DELAY = 0.9
RETRY_COUNT = 2

DB_FILE = "offers.db"
CSV_FILE = "results.csv"

# ---------- helpers ----------
session = requests.Session()
session.headers.update({"User-Agent": USER_AGENT})


def fetch(url, timeout=CRAWL_TIMEOUT, allow_redirects=True):
    for attempt in range(RETRY_COUNT + 1):
        try:
            r = session.get(url, timeout=timeout, allow_redirects=allow_redirects)
            r.raise_for_status()
            return r
        except Exception:
            if attempt < RETRY_COUNT:
                time.sleep(1 + attempt)
            else:
                return None


def is_same_site(url):
    try:
        parsed = urlparse(url)
        return parsed.netloc.endswith(urlparse(ROOT).netloc)
    except:
        return False


def normalize_url(url):
    parsed = urlparse(url)
    scheme = parsed.scheme or "https"
    netloc = parsed.netloc
    path = parsed.path or "/"
    return f"{scheme}://{netloc}{path}"


# ---------- DB ----------
def init_db():
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute(
        """CREATE TABLE IF NOT EXISTS offers (
               id INTEGER PRIMARY KEY,
               url TEXT UNIQUE,
               last_checked TEXT,
               location_text TEXT,
               raw_html TEXT
           )"""
    )
    conn.commit()
    return conn


def save_offer(conn, url, location_text, raw_html):
    cur = conn.cursor()
    now = datetime.utcnow().isoformat()
    cur.execute(
        "INSERT OR REPLACE INTO offers (url, last_checked, location_text, raw_html) VALUES (?, ?, ?, ?)",
        (url, now, location_text, raw_html),
    )
    conn.commit()


# ---------- scraping ----------
def extract_links_from_page(html, base_url):
    soup = BeautifulSoup(html, "html.parser")
    internal = set()
    offers = set()

    for a in soup.find_all("a", href=True):
        href = urljoin(base_url, a["href"].strip())
        if OFFER_DOMAIN_PATTERN.search(href):
            offers.add(href)
        elif is_same_site(href):
            internal.add(href)

    return internal, offers


def find_coupon_section_links(html, base_url):
    soup = BeautifulSoup(html, "html.parser")
    found_offers = set()

    li_candidates = soup.find_all("li")
    for li in li_candidates:
        text = li.get_text(separator=" ").strip()
        if "Go to the official Great Clips coupon webpage" in text:
            for a in li.find_all("a", href=True):
                href = urljoin(base_url, a["href"].strip())
                if OFFER_DOMAIN_PATTERN.search(href):
                    found_offers.add(href)
            if found_offers:
                return found_offers

    # fallback
    for a in soup.find_all("a", href=True):
        href = urljoin(base_url, a["href"].strip())
        if OFFER_DOMAIN_PATTERN.search(href):
            found_offers.add(href)

    return found_offers


def extract_location_info_from_offer(html):
    soup = BeautifulSoup(html, "html.parser")
    p = soup.find("p", id="terms_and_conditions")
    if p:
        return p.get_text(" ", strip=True)

    text = soup.get_text(" ", strip=True)

    m = re.search(r"(Valid at[\s\S]{0,400}?\.)", text, re.IGNORECASE)
    if m:
        return m.group(1).strip()

    m2 = re.search(r"(.{0,200}(Valid|Expires|Not valid|Limit one coupon)[\s\S]{0,200}?\.)", text, re.IGNORECASE)
    if m2:
        return m2.group(1).strip()

    return ""


# ---------- new: clean location output ----------
def clean_location_text(raw):
    """
    Extract only 'Great Clips <location> at <address>'.
    Removes everything after the first period.
    """
    if not raw:
        return ""

    text = " ".join(raw.split())  # normalize spacing

    # Try to extract "Valid at <location>."
    m = re.search(r"Valid at\s+(Great Clips.*?)(?:\.|$)", text, re.IGNORECASE)
    if m:
        return m.group(1).strip()

    return text


# ---------- crawler ----------
def crawl_site_for_offer_pages(root=ROOT, max_pages=MAX_PAGES):
    to_visit = [root]
    visited = set()
    found_pages = set()
    found_offers = set()

    pbar = tqdm(total=max_pages, desc="Crawling site", unit="page")

    while to_visit and len(visited) < max_pages:
        url = normalize_url(to_visit.pop(0))
        if url in visited:
            continue

        visited.add(url)
        pbar.update(1)

        r = fetch(url)
        time.sleep(REQUESTS_DELAY)
        if r is None:
            continue

        internal_links, offers = extract_links_from_page(r.text, url)

        path = urlparse(url).path
        if PAGE_MATCH_PATTERN.search(path) or PAGE_MATCH_PATTERN.search(url):
            found_pages.add(url)
            targeted = find_coupon_section_links(r.text, url)
            found_offers.update(targeted)

        found_offers.update(offers)

        for link in internal_links:
            if link not in visited and link not in to_visit and link.startswith(ROOT):
                to_visit.append(link)

    pbar.close()
    return found_pages, found_offers


# ---------- offers checking ----------
def check_offer(offer_url):
    r = fetch(offer_url)
    time.sleep(REQUESTS_DELAY)
    if r is None:
        return offer_url, "ERROR: failed to fetch", ""
    location = extract_location_info_from_offer(r.text)
    return offer_url, location, r.text


# ---------- main ----------
def main():
    conn = init_db()

    print("1) Crawling site...")
    pages, offers = crawl_site_for_offer_pages()
    print(f"Found {len(pages)} coupon pages and {len(offers)} offer links.")

    normalized_offers = sorted({normalize_url(u) for u in offers})

    cur = conn.cursor()
    cur.execute("SELECT url FROM offers")
    already = {row[0] for row in cur.fetchall()}

    to_check = [u for u in normalized_offers if u not in already]
    print(f"{len(to_check)} new offers to check.")

    results = []
    if to_check:
        print("2) Checking offer pages...")
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
            futures = {ex.submit(check_offer, url): url for url in to_check}
            for fut in tqdm(as_completed(futures), total=len(futures), desc="Checking offers"):
                url, location, raw_html = fut.result()
                location = clean_location_text(location)  # << clean output
                save_offer(conn, url, location, raw_html)
                results.append((url, location))

    print("3) Exporting CSV...")
    cur.execute("SELECT url, location_text, last_checked FROM offers ORDER BY last_checked DESC")
    rows = cur.fetchall()

    with open(CSV_FILE, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["url", "location", "timestamp"])
        for url, loc, ts in rows:
            writer.writerow([url, loc, ts])

    print(f"Done. Saved to {CSV_FILE} and {DB_FILE}.")
    conn.close()


if __name__ == "__main__":
    main()
