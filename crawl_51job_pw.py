#!/usr/bin/env python3
"""
51job Playwright 自动化爬虫
思路：用浏览器环境自动获取所有动态参数，直接从 Network 响应中拦截数据

用法：
    python3 crawl_51job_pw.py search "AI产品经理" 040000        # 单次搜索（第1页）
    python3 crawl_51job_pw.py search "AI产品经理" 040000 5     # 搜索并翻页5页
    python3 crawl_51job_pw.py search "AI产品经理" 040000 0     # 搜索并翻完所有页（直到无数据）
    python3 crawl_51job_pw.py industry                          # 获取行业
    python3 crawl_51job_pw.py function                         # 获取职业
    python3 crawl_51job_pw.py activity 040000                  # 获取活动

Cookie登录方式：
    1. 浏览器登录 https://www.51job.com
    2. 打开开发者工具（F12）→ Application → Cookies → 51job.com
    3. 复制所有cookie，格式如下：
       [{"name":"key1","value":"val1","domain":".51job.com"}, ...]
    4. 保存到 cookies.json 或 ~/.hermes/.env 中的 COOKIE_JSON
    5. 运行爬虫时会自动注入Cookie
"""

import json
import time
import re
import sys
import os
import argparse
import secrets
import urllib.parse
from pathlib import Path
from typing import Optional, List, Dict, Any

import playwright
from playwright.sync_api import sync_playwright, Page, BrowserContext


# ==================== 配置 ====================
# ==================== 配置 ====================
BASE_DIR = Path(__file__).parent / "output"
BASE_DIR.mkdir(exist_ok=True)

SEARCH_KEYWORD = "ai产品经理"
SEARCH_AREA = "040000"   # 默认地区码（深圳）；可用 dd_area_translation.json 查询城市对应 code
DEFAULT_PAGE_SIZE = 20   # 实际每页固定20条（JS硬编码，不受URL控制）
DEFAULT_MAX_PAGES = 0     # 0=不翻页，>0=翻固定页数，0=翻完所有（最多200页保护）

COOKIE_FILE = Path(__file__).parent / "cookies.txt"
AREA_DICT_PATH = Path(__file__).parent / "dd_area_translation.json"

# 地区名 → 地区码 索引（懒加载，模块级缓存）
_AREA_INDEX: Optional[Dict[str, str]] = None


# ==================== Cookie加载 ====================
def normalize_cookie_same_site(cookie: Dict) -> Dict:
    """规范化Cookie的sameSite字段"""
    if 'sameSite' in cookie:
        val = cookie['sameSite']
        # 转为首字母大写
        if isinstance(val, str):
            cookie['sameSite'] = val.capitalize()
            # 特殊处理 None
            if val.lower() == 'none':
                cookie['sameSite'] = 'None'
    return cookie


def parse_cookie_string(cookie_str: str) -> List[Dict]:
    """将原始cookie字符串解析为Cookie数组

    格式: name=value; name=value; ...
    注意：cookie value 中可能含有 URL 编码的分号 %3B，
    必须按 "; "（分号+空格）分割，而非单个 ";"，避免误切。
    """
    if not cookie_str or not cookie_str.strip():
        return []

    cookies = []
    # 按 "; " 分割（cookie 之间用分号+空格分隔）
    for part in cookie_str.split('; '):
        part = part.strip()
        if not part or '=' not in part:
            continue
        # 只取第一个=进行分割，value中可能包含=（如base64编码的值）
        idx = part.index('=')
        name = part[:idx].strip()
        value = part[idx+1:].strip()
        if name:
            cookies.append({
                "name": name,
                "value": value,
                "domain": ".51job.com",
                "path": "/",
                "secure": True,
                "httpOnly": False,
                "sameSite": "Lax"
            })
    return cookies


# 匹配 sensorsdata2015jssdkcross 这个神策 cookie，用于取账号 ID
_SENSORS_COOKIE_RE = re.compile(r'(?:^|;\s*)sensorsdata2015jssdkcross=([^;]+)')


