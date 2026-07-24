"""
Playwright滑块验证服务

基于Playwright实现滑块验证，支持反检测和轨迹学习
复刻原始 utils/xianyu_slider_stealth.py 的核心逻辑
"""
from __future__ import annotations

import os
import random
import re
import time
import json
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen

from loguru import logger

from common.services.captcha.concurrency import concurrency_manager, account_browser_lock_manager
from common.services.captcha.cookie_evidence import changed_x5sec_cookies, is_verification_url
from common.services.captcha.strategy_stats import strategy_stats
from common.services.captcha.browser_features import get_random_browser_features, get_stealth_script
from common.services.captcha.trajectory import TrajectoryGenerator
from common.services.captcha.slider_elements import SliderElementFinder
from common.services.captcha.verification_checker import VerificationChecker
from common.services.captcha.history_manager import HistoryManager
from common.utils.browser_utils import ensure_playwright_browser_path, get_chromium_executable_path, is_frozen
from common.utils.goofish_browser_identity import chrome_major
from common.utils.xianyu_utils import trans_cookies

try:
    from playwright.sync_api import sync_playwright, Page, Browser, BrowserContext, ElementHandle
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False
    Page = Any
    Browser = Any
    BrowserContext = Any
    ElementHandle = Any
    logger.warning("Playwright 未安装")


# url_provider 回调可返回的特殊哨兵值：表示"重新请求时 token 已可用、风控已解除，
# 根本不需要滑块验证"。run()/编排层据此提前结束，避免无谓地导航到失效链接或启动兜底引擎。
CAPTCHA_NOT_REQUIRED = "__CAPTCHA_NOT_REQUIRED__"

# 返回值哨兵：表示"验证链接已过期（页面显示'抱歉，页面访问出现了问题'），且本端无法
# 自助重取新链接"。作为 run()/solve() 返回元组中 cookies 位置的特殊值，由编排层识别后
# 以 engine='url_expired' 上报，最终让远程调用方据此刷新 URL 后重试。
URL_EXPIRED = "__URL_EXPIRED__"

DEFAULT_EXTERNAL_CDP_ENDPOINT = "http://host.docker.internal:9333"
DEFAULT_EXTERNAL_CDP_HOST_HEADER = "127.0.0.1:9333"


def _discover_external_cdp_websocket(
    endpoint: Optional[str] = None,
    host_header: Optional[str] = None,
) -> Tuple[str, str]:
    """Discover the persistent WSL Chrome websocket without exposing it in UI.

    Chrome's remote-debugging HTTP server rejects Docker's
    ``host.docker.internal`` Host header.  The browser is intentionally bound
    to WSL loopback, so the container reaches it through the Docker host alias
    while presenting the loopback Host header expected by Chrome.
    """
    endpoint = (
        endpoint
        or os.environ.get("CAPTCHA_EXTERNAL_CDP_ENDPOINT")
        or DEFAULT_EXTERNAL_CDP_ENDPOINT
    ).strip().rstrip("/")
    host_header = (
        host_header
        or os.environ.get("CAPTCHA_EXTERNAL_CDP_HOST_HEADER")
        or DEFAULT_EXTERNAL_CDP_HOST_HEADER
    ).strip()
    parsed_endpoint = urlsplit(endpoint)
    if parsed_endpoint.scheme not in {"http", "https"} or not parsed_endpoint.netloc:
        raise ValueError("外部 WSL Chrome CDP 地址无效")
    if any(char in host_header for char in "\r\n"):
        raise ValueError("外部 WSL Chrome Host header 无效")

    request = Request(
        f"{endpoint}/json/version",
        headers={"Host": host_header},
    )
    with urlopen(request, timeout=5) as response:
        metadata = json.loads(response.read().decode("utf-8"))
    websocket_url = str(metadata.get("webSocketDebuggerUrl") or "").strip()
    parsed_ws = urlsplit(websocket_url)
    if parsed_ws.scheme not in {"ws", "wss"} or not parsed_ws.path:
        raise RuntimeError("WSL Chrome 未返回可用的 CDP websocket")

    transport_scheme = "wss" if parsed_endpoint.scheme == "https" else "ws"
    rewritten = urlunsplit(
        (
            transport_scheme,
            parsed_endpoint.netloc,
            parsed_ws.path,
            parsed_ws.query,
            parsed_ws.fragment,
        )
    )
    return rewritten, host_header


