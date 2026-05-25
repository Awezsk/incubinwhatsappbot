# incubinwhatsappbot

## Scrapers

- `whatsapp_linkedin_scraper.py`: Scrapes LinkedIn company posts and forwards matches to WhatsApp.
- `website_news_scraper.py`: Scrapes website news/blog/post pages, looks for Google Form links on each post page, and forwards matching items to WhatsApp.
- `run_all_scrapers.py`: Runs the LinkedIn scraper first and the website scraper right after it.
- `run_bot.cmd`: Runs the combined scraper and appends output to `logs/scheduled_run.log`.
- `register_bot_schedule.ps1`: Registers a Windows scheduled task that runs the bot every 4 hours.

## WhatsApp recipients

Use either:

```env
TARGET_PHONE=+911234567890
```

or multiple numbers:

```env
TARGET_PHONES=+911234567890,+919876543210
```

If both are present, `TARGET_PHONES` is used.

## Website scraper setup

Add website URLs in `.env`:

```env
WEBSITE_TARGET_URLS=https://example.com/news,https://example.com/blog
WEBSITE_KEYWORDS=register,apply,admission,news,program
WEBSITE_ALLOWED_PATH_KEYWORDS=news,post,posts,blog,article,articles,update,updates,event,announcement
WEBSITE_MAX_ITEMS=5
```

When a matched website post contains a Google Form link such as `docs.google.com/forms/...` or `forms.gle/...`, that apply link is added to the WhatsApp message automatically.

Run:

```bash
python website_news_scraper.py
```

To run both scrapers in one pass:

```bash
python run_all_scrapers.py
```

If you use the website scraper, install Beautiful Soup first:

```bash
pip install beautifulsoup4
```

## Run 6 times per day

On Windows, this project can be scheduled every 4 hours, which gives 6 runs in 24 hours:

```powershell
powershell -ExecutionPolicy Bypass -File .\register_bot_schedule.ps1
```

That creates a scheduled task named `IncubeIn WhatsApp Bot`.

## GitHub Actions automation

This repo now includes [scraper-automation.yml](/C:/Users/awez7/OneDrive/Desktop/incubein/.github/workflows/scraper-automation.yml), which runs every 4 hours and can also be started manually from the Actions tab.

Add these GitHub repository secrets before enabling it:

- `TARGET_PHONE` or `TARGET_PHONES`
- `LINKEDIN_TARGET_URLS`
- `TARGET_KEYWORDS`
- `WEBSITE_TARGET_URLS`
- `WEBSITE_KEYWORDS`
- `WEBSITE_ALLOWED_PATH_KEYWORDS`
- `WEBSITE_MAX_ITEMS`
- `LINKEDIN_EMAIL`
- `LINKEDIN_PASSWORD`
- `ULTRAMSG_INSTANCE_ID` and `ULTRAMSG_TOKEN`, or the Twilio secrets

Notes:

- GitHub Actions cron uses UTC time, so `0 */4 * * *` runs every 4 hours in UTC.
- LinkedIn automation in GitHub Actions may still fail if LinkedIn asks for captcha, MFA, or a manual verification challenge.
- The combined runner now continues to the website scraper even if the LinkedIn scraper fails.
