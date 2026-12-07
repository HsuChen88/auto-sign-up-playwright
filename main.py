import asyncio
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from playwright.async_api import async_playwright

from notifier import Level, notify

# ========= 可調整參數 =========
TARGET_URL = "https://cis.ncu.edu.tw/HumanSys/student/stdSignIn"
USER_DATA_DIR = "./user_data"  # 瀏覽器資料夾（持久化）
TAIPEI_TZ = ZoneInfo("Asia/Taipei")
SECONDS_PER_HOUR = 60 * 60
SIGN_OUT_JITTER_SECONDS = 30 * 60
PORTAL_LOGIN_PREFIX = "https://portal.ncu.edu.tw/login"
PORTAL_TIMEOUT_PREFIX = "https://portal.ncu.edu.tw/timeout"
PORTAL_OAUTH_PREFIX = "https://portal.ncu.edu.tw/oauth"
# 需要人工登入時：每幾秒檢查一次、多久重複提醒、最多等多久
MANUAL_POLL_SECONDS = 5
MANUAL_RENOTIFY_SECONDS = 10 * 60
MANUAL_WAIT_TIMEOUT_SECONDS = 2 * 60 * 60
# 簽到頁若有多個計畫，用以下關鍵字定位要簽到的那一列（需同時包含所有關鍵字）
SIGN_IN_PLAN_KEYWORDS = (
    "職涯",
    "勞僱型-工讀生",
)


@dataclass(frozen=True)
class WorkPeriod:
    year: int
    month: int
    start_day: int
    end_day: int
    goal: str
    hours: int

    @property
    def start_date(self) -> date:
        return date(self.year, self.month, self.start_day)

    @property
    def end_date(self) -> date:
        return date(self.year, self.month, self.end_day)

    @property
    def seconds(self) -> int:
        return self.hours * SECONDS_PER_HOUR

    @property
    def label(self) -> str:
        return f"{self.start_date:%Y-%m-%d} ~ {self.end_date:%Y-%m-%d}"

    def includes(self, day: date) -> bool:
        return self.start_date <= day <= self.end_date

    def iter_dates(self):
        current = self.start_date
        while current <= self.end_date:
            yield current
            current += timedelta(days=1)


class WorkSchedule:
    def __init__(self, periods):
        self.periods = tuple(periods)
        self._validate()

    def find(self, day: date) -> WorkPeriod | None:
        return next((period for period in self.periods if period.includes(day)), None)

    def _validate(self):
        occupied_dates = {}
        for period in self.periods:
            if period.start_date > period.end_date:
                raise ValueError(f"工作期間起訖日期錯誤：{period.label}")
            if not period.goal.strip():
                raise ValueError(f"工作期間缺少工作目標：{period.label}")
            if not isinstance(period.hours, int) or period.hours <= 0:
                raise ValueError(f"每日工作時數需為正整數：{period.label}")

            for work_date in period.iter_dates():
                if work_date in occupied_dates:
                    previous = occupied_dates[work_date]
                    raise ValueError(
                        f"工作期間日期重疊：{work_date.isoformat()} "
                        f"同時存在於 {previous.label} 與 {period.label}"
                    )
                occupied_dates[work_date] = period


def work_period(year, month, start_day, end_day, goal, hours=8) -> WorkPeriod:
    return WorkPeriod(
        year=year,
        month=month,
        start_day=start_day,
        end_day=end_day,
        goal=goal,
        hours=hours,
    )


# 每個工作期間都有自己的工作目標與每日時數；同一期間內每日時數相同。
WORK_SCHEDULE = WorkSchedule([
    # 2026 年
    work_period(2026, 4, 6, 10, "閱讀既有程式碼與文件，釐清主要模組功能", hours=8),
    work_period(2026, 5, 4, 8, "實做徵才網雙語化，持續開發與測試，修正回報問題", hours=8),
    work_period(2026, 6, 8, 12, "為秋季國際生活動擴充功能、修復bug", hours=8),
    work_period(2026, 7, 6, 10, "部署架構、備份流程優化，建立統一管理介面", hours=8),
    work_period(2026, 8, 19, 21, "支援秋季國際生活動、協助解決問題", hours=8),
    work_period(2026, 8, 24, 28, "重構 Docker 部署、更新依賴套件", hours=8),
    work_period(2026, 9, 7, 11, "重構 Docker 部署、更新依賴套件", hours=8),
    work_period(2026, 9, 14, 17, "例行檢查並提升系統安全性", hours=5),
    work_period(2026, 10, 5, 9, "規劃多環境系統管理", hours=8),
    work_period(2026, 10, 12, 15, "支援春季活動報名", hours=5),
    work_period(2026, 11, 2, 6, "例行檢查並提升系統安全性", hours=8),
    work_period(2026, 11, 9, 12, "例行檢查並提升系統安全性", hours=5),
    work_period(2026, 12, 7, 11, "規劃新校園徵才網", hours=8),
    work_period(2026, 12, 14, 17, "校園徵才網管理功能新增", hours=5),
    work_period(2026, 12, 28, 29, "校園徵才網自動化驗證", hours=8),
    work_period(2026, 12, 30, 30, "討論、修正校園徵才網功能", hours=7),

    # 2027 年工作期間可接續新增在這裡。
])
# ========= 模擬人類延遲 =========
async def human_delay(min_ms=500, max_ms=3000):
    delay = random.uniform(min_ms, max_ms) / 1000
    await asyncio.sleep(delay)