class PlaywrightSliderService:
    """Playwright滑块验证服务"""

    # 浏览器启动参数
    BROWSER_ARGS = [
        "--no-sandbox",
        "--disable-setuid-sandbox",
        "--disable-dev-shm-usage",
        "--no-first-run",
        "--no-zygote",
        "--disable-web-security",
        "--start-maximized",
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
        "--disable-blink-features=AutomationControlled",
        "--disable-extensions",
        "--disable-default-apps",
        "--disable-sync",
        "--disable-translate",
        "--hide-scrollbars",
        "--mute-audio",
        "--no-default-browser-check",
        "--disable-logging",
        "--disable-popup-blocking",
        "--disable-prompt-on-repost",
        "--disable-hang-monitor",
        "--disable-client-side-phishing-detection",
        "--disable-component-extensions-with-background-pages",
        "--disable-background-mode",
        "--disable-domain-reliability",
        "--disable-features=TranslateUI",
        "--disable-ipc-flooding-protection",
        "--disable-field-trial-config",
        "--disable-background-networking",
        "--disable-back-forward-cache",
        "--disable-breakpad",
        "--disable-component-update",
        "--force-color-profile=srgb",
        "--metrics-recording-only",
        "--password-store=basic",
        "--use-mock-keychain",
        "--no-service-autorun",
        "--export-tagged-pdf",
        "--disable-search-engine-choice-screen",
        "--unsafely-disable-devtools-self-xss-warnings",
        "--allow-pre-commit-input"
    ]

    def __init__(
        self,
        user_id: str = "default",
        enable_learning: bool = True,
        headless: bool = True,
        use_external_wsl_chrome: bool = False,
    ):
        """
        初始化滑块验证服务
        
        Args:
            user_id: 用户ID
            enable_learning: 是否启用轨迹学习
            headless: 是否无头模式
        """
        if not PLAYWRIGHT_AVAILABLE:
            raise ImportError("Playwright 未安装，请运行: pip install playwright && playwright install chromium")

        self.user_id = user_id
        self.enable_learning = enable_learning
        self.use_external_wsl_chrome = bool(use_external_wsl_chrome)
        # 外部 WSL Chrome 已由桌面会话以有头模式启动；只有项目自己启动
        # Chromium 时才受容器 BROWSER_HEADLESS 默认值约束。
        if (
            not self.use_external_wsl_chrome
            and not headless
            and os.environ.get("BROWSER_HEADLESS", "").lower() == "true"
        ):
            logger.info(f"【{user_id}】检测到BROWSER_HEADLESS=true，强制使用无头模式")
            headless = True
        self.headless = False if self.use_external_wsl_chrome else headless
        self._external_cdp_connected = False
        self._external_isolated_context = False

        self.pure_user_id = concurrency_manager._extract_pure_user_id(user_id)

        self.playwright = None
        self.browser: Optional[Browser] = None
        self.context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None
        self.cdp_session = None

        # 持久化用户数据目录（参照旧框架）
        self.user_data_dir = os.path.join(os.getcwd(), 'browser_data', f'user_{self.pure_user_id}')
        os.makedirs(self.user_data_dir, exist_ok=True)
        logger.debug(f"【{self.pure_user_id}】使用用户数据目录: {self.user_data_dir}")

        # 初始化子模块
        self.trajectory_generator = TrajectoryGenerator(user_id)
        self.history_manager = HistoryManager(user_id, enable_learning)

        # 等待并发槽位（阻塞直到有空闲槽位）
        logger.info(f"【{self.pure_user_id}】检查并发限制...")
        if not concurrency_manager.wait_for_slot(self.user_id):
            stats = concurrency_manager.get_stats()
            raise Exception(f"滑块验证等待槽位超时，当前活跃: {stats['active_count']}/{stats['max_concurrent']}")

        # 标记槽位已获取，用于close时释放
        self._slot_acquired = True
        self._account_lock_acquired = False

        # 获取账号级互斥锁（防止同账号并发占用同一 user_data_dir 导致 Chrome PROFILE_IN_USE）
        # 超时时间复用全局槽位的等待超时，避免长时间阻塞
        try:
            account_lock_timeout = float(getattr(concurrency_manager, 'wait_timeout', 120) or 120)
        except Exception:
            account_lock_timeout = 120.0
        logger.info(
            f"【{self.pure_user_id}】获取账号级浏览器互斥锁（超时 {account_lock_timeout:.0f} 秒）..."
        )
        if not account_browser_lock_manager.acquire(self.pure_user_id, timeout=account_lock_timeout):
            # 获取账号锁失败，释放已获取的全局槽位后抛出
            try:
                concurrency_manager.unregister_instance(self.user_id)
                self._slot_acquired = False
            except Exception:
                pass
            raise Exception(
                f"账号 {self.pure_user_id} 已被另一个浏览器实例占用，等待 {account_lock_timeout:.0f} 秒未释放"
            )
        self._account_lock_acquired = True
        logger.info(f"【{self.pure_user_id}】账号级浏览器互斥锁已获取")

    def _setup_browser_path(self):
        """设置浏览器路径环境变量，解决 exe 打包后找不到浏览器的问题"""
        if not is_frozen():
            return

        browser_dir = ensure_playwright_browser_path()
        if browser_dir:
            logger.info(f"【{self.pure_user_id}】设置浏览器路径: {browser_dir}")
            return

        logger.warning(f"【{self.pure_user_id}】未找到 Playwright 浏览器目录，请先安装浏览器")

    def _find_browser_executable(self) -> Optional[str]:
        """定位 Chromium 可执行文件路径。"""
        if not is_frozen():
            return None
        return get_chromium_executable_path()

    def _clean_singleton_lock_files(self) -> None:
        """清理 user_data_dir 中残留的 Chrome Singleton 锁文件。

        Chrome 启动时会在 user_data_dir 创建 SingletonLock / SingletonCookie / SingletonSocket
        三个锁（Windows 上同名为普通文件，Linux 上为符号链接）。如果上一次浏览器进程没有干净退出，
        这些文件会残留，导致下次 launch_persistent_context 立即以 exit code 21 (PROFILE_IN_USE) 失败。

        本方法仅在已持有账号级互斥锁（``self._account_lock_acquired == True``）的前提下被调用，
        因此可以安全地认为：当前 user_data_dir 不可能有别的合法 Chrome 实例正在使用，
        发现的任何 Singleton* 文件都是孤儿，删除即可。
        """
        try:
            if not getattr(self, 'user_data_dir', None) or not os.path.isdir(self.user_data_dir):
                return

            for fname in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
                fpath = os.path.join(self.user_data_dir, fname)
                # 同时处理普通文件和符号链接（os.path.exists 对已断的链接返回 False）
                exists = os.path.exists(fpath) or os.path.islink(fpath)
                if not exists:
                    continue
                try:
                    if os.path.islink(fpath):
                        os.unlink(fpath)
                    else:
                        os.remove(fpath)
                    logger.warning(
                        f"【{self.pure_user_id}】已清理残留 Chrome 锁文件: {fpath}"
                    )
                except Exception as inner_e:
                    logger.warning(
                        f"【{self.pure_user_id}】清理 {fname} 失败（可忽略）: "
                        f"{type(inner_e).__name__}"
                    )
        except Exception as e:
            logger.warning(f"【{self.pure_user_id}】清理 Singleton 锁文件时出错（可忽略）: {type(e).__name__}")

    def init_browser(
        self,
        add_stealth_script: bool = True,
        existing_cookies_str: str = "",
    ) -> Optional[Page]:
        """初始化浏览器 - 使用持久化上下文（参照旧框架）
        
        Args:
            add_stealth_script: 是否添加反检测脚本（密码登录时不需要）
        """
        try:
            logger.info(f"【{self.pure_user_id}】启动Playwright...")
            
            # 设置浏览器路径环境变量（解决 exe 打包后找不到浏览器的问题）
            self._setup_browser_path()
            
            # Windows/Linux兼容性处理
            import sys
            import asyncio
            
            # Windows特殊处理：Playwright需要ProactorEventLoop来支持子进程
            if sys.platform == 'win32':
                try:
                    # 使用 ProactorEventLoop（支持子进程）
                    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
                    logger.debug(f"【{self.pure_user_id}】已设置Windows ProactorEventLoop策略")
                except Exception as e:
                    logger.warning(f"【{self.pure_user_id}】设置事件循环策略失败: {type(e).__name__}")
            
            # 不要创建新的事件循环，让 Playwright 使用默认的
            # 创建新事件循环会导致线程切换问题
            
            self.playwright = sync_playwright().start()
            logger.info(f"【{self.pure_user_id}】Playwright启动成功")

            if self.use_external_wsl_chrome:
                websocket_url, host_header = _discover_external_cdp_websocket()
                logger.info(
                    f"【{self.pure_user_id}】连接可见 WSL Chrome（有头外部 CDP）"
                )
                self.browser = self.playwright.chromium.connect_over_cdp(
                    websocket_url,
                    headers={"Host": host_header},
                    timeout=10000,
                )
                # From this point cleanup must never close the persistent
                # context, even if creating the dedicated tab fails.
                self._external_cdp_connected = True
                self.context = self._prepare_external_browser_context(
                    existing_cookies_str
                )
                self.page = self.context.new_page()
                if not self.page:
                    raise RuntimeError("WSL Chrome 验证页面创建失败")
                logger.info(
                    f"【{self.pure_user_id}】WSL Chrome 验证窗口已创建；"
                    "保留浏览器原始 UA 与语言环境"
                )
                self.element_finder = SliderElementFinder(self.page, self.user_id)
                self.verification_checker = VerificationChecker(self.page, self.user_id)
                return self.page

            browser_features = get_random_browser_features()

            # 构建启动参数
            args = self.BROWSER_ARGS.copy()
            args.append(f"--window-size={browser_features['window_size']}")
            args.append(f"--lang={browser_features['lang']}")
            args.append(f"--accept-lang={browser_features['accept_lang']}")

            logger.info(f"【{self.pure_user_id}】启动浏览器，headless模式: {self.headless}")
            logger.info(f"【{self.pure_user_id}】使用用户数据目录: {self.user_data_dir}")
            
            # 使用持久化上下文（参照旧框架，保存登录状态）
            launch_kwargs = {
                'headless': self.headless,
                'args': args,
                'viewport': {'width': 1980, 'height': 1024},
                'user_agent': browser_features['user_agent'],
                'locale': 'zh-CN',
                'accept_downloads': True,
                'ignore_https_errors': True,
                'extra_http_headers': {
                    'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8'
                }
            }
            executable_path = self._find_browser_executable()
            if executable_path:
                launch_kwargs['executable_path'] = executable_path
                logger.info(f"【{self.pure_user_id}】使用 Chromium 可执行文件: {executable_path}")

            # 启动前清理可能残留的 Singleton 锁文件（已持有账号锁，清理是安全的）
            self._clean_singleton_lock_files()

            # 启动浏览器；如果首次因 PROFILE_IN_USE 等原因失败，再清理一次锁文件并重试一次
            # timeout 设为 30 秒，防止网络不通或 Chrome 启动卡住导致浏览器进程永远不关闭
            self.context = None
            launch_attempts = 2
            last_launch_error: Optional[Exception] = None
            for attempt in range(1, launch_attempts + 1):
                try:
                    self.context = self.playwright.chromium.launch_persistent_context(
                        self.user_data_dir,
                        timeout=30000,
                        **launch_kwargs
                    )
                    if attempt > 1:
                        logger.info(
                            f"【{self.pure_user_id}】第 {attempt} 次尝试启动浏览器成功"
                        )
                    break
                except Exception as launch_e:
                    last_launch_error = launch_e
                    logger.warning(
                        f"【{self.pure_user_id}】第 {attempt}/{launch_attempts} 次启动浏览器失败: "
                        f"{type(launch_e).__name__}"
                    )
                    # 仅在还有重试机会时才清理并继续
                    if attempt < launch_attempts:
                        logger.info(
                            f"【{self.pure_user_id}】尝试清理残留锁文件后重试启动..."
                        )
                        self._clean_singleton_lock_files()
                        # 短暂等待 Chrome 子进程彻底退出，避免文件被占用导致清理失败
                        time.sleep(1)

            if not self.context:
                # 重试仍失败，把最后一次错误抛出
                raise last_launch_error if last_launch_error else Exception("浏览器上下文创建失败")

            # 持久化上下文的browser属性
            self.browser = self.context.browser

            logger.info(f"【{self.pure_user_id}】浏览器上下文创建成功（持久化模式）")

            # 创建新页面
            logger.info(f"【{self.pure_user_id}】创建新页面...")
            self.page = self.context.new_page()

            if not self.page:
                raise Exception("页面创建失败")
            logger.info(f"【{self.pure_user_id}】页面创建成功（{'最大化窗口模式' if not self.headless else '无头模式'}）")

            # ``user_agent`` 只覆盖传统 UA。Chromium 仍可能在 UA-CH 中暴露
            # HeadlessChrome/真实二进制版本，形成请求头与页面脚本不一致。
            try:
                major = str(chrome_major())
                brands = [
                    {"brand": "Not;A=Brand", "version": "99"},
                    {"brand": "Google Chrome", "version": major},
                    {"brand": "Chromium", "version": major},
                ]
                full_version = f"{major}.0.0.0"
                self.cdp_session = self.context.new_cdp_session(self.page)
                self.cdp_session.send(
                    "Emulation.setUserAgentOverride",
                    {
                        "userAgent": browser_features["user_agent"],
                        "acceptLanguage": browser_features["accept_lang"],
                        "platform": "Win32",
                        "userAgentMetadata": {
                            "brands": brands,
                            "fullVersionList": [
                                {"brand": "Not;A=Brand", "version": "99.0.0.0"},
                                {"brand": "Google Chrome", "version": full_version},
                                {"brand": "Chromium", "version": full_version},
                            ],
                            "fullVersion": full_version,
                            "platform": "Windows",
                            "platformVersion": "10.0.0",
                            "architecture": "x86",
                            "model": "",
                            "mobile": False,
                            "bitness": "64",
                            "wow64": False,
                        },
                    },
                )
                logger.info(
                    f"【{self.pure_user_id}】浏览器 UA/UA-CH 已统一为 Chrome {major}"
                )
            except Exception as cdp_e:
                logger.warning(
                    f"【{self.pure_user_id}】统一 UA metadata 失败: {type(cdp_e).__name__}"
                )

            # 添加增强反检测脚本（密码登录时不需要，参照旧框架）
            if add_stealth_script:
                logger.info(f"【{self.pure_user_id}】添加反检测脚本...")
                self.page.add_init_script(get_stealth_script(browser_features))
            logger.info(f"【{self.pure_user_id}】浏览器初始化完成")

            # 初始化元素查找器和验证检查器
            self.element_finder = SliderElementFinder(self.page, self.user_id)
            self.verification_checker = VerificationChecker(self.page, self.user_id)

            return self.page

        except Exception as e:
            logger.error(f"【{self.pure_user_id}】初始化浏览器失败: {type(e).__name__}")
            self._cleanup()
            raise

    def solve_slider(self, max_retries: int = 3) -> bool:
        """
        处理滑块验证
        
        Args:
            max_retries: 最大重试次数
            
        Returns:
            是否成功
        """
        failure_records = []

        # 滑动前快照 x5sec 旧值，供严格判定使用
        pre_x5sec = self._read_x5sec_value()
        logger.info(
            f"【{self.pure_user_id}】滑动前 x5sec 快照："
            f"{'<存在，值已脱敏>' if pre_x5sec else '<不存在>'}"
        )
        self.verification_checker.set_pre_x5sec(pre_x5sec)
        self.verification_checker.set_cookies_reader(self._read_all_cookies_dict)

        try:
            for attempt in range(1, max_retries + 1):
                # 根据尝试次数选择策略
                if attempt == 1:
                    current_strategy = "default"
                elif attempt == 2:
                    current_strategy = "cautious"
                else:
                    current_strategy = random.choice(["fast", "slow"])

                logger.info(f"【{self.pure_user_id}】滑块验证尝试 {attempt}/{max_retries}，策略: {current_strategy}")

                try:
                    # 查找滑块元素
                    slider_container, slider_button, slider_track = self.element_finder.find_slider_elements()

                    if not slider_button or not slider_track:
                        # 滑块元素消失，可能是人工已手动通过验证，检查是否已成功
                        logger.warning(f"【{self.pure_user_id}】未找到滑块元素，检查是否已验证通过...")
                        
                        # 检查1：x5sec cookie 是否已生成（验证通过的标志）
                        x5sec_value = self._read_x5sec_value()
                        if x5sec_value:
                            logger.info(f"【{self.pure_user_id}】✅ 未找到滑块但检测到 x5sec cookie，判定为验证已通过（可能人工完成）")
                            return True
                        
                        # 检查2：页面是否已跳转离开验证页面
                        try:
                            current_url = self.page.url
                            page_content = self.page.content()
                            has_captcha_keywords = any(
                                kw in page_content for kw in ["验证码", "captcha", "滑块", "nc_1_n1z", "nc-container"]
                            )
                            if not has_captcha_keywords:
                                logger.info(
                                    f"【{self.pure_user_id}】✅ 页面已不包含验证元素，"
                                    "判定为验证已通过（可能人工完成，链接已脱敏）"
                                )
                                return True
                        except Exception as check_e:
                            logger.warning(
                                f"【{self.pure_user_id}】检查页面状态时出错: "
                                f"{type(check_e).__name__}"
                            )
                        
                        # 确实未通过，尝试点击重试按钮
                        logger.info(f"【{self.pure_user_id}】验证未通过，尝试点击重试按钮")
                        self._click_slider_refresh()
                        time.sleep(2)
                        continue

                    # 同步frame引用到验证检查器
                    self.verification_checker.set_detected_frame(self.element_finder.get_detected_frame())

                    # 计算滑动距离
                    slide_distance = self.verification_checker.calculate_slide_distance(slider_button, slider_track)
                    if slide_distance <= 0:
                        logger.warning(f"【{self.pure_user_id}】滑动距离计算失败")
                        continue

                    # 生成轨迹
                    trajectory = self.trajectory_generator.generate_human_trajectory(slide_distance)
                    if not trajectory:
                        logger.warning(f"【{self.pure_user_id}】轨迹生成失败")
                        continue

                    # 执行滑动
                    slide_success = self._simulate_slide(slider_button, trajectory)
                    if not slide_success:
                        logger.warning(f"【{self.pure_user_id}】滑动执行失败")
                        strategy_stats.record_attempt(attempt, current_strategy, success=False)
                        continue

                    # 检查验证结果
                    success = self.verification_checker.check_verification_success_fast(slider_button)

                    if success:
                        logger.info(f"【{self.pure_user_id}】✅ 滑块验证成功（第{attempt}次）")

                        # 记录策略成功
                        strategy_stats.record_attempt(attempt, current_strategy, success=True)
                        logger.info(f"【{self.pure_user_id}】📊 记录策略: 第{attempt}次-{current_strategy}策略-成功")

                        # 保存成功记录
                        if self.enable_learning:
                            trajectory_data = self.trajectory_generator.get_trajectory_data()
                            self.history_manager.save_success_record(trajectory_data)
                            logger.info(f"【{self.pure_user_id}】已保存成功记录用于参数优化")

                        if attempt > 1:
                            logger.info(f"【{self.pure_user_id}】经过{attempt}次尝试后验证成功")

                        strategy_stats.log_summary()
                        return True
                    else:
                        logger.warning(f"【{self.pure_user_id}】❌ 第{attempt}次验证失败")

                        # 记录策略失败
                        strategy_stats.record_attempt(attempt, current_strategy, success=False)
                        logger.info(f"【{self.pure_user_id}】📊 记录策略: 第{attempt}次-{current_strategy}策略-失败")

                        # 分析失败原因
                        trajectory_data = self.trajectory_generator.get_trajectory_data()
                        failure_info = self.history_manager.analyze_failure(attempt, slide_distance, trajectory_data)
                        failure_records.append(failure_info)

                        if attempt < max_retries:
                            time.sleep(random.uniform(1, 2))
                            continue

                except Exception as e:
                    logger.error(
                        f"【{self.pure_user_id}】第{attempt}次处理滑块验证时出错: "
                        f"{type(e).__name__}"
                    )
                    if attempt < max_retries:
                        continue

            # 所有尝试都失败了
            logger.error(f"【{self.pure_user_id}】滑块验证失败，已尝试{max_retries}次")

            # 输出失败分析摘要
            if failure_records:
                logger.info(f"【{self.pure_user_id}】失败分析摘要:")
                for record in failure_records:
                    logger.info(
                        f"  - 第{record['attempt']}次: 距离{record['slide_distance']}px, "
                        f"步数{record['total_steps']}, 最终位置{record['final_left_px']}px"
                    )

            strategy_stats.log_summary()
            return False

        except Exception as e:
            logger.error(f"【{self.pure_user_id}】滑块验证异常: {type(e).__name__}")
            return False

    @staticmethod
    def _external_browser_unb(context: BrowserContext) -> Optional[str]:
        browser_cookies = context.cookies(
            ["https://www.goofish.com", "https://h5api.m.goofish.com"]
        )
        return next(
            (
                cookie.get("value")
                for cookie in browser_cookies
                if cookie.get("name") == "unb"
            ),
            None,
        )

    def _prepare_external_browser_context(
        self,
        existing_cookies_str: str,
    ) -> BrowserContext:
        """Select a safe account context in the visible WSL Chrome.

        A matching manually logged-in persistent context is reused unchanged.
        When the persistent profile has no Goofish identity, create a temporary
        isolated context and seed only that context with the current account
        cookies. A different logged-in account is always rejected.
        """
        expected_unb = trans_cookies(existing_cookies_str or "").get("unb")
        if not expected_unb:
            logger.error(
                f"【{self.pure_user_id}】目标账号缺少 unb，"
                "拒绝使用外部 WSL Chrome 验证"
            )
            raise RuntimeError("目标账号缺少平台身份")

        persistent_context = (
            self.browser.contexts[0] if self.browser.contexts else None
        )
        browser_unb = (
            self._external_browser_unb(persistent_context)
            if persistent_context is not None
            else None
        )
        if browser_unb != expected_unb:
            if browser_unb is None:
                self.context = self.browser.new_context(
                    no_viewport=True,
                    locale="zh-CN",
                    accept_downloads=True,
                    ignore_https_errors=True,
                    extra_http_headers={
                        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"
                    },
                )
                self._external_isolated_context = True
                self._inject_cookies_from_string(existing_cookies_str)
                self._validate_external_browser_identity(existing_cookies_str)
                logger.info(
                    f"【{self.pure_user_id}】WSL Chrome 持久 Profile 未登录闲鱼；"
                    "已创建临时隔离账号窗口，关闭后不保留项目 Cookie"
                )
                return self.context
            logger.error(
                f"【{self.pure_user_id}】WSL Chrome 当前登录账号与目标账号不一致，"
                "拒绝跨账号执行验证"
            )
            raise RuntimeError("WSL Chrome 登录账号不匹配")

        self._external_isolated_context = False
        logger.info(
            f"【{self.pure_user_id}】WSL Chrome 持久 Profile 与目标账号一致；"
            "复用其人工登录态"
        )
        return persistent_context

    def _validate_external_browser_identity(self, existing_cookies_str: str) -> None:
        """Require the selected WSL browser context to match the account."""
        expected_unb = trans_cookies(existing_cookies_str or "").get("unb")
        browser_unb = (
            self._external_browser_unb(self.context)
            if self.context is not None
            else None
        )
        if not expected_unb:
            logger.error(
                f"【{self.pure_user_id}】目标账号缺少 unb，"
                "拒绝使用外部 WSL Chrome 验证"
            )
            raise RuntimeError("目标账号缺少平台身份")
        if not browser_unb:
            logger.error(
                f"【{self.pure_user_id}】WSL Chrome 验证上下文缺少目标闲鱼账号，"
                "拒绝继续验证"
            )
            raise RuntimeError("WSL Chrome 验证上下文缺少目标闲鱼账号")
        if browser_unb != expected_unb:
            logger.error(
                f"【{self.pure_user_id}】WSL Chrome 验证上下文与目标账号不一致，"
                "拒绝跨账号执行验证"
            )
            raise RuntimeError("WSL Chrome 登录账号不匹配")

    def run(
        self,
        url: str,
        browser_timeout: int = 20,
        url_provider: Optional[Callable[[], Optional[str]]] = None,
        existing_cookies_str: str = "",
        manual_takeover_seconds: float = 0.0,
    ) -> Tuple[bool, Optional[Dict[str, str]]]:
        """
        运行滑块验证流程
        
        Args:
            url: 验证页面URL
            browser_timeout: 浏览器验证超时时间（秒），默认20秒
            url_provider: 可选的"重新获取验证链接"回调。由于 __init__ 中需要等待并发槽位/
                账号锁，再加上浏览器启动耗时，传入的 url（punish?x5secdata=...）可能在导航前
                就已过期，导致页面显示"抱歉，页面访问出现了问题"。提供该回调后：仅当导航命中
                过期页时才用它按需重新拉取链接并重试（链接未过期则完全不调用，避免多余请求）；
                若回调发现 token 已可用（风控解除），返回哨兵 CAPTCHA_NOT_REQUIRED，本方法据此
                提前结束。回调返回新 URL 字符串 / 哨兵 / None（None 时沿用原链接）。
            
        Returns:
            (是否成功, cookies字典)
        """
        cookies = None
        browser_start_time = None
        
        try:
            # 初始化浏览器
            self.init_browser(existing_cookies_str=existing_cookies_str)
            if self.use_external_wsl_chrome:
                self._validate_external_browser_identity(existing_cookies_str)
                logger.info(
                    f"【{self.pure_user_id}】WSL Chrome 平台身份与目标账号一致；"
                    "开始本次隔离验证"
                )
            else:
                self._inject_cookies_from_string(existing_cookies_str)
            # Freeze the caller/profile state before navigation.  Both manual
            # and automatic completion must prove that this attempt changed
            # x5sec; a value already present in the profile is not evidence.
            attempt_cookies_before = self._read_all_cookies_dict()
            browser_start_time = time.time()
            logger.info(
                f"【{self.pure_user_id}】浏览器已启动，单引擎预算 {browser_timeout} 秒；"
                "硬超时由外层隔离进程监督器负责"
            )

            def _get_fresh_url() -> Optional[str]:
                """调用 url_provider 重新获取一个新鲜的验证链接；失败返回 None。"""
                if url_provider is None:
                    return None
                try:
                    fresh = url_provider()
                    if fresh and isinstance(fresh, str):
                        return fresh
                    logger.info(f"【{self.pure_user_id}】重新获取验证链接返回空，沿用原链接")
                except Exception as up_e:
                    logger.warning(
                        f"【{self.pure_user_id}】重新获取验证链接异常，沿用原链接: "
                        f"{type(up_e).__name__}"
                    )
                return None

            def _load_and_read(target_url: str) -> Optional[str]:
                """导航到目标URL并读取页面内容。返回 page_content；需要中止时返回 None。"""
                logger.info(f"【{self.pure_user_id}】导航到验证页面（链接已脱敏）")
                try:
                    # goto 超时设为 browser_timeout 的一半，确保不会卡住超过总超时
                    goto_timeout = min(browser_timeout * 1000 // 2, 15000)
                    self.page.goto(target_url, wait_until="domcontentloaded", timeout=goto_timeout)
                except Exception as e:
                    # 页面加载可能会有各种异常，但只要页面对象存在就继续
                    logger.warning(
                        f"【{self.pure_user_id}】页面加载异常，尝试继续"
                        f"（error_type={type(e).__name__}，链接已脱敏）"
                    )
                    time.sleep(1)

                if self._check_browser_timeout(browser_start_time, browser_timeout):
                    return None

                # 短暂延迟
                delay = random.uniform(0.3, 0.8)
                logger.info(f"【{self.pure_user_id}】等待页面加载: {delay:.2f}秒")
                time.sleep(delay)

                # 快速滚动（模拟人类行为）
                self.page.mouse.move(640, 360)
                time.sleep(random.uniform(0.02, 0.05))
                self.page.mouse.wheel(0, random.randint(200, 500))
                time.sleep(random.uniform(0.02, 0.05))

                # 检查页面标题
                page_title = self.page.title()
                logger.info(f"【{self.pure_user_id}】页面标题: {page_title}")

                # 检查页面内容
                content = self.page.content()
                if self._check_browser_timeout(browser_start_time, browser_timeout):
                    return None
                return content

            # 先用原链接导航；仅当命中"页面访问出现了问题"过期页时，才按需重新取链接，
            # 最多重试 2 次。这样链接未过期时不会产生任何额外的 token 接口调用，避免无谓地
            # 增加调用频率（频繁调用 token 接口更易被风控盯上）。
            url_refresh_count = 0
            max_url_refreshes = 2 if url_provider is not None else 0
            page_content = None
            while True:
                page_content = _load_and_read(url)
                if page_content is None:
                    return False, None

                if "抱歉，页面访问出现了问题" in page_content:
                    if url_provider is not None and url_refresh_count < max_url_refreshes:
                        if self._check_browser_timeout(browser_start_time, browser_timeout):
                            return False, None
                        url_refresh_count += 1
                        logger.warning(
                            f"【{self.pure_user_id}】页面访问出现问题（链接已过期），"
                            f"第{url_refresh_count}次重新获取验证链接后重试"
                        )
                        retry_url = _get_fresh_url()
                        if retry_url == CAPTCHA_NOT_REQUIRED:
                            logger.info(f"【{self.pure_user_id}】重取链接时检测到 token 已可用，无需滑块验证，提前结束")
                            return True, None
                        if retry_url:
                            url = retry_url
                            continue
                        logger.error(f"【{self.pure_user_id}】重新获取验证链接失败，返回失败")
                    else:
                        logger.error(f"【{self.pure_user_id}】页面访问出现问题，直接返回失败")
                    # 链接已过期且无法自助重取：返回过期哨兵，供编排层/远程调用方刷新URL重试
                    return False, URL_EXPIRED
                break

            if "崩溃" in page_content or "STATUS_BREAKPOINT" in page_content:
                logger.error(f"【{self.pure_user_id}】页面崩溃（STATUS_BREAKPOINT），直接返回失败")
                return False, None
            if any(keyword in page_content for keyword in ["验证码", "captcha", "滑块", "slider"]):
                logger.info(f"【{self.pure_user_id}】页面内容包含验证码相关关键词")
                # 新鲜验证链接先立即用于自动滑动。旧流程会先空等完整人工窗口，
                # 使短时效 challenge 在自动动作发生前已经老化，并吞掉一半引擎预算。
                success = self._solve_slider_with_timeout(browser_start_time, browser_timeout)

                if success:
                    logger.info(f"【{self.pure_user_id}】滑块验证成功")

                    # 等待页面完全加载和跳转，让新的cookie生效
                    try:
                        logger.info(f"【{self.pure_user_id}】等待页面响应...")
                        time.sleep(1)  # 等待页面响应
                        
                        # 不等待networkidle，直接继续（参照旧框架）
                        logger.info(f"【{self.pure_user_id}】开始获取cookie")
                    except Exception as e:
                        logger.debug(
                            f"【{self.pure_user_id}】等待页面响应时出错: {type(e).__name__}"
                        )

                    current_cookies = self._read_all_cookies_dict()
                    changed = changed_x5sec_cookies(
                        attempt_cookies_before, current_cookies
                    )
                    try:
                        current_url = self.page.url or ""
                    except Exception:
                        current_url = ""
                    if not changed or is_verification_url(current_url):
                        logger.warning(
                            f"【{self.pure_user_id}】视觉动作完成但未取得本轮新 x5sec，"
                            "按失败处理"
                        )
                        return False, None
                    logger.info(
                        f"【{self.pure_user_id}】风控真通过，仅返回本轮变化的 x5sec"
                    )
                    return True, changed
                else:
                    logger.warning(f"【{self.pure_user_id}】滑块验证失败")

                    # 可见调试模式下，自动动作失败后再刷新一条 challenge，留给
                    # 操作者人工接管。人工窗口使用独立预算，并继续要求页面离开
                    # punish 且本轮收到新 x5sec，不能把纯视觉变化当成功。
                    if not self.headless and manual_takeover_seconds > 0:
                        manual_before = self._read_all_cookies_dict()
                        retry_url = _get_fresh_url()
                        if retry_url == CAPTCHA_NOT_REQUIRED:
                            logger.info(
                                f"【{self.pure_user_id}】自动滑动后重取链接时 token 已可用，"
                                "无需人工接管"
                            )
                            return True, None
                        if retry_url:
                            manual_start = (
                                browser_start_time
                                if self.use_external_wsl_chrome
                                else time.time()
                            )
                            browser_start_time = manual_start
                            page_content = _load_and_read(retry_url)
                            if page_content is not None:
                                requested_takeover_seconds = (
                                    float(browser_timeout)
                                    if self.use_external_wsl_chrome
                                    else manual_takeover_seconds
                                )
                                manual_cookies = self._wait_for_manual_takeover(
                                    manual_start,
                                    (
                                        browser_timeout
                                        if self.use_external_wsl_chrome
                                        else max(1, int(manual_takeover_seconds))
                                    ),
                                    requested_takeover_seconds,
                                    manual_before,
                                )
                                if manual_cookies:
                                    logger.info(
                                        f"【{self.pure_user_id}】人工接管窗口内检测到风控真通过，"
                                        "采用本轮新 x5sec（值已脱敏）"
                                    )
                                    return True, manual_cookies
                    return False, None
            else:
                logger.info(f"【{self.pure_user_id}】页面内容不包含验证码相关关键词，可能不需要验证")
                return True, None

        except Exception as e:
            logger.error(
                f"【{self.pure_user_id}】执行过程中出错: {type(e).__name__}"
            )
            return False, None

        finally:
            self.close()

    def _wait_for_manual_takeover(
        self,
        browser_start_time: float,
        browser_timeout: int,
        requested_seconds: float,
        before_cookies: Optional[Dict[str, str]] = None,
    ) -> Optional[Dict[str, str]]:
        """Keep a visible challenge open briefly for observation/manual input.

        The window is enabled only for a genuinely headful browser.  It never
        weakens the success contract: the page must leave the verification URL
        and this attempt must receive a changed ``x5sec`` value.
        """
        if self.headless or requested_seconds <= 0 or not self.context or not self.page:
            return None

        remaining = max(0.0, float(browser_timeout) - (time.time() - browser_start_time))
        wait_seconds = min(float(requested_seconds), remaining)
        if wait_seconds <= 0:
            return None

        before = (
            before_cookies
            if before_cookies is not None
            else self._read_all_cookies_dict()
        )
        logger.info(
            f"【{self.pure_user_id}】可见浏览器已打开，预留 {wait_seconds:.0f} 秒"
            "用于观察或人工接管滑块；窗口结束后按当前验证结果收口"
        )
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            current = self._read_all_cookies_dict()
            changed = changed_x5sec_cookies(before, current)
            try:
                current_url = self.page.url or ""
            except Exception:
                current_url = ""
            if changed and not is_verification_url(current_url):
                return changed
            time.sleep(0.25)
        logger.info(f"【{self.pure_user_id}】人工观察窗口结束，继续自动滑块")
        return None
    
    def _check_browser_timeout(self, start_time: float, timeout: int) -> bool:
        """检查浏览器是否超时
        
        Args:
            start_time: 浏览器启动时间
            timeout: 超时时间（秒）
            
        Returns:
            是否超时
        """
        if start_time is None:
            return False
        
        elapsed = time.time() - start_time
        if elapsed >= timeout:
            logger.error(f"【{self.pure_user_id}】⏰ 浏览器验证超时（{elapsed:.1f}秒 >= {timeout}秒），关闭浏览器并清理资源")
            return True
        
        remaining = timeout - elapsed
        if remaining <= 10:
            logger.warning(f"【{self.pure_user_id}】⏰ 剩余时间不足: {remaining:.1f}秒")
        
        return False
    
    def _read_x5sec_value(self) -> Optional[str]:
        """读取当前 context 里的 x5sec cookie 值；不存在返回 None。"""
        try:
            for c in (self.context.cookies() if self.context else []):
                if c.get("name") == "x5sec":
                    return c.get("value")
        except Exception:
            return None
        return None

    def _read_all_cookies_dict(self) -> Dict[str, str]:
        """快照当前 context 的全部 cookies 为 name->value dict。"""
        try:
            return {c["name"]: c["value"] for c in (self.context.cookies() if self.context else [])}
        except Exception:
            return {}

    def _inject_cookies_from_string(self, cookies_str: str) -> None:
        """Seed the challenge browser with the backend's current credentials.

        The database contract is a flat Cookie header, so the original scope is
        unavailable.  Existing Goofish cookies with the same names are removed
        before applying the repository's canonical ``.goofish.com``/``/``
        scope; otherwise a persistent profile can send both stale and current
        values.  ``__Host-`` cookies cannot be reconstructed safely and are
        deliberately skipped.
        """
        if not cookies_str or not self.context:
            return
        from common.utils.xianyu_utils import trans_cookies

        all_cookies = trans_cookies(cookies_str)
        parsed_cookies = {
            str(name): str(value)
            for name, value in all_cookies.items()
            if not str(name).startswith("__Host-")
        }
        cookie_records = [
            {
                "name": name,
                "value": value,
                "domain": ".goofish.com",
                "path": "/",
                "secure": True,
            }
            for name, value in parsed_cookies.items()
        ]
        if not cookie_records:
            return
        cookie_name_pattern = re.compile(
            "^(?:" + "|".join(re.escape(name) for name in parsed_cookies) + ")$"
        )
        self.context.clear_cookies(
            name=cookie_name_pattern,
            domain=re.compile(r"(^|\.)goofish\.com$"),
        )
        self.context.add_cookies(cookie_records)
        logger.info(
            f"【{self.pure_user_id}】验证浏览器已同步当前后端 Cookie"
            f"（{len(cookie_records)} 个，跳过 {len(all_cookies) - len(cookie_records)} 个"
            "无法安全恢复作用域的 Cookie，值已脱敏）"
        )

    def _click_slider_refresh(self) -> None:
        """点击滑块验证失败后的重试/刷新按钮，让滑块重新加载。

        滑块验证失败后，页面会隐藏轨道元素并显示 #nc_1_refresh1 或类似的
        刷新按钮（文案通常为"验证失败，点击框体重试"）。点击后滑块会重新
        初始化，轨道元素重新出现。
        """
        # 重试按钮的常见选择器
        refresh_selectors = [
            "#nc_1_refresh1",
            ".nc_iconfont.btn_refresh",
            ".errloading",
            "[class*='refresh']",
            ".nc-container",
        ]

        # 在主页面和所有 frame 中查找并点击
        frames_to_check = [self.page]
        if self.element_finder and self.element_finder.get_detected_frame():
            frames_to_check.insert(0, self.element_finder.get_detected_frame())

        for frame in frames_to_check:
            try:
                # 检查 frame 是否还有效
                if frame != self.page:
                    try:
                        _ = frame.url if hasattr(frame, 'url') else None
                    except Exception:
                        continue

                for selector in refresh_selectors:
                    try:
                        element = frame.query_selector(selector)
                        if element and element.is_visible():
                            element.click()
                            logger.info(f"【{self.pure_user_id}】✓ 已点击滑块重试按钮: {selector}")
                            return
                    except Exception:
                        continue
            except Exception:
                continue

        logger.warning(f"【{self.pure_user_id}】未找到滑块重试按钮")

    def _solve_slider_with_timeout(self, browser_start_time: float, browser_timeout: int) -> bool:
        """带超时检查的滑块验证
        
        Args:
            browser_start_time: 浏览器启动时间
            browser_timeout: 浏览器超时时间
            
        Returns:
            是否成功
        """
        failure_records = []
        max_retries = 3

        # 滑动前快照 x5sec 旧值，供严格判定使用
        pre_x5sec = self._read_x5sec_value()
        logger.info(
            f"【{self.pure_user_id}】滑动前 x5sec 快照："
            f"{'<存在，值已脱敏>' if pre_x5sec else '<不存在>'}"
        )
        # 同步给 checker，后续二次确认会用
        self.verification_checker.set_pre_x5sec(pre_x5sec)
        self.verification_checker.set_cookies_reader(self._read_all_cookies_dict)

        try:
            for attempt in range(1, max_retries + 1):
                # 检查超时
                if self._check_browser_timeout(browser_start_time, browser_timeout):
                    logger.error(f"【{self.pure_user_id}】滑块验证因浏览器超时而终止")
                    return False
                
                # 根据尝试次数选择策略
                if attempt == 1:
                    current_strategy = "default"
                elif attempt == 2:
                    current_strategy = "cautious"
                else:
                    current_strategy = random.choice(["fast", "slow"])

                logger.info(f"【{self.pure_user_id}】滑块验证尝试 {attempt}/{max_retries}，策略: {current_strategy}")

                try:
                    # 查找滑块元素
                    slider_container, slider_button, slider_track = self.element_finder.find_slider_elements()

                    if not slider_button or not slider_track:
                        # 滑块元素消失，可能是人工已手动通过验证，检查是否已成功
                        logger.warning(f"【{self.pure_user_id}】未找到滑块元素，检查是否已验证通过...")
                        
                        # 检查1：x5sec cookie 是否已生成（验证通过的标志）
                        x5sec_value = self._read_x5sec_value()
                        if x5sec_value:
                            logger.info(f"【{self.pure_user_id}】✅ 未找到滑块但检测到 x5sec cookie，判定为验证已通过（可能人工完成）")
                            return True
                        
                        # 检查2：页面是否已跳转离开验证页面
                        try:
                            current_url = self.page.url
                            page_content = self.page.content()
                            # 如果页面不再包含验证相关关键词，说明已通过
                            has_captcha_keywords = any(
                                kw in page_content for kw in ["验证码", "captcha", "滑块", "nc_1_n1z", "nc-container"]
                            )
                            if not has_captcha_keywords:
                                logger.info(
                                    f"【{self.pure_user_id}】✅ 页面已不包含验证元素，"
                                    "判定为验证已通过（可能人工完成，链接已脱敏）"
                                )
                                return True
                        except Exception as check_e:
                            logger.warning(
                                f"【{self.pure_user_id}】检查页面状态时出错: "
                                f"{type(check_e).__name__}"
                            )
                        
                        # 确实未通过，尝试点击重试按钮
                        logger.info(f"【{self.pure_user_id}】验证未通过，尝试点击重试按钮")
                        self._click_slider_refresh()
                        time.sleep(2)
                        continue
                    
                    # 检查超时
                    if self._check_browser_timeout(browser_start_time, browser_timeout):
                        return False

                    # 同步frame引用到验证检查器
                    self.verification_checker.set_detected_frame(self.element_finder.get_detected_frame())

                    # 计算滑动距离
                    slide_distance = self.verification_checker.calculate_slide_distance(slider_button, slider_track)
                    if slide_distance <= 0:
                        logger.warning(f"【{self.pure_user_id}】滑动距离计算失败")
                        continue

                    # 生成轨迹
                    trajectory = self.trajectory_generator.generate_human_trajectory(slide_distance)
                    if not trajectory:
                        logger.warning(f"【{self.pure_user_id}】轨迹生成失败")
                        continue

                    # 执行滑动
                    slide_success = self._simulate_slide(slider_button, trajectory)
                    if not slide_success:
                        logger.warning(f"【{self.pure_user_id}】滑动执行失败")
                        strategy_stats.record_attempt(attempt, current_strategy, success=False)
                        continue

                    # 检查验证结果
                    # 服务端拒绝通常会立即保留 punish 页面。单次确认最多 5 秒，
                    # 避免第一次视觉变化耗尽全部预算，让后续重试永远无法执行。
                    elapsed = time.time() - browser_start_time
                    confirm_budget = min(
                        5.0,
                        max(1.0, browser_timeout - elapsed - 3.0),
                    )
                    success = self.verification_checker.check_verification_success_fast(
                        slider_button, max_confirm_wait=confirm_budget
                    )

                    if success:
                        logger.info(f"【{self.pure_user_id}】✅ 滑块验证成功（第{attempt}次）")

                        # 记录策略成功
                        strategy_stats.record_attempt(attempt, current_strategy, success=True)
                        logger.info(f"【{self.pure_user_id}】📊 记录策略: 第{attempt}次-{current_strategy}策略-成功")

                        # 保存成功记录
                        if self.enable_learning:
                            trajectory_data = self.trajectory_generator.get_trajectory_data()
                            self.history_manager.save_success_record(trajectory_data)
                            logger.info(f"【{self.pure_user_id}】已保存成功记录用于参数优化")

                        if attempt > 1:
                            logger.info(f"【{self.pure_user_id}】经过{attempt}次尝试后验证成功")

                        strategy_stats.log_summary()
                        return True
                    else:
                        logger.warning(f"【{self.pure_user_id}】❌ 第{attempt}次验证失败")

                        # 记录策略失败
                        strategy_stats.record_attempt(attempt, current_strategy, success=False)
                        logger.info(f"【{self.pure_user_id}】📊 记录策略: 第{attempt}次-{current_strategy}策略-失败")

                        # 分析失败原因
                        trajectory_data = self.trajectory_generator.get_trajectory_data()
                        failure_info = self.history_manager.analyze_failure(attempt, slide_distance, trajectory_data)
                        failure_records.append(failure_info)

                        if attempt < max_retries:
                            time.sleep(random.uniform(1, 2))
                            continue

                except Exception as e:
                    logger.error(
                        f"【{self.pure_user_id}】第{attempt}次处理滑块验证时出错: "
                        f"{type(e).__name__}"
                    )
                    if attempt < max_retries:
                        continue

            # 所有尝试都失败了
            logger.error(f"【{self.pure_user_id}】滑块验证失败，已尝试{max_retries}次")

            # 输出失败分析摘要
            if failure_records:
                logger.info(f"【{self.pure_user_id}】失败分析摘要:")
                for record in failure_records:
                    logger.info(
                        f"  - 第{record['attempt']}次: 距离{record['slide_distance']}px, "
                        f"步数{record['total_steps']}, 最终位置{record['final_left_px']}px"
                    )

            strategy_stats.log_summary()
            return False

        except Exception as e:
            logger.error(f"【{self.pure_user_id}】滑块验证异常: {type(e).__name__}")
            return False

    def _simulate_slide(self, slider_button: ElementHandle, trajectory: List[Tuple[float, float, float]]) -> bool:
        """模拟滑动 - 优化版本
        
        Args:
            slider_button: 滑块按钮元素
            trajectory: 轨迹点列表
            
        Returns:
            是否执行成功
        """
        try:
            logger.info(f"【{self.pure_user_id}】开始优化滑动模拟...")

            # 等待页面稳定
            time.sleep(random.uniform(0.1, 0.3))

            # 获取滑块按钮中心位置
            button_box = slider_button.bounding_box()
            if not button_box:
                logger.error(f"【{self.pure_user_id}】无法获取滑块按钮位置")
                return False

            start_x = button_box["x"] + button_box["width"] / 2
            start_y = button_box["y"] + button_box["height"] / 2
            logger.debug(f"【{self.pure_user_id}】滑块位置: ({start_x}, {start_y})")

            # 第一阶段：移动到滑块附近
            try:
                offset_x = random.uniform(-30, -10)
                offset_y = random.uniform(-15, 15)
                self.page.mouse.move(
                    start_x + offset_x,
                    start_y + offset_y,
                    steps=random.randint(5, 10)
                )
                time.sleep(random.uniform(0.15, 0.3))

                self.page.mouse.move(
                    start_x,
                    start_y,
                    steps=random.randint(3, 6)
                )
                time.sleep(random.uniform(0.1, 0.25))
            except Exception as e:
                logger.warning(f"【{self.pure_user_id}】移动到滑块失败: {type(e).__name__}，继续尝试")

            # 第二阶段：悬停在滑块上
            try:
                slider_button.hover(timeout=2000)
                time.sleep(random.uniform(0.1, 0.3))
            except Exception as e:
                logger.warning(f"【{self.pure_user_id}】悬停滑块失败: {type(e).__name__}")

            # 第三阶段：按下鼠标
            try:
                self.page.mouse.move(start_x, start_y)
                time.sleep(random.uniform(0.05, 0.15))
                self.page.mouse.down()
                time.sleep(random.uniform(0.05, 0.15))
            except Exception as e:
                logger.error(f"【{self.pure_user_id}】按下鼠标失败: {type(e).__name__}")
                return False

            # 第四阶段：执行滑动轨迹
            try:
                start_time = time.time()
                current_x = start_x
                current_y = start_y

                for i, (x, y, delay) in enumerate(trajectory):
                    current_x = start_x + x
                    current_y = start_y + y

                    self.page.mouse.move(
                        current_x,
                        current_y,
                        steps=random.randint(1, 3)
                    )

                    actual_delay = delay * random.uniform(0.9, 1.1)
                    time.sleep(actual_delay)

                    # 记录最终位置
                    if i == len(trajectory) - 1:
                        try:
                            current_style = slider_button.get_attribute("style")
                            if current_style and "left:" in current_style:
                                left_match = re.search(r'left:\s*([^;]+)', current_style)
                                if left_match:
                                    left_value = left_match.group(1).strip()
                                    left_px = float(left_value.replace('px', ''))
                                    self.trajectory_generator.update_trajectory_data("final_left_px", left_px)
                                    logger.info(f"【{self.pure_user_id}】滑动完成: {len(trajectory)}步 - 最终位置: {left_value}")
                        except Exception:
                            pass

                # 刮刮乐特殊处理
                is_scratch = self.verification_checker.is_scratch_captcha()
                if is_scratch:
                    pause_duration = random.uniform(0.3, 0.5)
                    logger.warning(f"【{self.pure_user_id}】🎨 刮刮乐模式：在目标位置停顿{pause_duration:.2f}秒观察...")
                    time.sleep(pause_duration)

                # 释放鼠标
                time.sleep(random.uniform(0.02, 0.05))
                self.page.mouse.up()
                time.sleep(random.uniform(0.01, 0.03))

                elapsed_time = time.time() - start_time
                logger.info(f"【{self.pure_user_id}】滑动完成: 耗时={elapsed_time:.2f}秒, 最终位置=({current_x:.1f}, {current_y:.1f})")

                return True

            except Exception as e:
                logger.error(
                    f"【{self.pure_user_id}】执行滑动轨迹失败: {type(e).__name__}"
                )
                try:
                    self.page.mouse.up()
                except Exception:
                    pass
                return False

        except Exception as e:
            logger.error(f"【{self.pure_user_id}】滑动模拟异常: {type(e).__name__}")
            return False

    def _get_cookies_after_success(self) -> Optional[Dict[str, str]]:
        """滑块验证成功后获取cookie

        增强逻辑：
        - 取前再检一次当前 URL；如果仍在 punish/x5step=2/pureCaptcha
          路径上，说明实际上未通过，直接返回 None
        - 只返回 x5* 系列；若一个都没有或不含 x5sec，也返回 None
          避免上层误以为过了
        """
        try:
            logger.info(f"【{self.pure_user_id}】开始获取滑块验证成功后的页面cookie...")

            current_url = ""
            try:
                current_url = self.page.url or ""
            except Exception:
                pass
            logger.info(
                f"【{self.pure_user_id}】当前页面状态: "
                f"{'仍在验证页' if 'punish' in current_url else '已离开验证页'}"
            )

            try:
                logger.info(f"【{self.pure_user_id}】当前页面标题: {self.page.title()}")
            except Exception:
                pass

            # 从 punish 跳走后留个充足的窗口，让 set-cookie 落盘
            time.sleep(1)

            # 检查 URL 是否还在 punish
            punish_kw = ("punish", "x5step=2", "action=captcha", "pureCaptcha")
            if any(k in current_url for k in punish_kw):
                logger.error(
                    f"【{self.pure_user_id}】❌ 取cookie前发现URL仍在punish，"
                    "验证未真正通过，跳过cookie获取（链接已脱敏）"
                )
                return None

            # 获取浏览器中的所有cookie
            cookies = self.context.cookies()
            if not cookies:
                logger.warning(f"【{self.pure_user_id}】未获取到任何cookie")
                return None

            new_cookies: Dict[str, str] = {c["name"]: c["value"] for c in cookies}
            logger.info(
                f"【{self.pure_user_id}】滑块验证成功后已获取cookie，共{len(new_cookies)}个cookie"
            )
            logger.info(
                f"【{self.pure_user_id}】获取到的所有cookie: {list(new_cookies.keys())}"
            )

            # 筛选 x5* 相关 cookies
            filtered: Dict[str, str] = {}
            for name, value in new_cookies.items():
                lname = name.lower()
                if lname.startswith("x5") or "x5sec" in lname:
                    filtered[name] = value
                    logger.info(f"【{self.pure_user_id}】x5相关cookie已获取: {name}（值已脱敏）")

            logger.info(
                f"【{self.pure_user_id}】找到{len(filtered)}个x5相关cookies: "
                f"{list(filtered.keys())}"
            )

            # 必须含 x5sec 才算真过；仅有 x5secdata/x5sectag 等是验证未通过的信号
            if "x5sec" not in filtered:
                logger.error(
                    f"【{self.pure_user_id}】❌ x5相关cookie中没有 x5sec，验证未真正通过。"
                    f"已有key: {list(filtered.keys())}"
                )
                return None

            return filtered

        except Exception as e:
            logger.error(
                f"【{self.pure_user_id}】获取滑块验证成功后的cookie失败: "
                f"{type(e).__name__}"
            )
            return None

    def _cleanup(self):
        """清理资源 - 与旧框架保持一致的简洁实现"""
        pure_id = getattr(self, 'pure_user_id', 'unknown')

        if getattr(self, 'cdp_session', None):
            try:
                self.cdp_session.detach()
            except Exception:
                pass
            self.cdp_session = None
        
        # 关闭页面
        try:
            if hasattr(self, 'page') and self.page:
                self.page.close()
                logger.debug(f"【{pure_id}】页面已关闭")
                self.page = None
        except Exception as e:
            # 忽略线程错误，这是正常的清理过程
            if "cannot switch to a different thread" not in str(e):
                logger.warning(f"【{pure_id}】关闭页面时出错: {type(e).__name__}")

        # 外部 CDP 模式若为本次账号创建了临时隔离上下文，必须关闭整个上下文，
        # 从而同时关闭其窗口并丢弃注入的项目 Cookie。只有匹配的持久人工登录
        # 上下文仅关闭本次标签页，不能 context.close() 结束用户会话。
        if getattr(self, '_external_cdp_connected', False):
            if (
                getattr(self, '_external_isolated_context', False)
                and getattr(self, 'context', None)
            ):
                try:
                    self.context.close()
                    logger.info(
                        f"【{pure_id}】WSL Chrome 临时隔离账号窗口已关闭，"
                        "项目 Cookie 未写入持久 Profile"
                    )
                except Exception as e:
                    if "cannot switch to a different thread" not in str(e):
                        logger.warning(
                            f"【{pure_id}】关闭 WSL Chrome 临时上下文时出错: "
                            f"{type(e).__name__}"
                        )
            self.context = None
        else:
            try:
                if hasattr(self, 'context') and self.context:
                    self.context.close()
                    logger.debug(f"【{pure_id}】上下文已关闭")
                    self.context = None
            except Exception as e:
                # 忽略线程错误，这是正常的清理过程
                if "cannot switch to a different thread" not in str(e):
                    logger.warning(f"【{pure_id}】关闭上下文时出错: {type(e).__name__}")

        # 持久化上下文模式下，browser可能为None，跳过关闭
        try:
            if hasattr(self, 'browser') and self.browser:
                self.browser.close()
                logger.info(
                    f"【{pure_id}】"
                    f"{'已断开 WSL Chrome CDP（浏览器保持运行）' if getattr(self, '_external_cdp_connected', False) else '浏览器已关闭'}"
                )
                self.browser = None
        except Exception as e:
            # 忽略线程错误，这是正常的清理过程
            if "cannot switch to a different thread" not in str(e):
                logger.warning(f"【{pure_id}】关闭浏览器时出错: {type(e).__name__}")

        # 【修复】同步停止Playwright，确保资源真正释放
        try:
            if hasattr(self, 'playwright') and self.playwright:
                self.playwright.stop()  # 直接同步停止，不使用异步任务
                logger.info(f"【{pure_id}】Playwright已停止")
                self.playwright = None
        except Exception as e:
            # 忽略线程错误，这是正常的清理过程
            if "cannot switch to a different thread" not in str(e):
                logger.warning(f"【{pure_id}】停止Playwright时出错: {type(e).__name__}")

        # 注意：不清理user_data_dir，保持浏览器数据持久化

    def close(self):
        """关闭服务"""
        pure_id = getattr(self, 'pure_user_id', 'unknown')
        logger.info(f"【{pure_id}】开始清理资源...")
        
        # 先清理浏览器资源
        self._cleanup()

        # 释放账号级互斥锁（必须先于全局槽位释放，让排队中的同账号实例尽快拿到锁）
        if getattr(self, '_account_lock_acquired', False):
            try:
                account_browser_lock_manager.release(pure_id)
                self._account_lock_acquired = False
                logger.info(f"【{pure_id}】账号级浏览器互斥锁已释放")
            except Exception as e:
                logger.warning(f"【{pure_id}】释放账号锁时出错: {type(e).__name__}")

        # 释放槽位（只有获取过槽位才释放）
        if getattr(self, '_slot_acquired', False):
            try:
                concurrency_manager.unregister_instance(self.user_id)
                self._slot_acquired = False
                logger.info(f"【{pure_id}】槽位已释放")
            except Exception as e:
                logger.warning(f"【{pure_id}】释放槽位时出错: {type(e).__name__}")

        logger.info(f"【{pure_id}】资源清理完成")

    def __del__(self):
        """析构函数，确保资源释放"""
        try:
            # 检查是否有未释放的资源
            has_browser = hasattr(self, 'browser') and self.browser
            has_slot = getattr(self, '_slot_acquired', False)
            has_account_lock = getattr(self, '_account_lock_acquired', False)
            
            if has_browser or has_slot or has_account_lock:
                pure_id = getattr(self, 'pure_user_id', 'unknown')
                logger.warning(
                    f"【{pure_id}】析构函数检测到未释放的资源"
                    f"（浏览器={has_browser}, 槽位={has_slot}, 账号锁={has_account_lock}），执行清理"
                )
                self.close()
        except Exception as e:
            try:
                pure_id = getattr(self, 'pure_user_id', 'unknown')
                logger.debug(f"【{pure_id}】析构函数清理时出错: {type(e).__name__}")
            except Exception:
                pass

    def __enter__(self):
        self.init_browser()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()


def get_slider_stats() -> Dict[str, Any]:
    """获取滑块验证并发统计信息"""
    return concurrency_manager.get_stats()


def run_slider_verification(
    user_id: str, 
    url: str, 
    enable_learning: bool = True, 
    headless: bool = False,
    browser_timeout: int = 20,
    url_provider: Optional[Callable[[], Optional[str]]] = None,
    existing_cookies_str: str = "",
    manual_takeover_seconds: float = 0.0,
    use_external_wsl_chrome: bool = False,
) -> Tuple[bool, Optional[Dict[str, str]]]:
    """在独立进程中运行滑块验证（模块级别函数，支持ProcessPoolExecutor）
    
    Args:
        user_id: 用户ID
        url: 验证页面URL
        enable_learning: 是否启用学习
        headless: 是否无头模式
        browser_timeout: 浏览器验证超时时间（秒），默认20秒
        url_provider: 可选回调，浏览器就绪后用于重新获取新鲜验证链接，避免链接过期
        existing_cookies_str: 后端当前 Cookie 快照，导航前注入浏览器上下文
        
    Returns:
        (是否成功, cookies字典)
    """
    slider = None
    try:
        slider = PlaywrightSliderService(
            user_id=user_id,
            enable_learning=enable_learning,
            headless=headless,
            use_external_wsl_chrome=use_external_wsl_chrome,
        )
        return slider.run(
            url,
            browser_timeout=browser_timeout,
            url_provider=url_provider,
            existing_cookies_str=existing_cookies_str,
            manual_takeover_seconds=manual_takeover_seconds,
        )
    except Exception as e:
        logger.error(f"【{user_id}】滑块验证进程执行失败: {type(e).__name__}")
        return False, None
    finally:
        # 确保资源被释放，即使发生异常
        if slider is not None:
            try:
                slider.close()
            except Exception as close_e:
                logger.warning(
                    f"【{user_id}】滑块验证清理资源时出错: "
                    f"{type(close_e).__name__}"
                )

