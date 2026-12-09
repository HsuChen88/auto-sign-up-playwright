"""手動登入 Portal，更新 user_data 的 session。

用法（需在看得到螢幕的環境，例如桌面終端機；SSH 請用 X forwarding 或 DISPLAY=:0）：
    uv run python try-login.py
登入成功（離開登入頁）後會自動寫入標記檔並關閉瀏覽器，cron 啟動的主程式會偵測到並自動重試。
注意：若主程式正在使用同一個 profile，Chromium 會因 profile 鎖定而無法開啟；
主程式在需要登入時會先關閉自己的瀏覽器，所以收到通知後再執行即可。
"""
import asyncio
from datetime import datetime

from playwright.async_api import async_playwright

from main import LOGIN_DONE_FILE, PORTAL_LOGIN_PREFIX, USER_DATA_DIR

LOGIN_TIMEOUT_SECONDS = 15 * 60


async def main():
    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(
            USER_DATA_DIR,
            headless=False,
            args=["--disable-blink-features=AutomationControlled", "--start-maximized"],
            viewport={"width": 1280, "height": 800},
            locale="zh-TW",
            timezone_id="Asia/Taipei",
        )
        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto("https://portal.ncu.edu.tw/login")
        await page.wait_for_load_state("networkidle")
        if not page.url.startswith(PORTAL_LOGIN_PREFIX):
            print("✅ 已是登入狀態")
        else:
            print("請在瀏覽器中完成登入（成功後會自動偵測）...")
            await page.wait_for_url(
                lambda url: not url.startswith(PORTAL_LOGIN_PREFIX),
                timeout=LOGIN_TIMEOUT_SECONDS * 1000,
            )
            await asyncio.sleep(3)  # 讓 cookie 寫入 profile

        LOGIN_DONE_FILE.write_text(datetime.now().isoformat())
        print("✅ 登入完成，已通知主程式；關閉瀏覽器")
        await context.close()


if __name__ == "__main__":
    asyncio.run(main())
