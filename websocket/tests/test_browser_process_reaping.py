from __future__ import annotations

import asyncio
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from loguru import logger

from common.services.captcha.concurrency import (
    BrowserTaskTimeoutError,
    _descendant_processes,
    _process_group_members,
    _read_proc_process,
    account_browser_lock_manager,
    get_browser_stats,
    run_isolated_browser_task,
)

logger.remove()

ITERATIONS = int(os.environ.get("BROWSER_REAP_TEST_ITERATIONS", "10"))


def _proc_state(pid: int) -> str | None:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        return stat.rsplit(")", 1)[1].strip().split()[0]
    except (FileNotFoundError, ProcessLookupError, PermissionError, IndexError):
        return None


def _chromium_process_identities() -> dict[tuple[int, int], tuple[str, str]]:
    """Return OS-visible Chromium identities keyed by PID and start time."""
    identities: dict[tuple[int, int], tuple[str, str]] = {}
    for proc_dir in Path("/proc").glob("[0-9]*"):
        try:
            pid = int(proc_dir.name)
            comm = (proc_dir / "comm").read_text(encoding="utf-8").strip()
        except (FileNotFoundError, ProcessLookupError, PermissionError, ValueError):
            continue
        if comm not in {"chrome", "chrome-headless", "chrome_crashpad"}:
            continue
        process = _read_proc_process(pid)
        if process is not None:
            identities[(pid, process[3])] = (process[0], comm)
    return identities


def _assert_no_new_chromium_processes(
    baseline: dict[tuple[int, int], tuple[str, str]],
) -> None:
    current = _chromium_process_identities()
    unexpected = {
        identity: details
        for identity, details in current.items()
        if identity not in baseline
    }
    assert unexpected == {}, unexpected


def _spawn_zombie_child(marker_path: str, block: bool) -> str:
    """Create an actual OS zombie without calling ``wait`` in the worker."""
    child = subprocess.Popen(
        [sys.executable, "-c", "import os; os._exit(0)"],
        close_fds=True,
    )
    deadline = time.monotonic() + 2.0
    state = None
    while time.monotonic() < deadline:
        state = _proc_state(child.pid)
        if state == "Z":
            break
        time.sleep(0.01)
    Path(marker_path).write_text(
        f"{os.getpid()} {child.pid} {os.getpgrp()} {state or '-'}",
        encoding="utf-8",
    )
    if block:
        time.sleep(30)
    return "completed"


def _launch_playwright_browser_and_block(marker_path: str) -> None:
    """Launch a real Chromium tree and leave the hard deadline to the supervisor."""
    from playwright.sync_api import sync_playwright

    playwright = sync_playwright().start()
    browser = None
    try:
        browser = playwright.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--no-zygote"],
        )
        process_group_id = os.getpgrp()
        descendants = _descendant_processes(os.getpid())
        names = []
        for pid in descendants:
            try:
                names.append(Path(f"/proc/{pid}/comm").read_text(encoding="utf-8").strip())
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                pass
        Path(marker_path).write_text(
            f"{os.getpid()} {process_group_id} "
            f"{','.join(str(pid) for pid in sorted(descendants))} "
            f"{'|'.join(sorted(names))}",
            encoding="utf-8",
        )
        time.sleep(30)
    finally:
        if browser is not None:
            browser.close()
        playwright.stop()


def _run_drissionpage_fallback_success(marker_path: str, user_data_dir: str):
    """Exercise a real DrissionPage Chromium lifecycle with controlled success."""
    from common.services.captcha.drissionpage_slider import DrissionPageSliderService

    service = DrissionPageSliderService(
        user_id=f"drission-{os.getpid()}",
        headless=True,
        browser_timeout=5,
        user_data_dir=user_data_dir,
    )
    try:
        process_group_id = os.getpgrp()
        browser_pid = int(service.browser.process_id)
        browser_process = _read_proc_process(browser_pid)
        descendants = _descendant_processes(browser_pid)
        if browser_process is not None:
            descendants[browser_pid] = browser_process[3]
        names = []
        for pid in descendants:
            try:
                names.append(Path(f"/proc/{pid}/comm").read_text(encoding="utf-8").strip())
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                pass
        Path(marker_path).write_text(
            f"{os.getpid()} {process_group_id} "
            f"{','.join(str(pid) for pid in sorted(descendants))} "
            f"{'|'.join(sorted(names))}",
            encoding="utf-8",
        )
        # The integration boundary under test is browser process ownership and
        # cleanup.  Keep the challenge outcome deterministic while using the real
        # DrissionPage browser/driver launch and quit implementation.
        service._slide = lambda: None
        service._detect_blocked = lambda: False
        service.get_cookies_dict = lambda: {"x5sec": "test-value"}
        return service.run("about:blank")
    finally:
        service.close()


def _read_marker(marker_path: Path) -> tuple[int, int, int, str]:
    worker_pid, child_pid, process_group_id, state = marker_path.read_text(
        encoding="utf-8"
    ).split()
    return int(worker_pid), int(child_pid), int(process_group_id), state


def _assert_process_group_reaped(marker_path: Path) -> None:
    worker_pid, child_pid, process_group_id, initial_state = _read_marker(marker_path)
    assert initial_state == "Z", "fixture did not create a real OS zombie"
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if (
            _proc_state(worker_pid) is None
            and _proc_state(child_pid) is None
            and not _process_group_members(process_group_id)
        ):
            break
        time.sleep(0.02)
    assert _proc_state(worker_pid) is None
    assert _proc_state(child_pid) is None
    assert _process_group_members(process_group_id) == {}


