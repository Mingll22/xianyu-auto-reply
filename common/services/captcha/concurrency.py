"""
滑块验证全局并发控制

使用线程安全的方式控制滑块验证的并发数量
所有滑块验证（token刷新、密码登录等）共享同一个并发限制
"""
from __future__ import annotations

import asyncio
import functools
import multiprocessing
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, Optional, Set

from loguru import logger


# ==================== 禁用账号管理 ====================

class DisabledAccountManager:
    """
    禁用账号管理器（线程安全单例）
    
    管理因人脸验证超时等原因被禁用的账号列表
    """
    _instance: Optional["DisabledAccountManager"] = None
    _instance_lock = threading.Lock()
    
    def __new__(cls):
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance
    
    def __init__(self):
        if self._initialized:
            return
        
        self._lock = threading.Lock()
        self._disabled_accounts: Set[str] = set()  # 禁用账号集合
        self._initialized = True
        logger.info("禁用账号管理器初始化完成")
    
    def add(self, account_id: str):
        """添加禁用账号"""
        with self._lock:
            self._disabled_accounts.add(str(account_id))
            logger.info(f"账号 {account_id} 已添加到禁用列表")
    
    def remove(self, account_id: str):
        """移除禁用账号（账号重新启用时调用）"""
        with self._lock:
            self._disabled_accounts.discard(str(account_id))
            logger.info(f"账号 {account_id} 已从禁用列表移除")
    
    def contains(self, account_id: str) -> bool:
        """检查账号是否在禁用列表中"""
        with self._lock:
            return str(account_id) in self._disabled_accounts
    
    def get_all(self) -> Set[str]:
        """获取所有禁用账号"""
        with self._lock:
            return self._disabled_accounts.copy()
    
    def clear(self):
        """清空禁用列表"""
        with self._lock:
            self._disabled_accounts.clear()
            logger.info("禁用账号列表已清空")


# 全局禁用账号管理器实例
disabled_account_manager = DisabledAccountManager()


# ==================== 账号级浏览器互斥锁 ====================

class AccountBrowserLockManager:
    """账号级浏览器互斥锁管理器（线程安全单例）

    同一账号的 Playwright 持久化 user_data_dir 同一时间只能被一个 Chrome 进程持有，
    否则 Chrome 启动时检测到 SingletonLock 会立即以 exit code 21 退出（PROFILE_IN_USE）。

    本管理器为每个 account_id 维护一把进程内可重入的互斥锁，保证：
    - 同账号的多个 XianyuSliderStealth 实例排队执行（不会真正并发占用同一 user_data_dir）
    - 不同账号的实例之间互不干扰
    - 持有账号锁的代码可以安全地清理 user_data_dir 内的 Singleton 锁文件
      （不会误删正在运行的 Chrome 锁）
    """

    _instance: Optional["AccountBrowserLockManager"] = None
    _instance_lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return

        # 保护 _account_locks 字典自身的并发访问
        self._guard_lock = threading.Lock()
        # 每个 account_id 一把可重入锁（同一线程多次 acquire 不会死锁）
        self._account_locks: Dict[str, threading.RLock] = {}
        self._initialized = True
        logger.info("账号级浏览器互斥锁管理器初始化完成")

    def _get_lock(self, account_id: str) -> threading.RLock:
        """获取（或惰性创建）指定账号的互斥锁"""
        key = str(account_id)
        with self._guard_lock:
            lock = self._account_locks.get(key)
            if lock is None:
                lock = threading.RLock()
                self._account_locks[key] = lock
            return lock

    def acquire(self, account_id: str, timeout: Optional[float] = None) -> bool:
        """获取账号锁（阻塞等待）

        Args:
            account_id: 账号ID
            timeout: 超时时间（秒），None 表示无限等待；负数等价于不等待

        Returns:
            True 成功获取；False 超时未获取
        """
        lock = self._get_lock(account_id)
        try:
            if timeout is None:
                # threading.RLock.acquire(timeout=-1) 表示阻塞直到拿到
                acquired = lock.acquire(blocking=True)
            else:
                acquired = lock.acquire(timeout=max(0.0, float(timeout)))
            return bool(acquired)
        except Exception as exc:
            logger.warning(f"获取账号锁失败 ({account_id}): {exc}")
            return False

    def release(self, account_id: str):
        """释放账号锁

        仅在当前线程已持有锁时才会真正释放，否则忽略错误。
        """
        key = str(account_id)
        with self._guard_lock:
            lock = self._account_locks.get(key)
        if lock is None:
            return
        try:
            lock.release()
        except RuntimeError:
            # 当前线程未持有此锁，忽略
            pass