def extract_account_id(cookie_str: str) -> Optional[str]:
    """从原始 cookie 字符串中提取 51job 账号 ID。

    来源：sensorsdata2015jssdkcross（神策 SDK cookie）。
    - 优先取 distinct_id
    - 备选 history_login_id.value（即 $identity_login_id）
    """
    if not cookie_str:
        return None
    m = _SENSORS_COOKIE_RE.search(cookie_str)
    if not m:
        return None
    raw_value = urllib.parse.unquote(m.group(1))
    try:
        data = json.loads(raw_value)
    except (json.JSONDecodeError, ValueError):
        return None
    if data.get("distinct_id"):
        return str(data["distinct_id"])
    history = data.get("history_login_id")
    if isinstance(history, dict) and history.get("value"):
        return str(history["value"])
    return None


def load_cookies() -> Optional[List[Dict]]:
    """从 cookies.txt（或环境变量）加载 Cookie

    支持两种格式：
    1. JSON 数组格式（浏览器开发者工具导出）：[{"name":"guid","value":"xxx","domain":".51job.com"}, ...]
    2. 原始 cookie 字符串格式：name=value; name=value; ...
    """
    content = None

    # 1. 先尝试从 cookies.txt 加载
    if COOKIE_FILE.exists():
        try:
            content = COOKIE_FILE.read_text(encoding='utf-8').strip()
            if not content:
                raise ValueError("文件为空")
        except Exception as e:
            print(f"  [Cookie] 文件读取失败: {e}")
            content = None

    # 2. 尝试从环境变量加载（优先级更高，覆盖文件）
    cookie_json = os.environ.get("COOKIE_JSON", "")
    if cookie_json:
        content = cookie_json.strip()

    if not content:
        print("  [Cookie] 未找到Cookie，将以游客身份访问")
        return None

    # 先尝试 JSON 数组格式（浏览器导出格式）
    try:
        raw = json.loads(content)
        if isinstance(raw, list):
            cookies = [normalize_cookie_same_site(c) for c in raw]
            print(f"  [Cookie] JSON格式加载成功 ({len(cookies)} 个)")
            return cookies if cookies else None
    except (json.JSONDecodeError, ValueError):
        pass  # 不是 JSON，尝试原始字符串格式

    # 回退到原始 cookie 字符串格式
    try:
        cookies = parse_cookie_string(content)
        cookies = [normalize_cookie_same_site(c) for c in cookies]
        print(f"  [Cookie] 原始字符串格式解析出 {len(cookies)} 个")
        if not cookies:
            print(f"  [Cookie] 原始内容前200字符: {content[:200]!r}")
        else:
            # Debug: 打印每个 cookie 的 name + value 前50字符
            for c in cookies:
                print(f"    {c['name']} = {c['value'][:60]!r}{'...' if len(c['value']) > 60 else ''}")
        return cookies if cookies else None
    except Exception as e:
        print(f"  [Cookie] 原始字符串解析失败: {e}")

    print("  [Cookie] 无法解析Cookie格式，将以游客身份访问")
    return None


# ==================== 工具函数 ====================

def _resolve_account_id() -> str:
    """从 cookies.txt 提取账号 ID；提取不到则降级用 '0'。"""
    try:
        if COOKIE_FILE.exists():
            content = COOKIE_FILE.read_text(encoding='utf-8').strip()
            aid = extract_account_id(content)
            if aid:
                return aid
    except Exception as e:
        print(f"  [AccountID] 读取失败: {e}")
    return "0"


def make_property(user_type: str = "老用户", is_login: str = "是") -> str:
    accountid = _resolve_account_id()
    data = {
        "partner": "",
        "webId": 2,
        "fromdomain": "51job_web",
        "frompageUrl": "https://we.51job.com/",
        "pageUrl": "https://we.51job.com/",
        "identityType": "职场人",
        "userType": user_type,
        "isLogin": is_login,
        "accountid": accountid,
    }
    return urllib.parse.quote(json.dumps(data, ensure_ascii=False))


def save_json(data, filename: str) -> Path:
    path = BASE_DIR / filename
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"  [保存] {path}")
    return path


def safe_int(val, default=0):
    try:
        return int(val)
    except Exception:
        return default


# ==================== 地区码查询 ====================

