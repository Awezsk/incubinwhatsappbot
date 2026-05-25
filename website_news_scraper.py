import os
import re
import sys
from urllib.parse import urljoin

import requests
from dotenv import load_dotenv

from whatsapp_bot_proto import (
    download_image,
    get_target_phone_numbers,
    init_db,
    is_already_sent,
    mark_as_sent,
    send_via_twilio,
    send_via_ultramsg,
)

load_dotenv()

import io

if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout = io.TextIOWrapper(
        sys.stdout.buffer, encoding="utf-8", errors="replace", write_through=True
    )

TARGET_PHONES = get_target_phone_numbers()
WEBSITE_TARGET_URLS = [
    url.strip()
    for url in os.getenv("WEBSITE_TARGET_URLS", "").split(",")
    if url.strip()
]
WEBSITE_KEYWORDS = [
    keyword.strip().lower()
    for keyword in os.getenv(
        "WEBSITE_KEYWORDS",
        os.getenv(
            "TARGET_KEYWORDS",
            "startup,innovation,incubator,program,challenge,cohort,apply,register",
        ),
    ).split(",")
    if keyword.strip()
]
WEBSITE_ALLOWED_PATH_KEYWORDS = [
    keyword.strip().lower()
    for keyword in os.getenv(
        "WEBSITE_ALLOWED_PATH_KEYWORDS",
        "news,post,posts,blog,article,articles,update,updates,event,announcement",
    ).split(",")
    if keyword.strip()
]
WEBSITE_MAX_ITEMS = int(os.getenv("WEBSITE_MAX_ITEMS", "5"))

REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )
}

GOOGLE_FORM_PATTERNS = (
    "docs.google.com/forms",
    "forms.gle/",
)
DETAIL_PAGE_CACHE = {}


def normalize_space(text):
    return re.sub(r"\s+", " ", (text or "")).strip()


def make_absolute_url(base_url, href):
    if not href:
        return ""
    return urljoin(base_url, href.strip())


def looks_like_content_url(url):
    lowered = url.lower()
    return any(keyword in lowered for keyword in WEBSITE_ALLOWED_PATH_KEYWORDS)


def looks_like_google_form_url(url):
    lowered = (url or "").lower()
    return any(pattern in lowered for pattern in GOOGLE_FORM_PATTERNS)


def extract_image_url(container, base_url):
    img = container.select_one("img[src], img[data-src], img[data-lazy-src]")
    if not img:
        return ""

    src = img.get("src") or img.get("data-src") or img.get("data-lazy-src") or ""
    if not src:
        return ""

    return make_absolute_url(base_url, src)


def build_item_id(url, title):
    source = url or title
    safe = re.sub(r"[^a-zA-Z0-9]+", "_", source.lower()).strip("_")
    return f"website_{safe[:120]}"


def extract_google_form_links(html, base_url):
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        print("[!] beautifulsoup4 is not installed. Run: pip install beautifulsoup4")
        return []

    soup = BeautifulSoup(html, "html.parser")
    links = []
    seen = set()

    for link in soup.select("a[href], iframe[src], form[action]"):
        href = link.get("href") or link.get("src") or link.get("action") or ""
        absolute = make_absolute_url(base_url, href)
        if not absolute or not looks_like_google_form_url(absolute) or absolute in seen:
            continue
        seen.add(absolute)
        links.append(absolute)

    return links


def get_google_form_links(item):
    item_url = item.get("url", "").strip()
    if looks_like_google_form_url(item_url):
        return [item_url]

    source_url = item.get("source_url", "").strip()
    detail_url = item_url or source_url
    if not detail_url:
        return []

    if detail_url in DETAIL_PAGE_CACHE:
        return DETAIL_PAGE_CACHE[detail_url]

    try:
        response = requests.get(detail_url, timeout=30, headers=REQUEST_HEADERS)
        response.raise_for_status()
        links = extract_google_form_links(response.text, detail_url)
        DETAIL_PAGE_CACHE[detail_url] = links
        return links
    except Exception as exc:
        print(f"[-] Failed to inspect detail page for Google Form links: {detail_url} ({exc})")
        DETAIL_PAGE_CACHE[detail_url] = []
        return []


def extract_from_container(container, base_url):
    title_el = container.select_one("h1, h2, h3, h4, .title, .headline")
    link_el = container.select_one("a[href]")
    text_parts = []

    title = normalize_space(title_el.get_text(" ", strip=True) if title_el else "")
    href = make_absolute_url(base_url, link_el.get("href")) if link_el else ""

    for element in container.select("p, li"):
        chunk = normalize_space(element.get_text(" ", strip=True))
        if chunk:
            text_parts.append(chunk)
        if len(" ".join(text_parts)) > 500:
            break

    summary = normalize_space(" ".join(text_parts))
    image_url = extract_image_url(container, base_url)

    if not title and link_el:
        title = normalize_space(link_el.get_text(" ", strip=True))

    if not title and not summary:
        return None

    if href and not looks_like_content_url(href) and not any(
        keyword in f"{title} {summary}".lower() for keyword in WEBSITE_KEYWORDS
    ):
        return None

    return {
        "id": build_item_id(href, title),
        "title": title[:200],
        "url": href,
        "summary": summary[:700],
        "image_url": image_url,
        "source_url": base_url,
    }