# 全局单例
account_browser_lock_manager = AccountBrowserLockManager()


def is_account_disabled_in_db(account_id: str) -> bool:
    """
    检查账号在数据库中是否为禁用状态
    
    Args:
        account_id: 账号ID
        
    Returns:
        True: 账号已禁用
        False: 账号未禁用或查询失败
    """
    try:
        from sqlalchemy import create_engine, text
        
        # 尝试从不同服务获取配置
        db_url = None
        try:
            from common.core.config import get_settings
            settings = get_settings()
            db_url = settings.database_url
        except ImportError:
            pass
        
        if not db_url:
            try:
                from app.core.config import get_settings
                settings = get_settings()
                db_url = settings.database_url
            except ImportError:
                pass
        
        if not db_url:
            logger.warning(f"无法获取数据库配置")
            return False
        
        engine = create_engine(db_url, echo=False)
        
        try:
            with engine.connect() as conn:
                sql = text("SELECT status FROM xy_accounts WHERE account_id = :account_id")
                result = conn.execute(sql, {"account_id": account_id})
                row = result.fetchone()
                
                if row and row[0] == 'disabled':
                    return True
                return False
        finally:
            engine.dispose()
            
    except Exception as e:
        logger.warning(f"检查账号禁用状态失败: {account_id}, 错误: {e}")
        return False


def should_skip_account(account_id: str) -> bool:
    """
    检查是否应该跳过该账号的处理
    
    条件：账号在禁用列表中 且 数据库中状态为禁用
    
    Args:
        account_id: 账号ID
        
    Returns:
        True: 应该跳过
        False: 可以处理
    """
    # 先检查内存列表（快速判断）
    if not disabled_account_manager.contains(account_id):
        return False
    
    # 再检查数据库状态（确认是否真的禁用）
    if is_account_disabled_in_db(account_id):
        logger.info(f"账号 {account_id} 已禁用，跳过处理")
        return True
    
    # 数据库中未禁用，从列表中移除（可能已被手动启用）
    disabled_account_manager.remove(account_id)
    return False