def _load_area_index() -> Dict[str, str]:
    """懒加载地区名→code 索引（只收 codeType 1=省/直辖市、2=市；不要 3=区县）。"""
    global _AREA_INDEX
    if _AREA_INDEX is not None:
        return _AREA_INDEX
    if not AREA_DICT_PATH.exists():
        raise FileNotFoundError(
            f"地区字典不存在: {AREA_DICT_PATH}（请先下载 dd_area_translation.json）"
        )
    items = json.loads(AREA_DICT_PATH.read_text(encoding="utf-8"))
    idx: Dict[str, str] = {}
    for it in items:
        if it.get("codeType") not in ("1", "2"):
            continue
        name = it.get("value", "").strip()
        code = it.get("code", "").strip()
        if name and code:
            idx[name] = code
    _AREA_INDEX = idx
    return idx


def area_lookup(name: str) -> Optional[str]:
    """按城市名查 51job 地区码。

    - 精确匹配优先
    - 兼容常见后缀："上海市"→"上海"、"广东省"→"广东"、"自治区"同上
    - 找不到返回 None
    """
    if not name:
        return None
    name = name.strip()
    idx = _load_area_index()
    if name in idx:
        return idx[name]
    for suffix in ("市", "省", "自治区"):
        if name.endswith(suffix):
            short = name[: -len(suffix)]
            if short in idx:
                return idx[short]
    return None


# ==================== 任务：行业列表 ====================

def task_industry(ctx: BrowserContext, cookies: list = []):
    """通过搜索页自然触发的 vapi 接口拦截 industry 数据。
    
    该接口的 sign/path 是动态生成的（基于 property + 时间戳 + usertoken），
    直接调用硬编码的 URL 会返回 "签名不正确"。这里先访问搜索页，
    让页面 JS 自动请求 industry 字典，再拦截响应。
    """
    print("\n[任务] 获取行业列表...")

    page = ctx.new_page()
    intercepted = [None]
    captured_url = [None]

    def on_response(resp):
        if ("vapi.51job.com/resource.php" in resp.url
                and "dd_name=d_industry" in resp.url):
            try:
                intercepted[0] = resp.json()
                captured_url[0] = resp.url
            except Exception:
                pass

    page.on("response", on_response)

    # 导航到搜索页，让页面 JS 自动请求 industry 字典
    search_url = (
        f"https://we.51job.com/pc/search"
        f"?keyword={urllib.parse.quote(SEARCH_KEYWORD)}"
        f"&searchType=2&jobArea={SEARCH_AREA}&sortType=0&pageNum=1"
    )
    page.goto(search_url, wait_until="domcontentloaded", timeout=60_000)
    # 等待 industry 请求触发
    start = time.time()
    while intercepted[0] is None and (time.time() - start) < 15:
        page.wait_for_timeout(500)

    page.close()

    if intercepted[0]:
        data = intercepted[0]
        status = data.get("status")
        # 成功状态: 0 或 1（与 activity 一致）
        if status in ("0", "1"):
            save_json(data, "industry_list.json")
        else:
            print(f"  [API错误] status={status} message={data.get('message')}")
            save_json(data, "industry_list.json")  # 仍保存供排查
    else:
        print("  [未拦截到数据] 搜索页未触发 industry 接口，请检查页面结构")


# ==================== 任务：职业类型 ====================

def task_function(ctx: BrowserContext, cookies: list = []):
    print("\n[任务] 获取职业类型...")

    page = ctx.new_page()
    intercepted = [None]

    def on_response(resp):
        if "dd_funtype_standard.json" in resp.url:
            try:
                intercepted[0] = resp.json()
                print(f"  [拦截成功] function")
            except Exception:
                pass

    page.on("response", on_response)

    ts = int(time.time() * 1000)
    page.goto(
        f"https://fecdn.51jobcdn.com/fe/mc/dict/dd_funtype_standard.json?t={ts}",
        wait_until="networkidle",
        timeout=20_000,
    )

    if intercepted[0]:
        save_json(intercepted[0], "function_list.json")
    else:
        print("  [未拦截到数据]")

    page.close()


# ==================== 任务：搜索职位（多页翻页） ====================