# ========= 等待人工處理 =========
async def wait_for_manual_action(page, reason: str, is_resolved):
    """通知使用者並輪詢等待其在瀏覽器視窗處理完；逾時則丟出例外。"""
    notify("🙋 需要你操作", reason, Level.URGENT)
    try:
        await page.bring_to_front()
    except Exception:
        pass

    waited = 0
    while waited < MANUAL_WAIT_TIMEOUT_SECONDS:
        if is_resolved():
            print("✅ 偵測到已處理完成，自動繼續")
            return
        await asyncio.sleep(MANUAL_POLL_SECONDS)
        waited += MANUAL_POLL_SECONDS
        if waited % MANUAL_RENOTIFY_SECONDS == 0:
            notify("⏳ 仍在等你操作", f"{reason}（已等待 {waited // 60} 分鐘）", Level.URGENT)

    raise TimeoutError(f"等待人工處理逾時（{MANUAL_WAIT_TIMEOUT_SECONDS // 60} 分鐘）：{reason}")


# ======== 確認已進入人事管理系統 =========
async def ensure_in_target_url(page):
    while page.url != TARGET_URL:
        await human_delay(1000, 2000)
        print(f"🔀 目前頁面不是目標頁，切換至 {TARGET_URL}")
        await page.goto(TARGET_URL)
        await human_delay(3000, 5000)

        if page.url.startswith(PORTAL_LOGIN_PREFIX):
            print("🔐 偵測到 Portal 登入頁，嘗試登入中...")
            await handle_log_in(page)
            continue
        if page.url.startswith(PORTAL_TIMEOUT_PREFIX):
            print("⌛ 偵測到 Portal timeout 頁面，嘗試處理中...")
            await handle_timeout_page(page)
            continue
        if page.url.startswith(PORTAL_OAUTH_PREFIX):
            print("🔐 偵測到 OAuth 跳轉頁，嘗試處理中...")
            await handle_oauth_page(page)
            continue


    # 確認進入到簽到頁面
    if page.url == TARGET_URL:
        print("➡️ 已進入人事系統頁面")
        await human_delay()

        await click_plan_sign_in_link(page)
        print("➡️ 已進入簽到頁面")
        await human_delay()
    else:
        raise Exception("應該要在簽到頁面，但目前頁面 TARGET_URL 是：" + page.url)


async def click_plan_sign_in_link(page):
    # 頁面上可能有多個計畫，各自有一個「新增簽到」，先鎖定目標計畫所在的列
    rows = page.locator("#table1 tr").filter(has=page.get_by_role("link", name="新增簽到"))
    await rows.first.wait_for()
    for keyword in SIGN_IN_PLAN_KEYWORDS:
        rows = rows.filter(has_text=keyword)

    row_count = await rows.count()
    if row_count != 1:
        raise Exception(f"找到 {row_count} 個符合 {SIGN_IN_PLAN_KEYWORDS} 的計畫列，預期剛好 1 個")

    await rows.get_by_role("link", name="新增簽到").click()


async def handle_log_in(page):
    # 嘗試偵測是否有記住帳號資訊的隱藏欄位
    remembered_username = page.locator('input[type="hidden"][name="username"]')
    remembered_account = page.locator('input[type="hidden"][name="remember-as"]')
    has_remembered_username = await remembered_username.count() > 0
    has_remembered_account = await remembered_account.count() > 0

    if has_remembered_username and has_remembered_account:
        print("🔑 偵測到已記住帳號資訊，嘗試按下「登入 Portal」")
        await page.wait_for_selector("role=button[name='登入 Portal']")
        await page.get_by_role("button", name="登入 Portal").click()            
        await human_delay(3000, 5000)

    # 如果沒有記住帳號資訊，或按下登入後仍在登入頁，則提示使用者手動登入
    if page.url.startswith(PORTAL_LOGIN_PREFIX):
        print("🔍 仍停留在登入頁（尚無有效登入 session），需要手動登入")
        await wait_for_manual_action(
            page,
            "尚未登入 / 登入逾時，請在已開啟的瀏覽器視窗完成登入",
            is_resolved=lambda: not page.url.startswith(PORTAL_LOGIN_PREFIX),
        )
        await human_delay(3000, 5000)


async def handle_timeout_page(page):
    back_to_system_btn = page.get_by_role("button", name="回到系統")
    back_to_system_btn_exists = await back_to_system_btn.count() > 0
    if back_to_system_btn_exists:
        await human_delay()
        print("🖱️ 嘗試按下「回到系統」")
        await back_to_system_btn.click()
        await human_delay(3000, 5000)
    else:
        print("⚠️ 找不到「回到系統」按鈕，改為導向目標頁面")
        await page.goto(TARGET_URL)
        await human_delay(3000, 5000)