class BrowserSlotManager:
    """
    浏览器槽位管理器（线程安全单例）
    
    使用 Condition 实现等待/通知机制，确保多线程安全
    """
    _instance: Optional["BrowserSlotManager"] = None
    _instance_lock = threading.Lock()
    
    def __new__(cls):
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance
    
    def __init__(self):
        if self._initialized:
            return
        
        # 配置
        self._max_slots = 1  # 默认最大并发数
        self._wait_timeout = 120  # 默认等待超时（秒）
        self._config_loaded = False
        
        # 线程安全控制
        self._lock = threading.Lock()  # 保护内部状态
        self._condition = threading.Condition(self._lock)  # 等待/通知机制
        
        # 状态
        self._active_count = 0  # 当前活跃的浏览器数量
        self._active_users: Dict[str, float] = {}  # 活跃用户及其开始时间
        
        self._initialized = True
        logger.info("浏览器槽位管理器初始化完成")
    
    def _load_config(self):
        """延迟加载配置"""
        if self._config_loaded:
            return
        
        try:
            # 尝试从不同服务获取配置
            settings = None
            try:
                from common.core.config import get_settings
                settings = get_settings()
            except ImportError:
                pass
            
            if not settings:
                try:
                    from app.core.config import get_settings
                    settings = get_settings()
                except ImportError:
                    pass
            
            if settings:
                # 使用getattr安全获取配置，避免属性不存在的错误
                self._max_slots = getattr(settings, 'max_captcha_concurrent', 1)
                self._wait_timeout = getattr(settings, 'captcha_wait_timeout', 120)
                logger.info(f"浏览器槽位配置: 最大并发={self._max_slots}, 超时={self._wait_timeout}秒")
            else:
                logger.warning("无法获取配置，使用默认值")
                self._max_slots = 1
                self._wait_timeout = 120
        except Exception as e:
            logger.warning(f"加载配置失败，使用默认值: {e}")
            self._max_slots = 1
            self._wait_timeout = 120
        
        self._config_loaded = True
    
    def acquire(self, user_id: str, timeout: Optional[float] = None) -> bool:
        """
        获取浏览器槽位（阻塞等待）
        
        Args:
            user_id: 用户ID
            timeout: 超时时间（秒），None使用默认值
            
        Returns:
            True: 成功获取
            False: 超时失败
        """
        self._load_config()
        
        if timeout is None:
            timeout = self._wait_timeout
        
        pure_id = self._extract_pure_user_id(user_id)
        start_time = time.time()
        logged = False
        
        with self._condition:
            while self._active_count >= self._max_slots:
                # 计算剩余等待时间
                elapsed = time.time() - start_time
                remaining = timeout - elapsed
                
                if remaining <= 0:
                    logger.warning(
                        f"【{pure_id}】获取槽位超时({timeout}秒)，"
                        f"当前: {self._active_count}/{self._max_slots}"
                    )
                    return False
                
                # 首次等待时记录日志
                if not logged:
                    logger.info(
                        f"【{pure_id}】等待浏览器槽位，"
                        f"当前: {self._active_count}/{self._max_slots}，"
                        f"排队中..."
                    )
                    logged = True
                
                # 等待通知或超时
                self._condition.wait(timeout=min(remaining, 2.0))
            
            # 获取槽位
            self._active_count += 1
            self._active_users[user_id] = time.time()
            
            logger.info(
                f"【{pure_id}】获取槽位成功，"
                f"当前: {self._active_count}/{self._max_slots}"
            )
            return True
    
    def release(self, user_id: str):
        """
        释放浏览器槽位
        
        Args:
            user_id: 用户ID
        """
        pure_id = self._extract_pure_user_id(user_id)
        
        with self._condition:
            # 减少计数
            if self._active_count > 0:
                self._active_count -= 1
            
            # 移除用户记录
            self._active_users.pop(user_id, None)
            
            logger.info(
                f"【{pure_id}】释放槽位，"
                f"当前: {self._active_count}/{self._max_slots}"
            )
            
            # 通知等待的线程
            self._condition.notify_all()

    def try_acquire(self, user_id: str) -> bool:
        """Acquire without waiting or emitting queue-noise logs."""
        self._load_config()
        with self._condition:
            if self._active_count >= self._max_slots:
                return False
            self._active_count += 1
            self._active_users[user_id] = time.time()
            return True
    
    def get_stats(self) -> Dict[str, Any]:
        """获取统计信息"""
        self._load_config()
        with self._lock:
            return {
                'active_count': self._active_count,
                'max_concurrent': self._max_slots,
                'available_slots': self._max_slots - self._active_count,
                'active_users': list(self._active_users.keys()),
            }
    
    @property
    def max_concurrent(self) -> int:
        """最大并发数"""
        self._load_config()
        return self._max_slots
    
    @property
    def wait_timeout(self) -> int:
        """等待超时时间"""
        self._load_config()
        return self._wait_timeout
    
    def _extract_pure_user_id(self, user_id: str) -> str:
        """提取纯用户ID"""
        user_id = str(user_id)
        if '_' in user_id:
            parts = user_id.split('_')
            if len(parts) >= 2 and parts[-1].isdigit() and len(parts[-1]) >= 10:
                return '_'.join(parts[:-1])
        return user_id


# 全局单例
_slot_manager = BrowserSlotManager()


# ==================== 对外接口 ====================

def acquire_browser_slot(user_id: str, timeout: Optional[float] = None) -> bool:
    """获取浏览器槽位"""
    return _slot_manager.acquire(user_id, timeout)


def release_browser_slot(user_id: str):
    """释放浏览器槽位"""
    _slot_manager.release(user_id)


def try_acquire_browser_slot(user_id: str) -> bool:
    """Non-blocking browser-slot acquisition for async process supervision."""
    return _slot_manager.try_acquire(user_id)


def get_browser_stats() -> Dict[str, Any]:
    """获取统计信息"""
    return _slot_manager.get_stats()


# ==================== 兼容旧接口 ====================

