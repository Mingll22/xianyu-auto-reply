"""
IM会话管理器

功能：
1. 管理多账号的GoofishImClient实例（单例模式）
2. 根据account_id获取或创建IM客户端连接
3. 断开指定账号连接
4. 从数据库获取账号Cookie
5. 管理前端WebSocket客户端，将IM推送消息转发给前端
"""
import asyncio
import json
import time
from typing import Dict, List, Optional, Set

from loguru import logger
from starlette.websockets import WebSocket

from common.utils.cookie_refresh import get_account_credential_generation

from .im_client import GoofishImClient, ImManualVerificationRequiredError


CONNECT_FAILURE_COOLDOWN_SECONDS = 60.0
RECONNECT_INITIAL_DELAY_SECONDS = 2.0
RECONNECT_RETRY_DELAY_SECONDS = 60.0


class ImSessionManager:
    """IM会话管理器（单例），管理多账号的IM WebSocket客户端"""

    _instance: Optional["ImSessionManager"] = None

    _RETRYABLE_REASON = {
        "connector_requires_manual_verification",
        "connector_session_expired",
        "connector_token_rejected",
        "connector_unavailable",
        "connector_error",
    }

    def __init__(self):
        # account_id -> GoofishImClient
        self.clients: Dict[str, GoofishImClient] = {}
        self._lock = asyncio.Lock()
        # A failed connect can hold the lock for the whole captcha budget.  Keep
        # queued clicks/page instances from immediately starting the same
        # expensive verification again after the first attempt fails.
        self._connect_failures: Dict[str, float] = {}
        self._connect_failure_reasons: Dict[str, str] = {}
        # 失败断路器绑定到可信认证版本。扫码、人工 Cookie 或密码登录成功会
        # 轮换 credential_generation；普通 MTOP Set-Cookie 不会绕过冷却。
        self._connect_failure_generations: Dict[str, str | None] = {}
        # 仅记录本进程内由用户明确连接成功的账号。异常断线后自动恢复，
        # 显式断开或进程退出会清除，绝不把所有 active 账号擅自连上。
        self._desired_accounts: Set[str] = set()
        self._reconnect_tasks: Dict[str, asyncio.Task] = {}
        # 前端 WebSocket 客户端: account_id -> Set[WebSocket]
        self._ws_clients: Dict[str, Set[WebSocket]] = {}

    @classmethod
    def get_instance(cls) -> "ImSessionManager":
        """获取单例实例"""
        if cls._instance is None:
            cls._instance = ImSessionManager()
        return cls._instance

    async def get_or_connect(
        self, account_id: str, *, allow_captcha: bool = True
    ) -> GoofishImClient:
        """
        获取已连接的客户端，或新建连接

        Args:
            account_id: 账号ID

        Returns:
            已连接的GoofishImClient

        Raises:
            ValueError: 账号不存在或Cookie为空
            Exception: 连接失败
        """
        async with self._lock:
            # 已有连接且仍在线，直接返回
            if account_id in self.clients:
                client = self.clients[account_id]
                if client.is_connected:
                    self._desired_accounts.add(account_id)
                    return client
                # 已断开，清理后重建
                await client.disconnect()
                del self.clients[account_id]

            cookies_str, credential_generation = await self._get_account_auth_context(
                account_id
            )
            if not cookies_str:
                raise ValueError(f"账号Cookie为空: {account_id}")

            failed_at = self._connect_failures.get(account_id)
            if failed_at is not None:
                failure_generation = self._connect_failure_generations.get(account_id)
                if credential_generation and credential_generation != failure_generation:
                    logger.info(
                        f"【{account_id}】检测到可信登录凭据已更新，清除旧连接失败状态"
                    )
                    self._connect_failures.pop(account_id, None)
                    self._connect_failure_reasons.pop(account_id, None)
                    self._connect_failure_generations.pop(account_id, None)
                    failed_at = None

            if failed_at is not None:
                failure_reason = self._connect_failure_reasons.get(account_id)
                remaining = CONNECT_FAILURE_COOLDOWN_SECONDS - (
                    time.monotonic() - failed_at
                )
                # 后台同步/自动重连不具备发起交互验证的权限。一旦账号已明确
                # 进入人工验证状态，就保持锁定；只有用户显式连接
                # (allow_captcha=True) 才能在冷却后重新探测平台状态。
                if failure_reason == "connector_requires_manual_verification" and not allow_captcha:
                    raise ImManualVerificationRequiredError(
                        "平台要求交互式安全验证，后台自动重试已暂停；"
                        "请由用户显式完成账号验证"
                    )
                if remaining > 0:
                    if failure_reason == "connector_requires_manual_verification":
                        raise ImManualVerificationRequiredError(
                            "平台要求交互式安全验证，自动重试已暂停；"
                            f"请完成账号验证后等待 {max(1, int(remaining + 0.999))} 秒再连接"
                        )
                    raise RuntimeError(
                        f"连接验证刚失败，请 {max(1, int(remaining + 0.999))} 秒后重试"
                    )
                self._connect_failures.pop(account_id, None)
                self._connect_failure_reasons.pop(account_id, None)
                self._connect_failure_generations.pop(account_id, None)

            # 创建并连接
            client = GoofishImClient(account_id, cookies_str)
            success = await client.connect(allow_captcha=allow_captcha)
            if not success:
                self._connect_failures[account_id] = time.monotonic()
                failure_reason = (
                    "connector_requires_manual_verification"
                    if client.requires_manual_verification
                    else client.last_connect_error_code
                )
                if failure_reason not in self._RETRYABLE_REASON:
                    failure_reason = "connector_unavailable"
                self._connect_failure_reasons[account_id] = failure_reason
                self._connect_failure_generations[account_id] = credential_generation
                if failure_reason == "connector_requires_manual_verification":
                    raise ImManualVerificationRequiredError(
                        "平台要求交互式安全验证，自动重试已暂停；"
                        "自动保活不能代替平台验证"
                    )
                raise Exception("IM连接失败")

            self._connect_failures.pop(account_id, None)
            self._connect_failure_reasons.pop(account_id, None)
            self._connect_failure_generations.pop(account_id, None)
            self._desired_accounts.add(account_id)
            self.clients[account_id] = client
            self._ensure_connection_lost_callback(account_id, client)
            # 连接成功后，如果有前端WS客户端在等待，挂载推送回调
            await self._setup_push_callback_after_connect(account_id, client)
            return client

    def get_connect_failure_context(self, account_id: str) -> dict[str, object] | None:
        failure_reason = self._connect_failure_reasons.get(account_id)
        if not failure_reason:
            return None

        remaining = None
        failed_at = self._connect_failures.get(account_id)
        if failed_at is not None:
            delta = CONNECT_FAILURE_COOLDOWN_SECONDS - (time.monotonic() - failed_at)
            if delta > 0:
                remaining = max(1, int(delta + 0.999))

        payload: dict[str, object] = {
            "connector_error_code": failure_reason,
        }
        if remaining is not None and failure_reason != "connector_session_expired":
            payload["retry_after_seconds"] = remaining
        return payload

    async def disconnect(self, account_id: str):
        """
        断开指定账号的IM连接

        Args:
            account_id: 账号ID
        """
        self._desired_accounts.discard(account_id)
        await self._cancel_reconnect_task(account_id)
        async with self._lock:
            client = self.clients.pop(account_id, None)
            self._connect_failures.pop(account_id, None)
            self._connect_failure_reasons.pop(account_id, None)
            self._connect_failure_generations.pop(account_id, None)
            if client:
                await client.disconnect()
                logger.info(f"【{account_id}】IM会话已断开并移除")

    async def disconnect_all(self):
        """断开所有连接"""
        self._desired_accounts.clear()
        reconnect_tasks = list(self._reconnect_tasks.values())
        self._reconnect_tasks.clear()
        for task in reconnect_tasks:
            task.cancel()
        if reconnect_tasks:
            await asyncio.gather(*reconnect_tasks, return_exceptions=True)
        async with self._lock:
            for account_id, client in list(self.clients.items()):
                try:
                    await client.disconnect()
                except Exception as e:
                    logger.warning(f"【{account_id}】断开连接异常: {e}")
            self.clients.clear()
            self._connect_failures.clear()
            self._connect_failure_reasons.clear()
            self._connect_failure_generations.clear()
            logger.info("所有IM会话已断开")

    def _ensure_connection_lost_callback(
        self, account_id: str, client: GoofishImClient
    ) -> None:
        """连接异常丢失时安排有界频率的自动重连。"""
        if getattr(client, "_manager_connection_lost_cb_registered", False):
            return

        async def _on_connection_lost(reason: str) -> None:
            self._schedule_reconnect(account_id, client, reason)

        client.add_connection_lost_callback(_on_connection_lost)
        client._manager_connection_lost_cb_registered = True

    def _schedule_reconnect(
        self, account_id: str, client: GoofishImClient, reason: str
    ) -> None:
        """为仍期望在线的当前客户端创建唯一重连任务。"""
        if account_id not in self._desired_accounts:
            return
        if self.clients.get(account_id) is not client:
            return
        existing = self._reconnect_tasks.get(account_id)
        if existing and not existing.done():
            return

        logger.warning(
            f"【{account_id}】检测到IM断线({reason})，将自动重连"
        )
        task = asyncio.create_task(self._reconnect_loop(account_id))
        self._reconnect_tasks[account_id] = task

        def _cleanup(completed: asyncio.Task) -> None:
            if self._reconnect_tasks.get(account_id) is completed:
                self._reconnect_tasks.pop(account_id, None)

        task.add_done_callback(_cleanup)

    async def _reconnect_loop(self, account_id: str) -> None:
        """断线自动恢复；平台要求验证时 fail-closed 停止循环。"""
        delay = RECONNECT_INITIAL_DELAY_SECONDS
        while account_id in self._desired_accounts:
            await asyncio.sleep(delay)
            if account_id not in self._desired_accounts:
                return
            try:
                await self.get_or_connect(account_id, allow_captcha=False)
                logger.info(f"【{account_id}】IM自动重连成功")
                return
            except ImManualVerificationRequiredError as error:
                logger.error(f"【{account_id}】{error}")
                return
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.warning(
                    f"【{account_id}】IM自动重连失败，将在"
                    f"{int(RECONNECT_RETRY_DELAY_SECONDS)}秒后重试: {error}"
                )
                delay = RECONNECT_RETRY_DELAY_SECONDS

    async def _cancel_reconnect_task(self, account_id: str) -> None:
        task = self._reconnect_tasks.pop(account_id, None)
        if not task or task.done():
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    def get_connected_account_ids(self) -> list:
        """获取所有已连接的账号ID列表"""
        return [
            aid for aid, client in self.clients.items()
            if client.is_connected
        ]

    # ==================== 前端 WebSocket 客户端管理 ====================

    async def register_ws_client(self, account_id: str, ws: WebSocket):
        """
        注册前端 WebSocket 客户端，同时在 IM 客户端上挂载推送回调

        Args:
            account_id: 账号ID
            ws: 前端 WebSocket 连接
        """
        if account_id not in self._ws_clients:
            self._ws_clients[account_id] = set()
        self._ws_clients[account_id].add(ws)
        logger.info(f"【{account_id}】前端WebSocket客户端已注册，当前连接数: {len(self._ws_clients[account_id])}")

        # 确保 IM 客户端上已挂载推送回调
        client = self.clients.get(account_id)
        if client and client.is_connected:
            self._ensure_push_callback(account_id, client)

    async def unregister_ws_client(self, account_id: str, ws: WebSocket):
        """
        注销前端 WebSocket 客户端

        Args:
            account_id: 账号ID
            ws: 前端 WebSocket 连接
        """
        clients = self._ws_clients.get(account_id)
        if clients:
            clients.discard(ws)
            if not clients:
                del self._ws_clients[account_id]
        logger.info(
            f"【{account_id}】前端WebSocket客户端已注销，"
            f"剩余连接数: {len(self._ws_clients.get(account_id, set()))}"
        )

    def _ensure_push_callback(self, account_id: str, client: GoofishImClient):
        """确保 IM 客户端上已挂载推送回调（避免重复注册）"""
        # 用属性标记是否已挂载
        if getattr(client, "_push_cb_registered", False):
            return

        async def _forward_to_frontend(parsed_msg: dict):
            """将解析后的推送消息转发给所有前端 WebSocket 客户端"""
            ws_set = self._ws_clients.get(account_id)
            if not ws_set:
                return
            payload = json.dumps(parsed_msg, ensure_ascii=False)
            dead: List[WebSocket] = []
            for ws in ws_set:
                try:
                    await ws.send_text(payload)
                except Exception:
                    dead.append(ws)
            # 清理已断开的连接
            for ws in dead:
                ws_set.discard(ws)
            if not ws_set and account_id in self._ws_clients:
                del self._ws_clients[account_id]

        client.add_push_callback(_forward_to_frontend)
        client._push_cb_registered = True
        logger.info(f"【{account_id}】IM推送回调已挂载")

    async def _setup_push_callback_after_connect(
        self, account_id: str, client: GoofishImClient
    ):
        """连接成功后，如果已有前端客户端在等待，立即挂载推送回调"""
        if account_id in self._ws_clients and self._ws_clients[account_id]:
            self._ensure_push_callback(account_id, client)

    async def _get_account_auth_context(
        self, account_id: str
    ) -> tuple[str, str | None]:
        """从数据库获取账号 Cookie 与可信认证版本。

        Args:
            account_id: 账号ID

        Returns:
            ``(cookie, credential_generation)``；账号不存在或读取失败时
            cookie 为空字符串。
        """
        try:
            from sqlalchemy import select
            from common.db.session import async_session_maker
            from common.models import XYAccount

            async with async_session_maker() as db:
                result = await db.execute(
                    select(XYAccount).where(
                        XYAccount.account_id == account_id
                    )
                )
                account = result.scalar_one_or_none()

                if not account:
                    logger.error(
                        f"【{account_id}】数据库中未找到账号"
                    )
                    return "", None

                if not account.cookie:
                    logger.error(
                        f"【{account_id}】账号Cookie为空"
                    )
                    return "", None

                credential_generation = get_account_credential_generation(
                    account.metadata_json
                )
                if not credential_generation and account.last_login_at:
                    credential_generation = account.last_login_at.isoformat()
                return account.cookie, credential_generation

        except Exception as e:
            logger.error(f"【{account_id}】获取账号认证上下文失败: {e}")
            return "", None


def get_im_session_manager() -> ImSessionManager:
    """获取IM会话管理器单例的快捷方法"""
    return ImSessionManager.get_instance()
