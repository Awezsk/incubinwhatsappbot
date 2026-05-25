import asyncio

from website_news_scraper import run_website_scraper
from whatsapp_linkedin_scraper import run_linkedin_scraper


async def run_all():
    print("[*] Starting combined scraper run...")
    try:
        await run_linkedin_scraper()
        print("[*] LinkedIn scraping completed.")
    except Exception as exc:
        print(f"[-] LinkedIn scraping failed: {exc}")

    try:
        run_website_scraper()
        print("[*] Website scraping completed.")
    except Exception as exc:
        print(f"[-] Website scraping failed: {exc}")


if __name__ == "__main__":
    asyncio.run(run_all())