def extract_candidate_items(html, base_url):
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        print("[!] beautifulsoup4 is not installed. Run: pip install beautifulsoup4")
        return []

    soup = BeautifulSoup(html, "html.parser")
    seen = set()
    items = []

    selectors = [
        "article",
        ".post",
        ".posts",
        ".post-card",
        ".blog-post",
        ".blog-card",
        ".news-item",
        ".news-card",
        ".news-post",
        ".article",
        ".update",
        ".announcement",
        ".event",
    ]

    for selector in selectors:
        for container in soup.select(selector):
            item = extract_from_container(container, base_url)
            if not item:
                continue

            dedupe_key = item["url"] or item["title"]
            if not dedupe_key or dedupe_key in seen:
                continue

            seen.add(dedupe_key)
            items.append(item)

    if items:
        return items

    for link in soup.select("a[href]"):
        href = make_absolute_url(base_url, link.get("href"))
        text = normalize_space(link.get_text(" ", strip=True))
        if not href or not text:
            continue
        if not looks_like_content_url(href):
            continue

        dedupe_key = href
        if dedupe_key in seen:
            continue

        seen.add(dedupe_key)
        items.append(
            {
                "id": build_item_id(href, text),
                "title": text[:200],
                "url": href,
                "summary": "",
                "image_url": "",
                "source_url": base_url,
            }
        )

    return items


def item_matches_keywords(item):
    haystack = " ".join(
        [
            item.get("title", ""),
            item.get("summary", ""),
            item.get("url", ""),
        ]
    ).lower()
    return any(keyword in haystack for keyword in WEBSITE_KEYWORDS)


def scrape_website(url):
    print(f"[*] Scraping website: {url}")
    response = requests.get(url, timeout=30, headers=REQUEST_HEADERS)
    response.raise_for_status()

    items = extract_candidate_items(response.text, url)
    print(f"[i] Found {len(items)} candidate item(s) on {url}")
    return items


def send_item(item):
    post_id = item["id"]
    google_form_links = get_google_form_links(item)

    if TARGET_PHONES and all(is_already_sent(post_id, phone) for phone in TARGET_PHONES):
        print(f"[-] Already sent to all configured recipients: {post_id}")
        return

    title = item.get("title", "").strip()
    summary = item.get("summary", "").strip()
    url = item.get("url", "").strip()
    image_url = item.get("image_url", "").strip()

    message_parts = [f"Website update: {title or 'Untitled'}"]
    if summary:
        message_parts.append(summary[:700])
    if url:
        message_parts.append(f"Link: {url}")
    if google_form_links:
        message_parts.append(f"Apply form: {google_form_links[0]}")

    message_text = "\n\n".join(message_parts)

    local_img = None
    if image_url:
        local_img = download_image(image_url, post_id)

    for phone in TARGET_PHONES:
        if is_already_sent(post_id, phone):
            print(f"[-] Already sent to {phone}: {post_id}")
            continue

        sent = False
        if os.getenv("TWILIO_ACCOUNT_SID"):
            print(f"[*] Sending website item via Twilio to {phone}...")
            sent = send_via_twilio(phone, message_text, image_url or None)
        elif os.getenv("ULTRAMSG_INSTANCE_ID"):
            print(f"[*] Sending website item via UltraMsg to {phone}...")
            sent = send_via_ultramsg(phone, message_text, image_url or None)
            if not sent and image_url:
                print(f"[i] Retrying website item without image for {phone}...")
                sent = send_via_ultramsg(phone, message_text, None)
        else:
            print("[i] No WhatsApp API credentials configured in .env. Running Simulation Mode.")
            print(f"[DEMO ONLY] Recipient: {phone}")
            print(f"[DEMO ONLY] Image: {local_img or image_url or 'No image'}")
            print(f"[DEMO ONLY] Message:\n{message_text}")
            sent = True

        if sent:
            mark_as_sent(post_id, phone)
            print(f"[+] Sent and recorded website item for {phone}: {post_id}")


def run_website_scraper():
    init_db()

    if not TARGET_PHONES:
        print("[!] TARGET_PHONE or TARGET_PHONES is missing. Cannot send WhatsApp alerts.")
        return

    if not WEBSITE_TARGET_URLS:
        print("[!] WEBSITE_TARGET_URLS is empty. Add website/news links in .env first.")
        return

    print(f"[*] Website keywords: {WEBSITE_KEYWORDS}")
    print(f"[*] Sending to: {', '.join(TARGET_PHONES)}")

    matched_items = []
    for url in WEBSITE_TARGET_URLS:
        try:
            items = scrape_website(url)
        except Exception as exc:
            print(f"[-] Failed to scrape {url}: {exc}")
            continue

        for item in items:
            if item_matches_keywords(item):
                matched_items.append(item)

    if not matched_items:
        print("[!] No keyword-matching website items found. Falling back to latest items.")
        for url in WEBSITE_TARGET_URLS:
            try:
                items = scrape_website(url)
            except Exception as exc:
                print(f"[-] Failed fallback scrape for {url}: {exc}")
                continue
            matched_items.extend(items[:WEBSITE_MAX_ITEMS])

    unique_items = []
    seen_ids = set()
    for item in matched_items:
        if item["id"] in seen_ids:
            continue
        seen_ids.add(item["id"])
        unique_items.append(item)

    print(f"[+] Matched {len(unique_items)} website item(s).")

    for item in unique_items[:WEBSITE_MAX_ITEMS]:
        print(
            f"[i] Processing: {item.get('title', 'Untitled')} "
            f"({item.get('url') or item.get('source_url')})"
        )
        send_item(item)


if __name__ == "__main__":
    run_website_scraper()