class SliderConcurrencyManager:
    """兼容旧接口的包装类"""
    
    _instance = None
    _lock = threading.Lock()
    
    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance
    
    @property
    def max_concurrent(self) -> int:
        return _slot_manager.max_concurrent
    
    @property
    def wait_timeout(self) -> int:
        return _slot_manager.wait_timeout
    
    def can_start_instance(self, user_id: str) -> bool:
        stats = _slot_manager.get_stats()
        return stats['active_count'] < stats['max_concurrent']
    
    def wait_for_slot(self, user_id: str, timeout: Optional[int] = None) -> bool:
        return _slot_manager.acquire(user_id, timeout)
    
    def register_instance(self, user_id: str, instance: Any = None):
        # 槽位已在 wait_for_slot 中获取，这里只是兼容接口
        pass
    
    def unregister_instance(self, user_id: str):
        _slot_manager.release(user_id)
    
    def _extract_pure_user_id(self, user_id: str) -> str:
        return _slot_manager._extract_pure_user_id(user_id)
    
    def get_stats(self) -> Dict[str, Any]:
        return _slot_manager.get_stats()


# 全局实例
concurrency_manager = SliderConcurrencyManager()


# ==================== 浏览器任务专用线程池 ====================
#
# 所有"会长时间阻塞"的浏览器/Playwright 任务（滑块验证、密码登录、Cookie 续期等）
# 都必须通过本线程池调度，而不是 asyncio 默认线程池。
#
# 原因：这些任务内部会等待并发槽位/账号锁（可能 park 长达 120 秒）并驱动浏览器，
# 若占用 asyncio 默认线程池，会与 aiohttp 的 DNS 解析（ThreadedResolver 默认用同一线程池）
# 争抢线程。一旦默认线程池被这些长任务占满，aiohttp 的 getaddrinfo 排不到线程，
# 所有 token 刷新等网络请求会集体在超时时间后失败（即使网络本身完全正常）。

_browser_task_executor: Optional[ThreadPoolExecutor] = None
_browser_task_executor_lock = threading.Lock()


class BrowserTaskTimeoutError(TimeoutError):
    """A browser process exceeded its assigned wall-clock budget."""


class _BrowserWorkerTermination(BaseException):
    """Internal signal used to unwind browser code in the worker thread."""


_subreaper_lock = threading.Lock()
_subreaper_enabled: Optional[bool] = None
_browser_process_report_queue = None
_registered_browser_processes: Dict[int, int] = {}


def _enable_child_subreaper() -> bool:
    """Make the service process adopt orphaned browser grandchildren on Linux.

    Chromium is spawned by Playwright/DrissionPage inside the isolated worker,
    so after a forced worker exit its processes are grandchildren of Uvicorn.
    Linux normally reparents them to PID 1.  Becoming a child subreaper keeps
    those descendants attached to this supervisor long enough for explicit
    ``waitpid`` calls below.  Compose ``init: true`` remains a second line of
    defence for processes which deliberately create a new ancestry boundary.
    """
    global _subreaper_enabled
    if _subreaper_enabled is not None:
        return _subreaper_enabled
    with _subreaper_lock:
        if _subreaper_enabled is not None:
            return _subreaper_enabled
        if sys.platform != "linux":
            _subreaper_enabled = False
            return False
        try:
            import ctypes

            libc = ctypes.CDLL(None, use_errno=True)
            # Linux prctl(PR_SET_CHILD_SUBREAPER, 1)
            if libc.prctl(36, 1, 0, 0, 0) != 0:
                raise OSError(ctypes.get_errno(), "prctl(PR_SET_CHILD_SUBREAPER) failed")
            _subreaper_enabled = True
            logger.info("浏览器任务监督进程已启用 child-subreaper")
        except Exception as exc:
            _subreaper_enabled = False
            logger.warning(f"启用浏览器 child-subreaper 失败: {type(exc).__name__}")
        return _subreaper_enabled


def _read_proc_process(pid: int) -> Optional[tuple[str, int, int, int]]:
    """Return ``(state, ppid, process_group, starttime)`` from Linux procfs."""
    try:
        with open(f"/proc/{pid}/stat", "r", encoding="utf-8") as stat_file:
            stat = stat_file.read()
        fields = stat.rsplit(")", 1)[1].strip().split()
        return fields[0], int(fields[1]), int(fields[2]), int(fields[19])
    except (FileNotFoundError, ProcessLookupError, PermissionError, ValueError, IndexError):
        return None


