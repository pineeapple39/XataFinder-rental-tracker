import asyncio, re
from playwright.async_api import async_playwright

TARGET = "https://www.daft.ie/property-for-rent/ireland"

async def refresh():
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=False,   # temporarily visible so you can see if it loads
            args=["--no-sandbox", "--disable-dev-shm-usage"]
        )
        ctx = await browser.new_context(
            user_agent="Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36"
        )
        page = await ctx.new_page()
        print("Opening Daft — watch for a browser window...")
        try:
            await page.goto(TARGET, wait_until="domcontentloaded", timeout=60000)
        except Exception as e:
            print(f"Navigation warning (continuing anyway): {e}")

        print("Waiting for Cloudflare to settle...")
        await page.wait_for_timeout(6000)

        cookies = await ctx.cookies()
        cf = next((c["value"] for c in cookies if c["name"] == "cf_clearance"), None)

        if not cf:
            print("cf_clearance not found. Dumping all cookie names for debug:")
            for c in cookies:
                print(f"  {c['name']}")
        else:
            env_path = ".env"
            text = open(env_path).read()
            if "DAFT_CF_CLEARANCE=" in text:
                text = re.sub(r"DAFT_CF_CLEARANCE=.*", f"DAFT_CF_CLEARANCE={cf}", text)
            else:
                text += f"\nDAFT_CF_CLEARANCE={cf}"
            open(env_path, "w").write(text)
            print(f"✓ Updated cf_clearance: {cf[:40]}...")

        await browser.close()

asyncio.run(refresh())