def task_job_search(
    ctx: BrowserContext,
    cookies: list,
    keyword: str = SEARCH_KEYWORD,
    area: str = SEARCH_AREA,
    max_pages: int = DEFAULT_MAX_PAGES,
    page_size: int = DEFAULT_PAGE_SIZE,
):
    """
    通过 Playwright 打开 51job 搜索页，从 JS 环境获取动态参数，
    直接调用 API 获取数据，自动翻页直到无数据或达到限制。
    
    翻页接口: https://we.51job.com/api/job/search-pc
    """
    print(f"\n[任务] 搜索职位: {keyword} (area={area})")
    print(f"  [配置] max_pages={max_pages} ('0'=翻完所有), page_size={page_size}")

    all_jobs: List[Dict] = []
    page_num = 1
    total_count = 0
    has_more = True

    # 复用同一个 page，保持 JS 环境 session 一致
    page = ctx.new_page()

    # 第一次加载：用 wait_for_response 直接获取 API 响应（不依赖 decode__1048）
    intercepted_response: List[Optional[dict]] = [None]
    api_response_url: List[Optional[str]] = [None]

    init_url = (
        f"https://we.51job.com/pc/search"
        f"?keyword={urllib.parse.quote(keyword)}"
        f"&searchType=2&jobArea={area}&sortType=0&pageNum=1"
    )
    print(f"  [初始化] 导航到搜索页获取数据...")

    resp_data = None

    def on_init_response(resp):
        nonlocal resp_data
        if resp_data is None and "api/job/search-pc" in resp.url:
            try:
                resp_data = resp.json()
            except Exception:
                pass

    page.on("response", on_init_response)

    try:
        page.goto(init_url, wait_until="networkidle", timeout=20000)
    except Exception as e:
        print(f"  [错误] 初始化失败: {e}")
        page.remove_listener("response", on_init_response)
        page.close()
        return []

    page.remove_listener("response", on_init_response)

    if resp_data is None:
        print(f"  [错误] 未捕获到 API 响应")
        page.close()
        return []

    resultbody = resp_data.get("resultbody", {})
    job_body = resultbody.get("job", {})
    items = job_body.get("items", []) if isinstance(job_body, dict) else []
    total_count = safe_int(job_body.get("totalCount", 0)) if isinstance(job_body, dict) else 0
    print(f"  [第 1 页] 总计 {total_count} 条，获取 {len(items)} 条")
    all_jobs.extend(items)

    # account_id 从 51job cookie 的 cuid 中提取
    account_id = "81125828"
    # api_params 从 API 响应中暂时留空（翻页时每次从响应 URL 提取）
    api_params = {
        "accountId": account_id,
        "source": "1",
        "pageCode": "souemap",
        "scene": "7",
    }

    page_num = 2

    # 翻页：通过 page.evaluate 调用 API（JS 上下文可直接指定 pageNum）
    while has_more:
        print(f"\n  --- 第 {page_num} 页 ---")

        def call_api(pn: int) -> dict:
            ts = int(time.time())
            url = (
                f"https://we.51job.com/api/job/search-pc"
                f"?api_key=51job&timestamp={ts}"
                f"&keyword={urllib.parse.quote(keyword)}"
                f"&searchType=2&function=&industry="
                f"&jobArea={area}&jobArea2=&landmark=&metro="
                f"&salaryLow=0&salaryHigh=9&pageNum={pn}"
                f"&source=1&pageCode=souemap&scene=1"
                f"&accountId={account_id}"
            )
            return page.evaluate(
                "async (url) => { const r = await fetch(url, {'credentials':'include'}); return r.json(); }",
                url,
            )

        try:
            resp_data = call_api(page_num)
        except Exception as e:
            print(f"  [第 {page_num} 页] API 调用失败: {e}")
            has_more = False
            break

        # 解析响应数据
        resultbody = resp_data.get("resultbody", {})
        job_data = resultbody.get("job", {})

        total_count = 0
        if isinstance(job_data, dict):
            items: List[Dict] = job_data.get("items", [])
            total_count = safe_int(job_data.get("totalCount", 0))
            if page_num == 2:
                print(f"  [第 {page_num} 页] 总计 {total_count} 条")
        else:
            items = []
            print(f"  [第 {page_num} 页] job 结构异常: {type(job_data)}")

        if not items:
            print(f"  [第 {page_num} 页] 无数据，翻页结束")
            has_more = False
            break

        all_jobs.extend(items)
        print(f"  [第 {page_num} 页] 获取 {len(items)} 条，累计 {len(all_jobs)} 条")

        # --- 翻页终止判断 ---
        if max_pages > 0 and page_num >= max_pages:
            print(f"  已达最大页数限制 ({max_pages})，停止")
            has_more = False
            break

        if len(items) < page_size:
            print(f"  当前页条数 ({len(items)}) < pageSize ({page_size})，已到最后一页")
            has_more = False
            break

        # 用 totalCount 限制最大页数（避免 decode__1048 失效时无限翻页）
        if total_count > 0:
            max_pages_from_api = (total_count + page_size - 1) // page_size
            if page_num >= max_pages_from_api:
                print(f"  API 报 {total_count} 条，共 {max_pages_from_api} 页，已达上限，停止")
                has_more = False
                break

        # 200页保护上限（safety limit）
        if page_num >= 200:
            print(f"  已达200页保护上限，停止")
            has_more = False
            break

        page_num += 1
        time.sleep(1.5)

    page.close()

    if all_jobs:
        safe_name = re.sub(r"[^\w]", "_", keyword)[:30]
        save_json(all_jobs, f"jobs_{safe_name}_{area}_{len(all_jobs)}条.json")
        print(f"\n  [完成] 共抓取 {len(all_jobs)} 条职位")
    else:
        print("\n  [空] 未抓到任何职位数据")

    return all_jobs