def _process_group_members(process_group_id: int) -> Dict[int, str]:
    """Return every Linux process still belonging to one isolated task group."""
    if sys.platform != "linux" or not os.path.isdir("/proc"):
        return {}
    members: Dict[int, str] = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        pid = int(entry)
        process = _read_proc_process(pid)
        if process is not None and process[2] == process_group_id:
            members[pid] = process[0]
    return members


def _descendant_processes(root_pid: int) -> Dict[int, int]:
    """Snapshot every Linux descendant as ``pid -> starttime`` across groups."""
    if sys.platform != "linux" or not os.path.isdir("/proc"):
        return {}
    processes: Dict[int, tuple[str, int, int, int]] = {}
    for entry in os.listdir("/proc"):
        if entry.isdigit() and (process := _read_proc_process(int(entry))) is not None:
            processes[int(entry)] = process
    descendants: Dict[int, int] = {}
    parents = {root_pid}
    while parents:
        children = {
            pid
            for pid, process in processes.items()
            if process[1] in parents and pid not in descendants
        }
        if not children:
            break
        for pid in children:
            descendants[pid] = processes[pid][3]
        parents = children
    return descendants


def register_browser_process(process_id: int) -> None:
    """Register a browser root PID with the current isolated-task supervisor."""
    try:
        pid = int(process_id)
    except (TypeError, ValueError):
        return
    process = _read_proc_process(pid)
    if process is None:
        return
    tracked = {pid: process[3]}
    tracked.update(_descendant_processes(pid))
    _registered_browser_processes.update(tracked)
    if _browser_process_report_queue is not None:
        try:
            _browser_process_report_queue.put_nowait(tracked)
        except Exception:
            pass


def _remaining_tracked_processes(tracked_processes: Dict[int, int]) -> Dict[int, int]:
    """Filter a PID snapshot without confusing PID reuse for an old browser."""
    remaining: Dict[int, int] = {}
    for pid, starttime in tracked_processes.items():
        process = _read_proc_process(pid)
        if process is not None and process[3] == starttime:
            remaining[pid] = starttime
    return remaining


def _signal_tracked_processes(tracked_processes: Dict[int, int], signum: int) -> None:
    """Signal a previously identified browser tree, including new process groups."""
    for pid in _remaining_tracked_processes(tracked_processes):
        try:
            os.kill(pid, signum)
        except (OSError, ProcessLookupError, PermissionError):
            pass


def _reap_adopted_processes(
    tracked_processes: Dict[int, int],
    timeout: float = 5.0,
) -> None:
    """Wait for known descendants after they are adopted by this subreaper."""
    if not _subreaper_enabled or os.name != "posix":
        return
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        for pid in list(_remaining_tracked_processes(tracked_processes)):
            try:
                os.waitpid(pid, os.WNOHANG)
            except (ChildProcessError, OSError):
                pass
        if not _remaining_tracked_processes(tracked_processes) or time.monotonic() >= deadline:
            return
        time.sleep(0.02)


def _refresh_worker_descendants(tracked: Dict[int, int]) -> None:
    """Continuously discover descendants created during Chromium shutdown."""
    discovered = _descendant_processes(os.getpid())
    for pid in tuple(tracked):
        discovered.update(_descendant_processes(pid))
    new_processes = {
        pid: starttime
        for pid, starttime in discovered.items()
        if _registered_browser_processes.get(pid) != starttime
    }
    tracked.update(discovered)
    _registered_browser_processes.update(discovered)
    if new_processes and _browser_process_report_queue is not None:
        try:
            _browser_process_report_queue.put_nowait(new_processes)
        except Exception:
            pass


def _reap_worker_children() -> None:
    """Reap every exited direct child currently adopted by the worker."""
    while True:
        try:
            reaped_pid, _status = os.waitpid(-1, os.WNOHANG)
        except (ChildProcessError, OSError):
            return
        if reaped_pid <= 0:
            return


