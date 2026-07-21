"""
Cookie/Token管理模块
负责处理Cookie和Token相关的所有逻辑，包括：
- Token刷新
- 滑块验证检测和处理
- Cookie更新和重启
- 密码登录刷新
- Cookie有效性验证
- 浏览器刷新Cookie
- 扫码登录Cookie刷新
"""

import asyncio
import hashlib
import json
import time
import aiohttp
import requests
from typing import Optional
from loguru import logger

from common.db.session import async_session_maker
from common.services.captcha.concurrency import BrowserTaskTimeoutError, run_isolated_browser_task
from common.services.captcha.token_refetch import request_fresh_captcha_url
from common.utils.cookie_refresh import get_account_by_identity, update_account_cookies_in_db
from common.utils.goofish_browser_identity import browser_user_agent, sec_ch_ua
from common.utils.xianyu_utils import trans_cookies, generate_sign
from common.utils.time_utils import get_beijing_now_naive, random_token_cache_expiry
from .risk_recovery import RiskRecoveryPolicy, x5_cookie_changes


class CookieTokenManager:
    """Cookie/Token管理器"""
    
    def __init__(self, parent):
        """
        初始化Cookie/Token管理器
        
        Args:
            parent: XianyuLive实例，用于访问共享资源
        """
        self.parent = parent
        self._pending_risk_log_id: int | None = None
        from app.core.config import get_settings
        settings = get_settings()
        self._risk_recovery = RiskRecoveryPolicy(
            base_delay_seconds=max(1.0, settings.risk_recovery_base_delay_seconds),
            max_delay_seconds=max(1.0, settings.risk_recovery_max_delay_seconds),
            max_failures=max(1, settings.risk_recovery_max_failures),
        )
        self._credential_generation: str | None = None
        self._risk_credential_fingerprint = hashlib.sha256(
            (self.cookies_str or "").encode("utf-8")
        ).hexdigest()

    @staticmethod
    def _build_token_request_headers(cookies_str: str) -> dict[str, str]:
        """Build an IM token request identity matching the captcha browser.

        The account cookie, direct MTOP request, WebSocket registration and
        captcha browser must present one coherent Chrome major.  A stale
        hard-coded UA here is especially suspicious to the platform because
        captcha retries reuse the same cookie in a different browser identity.
        """
        return {
            'accept': 'application/json',
            'accept-language': 'zh-CN,zh;q=0.9,en;q=0.8',
            'cache-control': 'no-cache',
            'content-type': 'application/x-www-form-urlencoded',
            'pragma': 'no-cache',
            'priority': 'u=1, i',
            'sec-ch-ua': sec_ch_ua(),
            'sec-ch-ua-mobile': '?0',
            'sec-ch-ua-platform': '"Windows"',
            'sec-fetch-dest': 'empty',
            'sec-fetch-mode': 'cors',
            'sec-fetch-site': 'same-site',
            'user-agent': browser_user_agent(),
            'referer': 'https://www.goofish.com/',
            'origin': 'https://www.goofish.com',
            'cookie': (cookies_str or '').replace('\n', '').replace('\r', ''),
        }

    def _credential_fingerprint(self) -> str:
        """Return the frozen version for this trusted login generation."""
        return self._risk_credential_fingerprint

    def _observe_credential_generation(self, generation: str | None) -> bool:
        """Re-arm recovery only after a successful QR/password login generation changes."""
        normalized = str(generation or "").strip()
        if not normalized:
            return False
        if self._credential_generation is None:
            self._credential_generation = normalized
            self._risk_credential_fingerprint = hashlib.sha256(
                normalized.encode("utf-8")
            ).hexdigest()
            return False
        if self._credential_generation == normalized:
            return False

        self._credential_generation = normalized
        self._risk_credential_fingerprint = hashlib.sha256(
            normalized.encode("utf-8")
        ).hexdigest()
        self._risk_recovery.reset()
        self.parent.risk_recovery_state = "ready"
        self.parent.risk_cooldown_until = 0.0
        self.parent.risk_failure_count = 0
        self.parent.risk_failure_reason = None
        logger.info(f"【{self.cookie_id}】检测到新的人工登录代次，允许重新验证 IM Token")
        return True

    def _update_risk_log(self, log_id: int | None, status: str, result: str, **kwargs) -> None:
        if not log_id:
            return
        try:
            from common.db.compat import db_manager
            db_manager.update_risk_control_log(
                log_id=log_id,
                processing_status=status,
                processing_result=result,
                **kwargs,
            )
        except Exception as exc:
            logger.warning(f"【{self.cookie_id}】更新风控日志失败: {self._safe_str(exc)}")

    def _settle_pending_risk_log(self, status: str, result: str) -> None:
        log_id = self._pending_risk_log_id
        self._pending_risk_log_id = None
        self._update_risk_log(log_id, status, result)

    def _enter_risk_cooldown(self, reason: str) -> None:
        now = time.time()
        delay = self._risk_recovery.register_failure(
            now=now,
            credential_fingerprint=self._credential_fingerprint(),
        )
        self.parent.risk_cooldown_until = self._risk_recovery.cooldown_until
        self.parent.risk_failure_count = self._risk_recovery.failure_count
        self.parent.risk_failure_reason = reason
        exhausted = self._risk_recovery.requires_manual_recovery(
            credential_fingerprint=self._credential_fingerprint()
        )
        self.parent.risk_recovery_state = "authentication_required" if exhausted else "risk_cooldown"
        self.last_token_refresh_status = self.parent.risk_recovery_state
        logger.warning(
            f"【{self.cookie_id}】风险恢复失败，"
            f"{'停止自动重试并等待凭据变化或人工启动' if exhausted else f'进入冷却 {delay:.0f} 秒'}"
            f"（连续失败 {self._risk_recovery.failure_count}/{self._risk_recovery.max_failures}）"
        )
    
    # ==================== 属性代理 ====================
    
    @property
    def cookie_id(self):
        return self.parent.cookie_id
    
    @property
    def cookies_str(self):
        return self.parent.cookies_str
    
    @cookies_str.setter
    def cookies_str(self, value):
        self.parent.cookies_str = value
    
    @property
    def cookies(self):
        return self.parent.cookies
    
    @cookies.setter
    def cookies(self, value):
        self.parent.cookies = value
    
    @property
    def session(self):
        return self.parent.session
    
    @property
    def current_token(self):
        return self.parent.current_token
    
    @current_token.setter
    def current_token(self, value):
        self.parent.current_token = value
    
    @property
    def last_token_refresh_time(self):
        return self.parent.last_token_refresh_time
    
    @last_token_refresh_time.setter
    def last_token_refresh_time(self, value):
        self.parent.last_token_refresh_time = value
    
    @property
    def last_token_refresh_status(self):
        return self.parent.last_token_refresh_status
    
    @last_token_refresh_status.setter
    def last_token_refresh_status(self, value):
        self.parent.last_token_refresh_status = value
    
    @property
    def device_id(self):
        return self.parent.device_id
    
    @property
    def myid(self):
        return self.parent.myid
    
    @property
    def max_captcha_verification_count(self):
        return self.parent.max_captcha_verification_count
    
    @property
    def last_message_received_time(self):
        return self.parent.last_message_received_time
    
    @property
    def message_cookie_refresh_cooldown(self):
        return self.parent.message_cookie_refresh_cooldown
    
    @property
    def restarted_in_browser_refresh(self):
        return self.parent.restarted_in_browser_refresh
    
    @restarted_in_browser_refresh.setter
    def restarted_in_browser_refresh(self, value):
        self.parent.restarted_in_browser_refresh = value
    
    # ==================== 辅助方法代理 ====================
    
    def _safe_str(self, obj):
        if isinstance(obj, BaseException):
            return type(obj).__name__
        return self.parent._safe_str(obj)
    
    async def create_session(self):
        return await self.parent.create_session()
    
    async def send_token_refresh_notification(self, error_message: str, notification_type: str = "token_refresh",
                                             chat_id: str = None, attachment_path: str = None,
                                             verification_url: str = None):
        return await self.parent.send_token_refresh_notification(
            error_message=error_message,
            notification_type=notification_type,
            chat_id=chat_id,
            attachment_path=attachment_path,
            verification_url=verification_url
        )
    
    async def restart_instance(self, reason=None):
        return await self.parent.restart_instance(reason)

    async def _load_account_record(self):
        async with async_session_maker() as session:
            return await get_account_by_identity(
                self.cookie_id,
                owner_id=getattr(self.parent, 'user_id', None),
                session=session,
            )

    async def _load_account_info(self):
        account = await self._load_account_record()
        if not account:
            return None
        from common.utils.cookie_refresh import get_account_credential_generation

        credential_generation = get_account_credential_generation(account.metadata_json)
        if not credential_generation and account.last_login_at:
            credential_generation = account.last_login_at.isoformat()
        return {
            'cookie_value': account.cookie,
            'username': account.username,
            'password': account.login_password,
            'show_browser': account.show_browser,
            'credential_generation': credential_generation,
        }


    # ==================== Token缓存（数据库） ====================

    async def _get_cached_token(self) -> dict | None:
        """从数据库获取缓存的token和device_id
        
        查询 xy_token_cache 表，如果存在未过期的记录则返回
        
        Returns:
            包含token和device_id的字典，不存在或已过期则返回None
        """
        try:
            from sqlalchemy import text
            
            async with async_session_maker() as session:
                result = await session.execute(
                    text("""
                        SELECT token, device_id, expire_at 
                        FROM xy_token_cache 
                        WHERE user_id = :user_id 
                        LIMIT 1
                    """),
                    {"user_id": self.myid}
                )
                row = result.fetchone()
                
                if row:
                    token_val, device_id_val, expire_at = row
                    now = get_beijing_now_naive()
                    # 检查是否过期
                    if expire_at and expire_at > now:
                        remaining = expire_at - now
                        remaining_hours = int(remaining.total_seconds() // 3600)
                        remaining_minutes = int((remaining.total_seconds() % 3600) // 60)
                        logger.info(f"【{self.cookie_id}】Token缓存命中: user_id={self.myid}, 剩余有效时间={remaining_hours}小时{remaining_minutes}分钟")
                        return {'token': token_val, 'device_id': device_id_val}
                    else:
                        logger.info(f"【{self.cookie_id}】Token缓存已过期: user_id={self.myid}, 过期时间={expire_at}")
                        # 过期了则删除
                        await self._delete_cached_token()
                else:
                    logger.info(f"【{self.cookie_id}】Token缓存未命中: user_id={self.myid}")
        except Exception as e:
            logger.warning(f"【{self.cookie_id}】获取Token缓存失败: {type(e).__name__}")
        return None

    async def _set_cached_token(self, token: str, device_id: str):
        """将token和device_id缓存到数据库
        
        使用 INSERT ... ON DUPLICATE KEY UPDATE 实现插入或更新
        过期时间由环境变量 TOKEN_CACHE_TTL_MIN_HOURS / TOKEN_CACHE_TTL_MAX_HOURS 控制，
        未配置时默认 4~7 小时随机

        Args:
            token: IM Token
            device_id: 设备ID
        """
        try:
            from sqlalchemy import text

            # 过期时间在配置区间内随机取值（默认 4~7 小时）
            expire_at, ttl_hours = random_token_cache_expiry()
            
            async with async_session_maker() as session:
                await session.execute(
                    text("""
                        INSERT INTO xy_token_cache (user_id, token, device_id, expire_at, created_at, updated_at)
                        VALUES (:user_id, :token, :device_id, :expire_at, NOW(), NOW())
                        ON DUPLICATE KEY UPDATE 
                            token = VALUES(token),
                            device_id = VALUES(device_id),
                            expire_at = VALUES(expire_at),
                            updated_at = NOW()
                    """),
                    {
                        "user_id": self.myid,
                        "token": token,
                        "device_id": device_id,
                        "expire_at": expire_at
                    }
                )
                await session.commit()
                logger.info(f"【{self.cookie_id}】Token已缓存到数据库 (过期时间={expire_at.strftime('%Y-%m-%d %H:%M:%S')}, TTL={ttl_hours:.1f}小时)")
        except Exception as e:
            logger.warning(f"【{self.cookie_id}】缓存Token到数据库失败: {type(e).__name__}")

    async def _delete_cached_token(self):
        """删除数据库中缓存的token"""
        try:
            from common.db.session import async_session_maker
            from sqlalchemy import text
            
            async with async_session_maker() as session:
                await session.execute(
                    text("DELETE FROM xy_token_cache WHERE user_id = :user_id"),
                    {"user_id": self.myid}
                )
                await session.commit()
                logger.info(f"【{self.cookie_id}】已清除Token缓存: user_id={self.myid}")
        except Exception as e:
            logger.warning(f"【{self.cookie_id}】清除Token缓存失败: {type(e).__name__}")

    # ==================== Cookie更新 ====================

    async def update_config_cookies(self):
        """更新数据库中的cookies（不会覆盖账号密码等其他字段）"""
        try:
            # 更新数据库中的Cookie
            if hasattr(self.parent, 'cookie_id') and self.cookie_id:
                try:
                    # 获取当前Cookie的用户ID，避免在刷新时改变所有者
                    current_user_id = None
                    if hasattr(self.parent, 'user_id') and self.parent.user_id:
                        current_user_id = self.parent.user_id

                    logger.info(f"【{self.cookie_id}】保存 Cookie 更新（值已脱敏）")
                    # 使用 update_cookie_account_info 避免覆盖其他字段
                    success = await update_account_cookies_in_db(
                        self.cookie_id, 
                        self.cookies_str,
                        owner_id=current_user_id,
                    )
                    if not success:
                        logger.warning(f"更新Cookie到数据库失败: {self.cookie_id}")
                    else:
                        logger.warning(f"已更新Cookie到数据库: {self.cookie_id}")
                except Exception as e:
                    logger.error(f"更新数据库Cookie失败: {self._safe_str(e)}")
                    await self.send_token_refresh_notification(
                        f"数据库Cookie更新失败: {type(e).__name__}", "db_update_failed"
                    )
            else:
                logger.warning("Cookie ID不存在，无法更新数据库")
                await self.send_token_refresh_notification("Cookie ID不存在，无法更新数据库", "cookie_id_missing")

        except Exception as e:
            logger.error(f"更新Cookie失败: {self._safe_str(e)}")
            await self.send_token_refresh_notification(
                f"Cookie更新失败: {type(e).__name__}", "cookie_update_failed"
            )

    # ==================== 滑块验证检测 ====================

    def need_captcha_verification(self, res_json: dict) -> bool:
        """检查响应是否需要滑块验证"""
        try:
            if not isinstance(res_json, dict):
                return False

            # 检查返回的错误信息
            ret_value = res_json.get('ret', [])
            logger.debug(f"【{self.cookie_id}】检查滑块验证响应: ret={list(ret_value)[:3]}")
            if not ret_value:
                return False

            # 检查是否包含需要验证的关键词
            captcha_keywords = [
                'FAIL_SYS_USER_VALIDATE',  # 用户验证失败
                'RGV587_ERROR',            # 风控错误
                '哎哟喂,被挤爆啦',          # 被挤爆了
                '哎哟喂，被挤爆啦',         # 被挤爆了（中文逗号）
                '挤爆了',                  # 挤爆了
                '请稍后重试',              # 请稍后重试
                'punish?x5secdata',        # 惩罚页面
                'captcha',                 # 验证码
            ]

            error_msg = str(ret_value[0]) if ret_value else ''

            # 检查错误信息是否包含需要验证的关键词
            for keyword in captcha_keywords:
                if keyword in error_msg:
                    logger.info(f"【{self.cookie_id}】检测到需要滑块验证的关键词: {keyword}")
                    return True

            # 检查data字段中是否包含验证URL
            data = res_json.get('data', {})
            if isinstance(data, dict) and 'url' in data:
                url = data.get('url', '')
                if 'punish' in url or 'captcha' in url or 'validate' in url:
                    logger.info(f"【{self.cookie_id}】检测到验证链接（内容已脱敏）")
                    return True

            return False

        except Exception as e:
            logger.error(f"【{self.cookie_id}】检查是否需要滑块验证时出错: {self._safe_str(e)}")
            return False


    # ==================== 滑块验证处理 ====================

    def _request_captcha_url_sync(self) -> Optional[str]:
        """同步重新请求 token 接口，提取一个新鲜的滑块验证链接。

        说明：滑块验证在独立线程中执行（asyncio.to_thread），而浏览器需要等待并发槽位/
        账号锁并完成启动，期间最初拿到的 punish?x5secdata 链接极易过期，导致页面显示
        "抱歉，页面访问出现了问题"。本方法在浏览器就绪后被回调，使用同步 requests 重新
        触发一次 token 接口，拿到最新的验证链接再交给浏览器导航，从源头规避链接过期。

        Returns:
            新的验证 URL；若接口已不再要求验证或解析失败则返回 None（此时沿用原链接）。
        """
        try:
            from app.services.captcha.slider_stealth import CAPTCHA_NOT_REQUIRED

            # 幂等缓存：本轮若已确认 token 可用，直接返回哨兵，绝不重复请求 token 接口。
            # 这样即便 run()/兜底编排层多次回调本方法，也只会真正请求一次，避免频繁调用。
            if getattr(self, '_refetch_token_ok', False):
                return CAPTCHA_NOT_REQUIRED

            logger.info(f"【{self.cookie_id}】浏览器就绪，重新请求新鲜的滑块验证链接...")
            # 与远程过滑块接口共用同一份"凭 Cookie 重取链接"逻辑（common.token_refetch）
            res = request_fresh_captcha_url(
                self.cookie_id, self.cookies, self.cookies_str, self.device_id
            )

            # 风控已解除、token 直接可用：缓存结果并返回哨兵，让上层提前结束滑块流程、直接采用新 token
            if res.get("token_ok"):
                try:
                    self._refetch_token_ok = True
                    self._refetch_new_token = res.get("new_token")
                    # 捕获接口可能下发的刷新后 cookie
                    self._refetch_new_cookies = res.get("new_cookies") or {}
                except Exception:
                    pass
                return CAPTCHA_NOT_REQUIRED

            fresh_url = res.get("fresh_url")
            if fresh_url:
                return fresh_url

            # 未返回新链接：沿用原链接
            return None
        except Exception as e:
            logger.warning(f"【{self.cookie_id}】重新获取滑块验证链接失败，沿用原链接: {self._safe_str(e)}")
            return None

    async def _load_remote_captcha_config(self) -> dict | None:
        """读取全局"远程过滑块"配置（system_settings，仅管理员可配）。

        Returns:
            dict {url, secret, pass_cookies, device_id}；未配置或读取失败返回 None（此时走本机逻辑）。
            - pass_cookies 为 True 时表示"调用远程接口时传递账号 Cookie"（默认关闭）；
            - device_id 仅在 pass_cookies 开启时一并下发，供远程端在链接过期时重取新链接。
        """
        try:
            from common.db.session import async_session_maker
            from common.models.system_setting import SystemSetting
            from sqlalchemy import select

            async with async_session_maker() as session:
                rows = (await session.execute(
                    select(SystemSetting).where(
                        SystemSetting.key.in_(
                            [
                                "captcha.remote_service_url",
                                "captcha.remote_secret_key",
                                "captcha.remote_pass_cookies",
                            ]
                        )
                    )
                )).scalars().all()
            m = {r.key: (r.value or "") for r in rows}
            url = (m.get("captcha.remote_service_url") or "").strip()
            secret = (m.get("captcha.remote_secret_key") or "").strip()
            pass_cookies = (m.get("captcha.remote_pass_cookies") or "").strip().lower() == "true"
            if url and secret:
                return {
                    "url": url,
                    "secret": secret,
                    "pass_cookies": pass_cookies,
                    # 仅开启开关时下发 device_id，未开启则不携带任何账号信息
                    "device_id": (self.device_id or "") if pass_cookies else "",
                }
        except Exception as e:
            logger.warning(f"【{self.cookie_id}】读取远程过滑块配置失败（走本机逻辑）: {self._safe_str(e)}")
        return None

    async def _load_browser_captcha_config(self) -> dict:
        """读取风控页保存的浏览器模式与有界人工接管窗口配置。"""
        from app.core.config import get_settings
        from common.services.captcha.runtime_config import (
            load_captcha_browser_runtime_config,
        )

        settings = get_settings()
        return await load_captcha_browser_runtime_config(
            default_headless=bool(settings.browser_headless),
            default_manual_takeover_seconds=float(
                settings.captcha_manual_takeover_seconds
            ),
        )

    async def handle_captcha_verification(self, res_json: dict) -> str:
        """处理滑块验证，返回新的cookies字符串"""
        try:
            import os
            
            # 检查消息接收冷却时间 - 收到消息后5分钟内不执行滑块验证
            current_time = time.time()
            time_since_last_message = current_time - self.last_message_received_time
            if self.last_message_received_time > 0 and time_since_last_message < self.message_cookie_refresh_cooldown:
                remaining_time = self.message_cookie_refresh_cooldown - time_since_last_message
                remaining_minutes = int(remaining_time // 60)
                remaining_seconds = int(remaining_time % 60)
                logger.info(f"【{self.cookie_id}】收到消息后冷却中，暂停滑块验证，还需等待 {remaining_minutes}分{remaining_seconds}秒")
                return None
            
            logger.info(f"【{self.cookie_id}】开始处理滑块验证...")

            # 获取验证URL
            verification_url = None
            data = res_json.get('data', {})
            if isinstance(data, dict) and 'url' in data:
                verification_url = data.get('url')

            if not verification_url:
                logger.info(f"【{self.cookie_id}】未找到验证URL，认为不需要滑块验证")
                return None

            logger.info(f"【{self.cookie_id}】已收到滑块验证链接（内容已脱敏）")

            browser_runtime = await self._load_browser_captcha_config()
            browser_headless = bool(browser_runtime["headless"])
            keep_challenge_open = bool(browser_runtime["keep_challenge_open"])
            use_external_wsl_chrome = bool(
                browser_runtime["use_external_wsl_chrome"]
            )
            browser_mode = (
                "WSL Chrome（有头外部CDP）"
                if use_external_wsl_chrome
                else ("无头" if browser_headless else "可见")
            )
            keep_label = "保留人工接管窗口" if keep_challenge_open else "不保留人工接管窗口"
            
            # 记录风控日志
            log_id = None
            captcha_start_time = time.time()
            try:
                from common.db.compat import db_manager
                log_id = db_manager.add_risk_control_log(
                    cookie_id=self.cookie_id,
                    event_type='slider_captcha',
                    event_description=(
                        f'触发场景: Token刷新; 浏览器: {browser_mode}; '
                        f'{keep_label}; 控制方式: CDP; 验证链接已脱敏'
                    ),
                    processing_status='processing'
                )
                if log_id:
                    logger.info(f"【{self.cookie_id}】风控日志记录成功，ID: {log_id}")
            except Exception as log_e:
                logger.error(f"【{self.cookie_id}】记录风控日志失败: {type(log_e).__name__}")

            try:
                from app.services.captcha.slider_stealth import run_slider_verification_with_fallback

                # 重置"重取链接时 token 已可用"标志，避免读到上一次的残留值
                self._refetch_token_ok = False
                self._refetch_new_token = None
                self._refetch_new_cookies = {}

                # 读取全局"远程过滑块"配置（system_settings，仅管理员可配）。
                # 配置了则优先走远程接口；远程超时/不可用时回退本机逻辑。
                remote_config = await self._load_remote_captcha_config()
                if use_external_wsl_chrome:
                    # The explicit WSL-browser mode is authoritative and must
                    # not enter the configured remote-solver path first.
                    remote_config = None

                # 风控浏览器运行在独立子进程。ThreadPoolExecutor 不能中止正在执行的
                # Playwright/DrissionPage 调用；子进程超时或取消时会连同浏览器子进程树
                # 一起结束，避免继续占用账号锁、并发槽位或服务线程池。
                # run_slider_verification_with_fallback: 远程(可选)→真人/主引擎(Playwright)→DrissionPage 兜底
                # 返回 (是否成功, cookies, 通过引擎: remote/real_mouse/playwright/drissionpage/None)
                from app.core.config import get_settings
                from common.services.captcha.runtime_config import (
                    EXTERNAL_WSL_CHROME_LOCK_ID,
                )
                total_timeout = max(1.0, get_settings().captcha_risk_total_timeout_seconds)
                try:
                    success, cookies, captcha_engine = await run_isolated_browser_task(
                        run_slider_verification_with_fallback,
                        f"{self.cookie_id}",
                        verification_url,
                        True,   # enable_learning
                        browser_headless,
                        20,     # browser_timeout（主引擎）
                        self.cookies_str,  # existing_cookies_str，供 DrissionPage 兜底注入
                        None,   # 子进程不可安全调用父进程的数据库/Token 回调
                        remote_config,  # 远程过滑块配置 (url, secret) | None
                        manual_takeover_seconds=float(
                            browser_runtime["manual_takeover_seconds"]
                        ),
                        fallback_headless=browser_headless,
                        use_external_wsl_chrome=use_external_wsl_chrome,
                        timeout=total_timeout,
                        account_id=(
                            EXTERNAL_WSL_CHROME_LOCK_ID
                            if use_external_wsl_chrome
                            else str(self.cookie_id)
                        ),
                    )
                except BrowserTaskTimeoutError:
                    captcha_duration = time.time() - captcha_start_time
                    logger.error(f"【{self.cookie_id}】滑块验证总超时（{total_timeout:.0f}秒）")
                    self._update_risk_log(
                        log_id,
                        "timed_out",
                        f"滑块验证总超时（{total_timeout:.0f}秒），任务已结束，耗时: {captcha_duration:.2f}秒",
                    )
                    return None

                # 重取链接时发现 token 已可用（风控解除，无需滑块）：直接采用，跳过滑块结果处理。
                # 合并接口可能下发的刷新 cookie，并返回 cookies_str，让上层 refresh_token
                # 清缓存后重试 token 刷新（此时风控已解除，会直接成功）。
                if getattr(self, '_refetch_token_ok', False):
                    logger.info(f"【{self.cookie_id}】滑块流程中检测到 token 已可用，直接采用，跳过滑块验证")
                    try:
                        if getattr(self, '_refetch_new_cookies', None):
                            self.cookies.update(self._refetch_new_cookies)
                            self.cookies_str = '; '.join([f"{k}={v}" for k, v in self.cookies.items()])
                            await self.update_config_cookies()
                            logger.info(f"【{self.cookie_id}】已合并重取 token 时下发的刷新 cookie")
                    except Exception as merge_e:
                        logger.warning(f"【{self.cookie_id}】合并重取 cookie 失败（可忽略）: {self._safe_str(merge_e)}")

                    captcha_duration = time.time() - captcha_start_time
                    self._update_risk_log(
                        log_id,
                        'processing',
                        f'重取验证链接时检测到可用会话，等待 Token 验证，耗时: {captcha_duration:.2f}秒',
                    )
                    self._pending_risk_log_id = log_id

                    self._refetch_token_ok = False
                    return self.cookies_str

                if success and cookies:
                    logger.info(f"【{self.cookie_id}】滑块视觉验证完成，开始校验凭据变化")
                    captcha_duration = time.time() - captcha_start_time

                    # 只提取 x5sec 相关 cookie。视觉动作完成并不等于风控解除；
                    # 必须至少有一个 x5 值实际改变，且稍后的 Token API 验证成功。
                    updated_cookies = self.cookies.copy()
                    new_cookie_count = 0
                    updated_cookie_count = 0
                    x5sec_cookies = {}

                    for cookie_name, cookie_value in cookies.items():
                        cookie_name_lower = cookie_name.lower()
                        if cookie_name_lower.startswith('x5') or 'x5sec' in cookie_name_lower:
                            x5sec_cookies[cookie_name] = cookie_value

                    changed_x5_names = x5_cookie_changes(self.cookies, x5sec_cookies)
                    logger.info(
                        f"【{self.cookie_id}】滑块返回 {len(x5sec_cookies)} 个 x5 名称，"
                        f"实际变化 {len(changed_x5_names)} 个"
                    )

                    # 滑块视觉验证通过但未下发任何 x5* cookie：服务端实际并未放行（典型场景为
                    # 浏览器/HTTP 出口 IP 不一致或风控环境异常）。若仍按"成功"返回 cookies_str，
                    # 上层 refresh_token 会认为滑块成功并立即重试 token 刷新，但 cookies 实际未变，
                    # token 接口必然再次返回 FAIL_SYS_USER_VALIDATE → 又触发滑块，形成死循环。
                    # 这里显式判定失败，让上层走 failed_captcha 分支（不计入禁用计数），
                    # 避免账号被误累加 _token_fetch_failures 直至 10 次自动禁用。
                    if not x5sec_cookies:
                        logger.error(
                            f"【{self.cookie_id}】滑块视觉验证通过但未获取到任何 x5 相关 cookie，"
                            f"判定为失败（浏览器返回的 cookies: {list(cookies.keys())}）"
                        )
                        captcha_duration = time.time() - captcha_start_time
                        if log_id:
                            try:
                                from common.db.compat import db_manager
                                db_manager.update_risk_control_log(
                                    log_id=log_id,
                                    processing_status='failed',
                                    processing_result=(
                                        f'滑块视觉通过但未下发 x5sec cookie（疑似环境/IP 风控），'
                                        f'耗时: {captcha_duration:.2f}秒'
                                    ),
                                )
                            except Exception as update_e:
                                logger.error(f"【{self.cookie_id}】更新风控日志失败: {type(update_e).__name__}")
                        return None

                    if not changed_x5_names:
                        logger.warning(
                            f"【{self.cookie_id}】滑块视觉完成但 x5 凭据未变化，风控尚未解除"
                        )
                        self._update_risk_log(
                            log_id,
                            'failed',
                            f'滑块动作完成但 x5 凭据未变化，风控未解除，耗时: {captcha_duration:.2f}秒',
                            captcha_engine=captcha_engine,
                        )
                        return None

                    for cookie_name, cookie_value in x5sec_cookies.items():
                        if cookie_name in updated_cookies:
                            if updated_cookies[cookie_name] != cookie_value:
                                updated_cookies[cookie_name] = cookie_value
                                updated_cookie_count += 1
                        else:
                            updated_cookies[cookie_name] = cookie_value
                            new_cookie_count += 1

                    cookies_str = "; ".join([f"{k}={v}" for k, v in updated_cookies.items()])

                    # 更新数据库
                    try:
                        old_cookies_str = self.cookies_str
                        old_cookies_dict = self.cookies.copy()

                        self.cookies_str = cookies_str
                        self.cookies = updated_cookies
                        
                        await self.update_config_cookies()
                        logger.info(
                            f"【{self.cookie_id}】x5 凭据已保存: 新增{new_cookie_count}个, 更新{updated_cookie_count}个；"
                            "等待 Token 验证"
                        )
                        engine_label_map = {
                            'drissionpage': '兜底引擎(DrissionPage)',
                            'real_mouse': '真人鼠标引擎(RealMouse)',
                            'remote': '远程接口(Remote)',
                            'playwright': '主引擎(Playwright)',
                            'wsl_chrome': 'WSL Chrome(外部CDP)',
                        }
                        engine_label = engine_label_map.get(captcha_engine, '主引擎(Playwright)')
                        self._update_risk_log(
                            log_id,
                            'processing',
                            (
                                f'滑块动作完成（{engine_label}），x5 凭据已变化；'
                                f'开始 Token 验证，耗时: {captcha_duration:.2f}秒'
                            ),
                            captcha_engine=captcha_engine,
                        )
                        self._pending_risk_log_id = log_id

                    except Exception as update_e:
                        logger.error(f"【{self.cookie_id}】自动更新数据库cookies失败: {self._safe_str(update_e)}")
                        self.cookies_str = old_cookies_str
                        self.cookies = old_cookies_dict
                        self._update_risk_log(
                            log_id,
                            'error',
                            f'滑块动作完成但凭据保存失败，耗时: {captcha_duration:.2f}秒',
                        )
                        return None

                    return cookies_str
                else:
                    logger.error(f"【{self.cookie_id}】滑块验证失败")
                    
                    # 更新风控日志为失败状态
                    captcha_duration = time.time() - captcha_start_time
                    if log_id:
                        try:
                            from common.db.compat import db_manager
                            db_manager.update_risk_control_log(
                                log_id=log_id,
                                processing_status='failed',
                                processing_result=f'滑块验证失败，耗时: {captcha_duration:.2f}秒'
                            )
                        except Exception as update_e:
                            logger.error(f"【{self.cookie_id}】更新风控日志失败: {type(update_e).__name__}")
                    
                    return None

            except ImportError as import_e:
                logger.error(f"【{self.cookie_id}】滑块验证导入失败: {type(import_e).__name__}")
                
                # 更新风控日志为异常状态
                if log_id:
                    try:
                        from common.db.compat import db_manager
                        db_manager.update_risk_control_log(
                            log_id=log_id,
                            processing_status='error',
                            error_message='滑块验证模块未安装'
                        )
                    except Exception:
                        pass
                
                await self.send_token_refresh_notification(
                    f"滑块验证功能不可用，请安装Playwright",
                    "captcha_dependency_missing"
                )
                return None

            except asyncio.CancelledError:
                # 任务被取消，记录日志并重新抛出
                logger.warning(f"【{self.cookie_id}】滑块验证任务被取消")
                captcha_duration = time.time() - captcha_start_time
                if log_id:
                    try:
                        from common.db.compat import db_manager
                        db_manager.update_risk_control_log(
                            log_id=log_id,
                            processing_status='cancelled',
                            processing_result=f'任务被取消，耗时: {captcha_duration:.2f}秒'
                        )
                    except Exception:
                        pass
                raise

            except Exception as stealth_e:
                logger.error(f"【{self.cookie_id}】滑块验证异常: {self._safe_str(stealth_e)}")
                
                # 更新风控日志为异常状态
                captcha_duration = time.time() - captcha_start_time
                if log_id:
                    try:
                        from common.db.compat import db_manager
                        db_manager.update_risk_control_log(
                            log_id=log_id,
                            processing_status='error',
                            processing_result=f'滑块验证异常，耗时: {captcha_duration:.2f}秒',
                            error_message=self._safe_str(stealth_e)
                        )
                    except Exception:
                        pass
                
                return None

        except asyncio.CancelledError:
            logger.warning(f"【{self.cookie_id}】处理滑块验证时任务被取消")
            raise
        except Exception as e:
            logger.error(f"【{self.cookie_id}】处理滑块验证时出错: {self._safe_str(e)}")
            return None

    # ==================== Cookie更新并重启 ====================

    async def update_cookies_and_restart(self, new_cookies_str: str):
        """更新cookies并重启任务"""
        try:
            logger.info(f"【{self.cookie_id}】开始更新cookies并重启任务...")

            if not new_cookies_str or not new_cookies_str.strip():
                logger.error(f"【{self.cookie_id}】新cookies为空，无法更新")
                return False

            try:
                new_cookies_dict = trans_cookies(new_cookies_str)
                if not new_cookies_dict:
                    logger.error(f"【{self.cookie_id}】新cookies解析失败")
                    return False
            except Exception as parse_e:
                logger.error(f"【{self.cookie_id}】新cookies解析异常: {self._safe_str(parse_e)}")
                return False

            # 合并cookies
            current_cookies_dict = trans_cookies(self.cookies_str)
            merged_cookies_dict = current_cookies_dict.copy()

            for key, value in new_cookies_dict.items():
                merged_cookies_dict[key] = value

            merged_cookies_str = '; '.join([f"{k}={v}" for k, v in merged_cookies_dict.items()])

            # 更新实例cookies
            self.cookies_str = merged_cookies_str
            self.cookies = merged_cookies_dict

            # 更新数据库
            await self.update_config_cookies()
            logger.info(f"【{self.cookie_id}】cookies已更新到数据库")

            # Cookie已变更，清除旧的Token缓存（新Cookie需要重新获取Token）
            await self._delete_cached_token()

            # 重启实例
            await self.restart_instance("Cookie更新后重启")
            return True

        except Exception as e:
            logger.error(f"【{self.cookie_id}】更新cookies并重启失败: {self._safe_str(e)}")
            return False


    # ==================== Token刷新核心逻辑 ====================

    async def refresh_token(self, captcha_retry_count: int = 0, token_expiry_retry_count: int = 0):
        """刷新token
        
        Args:
            captcha_retry_count: 滑块验证重试次数，用于防止无限递归
            token_expiry_retry_count: 令牌过期重试次数（FAIL_SYS_TOKEN_EXOIRED/EXPIRED），用于防止无限重试
        """
        notification_sent = False
        
        try:
            # 检查账号是否已禁用
            from app.services.captcha.concurrency import should_skip_account
            if should_skip_account(self.cookie_id):
                logger.warning(f"【{self.cookie_id}】账号已禁用，跳过token刷新")
                return None
            
            logger.info(f"【{self.cookie_id}】开始刷新token... (滑块验证重试次数: {captcha_retry_count})")
            self.last_token_refresh_status = "started"

            # 风控断路只允许由可信登录事件解锁。普通 MTOP 失败响应也会轮换
            # Cookie 并写库，不能把任意 Cookie 字符串变化当作重新认证。
            account_info = None
            try:
                account_info = await self._load_account_info()
                if account_info:
                    self._observe_credential_generation(
                        account_info.get("credential_generation")
                    )
                    if captcha_retry_count == 0 and account_info.get("cookie_value"):
                        new_cookies_str = account_info["cookie_value"]
                        if new_cookies_str != self.cookies_str:
                            logger.info(f"【{self.cookie_id}】检测到数据库中的cookie已更新，重新加载cookie")
                            self.cookies_str = new_cookies_str
                            self.cookies = trans_cookies(self.cookies_str)
                            logger.warning(f"【{self.cookie_id}】Cookie已从数据库重新加载")
            except Exception as reload_e:
                logger.warning(
                    f"【{self.cookie_id}】从数据库读取认证代次或Cookie失败，"
                    f"继续使用当前凭据: {self._safe_str(reload_e)}"
                )

            credential_fingerprint = self._credential_fingerprint()
            if not self._risk_recovery.can_attempt(
                now=time.time(), credential_fingerprint=credential_fingerprint
            ):
                self.parent.risk_cooldown_until = self._risk_recovery.cooldown_until
                self.parent.risk_failure_count = self._risk_recovery.failure_count
                if self._risk_recovery.requires_manual_recovery(
                    credential_fingerprint=credential_fingerprint
                ):
                    self.parent.risk_recovery_state = "authentication_required"
                    self.last_token_refresh_status = "authentication_required"
                    logger.warning(f"【{self.cookie_id}】风险恢复达到上限，等待凭据变化或人工启动")
                else:
                    self.parent.risk_recovery_state = "risk_cooldown"
                    self.last_token_refresh_status = "risk_cooldown"
                    logger.info(f"【{self.cookie_id}】风险恢复冷却中，跳过本次 Token 请求")
                return None
            
            # 检查数据库Token缓存（仅首次调用时，滑块重试/令牌过期重试时跳过）
            if captcha_retry_count == 0 and token_expiry_retry_count == 0:
                cached = await self._get_cached_token()
                if cached:
                    cached_token = cached['token']
                    cached_device_id = cached['device_id']
                    # 恢复device_id，确保后续注册用同一个
                    self.parent.device_id = cached_device_id
                    self.current_token = cached_token
                    self.last_token_refresh_time = time.time()
                    self.last_token_refresh_status = "success_from_cache"
                    logger.info(f"【{self.cookie_id}】使用数据库缓存的Token和Device ID")
                    logger.info(f"【{self.cookie_id}】缓存Token已恢复（长度={len(cached_token)}）")
                    logger.info(f"【{self.cookie_id}】缓存Device ID已恢复")
                    return cached_token
            self.restarted_in_browser_refresh = False

            # 检查滑块验证重试次数
            if captcha_retry_count >= self.max_captcha_verification_count:
                logger.error(f"【{self.cookie_id}】滑块验证重试次数已达上限 ({self.max_captcha_verification_count})，停止重试")
                await self.send_token_refresh_notification(
                    f"滑块验证重试次数已达上限，请手动处理",
                    "captcha_max_retries_exceeded"
                )
                notification_sent = True
                self._enter_risk_cooldown("failed_captcha_max_retries")
                return None

            # 检查消息接收冷却时间
            current_time = time.time()
            time_since_last_message = current_time - self.last_message_received_time
            if self.last_message_received_time > 0 and time_since_last_message < self.message_cookie_refresh_cooldown:
                remaining_time = self.message_cookie_refresh_cooldown - time_since_last_message
                remaining_minutes = int(remaining_time // 60)
                remaining_seconds = int(remaining_time % 60)
                logger.info(f"【{self.cookie_id}】收到消息后冷却中，放弃本次token刷新，还需等待 {remaining_minutes}分{remaining_seconds}秒")
                self.last_token_refresh_status = "skipped_cooldown"
                return None

            # 数据库 Cookie 已在断路判断前加载，以便新的人工登录代次可以解锁。
            logger.info(f"【{self.cookie_id}】开始执行Cookie刷新任务...")
            if captcha_retry_count > 0:
                logger.warning(f"【{self.cookie_id}】滑块验证重试中，跳过从数据库重新加载Cookie，使用内存中已更新的Cookie")

            # 生成时间戳
            timestamp = str(int(time.time() * 1000))

            params = {
                'jsv': '2.7.2',
                'appKey': '34839810',
                't': timestamp,
                'sign': '',
                'v': '1.0',
                'type': 'originaljson',
                'accountSite': 'xianyu',
                'dataType': 'json',
                'timeout': '20000',
                'api': 'mtop.taobao.idlemessage.pc.login.token',
                'sessionOption': 'AutoLoginOnly',
                'dangerouslySetWindvaneParams': '%5Bobject%20Object%5D',
                'smToken': 'token',
                'queryToken': 'sm',
                'sm': 'sm',
                'spm_cnt': 'a21ybx.im.0.0',
                'spm_pre': 'a21ybx.home.sidebar.1.4c053da6vYwnmf',
                'log_id': '4c053da6vYwnmf'
            }
            data_val = '{"appKey":"444e9908a51d1cb236a27862abc769c9","deviceId":"' + self.device_id + '"}'
            data = {'data': data_val}

            # 获取token（使用已解析的self.cookies，避免重复解析）
            token = self.cookies.get('_m_h5_tk', '').split('_')[0] if self.cookies.get('_m_h5_tk') else ''
            sign = generate_sign(params['t'], token, data_val)
            params['sign'] = sign

            # 请求头与验证码浏览器、WebSocket 注册共用同一 Chrome 身份。
            headers = self._build_token_request_headers(self.cookies_str)

            api_url = 'https://h5api.m.goofish.com/h5/mtop.taobao.idlemessage.pc.login.token/1.0/'
            
            logger.info(f"【{self.cookie_id}】发起Token刷新API请求: {api_url}")
            request_start_time = time.time()
            
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    api_url,
                    params=params,
                    data=data,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=30)
                ) as response:
                    request_duration = time.time() - request_start_time
                    logger.info(f"【{self.cookie_id}】Token刷新API响应: 状态码={response.status}, 耗时={request_duration:.2f}秒")
                    res_json = await response.json()
                    # 响应可能包含 accessToken/refreshToken，绝不能写入日志。
                    logger.info(f"【{self.cookie_id}】Token刷新响应已收到（不记录凭据内容）")

                    # 检查并更新Cookie
                    if 'set-cookie' in response.headers:
                        new_cookies = {}
                        for cookie in response.headers.getall('set-cookie', []):
                            if '=' in cookie:
                                name, value = cookie.split(';')[0].split('=', 1)
                                new_cookies[name.strip()] = value.strip()

                        if new_cookies:
                            self.cookies.update(new_cookies)
                            self.cookies_str = '; '.join([f"{k}={v}" for k, v in self.cookies.items()])
                            await self.update_config_cookies()
                            logger.warning("已更新Cookie到数据库")

                    if isinstance(res_json, dict):
                        ret_value = res_json.get('ret', [])
                        if any('SUCCESS::调用成功' in ret for ret in ret_value):
                            if 'data' in res_json and 'accessToken' in res_json['data']:
                                new_token = res_json['data']['accessToken']
                                self.current_token = new_token
                                self.last_token_refresh_time = time.time()
                                self.parent.last_message_received_time = 0
                                logger.warning(f"【{self.cookie_id}】Token刷新成功，已重置消息接收时间标识")
                                logger.info(f"【{self.cookie_id}】Token刷新成功（Token长度={len(new_token)}）")
                                self.last_token_refresh_status = "success"
                                self._risk_recovery.reset()
                                self.parent.risk_recovery_state = "ready"
                                self.parent.risk_cooldown_until = 0.0
                                self.parent.risk_failure_count = 0
                                self.parent.risk_failure_reason = None
                                self._settle_pending_risk_log(
                                    "success",
                                    "Token 验证成功，风控已解除并取得有效 IM Token",
                                )
                                # 缓存token和device_id到数据库
                                await self._set_cached_token(new_token, self.device_id)
                                return new_token

                    # 检查是否需要滑块验证
                    if self.need_captcha_verification(res_json):
                        logger.warning(f"【{self.cookie_id}】检测到需要滑块验证，开始处理...")
                        self._settle_pending_risk_log(
                            "failed",
                            "Token 验证后仍被风控拒绝，未取得有效 IM Token",
                        )
                        
                        try:
                            captcha_start_time = time.time()
                            new_cookies_str = await self.handle_captcha_verification(res_json)
                            captcha_duration = time.time() - captcha_start_time

                            if new_cookies_str:
                                logger.info(f"【{self.cookie_id}】滑块验证成功，准备重新刷新token...")
                                # 滑块验证成功后，清除旧缓存并重新获取token
                                await self._delete_cached_token()
                                return await self.refresh_token(captcha_retry_count=captcha_retry_count + 1)
                            else:
                                logger.error(f"【{self.cookie_id}】滑块验证失败")
                                notification_sent = True
                                self._enter_risk_cooldown("failed_captcha")
                                self.current_token = None
                                await self._delete_cached_token()
                                return None
                        except Exception as captcha_e:
                            logger.error(f"【{self.cookie_id}】滑块验证处理异常: {self._safe_str(captcha_e)}")
                            notification_sent = True
                            self._enter_risk_cooldown("failed_captcha_exception")
                            self.current_token = None
                            await self._delete_cached_token()
                            return None

                    # 检查是否包含"Session过期"（仅Session过期触发密码登录，令牌过期不触发）
                    if isinstance(res_json, dict):
                        res_json_str = json.dumps(res_json, ensure_ascii=False, separators=(',', ':'))
                        if 'Session过期' in res_json_str:
                            refresh_result = await self.try_password_login_refresh("Session过期")
                            
                            if refresh_result == "no_credentials":
                                # 未配置密码，禁用账号
                                logger.debug(f"【{self.cookie_id}】Session过期且未配置密码，立即禁用账号")
                                
                                # 自动禁用账号
                                try:
                                    from common.db.compat import db_manager
                                    db_manager.disable_account(self.cookie_id, reason="账号已掉线且未配置账号密码，自动禁用")
                                    logger.warning(f"【{self.cookie_id}】账号已自动禁用")
                                except Exception as disable_e:
                                    logger.error(f"【{self.cookie_id}】自动禁用账号失败: {self._safe_str(disable_e)}")
                                
                                notification_sent = True
                                return None
                            elif refresh_result == True:
                                # 刷新成功，清除旧缓存并重新获取token
                                await self._delete_cached_token()
                                return await self.refresh_token(captcha_retry_count + 1)
                            elif refresh_result == "skipped_cooldown":
                                # 密码登录冷却期内跳过：包括「上次登录冷却 300 秒内」与「账密错误
                                # 冷却 5 小时内」两种确定性可恢复状态。账号本身一切正常，只是
                                # 当下不能立即用密码登录刷新 cookie，应等待冷却结束 / 用户修正
                                # 账密。标记为 skipped_cooldown（main 循环 non_counted_statuses
                                # 已包含此状态，不计入 _token_fetch_failures，避免被自动禁用）。
                                self.last_token_refresh_status = "skipped_cooldown"
                                self.current_token = None
                                await self._delete_cached_token()
                                return None
                            else:
                                # 刷新失败（密码登录真实失败：账号信息缺失等）
                                notification_sent = True
                                self.last_token_refresh_status = "failed_session_expired"
                                self.current_token = None
                                await self._delete_cached_token()
                                return None

                    # FAIL_SYS_TOKEN_EXOIRED/EXPIRED：允许自动重试一次
                    try:
                        if isinstance(res_json, dict) and token_expiry_retry_count < 1:
                            ret_value = res_json.get('ret', []) or []
                            ret_str = json.dumps(ret_value, ensure_ascii=False)
                            if 'FAIL_SYS_TOKEN_EXOIRED' in ret_str or 'FAIL_SYS_TOKEN_EXPIRED' in ret_str:
                                logger.warning(f"【{self.cookie_id}】检测到令牌过期，准备重试一次: {ret_value}")
                                await asyncio.sleep(0.5)
                                return await self.refresh_token(
                                    captcha_retry_count=captcha_retry_count,
                                    token_expiry_retry_count=token_expiry_retry_count + 1,
                                )
                    except Exception as retry_e:
                        logger.warning(f"【{self.cookie_id}】令牌过期重试判断异常: {self._safe_str(retry_e)}")

                    safe_ret = list(res_json.get('ret', []) or [])[:3] if isinstance(res_json, dict) else []
                    logger.error(f"【{self.cookie_id}】Token刷新失败: ret={safe_ret}")
                    self.current_token = None
                    self.last_token_refresh_status = "failed_api"
                    self._settle_pending_risk_log(
                        "failed",
                        "Token 验证失败，未取得有效 IM Token，风控未解除",
                    )
                    await self._delete_cached_token()

                    if not notification_sent:
                        await self.send_token_refresh_notification("Token 刷新业务校验失败", "token_refresh_failed")
                    return None

        except asyncio.TimeoutError:
            logger.error(f"【{self.cookie_id}】Token刷新API请求超时（30秒）")
            self.current_token = None
            self.last_token_refresh_status = "failed_timeout"
            self._settle_pending_risk_log(
                "timed_out",
                "Token 验证超时，无法确认风控是否解除",
            )
            # 超时属于网络问题，不代表 token 失效，保留数据库缓存 token 供下次重试，避免误删后被迫走滑块
            return None
        except aiohttp.ClientError as e:
            logger.error(f"【{self.cookie_id}】Token刷新网络错误: {type(e).__name__}")
            self.current_token = None
            self.last_token_refresh_status = "failed_network"
            self._settle_pending_risk_log(
                "failed",
                "Token 验证网络失败，无法确认风控是否解除",
            )
            # 网络错误同样不删数据库缓存 token，保留供下次重试
            return None
        except Exception as e:
            logger.error(f"【{self.cookie_id}】Token刷新异常: {type(e).__name__}: {self._safe_str(e)}")
            self.current_token = None
            self.last_token_refresh_status = "failed_exception"
            self._settle_pending_risk_log(
                "failed",
                "Token 验证异常，无法确认风控是否解除",
            )
            await self._delete_cached_token()

            if not notification_sent:
                await self.send_token_refresh_notification(
                    f"Token刷新异常: {type(e).__name__}", "token_refresh_exception"
                )
            return None

    # ==================== 密码登录刷新 ====================

    async def try_password_login_refresh(self, trigger_reason: str = "令牌/Session过期"):
        """尝试通过密码登录刷新Cookie并重启实例

        每次调用都会写入一条账号登录日志（xy_account_login_logs），便于在
        「日志管理 / 账号登录日志」中复盘登录尝试结果与失败原因。
        """
        logger.warning(f"【{self.cookie_id}】检测到{trigger_reason}，准备刷新Cookie并重启实例...")

        # 记录账号登录日志的辅助变量与函数：在每个出口前调用一次，统一计算耗时
        start_ts = time.time()
        # username 在 account_info 加载后才会被赋值；闭包内只读取，赋值由外层完成
        login_username: str | None = None
        # 接口续期失败原因（在接口续期失败后赋值，供后续日志拼接）
        _api_renew_fail_msg: str = ""

        def _record_login_log(
            login_status: str,
            failure_reason: str | None = None,
            error_message: str | None = None,
            updated_cookie_names: str | None = None,
        ) -> None:
            """记录一条账号登录日志（写日志失败不影响主流程）。"""
            try:
                from common.db.compat import db_manager
                duration_ms = int((time.time() - start_ts) * 1000)
                # 如果接口续期失败了，在 error_message 前拼接续期失败信息
                final_error_message = error_message
                if _api_renew_fail_msg and error_message:
                    final_error_message = f"{_api_renew_fail_msg}，{error_message}"
                db_manager.add_account_login_log(
                    cookie_id=self.cookie_id,
                    login_status=login_status,
                    username=login_username,
                    trigger_reason=trigger_reason,
                    failure_reason=failure_reason,
                    error_message=final_error_message,
                    updated_cookie_names=updated_cookie_names,
                    duration_ms=duration_ms,
                )
            except Exception as log_e:
                logger.warning(f"【{self.cookie_id}】写入账号登录日志失败: {self._safe_str(log_e)}")

        try:
            from common.db.compat import db_manager
            
            # 检查密码登录冷却期
            current_time = time.time()
            last_password_login = self.parent._last_password_login_time.get(self.cookie_id, 0) if hasattr(self.parent, '_last_password_login_time') else 0
            password_login_cooldown = getattr(self.parent, '_password_login_cooldown', 300)
            time_since_last_login = current_time - last_password_login
            
            if last_password_login > 0 and time_since_last_login < password_login_cooldown:
                remaining_time = password_login_cooldown - time_since_last_login
                cooldown_msg = (
                    f"距离上次密码登录仅 {time_since_last_login:.1f} 秒，"
                    f"仍在冷却期内（还需等待 {remaining_time:.1f} 秒），跳过密码登录"
                )
                logger.warning(f"【{self.cookie_id}】{cooldown_msg}")
                _record_login_log("skipped_cooldown", "login_cooldown", cooldown_msg)
                # 返回 "skipped_cooldown" 而非 False，以便上层 refresh_token 把 status 标记为
                # 不计入禁用计数的 "skipped_cooldown"（避免 main 循环每 5 秒一次地累加
                # _token_fetch_failures，1 分钟内达到 10 次后误把账号自动禁用）。
                return "skipped_cooldown"
            
            # 检查账密错误冷却期（5小时）
            password_error_time = self.parent._password_error_cooldown_time.get(self.cookie_id, 0) if hasattr(self.parent, '_password_error_cooldown_time') else 0
            password_error_cooldown = getattr(self.parent, '_password_error_cooldown', 5 * 60 * 60)
            time_since_error = current_time - password_error_time
            
            if password_error_time > 0 and time_since_error < password_error_cooldown:
                remaining_hours = (password_error_cooldown - time_since_error) / 3600
                cooldown_msg = f"账密错误冷却期内（还需等待 {remaining_hours:.1f} 小时），跳过密码登录"
                logger.warning(f"【{self.cookie_id}】{cooldown_msg}")
                _record_login_log("skipped_cooldown", "password_error_cooldown", cooldown_msg)
                # 同上：账密错误已经在第一次发生时立即禁用了账号。当用户手动启用账号后，
                # cookie 仍然 Session 过期；冷却期内跳过密码登录是确定性的可恢复状态
                # （等待用户修正账密 / 等冷却结束），不应该被算作「真实故障」累加禁用计数。
                return "skipped_cooldown"

            logger.info(f"【{self.cookie_id}】{trigger_reason}触发Cookie刷新和实例重启")

            # ====== 优先尝试接口续期（轻量级，无需浏览器） ======
            try:
                from common.services.cookie_renew_api_service import cookie_renew_api_service
                logger.info(f"【{self.cookie_id}】先尝试接口续期（silentHasLogin + setLoginSettings）...")
                logger.info(f"【{self.cookie_id}】开始 Cookie 续期（凭据内容已脱敏）")
                renew_result = await cookie_renew_api_service.renew(self.cookies_str, self.cookie_id)

                # 不管续期是否成功，只要有Cookie字段更新就先写入数据库
                if renew_result.updated_cookie_names:
                    self.cookies_str = renew_result.new_cookies_str
                    self.cookies = trans_cookies(self.cookies_str)
                    await self.update_config_cookies()
                    logger.info(
                        f"【{self.cookie_id}】接口返回Cookie已更新 "
                        f"{len(renew_result.updated_cookie_names)} 个字段："
                        f"{', '.join(renew_result.updated_cookie_names)}"
                    )

                logger.info(f"【{self.cookie_id}】Cookie 续期结束（凭据内容已脱敏）")

                if renew_result.success:
                    # 续期成功（可能是接口续期或浏览器续期），跳过密码登录
                    renew_method_desc = "接口续期" if renew_result.renew_method == "api" else "浏览器续期"
                    logger.info(
                        f"【{self.cookie_id}】{renew_method_desc}成功，跳过密码登录"
                    )
                    log_reason = f"api_renew_success" if renew_result.renew_method == "api" else "browser_renew_success"
                    _record_login_log(
                        "success",
                        log_reason,
                        f"{renew_method_desc}成功，更新了 {len(renew_result.updated_cookie_names)} 个字段："
                        f"{', '.join(renew_result.updated_cookie_names)}，无需密码登录"
                        if renew_result.updated_cookie_names
                        else f"{renew_method_desc}成功，Cookie无变化，无需密码登录",
                        updated_cookie_names=",".join(renew_result.updated_cookie_names) if renew_result.updated_cookie_names else None,
                    )
                    return True
                else:
                    logger.info(
                        f"【{self.cookie_id}】续期未成功"
                        f"（{renew_result.api_message}），"
                        f"继续尝试密码登录..."
                    )
            except Exception as renew_exc:
                logger.warning(
                    f"【{self.cookie_id}】续期异常（不影响后续密码登录）: {self._safe_str(renew_exc)}"
                )

            # ====== 续期未成功，继续原有密码登录流程 ======
            # 标记续期失败原因（闭包变量，_record_login_log 会自动拼接）
            _api_renew_fail_msg = "接口续期和浏览器续期均失败"

            account_info = await self._load_account_info()
            
            if not account_info:
                err_msg = "无法获取账号信息"
                logger.error(f"【{self.cookie_id}】{err_msg}")
                _record_login_log("failed", "account_info_missing", err_msg)
                return False

            # 拿到 username 后赋给闭包变量，确保后续每条日志都带上账号快照
            login_username = (account_info.get('username') or '') or None
            
            # 检查数据库中的cookie是否已经更新
            db_cookie_value = account_info.get('cookie_value', '')
            if db_cookie_value and db_cookie_value != self.cookies_str:
                logger.info(f"【{self.cookie_id}】检测到数据库中的cookie已更新，重新加载cookie")
                self.cookies_str = db_cookie_value
                self.cookies = trans_cookies(self.cookies_str)
                logger.info(f"【{self.cookie_id}】Cookie已从数据库重新加载，跳过密码登录刷新")
                _record_login_log(
                    "success",
                    "cookie_already_updated_externally",
                    "数据库中的Cookie已被外部更新，直接复用，无需密码登录",
                )
                return True
            
            username = account_info.get('username', '')
            password = account_info.get('password', '')
            show_browser = account_info.get('show_browser', False)
            
            if not username or not password:
                err_msg = "未配置用户名或密码，无法自动刷新Cookie"
                logger.warning(f"【{self.cookie_id}】{err_msg}")
                await self.send_token_refresh_notification(
                    f"检测到{trigger_reason}，但未配置用户名或密码，无法自动刷新Cookie",
                    "no_credentials"
                )
                _record_login_log("no_credentials", "no_credentials", err_msg)
                return "no_credentials"  # 返回特殊值表示未配置密码，不触发重启
            
            # 使用 Playwright 登录
            from app.services.captcha.xianyu_slider_stealth import XianyuSliderStealth
            browser_mode = "有头" if show_browser else "无头"
            logger.info(f"【{self.cookie_id}】开始使用{browser_mode}浏览器进行密码登录刷新Cookie...")
            logger.info(f"【{self.cookie_id}】使用账号: {username}")
            
            # 在进入线程前捕获事件循环
            main_loop = asyncio.get_running_loop()
            
            # 同步回调函数（在工作线程中调用）
            def notification_callback_sync(message: str, screenshot_path: str = None, verification_url: str = None):
                try:
                    future = asyncio.run_coroutine_threadsafe(
                        self.send_token_refresh_notification(
                            error_message=message,
                            notification_type="token_refresh",
                            chat_id=None,
                            attachment_path=screenshot_path,
                            verification_url=verification_url
                        ),
                        main_loop
                    )
                    future.result(timeout=10)  # 等待最多10秒
                except Exception as e:
                    logger.warning(f"【{self.cookie_id}】发送通知失败: {type(e).__name__}")
            
            # 把构造函数和登录都放到线程中，避免阻塞事件循环
            def _do_password_login():
                slider = XianyuSliderStealth(user_id=self.cookie_id, enable_learning=False, headless=not show_browser)
                try:
                    return slider.login_with_password_playwright(
                        account=username,
                        password=password,
                        show_browser=show_browser,
                        notification_callback=notification_callback_sync
                    )
                finally:
                    try:
                        slider.close()
                    except Exception:
                        pass
            
            # 密码登录同样驱动浏览器，必须走浏览器任务专用线程池，避免占用默认线程池
            result = await run_browser_task(_do_password_login)
            
            if result:
                logger.info(f"【{self.cookie_id}】密码登录成功，获取到Cookie")
                
                # 密码登录成功，清除旧的Token缓存（新Cookie需要重新获取Token）
                await self._delete_cached_token()
                
                new_cookies_str = '; '.join([f"{k}={v}" for k, v in result.items()])
                # 记录密码登录获取到的新cookies
                logger.info(f"【{self.cookie_id}】密码登录已获取新的 Cookie（凭据内容已脱敏）")
                
                # 记录密码登录时间
                if hasattr(self.parent, '_last_password_login_time'):
                    self.parent._last_password_login_time[self.cookie_id] = time.time()
                logger.warning(f"【{self.cookie_id}】已记录密码登录时间，冷却期 {password_login_cooldown} 秒")
                
                try:
                    await self.send_token_refresh_notification(
                        f"账号密码登录成功，Cookie已获取，准备更新并重启",
                        "password_login_success"
                    )
                except Exception as notify_e:
                    logger.warning(f"【{self.cookie_id}】发送通知失败: {self._safe_str(notify_e)}")
                
                update_success = await self.update_cookies_and_restart(new_cookies_str)
                
                if update_success:
                    logger.info(f"【{self.cookie_id}】Cookie更新并重启任务成功")
                    _record_login_log("success", None, "密码登录成功，Cookie已更新且实例已重启")
                    return True
                else:
                    err_msg = "Cookie更新或实例重启失败（密码登录已成功）"
                    logger.error(f"【{self.cookie_id}】{err_msg}")
                    _record_login_log("failed", "cookie_update_failed", err_msg)
                    return False
                    
            else:
                err_msg = "密码登录失败，未获取到Cookie"
                logger.warning(f"【{self.cookie_id}】{err_msg}")
                _record_login_log("failed", "login_no_cookie_returned", err_msg)
                return False

        except Exception as refresh_e:
            # ============== baxia-punish 风控图形滑块特殊处理 ==============
            # 该异常表示账号本身正常，仅是闲鱼风控系统识别出可疑行为弹了图形验证（如"找两个松鼠"），
            # 处理策略：不禁用账号、设置 5 小时冷却避免反复触发风控、发送特定通知。
            # 必须通过 isinstance 单独识别，避免被下面的"账密错误"分支误判为禁用场景。
            try:
                from common.services.captcha.xianyu_slider_stealth import BaxiaPunishCaptchaException
                _is_baxia_punish = isinstance(refresh_e, BaxiaPunishCaptchaException)
            except Exception:
                _is_baxia_punish = False
            
            if _is_baxia_punish:
                punish_msg = "BaxiaPunishCaptchaException：需要人工完成图形验证"
                logger.warning(
                    f"【{self.cookie_id}】检测到 baxia-punish 风控图形滑块验证："
                    f"{punish_msg}；账号本身正常，仅设置冷却期，不禁用账号"
                )
                # 设置 5 小时冷却（与账密错误共用同一冷却字段）
                if hasattr(self.parent, '_password_error_cooldown_time'):
                    self.parent._password_error_cooldown_time[self.cookie_id] = time.time()
                    cooldown_hours = getattr(self.parent, '_password_error_cooldown', 5 * 60 * 60) / 3600
                    logger.warning(
                        f"【{self.cookie_id}】已设置 {cooldown_hours:.0f} 小时冷却期，期间不再尝试自动登录"
                    )
                # 发送通知
                try:
                    await self.send_token_refresh_notification(
                        (
                            f"账号在密码登录过程中触发了闲鱼风控图形验证（如\"找两个松鼠\"等图形识别滑块），"
                            f"系统无法自动通过此类验证。\n"
                            f"账号本身正常，已暂停 5 小时后再尝试自动登录。\n"
                            f"如急需登录，请手动登录账号或稍后再试。\n\n"
                            f"提示：{punish_msg}"
                        ),
                        "baxia_punish_captcha"
                    )
                except Exception as notify_e:
                    logger.warning(
                        f"【{self.cookie_id}】发送风控验证通知失败: {self._safe_str(notify_e)}"
                    )
                _record_login_log("failed", "baxia_punish_captcha", punish_msg)
                return False
            # ============== baxia-punish 处理结束 ==============
            
            raw_error_msg = str(refresh_e)

            # 检测账密错误，禁用账号并设置冷却期
            # 关键字命中只决定是否设置 5 小时冷却（避免被风控），其他类型错误（如冻结）不需要冷却
            is_bad_credentials = (
                '账密错误' in raw_error_msg
                or '账号密码错误' in raw_error_msg
                or '用户名或密码错误' in raw_error_msg
            )
            error_msg = "账号密码错误" if is_bad_credentials else type(refresh_e).__name__
            logger.error(f"【{self.cookie_id}】Cookie刷新或实例重启失败: {error_msg}")
            if is_bad_credentials:
                # 直接使用原始错误文案作为禁用原因（不加前缀），与内层 _disable_account_on_timeout 保持一致
                disable_reason = error_msg if error_msg else "账号密码错误"
                try:
                    from common.db.compat import db_manager
                    db_manager.disable_account(self.cookie_id, reason=disable_reason)
                    logger.warning(f"【{self.cookie_id}】检测到账密错误，账号已自动禁用，原因: {disable_reason}")
                except Exception as disable_e:
                    logger.error(f"【{self.cookie_id}】禁用账号失败: {self._safe_str(disable_e)}")
                
                # 设置冷却期
                if hasattr(self.parent, '_password_error_cooldown_time'):
                    self.parent._password_error_cooldown_time[self.cookie_id] = time.time()
                    cooldown_hours = getattr(self.parent, '_password_error_cooldown', 5 * 60 * 60) / 3600
                    logger.warning(f"【{self.cookie_id}】已设置 {cooldown_hours:.0f} 小时冷却期，期间不再尝试自动登录")
                
                try:
                    await self.send_token_refresh_notification(
                        (
                            f"账号密码登录失败，账号已自动禁用，请检查账号密码是否正确后重新启用。\n"
                            f"失败原因: {error_msg or '未知错误'}"
                        ),
                        "password_error"
                    )
                except Exception as notify_e:
                    logger.warning(f"【{self.cookie_id}】发送账密错误通知失败: {self._safe_str(notify_e)}")
            
            # 异常分支统一记录登录日志：区分账密错误 / 其他异常
            _record_login_log(
                "failed",
                "bad_credentials" if is_bad_credentials else "exception",
                error_msg,
            )
            return False

    # ==================== Cookie有效性验证 ====================

    async def verify_cookie_validity(self) -> dict:
        """验证Cookie的有效性，通过实际调用API测试"""
        logger.info(f"【{self.cookie_id}】开始验证Cookie有效性（使用真实API调用）...")
        
        result = {
            'valid': True,
            'confirm_api': None,
            'image_api': None,
            'details': []
        }
        
        try:
            logger.info(f"【{self.cookie_id}】测试图片上传API...")
            
            import tempfile
            import os
            from PIL import Image
            
            temp_dir = tempfile.gettempdir()
            test_image_path = os.path.join(temp_dir, f'cookie_test_{self.cookie_id}.png')
            
            try:
                img = Image.new('RGB', (1, 1), color='white')
                img.save(test_image_path, 'PNG')
                logger.info(f"【{self.cookie_id}】已创建测试图片: {test_image_path}")
                
                from common.utils.image_uploader import ImageUploader
                uploader = ImageUploader(cookies_str=self.cookies_str)
                
                await uploader.create_session()
                
                try:
                    upload_result = await uploader.upload_image(test_image_path)
                finally:
                    await uploader.close_session()
                
                if upload_result:
                    logger.info(f"【{self.cookie_id}】✅ 图片上传API验证通过")
                    result['image_api'] = True
                    result['details'].append("图片上传API: 通过验证")
                else:
                    logger.warning(f"【{self.cookie_id}】❌ 图片上传API验证失败")
                    result['image_api'] = False
                    result['valid'] = False
                    result['details'].append("图片上传API: 上传失败，可能Cookie已失效")
                
            finally:
                if os.path.exists(test_image_path):
                    try:
                        os.remove(test_image_path)
                        logger.info(f"【{self.cookie_id}】已清理测试图片")
                    except Exception:
                        pass
                        
        except Exception as e:
            logger.error(f"【{self.cookie_id}】图片上传API验证异常: {self._safe_str(e)}")
            result['image_api'] = True
            result['details'].append(f"图片上传API: 调用异常(可能非Cookie问题)")
        
        result['details'] = '; '.join(result['details'])
        logger.info(f"【{self.cookie_id}】Cookie有效性验证完成（结果内容已脱敏）")
        return result