# ==================== 任务：活动列表 ====================

def task_activity(ctx: BrowserContext, cookies: list = [], area: str = SEARCH_AREA, keyword: str = "ai产品经理"):
    print(f"\n[任务] 获取活动列表 (area={area})...")

    page = ctx.new_page()
    intercepted = [None]

    def on_response(resp):
        if "zone-king-kong-module-list" in resp.url:
            try:
                if resp.ok:
                    data = resp.json()
                    status = data.get("status")
                    if status in ("0", "1"):
                        intercepted[0] = data
                        print(f"  [拦截成功] activity (status={status})")
                    else:
                        print(f"  [API错误] status={status} message={data.get('message')}")
                else:
                    print(f"  [响应异常] status={resp.status}")
            except Exception as e:
                print(f"  [解析失败] {e}")

    page.on("response", on_response)

    # 关键：必须先导航到搜索页，让 JS 环境生成动态 sign，再由 JS 发起 activity 请求
    search_url = (
        f"https://we.51job.com/pc/search"
        f"?keyword={urllib.parse.quote(keyword)}&searchType=2&jobArea={area}&sortType=0&pageNum=1"
    )
    print(f"  导航到搜索页: {search_url[:70]}...")
    page.goto(search_url, wait_until="networkidle", timeout=30_000)
    page.wait_for_timeout(5000)

    if intercepted[0]:
        # 提取每个活动的 jumpUrl + 名称
        activities = []
        resultbody = intercepted[0].get("resultbody", [])
        if isinstance(resultbody, list):
            for item in resultbody:
                activities.append({
                    "name": item.get("title", item.get("name", "")),
                    "jumpUrl": item.get("jumpUrl", item.get("url", "")),
                    "id": item.get("id", ""),
                })
        elif isinstance(resultbody, dict):
            items = resultbody.get("items", resultbody.get("list", []))
            for item in items:
                activities.append({
                    "name": item.get("title", item.get("name", "")),
                    "jumpUrl": item.get("jumpUrl", item.get("url", "")),
                    "id": item.get("id", ""),
                })

        if activities:
            save_json(activities, f"activity_jumpurls_{area}.json")
            print(f"  [保存] {len(activities)} 个活动已保存到 activity_jumpurls_{area}.json")
            for a in activities:
                print(f"    - {a['name']}: {a['jumpUrl']}")
        else:
            print("  [警告] resultbody 结构未知，请截图响应内容")
            save_json(intercepted[0], f"activity_raw_{area}.json")
    else:
        print("  [未拦截到数据] 页面可能未触发金刚区接口，请确认当前 search 页面结构")

    page.close()


# ==================== 浏览器初始化 ====================