def _shutdown_and_reap_worker_descendants(timeout: float = 10.0) -> Dict[int, int]:
    """Drain browser children while their original worker parent is still alive.

    Chromium may create or reparent helpers while it is shutting down.  An
    empty first snapshot is therefore not completion: require a short quiet
    window with no live registered PID and no newly discovered descendant.
    """
    if os.name != "posix":
        return {}
    tracked = dict(_registered_browser_processes)
    phase_deadline = time.monotonic() + min(2.0, max(0.5, timeout / 2))
    quiet_since: Optional[float] = None
    while time.monotonic() < phase_deadline:
        _refresh_worker_descendants(tracked)
        _signal_tracked_processes(tracked, signal.SIGTERM)
        _reap_worker_children()
        _refresh_worker_descendants(tracked)
        if not _remaining_tracked_processes(tracked):
            quiet_since = quiet_since or time.monotonic()
            if time.monotonic() - quiet_since >= 1.0:
                return {}
        else:
            quiet_since = None
        time.sleep(0.02)

    phase_deadline = time.monotonic() + max(0.5, timeout - 2.0)
    quiet_since = None
    while time.monotonic() < phase_deadline:
        _refresh_worker_descendants(tracked)
        _signal_tracked_processes(tracked, signal.SIGKILL)
        _reap_worker_children()
        _refresh_worker_descendants(tracked)
        if not _remaining_tracked_processes(tracked):
            quiet_since = quiet_since or time.monotonic()
            if time.monotonic() - quiet_since >= 1.0:
                return {}
        else:
            quiet_since = None
        time.sleep(0.02)
    return _remaining_tracked_processes(tracked)


def _reap_adopted_process_group(process_group_id: int, timeout: float = 2.0) -> None:
    """Explicitly wait for browser descendants adopted by the subreaper."""
    if not _subreaper_enabled or os.name != "posix":
        return
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        while True:
            try:
                reaped_pid, _status = os.waitpid(-process_group_id, os.WNOHANG)
            except (ChildProcessError, OSError):
                break
            if reaped_pid <= 0:
                break
        if not _process_group_members(process_group_id) or time.monotonic() >= deadline:
            return
        time.sleep(0.02)


def _publish_isolated_worker_result(
    result_queue,
    process_report_queue,
    payload: tuple[str, Any, Dict[int, int]],
) -> None:
    """Flush the result, then bypass third-party interpreter-exit hooks.

    DrissionPage can leave daemon threads alive after ``Chromium.quit()``.
    Normal interpreter shutdown gives those threads a window to relaunch Chrome
    after success was already reported.  Browser descendants have been stopped
    and waited before this point, so POSIX workers flush both queues and exit
    without running those third-party hooks.
    """
    result_queue.put(payload)
    result_queue.close()
    result_queue.join_thread()
    process_report_queue.close()
    process_report_queue.join_thread()
    if os.name == "posix":
        os._exit(0)


def _isolated_browser_process_entry(
    result_queue,
    process_report_queue,
    func,
    args,
    kwargs,
) -> None:
    """Run one browser task in its own process group.

    The caller may terminate this process group without relying on Python thread
    cancellation.  This function must stay module-level so the ``spawn`` start
    method can import it on every supported platform.
    """
    global _browser_process_report_queue, _registered_browser_processes
    _browser_process_report_queue = process_report_queue
    _registered_browser_processes = {}
    if os.name == "posix":
        try:
            os.setsid()
        except OSError:
            pass
        # Chromium helpers may double-fork or create their own process groups.
        # Keeping this worker as a subreaper preserves PPID ancestry until the
        # parent supervisor has recorded and reclaimed the complete tree.
        _enable_child_subreaper()

        def _request_worker_shutdown(signum, _frame):
            raise _BrowserWorkerTermination(f"browser worker received signal {signum}")

        # First-stage termination unwinds the browser function in its creating
        # thread, allowing Playwright/DrissionPage finally blocks to close and
        # wait for Chromium before the supervisor escalates to a process-tree kill.
        signal.signal(signal.SIGTERM, _request_worker_shutdown)
        signal.signal(signal.SIGINT, _request_worker_shutdown)
    try:
        result = func(*args, **kwargs)
    except BaseException as exc:
        # Do not marshal traceback text: browser libraries can include URLs or
        # headers in exceptions.  The parent only needs a stable failure kind.
        _shutdown_and_reap_worker_descendants()
        _publish_isolated_worker_result(
            result_queue,
            process_report_queue,
            ("error", type(exc).__name__, dict(_registered_browser_processes)),
        )
    else:
        _shutdown_and_reap_worker_descendants()
        _publish_isolated_worker_result(
            result_queue,
            process_report_queue,
            ("ok", result, dict(_registered_browser_processes)),
        )