async def handle_oauth_page(page):
    go_btn = page.get_by_role("button", name="前往")
    go_btn_exists = await go_btn.count() > 0
    if go_btn_exists:
        print("🖱️ 嘗試按下「前往」")
        await human_delay()
        await go_btn.first.click()
        await human_delay(3000, 5000)
    else:
        print("⚠️ 找不到「前往」按鈕，需要手動處理")
        await wait_for_manual_action(
            page,
            "OAuth 跳轉頁找不到「前往」按鈕，請在瀏覽器視窗手動處理",
            is_resolved=lambda: not page.url.startswith(PORTAL_OAUTH_PREFIX),
        )


# ========= 簽到 / 簽退流程 =========
async def sign_in(page, work_period) -> datetime:
    """簽到並回傳預計簽退時間。"""
    await ensure_in_target_url(page)
    await human_delay()

    await page.wait_for_selector("role=button[name='更新時間']")
    await page.get_by_role("button", name="更新時間").click()
    print(f"🕐 更新時間：{datetime.now(TAIPEI_TZ).strftime('%H:%M:%S')}")
    await human_delay()
    
    await page.wait_for_selector("role=button[name='簽到']")
    await page.get_by_role("button", name="簽到").click()
    sign_in_time = datetime.now(TAIPEI_TZ)
    await human_delay()

    wait_seconds = work_period.seconds + random.randint(0, SIGN_OUT_JITTER_SECONDS)
    sign_out_time = sign_in_time + timedelta(seconds=wait_seconds)
    notify(
        "✅ 簽到完成",
        f"簽到 {sign_in_time:%H:%M:%S}，預計簽退 {sign_out_time:%H:%M:%S}（間隔 {wait_seconds / 3600:.2f} 小時）",
    )
    return sign_out_time


async def sign_out(page, work_message: str):
    await ensure_in_target_url(page)
    await human_delay()
    
    await page.wait_for_selector("#AttendWork")
    await page.locator("#AttendWork").click()
    await human_delay()
    
    await page.locator("#AttendWork").fill(work_message)
    print(f"📝 工作內容：{work_message}")
    await human_delay()

    await page.wait_for_selector("role=button[name='更新時間']")
    await page.get_by_role("button", name="更新時間").click()
    print(f"🕐 更新時間：{datetime.now(TAIPEI_TZ).strftime('%H:%M:%S')}")
    await human_delay()
    
    await page.wait_for_selector("role=button[name='簽退']")
    await page.get_by_role("button", name="簽退").click()
    notify("✅ 簽退完成", f"簽退 {datetime.now(TAIPEI_TZ):%H:%M:%S}，工作內容：{work_message}")
    await human_delay(3000, 5000)


async def run_automation(page, work_period):
    sign_out_time = await sign_in(page, work_period)

    wait_seconds = max(0, (sign_out_time - datetime.now(TAIPEI_TZ)).total_seconds())
    await asyncio.sleep(wait_seconds)

    await sign_out(page, work_period.goal)


# ========= 主流程 =========
async def main():
    now = datetime.now(TAIPEI_TZ)
    today = now.date()
    work_period = WORK_SCHEDULE.find(today)
    if work_period is None:
        print(f"🔕 今日日期 {today.isoformat()} 不在上班日期中，略過所有自動流程。")
        return

    print(f"📅 今日是 {today.isoformat()} 上班日，開始準備自動流程。")
    print(f"🗓️ 工作期間：{work_period.label}")
    print(f"⏳ 今日工作時數：{work_period.hours} 小時")
    print(f"📝 工作日誌內容：{work_period.goal}")


    # 0:00–8:00 之間：等到 8:00 再執行；8:00–23:59 之間：直接開始執行
    start_time = now.replace(hour=8, minute=0, second=0, microsecond=0)
    if now < start_time:
        wait_seconds = (start_time - now).total_seconds()
        print(f"⏰ 目前時間：{now.strftime('%H:%M:%S')}，將於 {start_time.strftime('%m/%d %H:%M:%S')} 開始執行（等待 {wait_seconds/3600:.1f} 小時）")
        await asyncio.sleep(wait_seconds)
    else:
        print(f"⏰ 目前時間：{now.strftime('%H:%M:%S')}，已過 8:00，直接開始執行")
    

    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(
            USER_DATA_DIR,
            headless=False,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--start-maximized"
            ],
            viewport={"width": 1280, "height": 800},
            locale="zh-TW",
            timezone_id="Asia/Taipei",
        )

        page = context.pages[0] if context.pages else await context.new_page()

        # 避免 webdriver 被檢測
        await page.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', {
                get: () => undefined
            });
        """)

        notify(
            "🚀 自動簽到開始",
            f"{today.isoformat()}｜工作 {work_period.hours} 小時｜{work_period.goal}",
        )

        try:
            await run_automation(page, work_period)
            notify("🎉 今日流程全部完成", "簽到與簽退皆已完成")
        except Exception as e:
            notify("❌ 自動簽到失敗", f"{type(e).__name__}: {e}", Level.URGENT)

        
        # input("按下 Enter 鍵結束程式...")

if __name__ == "__main__":
    asyncio.run(main())