def make_browser_context(p: playwright.sync_api.Playwright) -> tuple:
    """创建 BrowserContext 并完成 51job 登录认证

    方式：
    1. 优先从 cookies.txt 注入 cookie
    2. 若 cookie 中缺少关键字段（accountId / user-token），改为手动登录
    3. 手动登录：访问 https://login.51job.com，填写账密，自动完成登录

    返回 (ctx, login_method, cookies) 元组。cookies 是 load_cookies() 返回的原始列表。
    """
    browser = p.chromium.launch(
        headless=True,
        args=[
            "--disable-blink-features=AutomationControlled",
            "--no-sandbox",
            "--disable-setuid-sandbox",
        ],
    )
    ctx = browser.new_context(
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        locale="zh-CN",
        extra_http_headers={"accept-language": "zh-CN,zh;q=0.9"},
    )

    # 尝试加载并注入Cookie
    cookies = load_cookies()
    login_method = "cookie"
    if cookies:
        try:
            ctx.add_cookies(cookies)
            print(f"  [Cookie] Cookie注入成功 ({len(cookies)} 个)")
            print(f"  [Cookie] names: {[c['name'] for c in cookies]}")
        except Exception as e:
            print(f"  [Cookie] Cookie注入失败: {e}")
            cookies = None

    # 检查 cookie 是否包含登录态（accountId 和 user-token）
    if cookies:
        has_account = any(c["name"] == "51job" and "cuid%3D" in c["value"] for c in cookies)
        has_user_token = any(c["name"] in ("51job", "sensor") for c in cookies)
        if has_account and has_user_token:
            print(f"  [登录] 使用 cookies.txt 中的 Cookie 登录")
            return ctx, login_method, cookies
        else:
            print(f"  [登录] Cookie 不完整，尝试手动登录...")

    # 手动登录
    login_method = "manual"
    print(f"  [登录] 正在打开 51job 登录页面...")
    page = ctx.new_page()

    # 访问登录页
    page.goto("https://login.51job.com", wait_until="domcontentloaded", timeout=30_000)
    page.wait_for_timeout(3000)

    # 查找用户名/密码输入框
    try:
        # 尝试多种选择器
        username_selectors = [
            "input[name='loginname']",
            "input[id='loginname']",
            "input[placeholder*='手机/邮箱/用户名']",
            "#loginname",
            ".i-text[data-role='username']",
        ]
        password_selectors = [
            "input[name='password']",
            "input[id='password']",
            "input[type='password']",
            "#password",
            ".i-text[data-role='password']",
        ]

        username_el = None
        for sel in username_selectors:
            try:
                username_el = page.wait_for_selector(sel, timeout=3000)
                if username_el:
                    break
            except Exception:
                continue

        if not username_el:
            print(f"  [登录] 未找到用户名输入框，请检查登录页结构")
            page.screenshot(path=str(BASE_DIR / "login_debug.png"))
            page.close()
            return ctx, login_method, cookies

        # 读取账号密码
        import json as _json
        config_path = Path(__file__).parent / "config.json"
        if config_path.exists():
            config = _json.loads(config_path.read_text(encoding="utf-8"))
            username = config.get("51job_username", "")
            password = config.get("51job_password", "")
        else:
            username = ""
            password = ""
            print(f"  [登录] 未找到 config.json 中的 51job 账密配置，请添加")

        if not username or not password:
            print(f"  [登录] 缺少账密，跳过手动登录")
            page.close()
            return ctx, login_method, cookies

        password_el = None
        for sel in password_selectors:
            try:
                password_el = page.wait_for_selector(sel, timeout=3000)
                if password_el:
                    break
            except Exception:
                continue

        if not password_el:
            print(f"  [登录] 未找到密码输入框，请检查登录页结构")
            page.screenshot(path=str(BASE_DIR / "login_debug.png"))
            page.close()
            return ctx, login_method, cookies

        # 填写账密并提交
        username_el.fill(username)
        page.wait_for_timeout(500)
        password_el.fill(password)
        page.wait_for_timeout(500)

        # 点击登录按钮
        login_btn_selectors = [
            "button[data-role='login-btn']",
            "#login_btn",
            ".i-btn[data-role='login']",
            "button:has-text('登录')",
        ]
        login_btn = None
        for sel in login_btn_selectors:
            try:
                login_btn = page.wait_for_selector(sel, timeout=3000)
                if login_btn:
                    break
            except Exception:
                continue

        if login_btn:
            login_btn.click()
            page.wait_for_timeout(5000)
            print(f"  [登录] 登录表单已提交")
        else:
            print(f"  [登录] 未找到登录按钮，尝试回车提交")
            password_el.press("Enter")
            page.wait_for_timeout(5000)

        # 验证登录成功
        current_url = page.url
        if "login" not in current_url.lower():
            print(f"  [登录] 登录成功，当前URL: {current_url}")
        else:
            print(f"  [登录] 可能未跳转，URL: {current_url}")
            page.screenshot(path=str(BASE_DIR / "login_result.png"))

    except Exception as e:
        print(f"  [登录] 手动登录过程出错: {e}")
        try:
            page.screenshot(path=str(BASE_DIR / "login_error.png"))
        except Exception:
            pass

    page.close()
    return ctx, login_method, cookies
    
    return ctx