def _drain_browser_process_reports(process_report_queue) -> Dict[int, int]:
    """Drain non-blocking PID identity reports emitted by browser adapters."""
    reported: Dict[int, int] = {}
    while True:
        try:
            payload = process_report_queue.get_nowait()
        except queue.Empty:
            break
        if isinstance(payload, dict):
            reported.update(payload)
    return reported


def _terminate_isolated_browser_process(
    process: multiprocessing.Process,
    tracked_processes: Optional[Dict[int, int]] = None,
) -> None:
    """Stop, join, and reap the worker plus its complete browser process group."""
    process_group_id = process.pid
    tracked = dict(tracked_processes or {})
    tracked.update(_descendant_processes(process.pid))
    if os.name == "posix":
        # Give the worker's SIGTERM handler a chance to unwind browser objects
        # on their owning thread.  This is the only path that lets the browser
        # driver perform its own child waits after an external timeout/cancel.
        if process.is_alive():
            try:
                process.terminate()
            except (OSError, ProcessLookupError):
                pass
            process.join(timeout=2.0)

        if process.is_alive():
            tracked.update(_descendant_processes(process.pid))

        # If graceful cleanup did not empty the group, terminate the whole tree
        # by process-group identity.  No command-line/user-data-dir matching is
        # involved, so renderer, utility and crashpad descendants are covered.
        if _process_group_members(process_group_id) or _remaining_tracked_processes(tracked):
            _signal_tracked_processes(tracked, signal.SIGTERM)
            try:
                os.killpg(process_group_id, signal.SIGTERM)
            except (OSError, ProcessLookupError):
                pass
            process.join(timeout=0.5)
        if _process_group_members(process_group_id) or _remaining_tracked_processes(tracked):
            _signal_tracked_processes(tracked, signal.SIGKILL)
            try:
                os.killpg(process_group_id, signal.SIGKILL)
            except (OSError, ProcessLookupError):
                pass
    else:
        if process.is_alive():
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    capture_output=True,
                    timeout=5,
                    check=False,
                )
            except Exception:
                process.terminate()
    process.join(timeout=1.0)
    if process.is_alive():
        process.kill()
        process.join(timeout=1.0)
    _reap_adopted_processes(tracked)
    _reap_adopted_process_group(process_group_id)


def _finish_isolated_browser_process(
    process: multiprocessing.Process,
    tracked_processes: Optional[Dict[int, int]] = None,
) -> None:
    """Wait for a completed worker and clean any browser descendants it leaked."""
    process_group_id = process.pid
    tracked = dict(tracked_processes or {})
    tracked.update(_descendant_processes(process.pid))
    process.join(timeout=2.0)
    if (
        process.is_alive()
        or _process_group_members(process_group_id)
        or _remaining_tracked_processes(tracked)
    ):
        _terminate_isolated_browser_process(process, tracked)
    else:
        _reap_adopted_processes(tracked)
        _reap_adopted_process_group(process_group_id)