@unittest.skipUnless(sys.platform == "linux", "requires Linux procfs/subreaper")
class BrowserProcessReapingIntegrationTest(unittest.TestCase):
    @unittest.skipUnless(
        importlib.util.find_spec("DrissionPage") is not None,
        "DrissionPage is not installed",
    )
    def test_ten_real_drissionpage_fallbacks_leave_no_chromium_processes(self):
        chromium_baseline = _chromium_process_identities()
        with tempfile.TemporaryDirectory() as temp_dir:
            for iteration in range(ITERATIONS):
                marker = Path(temp_dir) / f"drission-fallback-{iteration}.txt"
                user_data_dir = Path(temp_dir) / f"drission-profile-{iteration}"
                result = asyncio.run(
                    run_isolated_browser_task(
                        _run_drissionpage_fallback_success,
                        str(marker),
                        str(user_data_dir),
                        timeout=20,
                        account_id=f"drission-fallback-{iteration}",
                    )
                )
                self.assertEqual(result, (True, {"x5sec": "test-value"}))
                worker_pid, process_group_id, descendant_pids, names = marker.read_text(
                    encoding="utf-8"
                ).split(maxsplit=3)
                self.assertTrue(
                    any(name.startswith("chrome") for name in names.split("|")),
                    names,
                )
                self.assertIsNone(_proc_state(int(worker_pid)))
                self.assertEqual(_process_group_members(int(process_group_id)), {})
                for pid in descendant_pids.split(","):
                    process = _read_proc_process(int(pid))
                    self.assertIsNone(process, (pid, process))
                _assert_no_new_chromium_processes(chromium_baseline)

        self.assertEqual(get_browser_stats()["active_count"], 0)

    @unittest.skipUnless(
        importlib.util.find_spec("playwright") is not None,
        "Playwright is not installed",
    )
    def test_ten_real_playwright_timeouts_leave_no_chromium_processes(self):
        chromium_baseline = _chromium_process_identities()
        with tempfile.TemporaryDirectory() as temp_dir:
            for iteration in range(ITERATIONS):
                marker = Path(temp_dir) / f"playwright-timeout-{iteration}.txt"
                with self.assertRaises(BrowserTaskTimeoutError):
                    asyncio.run(
                        run_isolated_browser_task(
                            _launch_playwright_browser_and_block,
                            str(marker),
                            # Repeated cold starts can exceed six seconds on a
                            # loaded Docker/WSL host.  The fixture blocks for 30
                            # seconds, so twelve still guarantees a hard timeout
                            # after the real Chromium tree has been observed.
                            timeout=12.0,
                            account_id=f"playwright-timeout-{iteration}",
                        )
                    )
                worker_pid, process_group_id, descendant_pids, names = marker.read_text(
                    encoding="utf-8"
                ).split(maxsplit=3)
                self.assertTrue(
                    any(name.startswith("chrome") for name in names.split("|")),
                    names,
                )
                self.assertIsNone(_proc_state(int(worker_pid)))
                self.assertEqual(_process_group_members(int(process_group_id)), {})
                for pid in descendant_pids.split(","):
                    self.assertIsNone(_proc_state(int(pid)))
                _assert_no_new_chromium_processes(chromium_baseline)

        self.assertEqual(get_browser_stats()["active_count"], 0)

    def test_ten_isolated_browser_timeouts_reap_real_os_zombies(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            for iteration in range(ITERATIONS):
                marker = Path(temp_dir) / f"timeout-{iteration}.txt"
                with self.assertRaises(BrowserTaskTimeoutError):
                    asyncio.run(
                        run_isolated_browser_task(
                            _spawn_zombie_child,
                            str(marker),
                            True,
                            timeout=4.0,
                            account_id=f"timeout-account-{iteration}",
                        )
                    )
                _assert_process_group_reaped(marker)

        self.assertEqual(get_browser_stats()["active_count"], 0)

    def test_ten_normal_browser_completions_reap_real_os_zombies(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            for iteration in range(ITERATIONS):
                marker = Path(temp_dir) / f"normal-{iteration}.txt"
                result = asyncio.run(
                    run_isolated_browser_task(
                        _spawn_zombie_child,
                        str(marker),
                        False,
                        timeout=3,
                        account_id=f"normal-account-{iteration}",
                    )
                )
                self.assertEqual(result, "completed")
                _assert_process_group_reaped(marker)

        self.assertEqual(get_browser_stats()["active_count"], 0)

    def test_cancelled_browser_task_reaps_processes_and_releases_guards(self):
        account_id = "cancelled-account"
        with tempfile.TemporaryDirectory() as temp_dir:
            marker = Path(temp_dir) / "cancelled.txt"

            async def _cancel_running_task():
                task = asyncio.create_task(
                    run_isolated_browser_task(
                        _spawn_zombie_child,
                        str(marker),
                        True,
                        timeout=30,
                        account_id=account_id,
                    )
                )
                deadline = time.monotonic() + 3.0
                while not marker.exists() and time.monotonic() < deadline:
                    await asyncio.sleep(0.02)
                self.assertTrue(marker.exists())
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

            asyncio.run(_cancel_running_task())
            _assert_process_group_reaped(marker)

        self.assertEqual(get_browser_stats()["active_count"], 0)
        self.assertTrue(account_browser_lock_manager.acquire(account_id, timeout=0))
        account_browser_lock_manager.release(account_id)


if __name__ == "__main__":
    unittest.main()