# ==================== 主逻辑 ====================

def run(task_fn, *args):
    with sync_playwright() as p:
        result = make_browser_context(p)
        if isinstance(result, tuple):
            ctx, login_method, cookies = result
        else:
            ctx = result
            login_method = "unknown"
            cookies = []
        result = task_fn(ctx, cookies, *args)
        ctx.close()
        return result


def _resolve_area(args_area: Optional[str], args_area_name: Optional[str]) -> str:
    """从 CLI 参数拿到地区码：--area-name 优先，其次位置参数，默认 SEARCH_AREA。"""
    if args_area_name:
        code = area_lookup(args_area_name)
        if not code:
            raise SystemExit(
                f"  [错误] 未找到城市: {args_area_name!r}（请检查拼写或直接用地区码）"
            )
        print(f"  [地区] '{args_area_name}' → {code}")
        return code
    return args_area or SEARCH_AREA


def main():
    parser = argparse.ArgumentParser(
        prog="crawl_51job_pw",
        description="51job Playwright 自动化爬虫",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  python3 crawl_51job_pw.py search 'AI产品经理' 040000                  # 用地区码\n"
            "  python3 crawl_51job_pw.py search 'AI产品经理' --area-name 上海        # 按城市名\n"
            "  python3 crawl_51job_pw.py search 'AI产品经理' 040000 --max-pages 5    # 翻 5 页\n"
            "  python3 crawl_51job_pw.py search 'AI产品经理' --area-name 上海 --all  # 翻完所有页\n"
            "  python3 crawl_51job_pw.py industry\n"
            "  python3 crawl_51job_pw.py function\n"
            "  python3 crawl_51job_pw.py activity --area-name 上海\n"
        ),
    )
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    # search
    p_s = sub.add_parser("search", help="搜索职位并翻页")
    p_s.add_argument("keyword", nargs="?", default=SEARCH_KEYWORD, help="搜索关键词")
    p_s.add_argument("area", nargs="?", default=None, help="地区码（如 040000）")
    p_s.add_argument("--area-name", default=None, help="按城市名查地区码（如 '上海'）")
    p_s.add_argument("--max-pages", type=int, default=None, help="最大页数（0=翻完所有）")
    p_s.add_argument("--page-size", type=int, default=None, help="每页条数")
    p_s.add_argument(
        "--all", action="store_true",
        help="快捷开关：max_pages=0（翻完所有页）",
    )

    # industry / function
    sub.add_parser("industry", help="获取行业列表")
    sub.add_parser("function", help="获取职业类型")

    # activity
    p_a = sub.add_parser("activity", help="获取活动列表（金刚区）")
    p_a.add_argument("area", nargs="?", default=None, help="地区码")
    p_a.add_argument("--area-name", default=None, help="按城市名查地区码")

    args = parser.parse_args()

    if args.cmd == "search":
        if args.area and args.area_name:
            raise SystemExit("  [错误] 位置参数 area 与 --area-name 互斥，请二选一")
        area = _resolve_area(args.area, args.area_name)
        if args.all:
            max_pages = 0
        else:
            max_pages = args.max_pages if args.max_pages is not None else DEFAULT_MAX_PAGES
        page_size = args.page_size if args.page_size is not None else DEFAULT_PAGE_SIZE
        run(task_job_search, args.keyword, area, max_pages, page_size)
    elif args.cmd == "industry":
        run(task_industry)
    elif args.cmd == "function":
        run(task_function)
    elif args.cmd == "activity":
        area = _resolve_area(args.area, args.area_name)
        run(task_activity, area)


if __name__ == "__main__":
    main()