async def run_isolated_browser_task(
    func: Callable[..., Any],
    *args: Any,
    timeout: float,
    account_id: str,
    **kwargs: Any,
) -> Any:
    """Run a cancellable browser task in a child process.

    A ``ThreadPoolExecutor`` cannot cancel a running Playwright/DrissionPage
    call.  Risk recovery therefore uses this helper: timeout or coroutine
    cancellation kills the worker process group, including browser children,
    before the account worker is allowed to proceed.
    """
    deadline = time.monotonic() + max(0.1, float(timeout))
    slot_acquired = False
    account_lock_acquired = False
    # Reserve the existing parent-process slot and account lock before spawn.
    # All legacy thread tasks use these same guards, so isolated tasks cannot
    # bypass max concurrency or a persistent browser profile lock.
    try:
        while not account_lock_acquired:
            account_lock_acquired = account_browser_lock_manager.acquire(account_id, timeout=0)
            if account_lock_acquired:
                break
            if time.monotonic() >= deadline:
                raise BrowserTaskTimeoutError("browser account lock timed out")
            await asyncio.sleep(0.05)
        while not slot_acquired:
            slot_acquired = try_acquire_browser_slot(account_id)
            if slot_acquired:
                break
            if time.monotonic() >= deadline:
                raise BrowserTaskTimeoutError("browser slot timed out")
            await asyncio.sleep(0.05)

        _enable_child_subreaper()
        context = multiprocessing.get_context("spawn")
        result_queue = context.Queue(maxsize=1)
        process_report_queue = context.Queue()
        process = context.Process(
            target=_isolated_browser_process_entry,
            args=(result_queue, process_report_queue, func, args, kwargs),
            daemon=False,
        )
        process_finished = False
        observed_processes: Dict[int, int] = {}
        next_process_snapshot = 0.0
        process.start()
        while True:
            observed_processes.update(
                _drain_browser_process_reports(process_report_queue)
            )
            now = time.monotonic()
            if now >= next_process_snapshot:
                observed_processes.update(_descendant_processes(process.pid))
                next_process_snapshot = now + 0.2
            try:
                status, payload, reported_processes = result_queue.get_nowait()
                observed_processes.update(reported_processes)
                _finish_isolated_browser_process(process, observed_processes)
                process_finished = True
                if status == "ok":
                    return payload
                raise RuntimeError(f"browser_worker_{payload}")
            except queue.Empty:
                pass

            if not process.is_alive():
                try:
                    status, payload, reported_processes = result_queue.get(timeout=0.2)
                except queue.Empty:
                    _terminate_isolated_browser_process(process, observed_processes)
                    process_finished = True
                    raise RuntimeError("browser_worker_exited_without_result")
                observed_processes.update(reported_processes)
                _finish_isolated_browser_process(process, observed_processes)
                process_finished = True
                if status == "ok":
                    return payload
                raise RuntimeError(f"browser_worker_{payload}")

            if time.monotonic() >= deadline:
                _terminate_isolated_browser_process(process, observed_processes)
                process_finished = True
                raise BrowserTaskTimeoutError("browser task timed out")
            await asyncio.sleep(0.05)
    finally:
        if "process" in locals():
            if process.pid is not None and "process_report_queue" in locals():
                observed_processes.update(
                    _drain_browser_process_reports(process_report_queue)
                )
            if process.pid is not None and not locals().get("process_finished", False):
                _terminate_isolated_browser_process(
                    process,
                    locals().get("observed_processes", {}),
                )
            if "result_queue" in locals():
                result_queue.close()
                result_queue.join_thread()
            if "process_report_queue" in locals():
                if process.pid is not None:
                    observed_processes.update(
                        _drain_browser_process_reports(process_report_queue)
                    )
                    if _remaining_tracked_processes(observed_processes):
                        _terminate_isolated_browser_process(process, observed_processes)
                process_report_queue.close()
                process_report_queue.join_thread()
            process.close()
        if slot_acquired:
            release_browser_slot(account_id)
        if account_lock_acquired:
            account_browser_lock_manager.release(account_id)


def get_browser_task_executor() -> ThreadPoolExecutor:
    """返回浏览器任务专用线程池（与 asyncio 默认线程池隔离的单例）。

    线程池大小 = 浏览器并发槽位上限 + 少量余量。余量用于容纳"已进入任务但正在等待
    槽位/账号锁"的线程，避免它们排队时阻塞新任务进入；整体仍有上限，绝不会无限增长。
    """
    global _browser_task_executor
    if _browser_task_executor is None:
        with _browser_task_executor_lock:
            if _browser_task_executor is None:
                try:
                    slots = int(_slot_manager.max_concurrent or 1)
                except Exception:
                    slots = 1
                max_workers = max(2, slots + 2)
                _browser_task_executor = ThreadPoolExecutor(
                    max_workers=max_workers,
                    thread_name_prefix="browser-task",
                )
                logger.info(f"浏览器任务专用线程池初始化完成，max_workers={max_workers}")
    return _browser_task_executor


async def run_browser_task(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """在浏览器任务专用线程池中运行同步阻塞函数（替代 asyncio.to_thread）。

    用于所有长阻塞的浏览器/验证码任务，避免占用 asyncio 默认线程池导致
    aiohttp DNS 解析被饿死、网络请求集体超时。
    """
    loop = asyncio.get_running_loop()
    call = functools.partial(func, *args, **kwargs)
    return await loop.run_in_executor(get_browser_task_executor(), call)

