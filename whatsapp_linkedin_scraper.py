import asyncio
import io
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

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

if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout = io.TextIOWrapper(
        sys.stdout.buffer, encoding="utf-8", errors="replace", write_through=True
    )

SESSION_FILE = Path("linkedin_session.json")
TARGET_PHONES = get_target_phone_numbers()
KEYWORDS = [
    keyword.strip().lower()
    for keyword in os.getenv("TARGET_KEYWORDS", "register").split(",")
    if keyword.strip()
]
LINKEDIN_MAX_ITEMS_PER_URL = int(os.getenv("LINKEDIN_MAX_ITEMS_PER_URL", "2"))
LINKEDIN_EMAIL = os.getenv("LINKEDIN_EMAIL", "")
LINKEDIN_PASSWORD = os.getenv("LINKEDIN_PASSWORD", "")

LINKEDIN_TARGET_URLS = [
    url.strip()
    for url in os.getenv("LINKEDIN_TARGET_URLS", "").split(",")
    if url.strip()
]

if not LINKEDIN_TARGET_URLS:
    fallback_url = os.getenv(
        "SCRAPE_TARGET_URL",
        "https://www.linkedin.com/company/infed/posts/?feedView=all",
    ).strip()
    if fallback_url:
        LINKEDIN_TARGET_URLS = [fallback_url]


def make_posts_url(url):
    cleaned = url.strip().rstrip("/")
    if "/posts" in cleaned:
        return cleaned if "feedView=all" in cleaned else f"{cleaned}?feedView=all"
    return f"{cleaned}/posts/?feedView=all"


def slug_from_url(url):
    parsed = urlparse(url)
    slug = parsed.path.strip("/").split("/")[-1] if parsed.path else "linkedin"
    return re.sub(r"[^a-zA-Z0-9_-]", "_", slug) or "linkedin"


async def login_to_linkedin(page):
    print("[*] Detecting LinkedIn login state...")

    if (
        "signup" in page.url
        or await page.query_selector("text=Join LinkedIn")
        or await page.query_selector("text=Already on LinkedIn?")
    ):
        print("[!] Hit LinkedIn sign-up wall. Redirecting to login page...")
        try:
            await page.goto("https://www.linkedin.com/login")
            await page.wait_for_timeout(3000)
        except Exception as exc:
            print(f"[-] Redirect to login page failed: {exc}")

    if (
        "login" in page.url
        or "signin" in page.url
        or await page.query_selector("input#username")
        or await page.query_selector("input[name='session_key']")
    ):
        print("[!] LinkedIn login required.")

        if LINKEDIN_EMAIL and LINKEDIN_PASSWORD:
            print("[*] Attempting automated LinkedIn login...")
            try:
                username_field = await page.query_selector(
                    "input#username, input[name='session_key']"
                )
                password_field = await page.query_selector(
                    "input#password, input[name='session_password']"
                )
                if username_field and password_field:
                    await username_field.fill(LINKEDIN_EMAIL)
                    await password_field.fill(LINKEDIN_PASSWORD)
                    submit_btn = await page.query_selector(
                        "button[type='submit'], button.btn__primary--large"
                    )
                    if submit_btn:
                        await submit_btn.click()
                        await page.wait_for_timeout(5000)

                if "login" not in page.url and "signin" not in page.url:
                    print("[+] Automated LinkedIn login succeeded.")
                    return True

                await page.screenshot(path="login_failed.png")
                print(
                    "[-] Automated LinkedIn login failed. "
                    "Saved screenshot to login_failed.png"
                )
            except Exception as exc:
                await page.screenshot(path="login_failed.png")
                print(f"[-] Automated LinkedIn login error: {exc}")

        print("\n" + "=" * 70)
        print(" LinkedIn manual login required.")
        print(" A visible browser window will open if needed.")
        print(" Please complete login there and the session will be saved.")
        print("=" * 70 + "\n")
        return False

    return True


async def get_post_age_in_days(card):
    subtext_selectors = [
        "span.update-components-actor__subtext",
        "span.feed-shared-actor__sub-text",
        "span.feed-shared-actor__meta",
        "time",
        ".update-components-actor__subtext-item",
    ]

    for selector in subtext_selectors:
        elements = await card.query_selector_all(selector)
        for element in elements:
            text = (await element.inner_text()).replace("•", "").strip().lower()
            if not text:
                continue

            match = re.search(
                r"(\d+)\s*(s|m|h|d|w|mo|yr|second|minute|hour|day|week|month|year)s?\b",
                text,
            )
            if match:
                value = int(match.group(1))
                unit = match.group(2)
                if unit in ("s", "second", "m", "minute", "h", "hour"):
                    return 0
                if unit in ("d", "day"):
                    return value
                if unit in ("w", "week"):
                    return value * 7
                if unit in ("mo", "month"):
                    return value * 30
                if unit in ("yr", "year"):
                    return value * 365

            if "yesterday" in text:
                return 1
            if "just now" in text or text == "now":
                return 0

    return None


async def wait_for_manual_login(page, target_url):
    print("[*] Waiting for manual LinkedIn login to complete...")
    for _ in range(180):
        await page.wait_for_timeout(1000)
        if "linkedin.com" in page.url and not (
            await page.query_selector("input#username")
        ):
            try:
                await page.goto(target_url, wait_until="domcontentloaded", timeout=45000)
                await page.wait_for_timeout(5000)
                return True
            except Exception:
                continue
    return False


async def ensure_logged_in(page, browser_factory, context_args, target_url):
    logged_in = await login_to_linkedin(page)
    if logged_in:
        return page, True

    print("[*] Re-launching LinkedIn session in visible browser mode...")
    browser, context, page = await browser_factory(headless=False, context_args=context_args)
    await page.goto(target_url, wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(5000)

    logged_in = await login_to_linkedin(page)
    if logged_in:
        return page, True

    logged_in = await wait_for_manual_login(page, target_url)
    if logged_in:
        print(f"[+] Manual LinkedIn login completed for {target_url}")
        return page, True

    return page, False


async def find_post_cards(page):
    post_selectors = [
        "div.feed-shared-update-v2",
        "div.org-update",
        ".org-updates-activity-card",
        "article",
    ]

    for selector in post_selectors:
        cards = await page.query_selector_all(selector)
        if cards:
            print(f"[+] Found {len(cards)} LinkedIn posts using selector '{selector}'")
            return cards

    cards = await page.query_selector_all("[data-urn]")
    print(f"[i] Fallback LinkedIn selector found {len(cards)} elements")
    return cards


async def extract_post(card, index, source_label):
    age_days = await get_post_age_in_days(card)
    if age_days is not None and age_days > 2:
        print(f"Post {index + 1}: skipped, too old ({age_days} days).")
        return None

    text = (await card.inner_text()).strip()
    if not text:
        return None

    text_lower = text.lower()
    urn = await card.get_attribute("data-urn")
    if not urn:
        urn = f"{source_label}_{abs(hash(text[:150]))}"

    image_url = ""
    img_selectors = [
        "div.update-components-image__container img",
        "div.feed-shared-image__container img",
        "img.update-components-image__image",
    ]
    for selector in img_selectors:
        img_el = await card.query_selector(selector)
        if img_el:
            src = await img_el.get_attribute("src")
            if src and src.startswith("http"):
                image_url = src
                break

    if not image_url:
        all_imgs = await card.query_selector_all("img")
        for img in all_imgs:
            src = await img.get_attribute("src")
            alt = (await img.get_attribute("alt")) or ""
            if not src or not src.startswith("http"):
                continue
            if any(skip in alt.lower() for skip in ("avatar", "logo", "member")):
                continue
            image_url = src
            break

    links = []
    link_elements = await card.query_selector_all("a[href]")
    for link_el in link_elements:
        href = await link_el.get_attribute("href")
        if href and href.startswith("http") and "linkedin.com" not in href and href not in links:
            links.append(href)

    has_keyword = any(keyword in text_lower for keyword in KEYWORDS)
    age_label = f"{age_days} days ago" if age_days is not None else "unknown age"
    print(
        f"Post {index + 1}: age={age_label} keyword={has_keyword} "
        f"image={'yes' if image_url else 'no'}"
    )

    return {
        "index": index + 1,
        "id": urn,
        "description": text,
        "image_url": image_url,
        "links": links,
        "has_keyword": has_keyword,
        "age_days": age_days,
    }


def send_post(post, source_url):
    post_id = post["id"]
    description = post["description"]
    image_url = post["image_url"]
    links = post.get("links", [])

    if TARGET_PHONES and all(is_already_sent(post_id, phone) for phone in TARGET_PHONES):
        print(f"[-] LinkedIn post already sent to all configured recipients: {post_id}")
        return

    local_img = None
    if image_url:
        local_img = download_image(image_url, post_id)

    message_text = f"LinkedIn update from {source_url}\n\n{description}"
    if links:
        message_text += "\n\nLinks:\n" + "\n".join(links)

    for phone in TARGET_PHONES:
        if is_already_sent(post_id, phone):
            print(f"[-] LinkedIn post already sent to {phone}: {post_id}")
            continue

        sent = False
        if os.getenv("TWILIO_ACCOUNT_SID"):
            print(f"[*] Sending LinkedIn item via Twilio to {phone}...")
            sent = send_via_twilio(phone, message_text, image_url or None)
        elif os.getenv("ULTRAMSG_INSTANCE_ID"):
            print(f"[*] Sending LinkedIn item via UltraMsg to {phone}...")
            sent = send_via_ultramsg(phone, message_text, image_url or None)
        else:
            print("[i] No WhatsApp API credentials configured. Running simulation mode.")
            print(f"[DEMO ONLY] Recipient: {phone}")
            print(f"[DEMO ONLY] Image: {local_img or image_url or 'No image'}")
            print(f"[DEMO ONLY] Message:\n{message_text}")
            sent = True

        if sent:
            mark_as_sent(post_id, phone)
            print(f"[+] Sent and recorded LinkedIn post for {phone}: {post_id}")


async def scrape_target(page, target_url):
    posts_url = make_posts_url(target_url)
    source_label = slug_from_url(target_url)
    screenshot_path = f"linkedin_{source_label}_page.png"

    print(f"\n[*] Scraping LinkedIn target: {posts_url}")
    await page.goto(posts_url, wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(5000)
    await page.screenshot(path=screenshot_path)
    print(f"[i] Saved LinkedIn screenshot to {screenshot_path}")

    cards = await find_post_cards(page)
    collected_posts = []
    for index, card in enumerate(cards):
        post = await extract_post(card, index, source_label)
        if post:
            collected_posts.append(post)

    keyword_posts = [post for post in collected_posts if post["has_keyword"]]
    chosen_posts = keyword_posts[:LINKEDIN_MAX_ITEMS_PER_URL]
    if not chosen_posts:
        chosen_posts = collected_posts[:LINKEDIN_MAX_ITEMS_PER_URL]

    print(
        f"[i] {len(collected_posts)} recent LinkedIn posts found, "
        f"{len(keyword_posts)} matching keyword(s), "
        f"sending up to {len(chosen_posts)} for this target."
    )

    for post in chosen_posts:
        send_post(post, posts_url)


async def run_linkedin_scraper():
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("[!] Playwright is not installed. Run: pip install playwright")
        return

    init_db()

    if not TARGET_PHONES:
        print("[!] TARGET_PHONE or TARGET_PHONES is missing. Cannot send WhatsApp alerts.")
        return

    if not LINKEDIN_TARGET_URLS:
        print("[!] No LinkedIn target URLs configured.")
        return

    print(f"[*] LinkedIn targets: {len(LINKEDIN_TARGET_URLS)}")
    print(f"[*] LinkedIn keywords: {KEYWORDS}")
    print(f"[*] Sending to: {', '.join(TARGET_PHONES)}")

    async with async_playwright() as p:
        browser = None
        context = None

        async def browser_factory(headless, context_args):
            nonlocal browser, context
            if browser:
                await browser.close()
            browser = await p.chromium.launch(headless=headless)
            context = await browser.new_context(**context_args)
            return browser, context, await context.new_page()

        session_exists = SESSION_FILE.exists()
        headless_mode = bool(LINKEDIN_EMAIL) or session_exists
        if not session_exists and not LINKEDIN_EMAIL:
            headless_mode = False

        context_args = {
            "user_agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            ),
            "viewport": {"width": 1280, "height": 800},
        }
        if session_exists:
            context_args["storage_state"] = str(SESSION_FILE)
            print(f"[+] Loading LinkedIn session from {SESSION_FILE}")

        try:
            browser, context, page = await browser_factory(headless_mode, context_args)
            first_url = make_posts_url(LINKEDIN_TARGET_URLS[0])
            await page.goto(first_url, wait_until="domcontentloaded", timeout=45000)
            await page.wait_for_timeout(5000)
            page, logged_in = await ensure_logged_in(
                page, browser_factory, context_args, first_url
            )
            if not logged_in:
                print("[-] Could not complete LinkedIn login. Aborting LinkedIn scraper.")
                return

            try:
                await context.storage_state(path=str(SESSION_FILE))
                print(f"[+] Saved LinkedIn session to {SESSION_FILE}")
            except Exception:
                pass

            for target_url in LINKEDIN_TARGET_URLS:
                try:
                    await scrape_target(page, target_url)
                except Exception as exc:
                    print(f"[-] Failed to scrape LinkedIn target {target_url}: {exc}")

        finally:
            if context:
                try:
                    await context.storage_state(path=str(SESSION_FILE))
                except Exception:
                    pass
            if browser:
                await browser.close()


async def scrape_page_and_send():
    await run_linkedin_scraper()


if __name__ == "__main__":
    asyncio.run(run_linkedin_scraper())
