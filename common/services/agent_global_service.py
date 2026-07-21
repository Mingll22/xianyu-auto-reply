"""全局 DeepSeek Agent 配置、健康与可观测性服务。

该模块刻意不执行 Agent Tool Loop；它提供后续 runtime 可复用的配置预检、
Provider 调用记录及健康/统计基础设施。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from time import perf_counter
from typing import Literal

import asyncio

import aiohttp
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from common.core.config import get_settings
from common.db.session import async_session_maker
from common.models import (
    AgentGlobalSettings,
    AgentProviderCallLog,
    AgentProviderCredential,
    AgentRun,
    AgentToolCall,
    ServiceHealthCheck,
)
from common.schemas.agent import (
    DEFAULT_ALLOWED_TOOLS,
    AgentHealthOverviewResponse,
    AgentObservabilityMetricsResponse,
    AgentProviderFailureResponse,
    AgentRuntimeStatusResponse,
    AgentSettingsAdminResponse,
    HealthCheckSummary,
    MetricsBucket,
)

BUSINESS_PROVIDER_REQUEST_TYPE = "agent_completion"
SERVICE_DEEPSEEK = "deepseek"
SERVICE_PRODUCT = "product_intelligence"
STATUS_UNCONFIGURED = "unconfigured"
STATUS_UNKNOWN = "unknown"
STATUS_HEALTHY = "healthy"
STATUS_DEGRADED = "degraded"
STATUS_UNAVAILABLE = "unavailable"
STATUS_DISABLED = "disabled"
HEALTHY_PROVIDER_SUCCESS_RATE = 0.95
DEGRADED_LATENCY_MS = 5000


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _safe_error_summary(error: Exception | str | None, http_status: int | None = None) -> str | None:
    """仅返回可展示的短摘要，绝不转发第三方响应正文或异常原文。"""
    if http_status:
        return f"HTTP {http_status}"
    if isinstance(error, (asyncio.TimeoutError, TimeoutError)):
        return "请求超时"
    if isinstance(error, aiohttp.ClientError):
        return "网络连接失败"
    if error:
        return "请求失败"
    return None


@dataclass(frozen=True)
class GlobalAgentRuntimeConfig:
    code: Literal[
        "AGENT_DISABLED",
        "AGENT_NO_ACTIVE_CREDENTIAL",
        "AGENT_ACTIVE_CREDENTIAL_DISABLED",
        "AGENT_ACTIVE_CREDENTIAL_MISSING_KEY",
        "AGENT_PROVIDER_UNHEALTHY",
        "AGENT_AVAILABLE",
    ]
    settings: AgentGlobalSettings
    credential: AgentProviderCredential | None
    health_status: str

    @property
    def configured(self) -> bool:
        return bool(self.credential and self.credential.enabled and self.credential.api_key.strip())

    @property
    def available(self) -> bool:
        return self.code == "AGENT_AVAILABLE"


class AgentGlobalSettingsService:
    """全局单例配置读写服务。"""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_or_create(self) -> AgentGlobalSettings:
        setting = await self.session.get(AgentGlobalSettings, 1)
        if setting:
            await self._migrate_legacy_key(setting)
            return setting
        setting = AgentGlobalSettings(
            id=1,
            enabled=False,
            provider_preset="deepseek_official",
            base_url="https://api.deepseek.com",
            api_key="",
            credential_version=0, active_credential_id=None,
            default_model="deepseek-v4-flash",
            thinking_enabled=False,
            reply_mode="draft",
            trigger_mode="manual",
            max_tool_rounds=3,
            request_timeout_seconds=30,
            allowed_tools_json=list(DEFAULT_ALLOWED_TOOLS),
        )
        self.session.add(setting)
        await self.session.flush()
        await self.session.refresh(setting)
        return setting

    async def _migrate_legacy_key(self, setting: AgentGlobalSettings) -> None:
        """一次性迁移旧列；查询不到凭据时才复制，避免重复或覆盖管理员记录。"""
        if not (setting.api_key or "").strip():
            return
        exists = (await self.session.execute(select(AgentProviderCredential.id).limit(1))).scalar_one_or_none()
        if exists is not None:
            return
        credential = AgentProviderCredential(name="默认 Key", api_key=setting.api_key, enabled=True, credential_version=max(setting.credential_version, 1))
        self.session.add(credential); await self.session.flush()
        setting.active_credential_id = credential.id
        setting.api_key = ""
        await self.session.flush()

    async def update(self, payload: dict, updated_by: int) -> tuple[AgentGlobalSettings, bool]:
        setting = await self.get_or_create()
        key_changed = False
        mapping = {
            "enabled": "enabled",
            "provider_preset": "provider_preset",
            "base_url": "base_url",
            "default_model": "default_model",
            "thinking_enabled": "thinking_enabled",
            "reasoning_effort": "reasoning_effort",
            "system_prompt": "system_prompt",
            "reply_mode": "reply_mode",
            "trigger_mode": "trigger_mode",
            "max_tool_rounds": "max_tool_rounds",
            "request_timeout_seconds": "request_timeout_seconds",
        }
        for input_name, field_name in mapping.items():
            if input_name in payload:
                setattr(setting, field_name, payload[input_name])
        if "allowed_tools" in payload:
            setting.allowed_tools_json = payload["allowed_tools"]
        setting.updated_by = updated_by
        await self.session.flush()
        return setting, key_changed

    @staticmethod
    def to_admin_response(setting: AgentGlobalSettings) -> AgentSettingsAdminResponse:
        return AgentSettingsAdminResponse(
            id=setting.id,
            enabled=setting.enabled,
            provider_preset=setting.provider_preset,
            base_url=setting.base_url,
            active_credential_id=setting.active_credential_id,
            default_model=setting.default_model,
            thinking_enabled=setting.thinking_enabled,
            reasoning_effort=setting.reasoning_effort,
            system_prompt=setting.system_prompt,
            reply_mode=setting.reply_mode,
            trigger_mode=setting.trigger_mode,
            max_tool_rounds=setting.max_tool_rounds,
            request_timeout_seconds=setting.request_timeout_seconds,
            allowed_tools=list(setting.allowed_tools_json or []),
            updated_by=setting.updated_by,
            created_at=setting.created_at,
            updated_at=setting.updated_at,
        )


@dataclass(frozen=True)
class ResolvedAgentCredential:
    credential_id: int
    credential_name: str
    credential_version: int
    api_key: str


async def resolve_active_agent_credential(session: AsyncSession, setting: AgentGlobalSettings | None = None) -> tuple[ResolvedAgentCredential | None, str | None]:
    setting = setting or await AgentGlobalSettingsService(session).get_or_create()
    if not setting.active_credential_id:
        return None, "AGENT_NO_ACTIVE_CREDENTIAL"
    credential = await session.get(AgentProviderCredential, setting.active_credential_id)
    if credential is None:
        return None, "AGENT_NO_ACTIVE_CREDENTIAL"
    if not credential.enabled:
        return None, "AGENT_ACTIVE_CREDENTIAL_DISABLED"
    if not credential.api_key.strip():
        return None, "AGENT_ACTIVE_CREDENTIAL_MISSING_KEY"
    return ResolvedAgentCredential(credential.id, credential.name, credential.credential_version, credential.api_key), None


class AgentProviderCallRecorder:
    """供后续 Agent runtime 包装真实 Provider 请求的无正文记录器。"""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def record(
        self,
        settings: AgentGlobalSettings | object,
        credential: ResolvedAgentCredential,
        *,
        success: bool,
        started_at: datetime,
        finished_at: datetime,
        request_type: str = BUSINESS_PROVIDER_REQUEST_TYPE,
        agent_run_id: int | None = None,
        http_status: int | None = None,
        finish_reason: str | None = None,
        error_type: str | None = None,
        error_code: str | None = None,
        latency_ms: int | None = None,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        total_tokens: int | None = None,
        cached_prompt_tokens: int | None = None,
        cache_miss_prompt_tokens: int | None = None,
        tool_call_count: int = 0,
        phase: str | None = None,
        attempt: int = 1,
    ) -> AgentProviderCallLog:
        log = AgentProviderCallLog(
            agent_run_id=agent_run_id,
            provider_config_id=getattr(settings, "settings_id", 1),
            platform_user_id=getattr(settings, "platform_user_id", None),
            phase=phase,
            attempt=max(1, int(attempt)),
            credential_version=credential.credential_version,
            credential_id=credential.credential_id,
            credential_name_snapshot=credential.credential_name,
            provider_preset=getattr(settings, "provider", getattr(settings, "provider_preset", "deepseek_official")),
            model=getattr(settings, "model", getattr(settings, "default_model", "")),
            request_type=request_type,
            success=success,
            http_status=http_status,
            finish_reason=finish_reason,
            error_type=error_type,
            error_code=error_code,
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            cached_prompt_tokens=cached_prompt_tokens,
            cache_miss_prompt_tokens=cache_miss_prompt_tokens,
            tool_call_count=tool_call_count,
            started_at=started_at,
            finished_at=finished_at,
        )
        self.session.add(log)
        # 业务请求同时作为被动健康信号；connection_test 不计入业务指标，也不走此分支。
        if request_type == BUSINESS_PROVIDER_REQUEST_TYPE:
            self.session.add(ServiceHealthCheck(
                service_type=SERVICE_DEEPSEEK,
                check_type="passive_call",
                credential_version=credential.credential_version,
                success=success,
                status=STATUS_HEALTHY if success else STATUS_UNAVAILABLE,
                latency_ms=latency_ms,
                http_status=http_status,
                error_type=error_type,
                error_message_summary=_safe_error_summary(None, http_status) if not success else None,
                checked_at=finished_at,
            ))
        await self.session.flush()
        return log


class AgentHealthService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def record(
        self,
        *,
        service_type: str,
        check_type: str,
        credential_version: int | None,
        success: bool,
        status: str,
        latency_ms: int | None = None,
        http_status: int | None = None,
        error_type: str | None = None,
        error_message_summary: str | None = None,
        checked_at: datetime | None = None,
    ) -> ServiceHealthCheck:
        check = ServiceHealthCheck(
            service_type=service_type,
            check_type=check_type,
            credential_version=credential_version,
            success=success,
            status=status,
            latency_ms=latency_ms,
            http_status=http_status,
            error_type=error_type,
            error_message_summary=error_message_summary,
            checked_at=checked_at or utc_now(),
        )
        self.session.add(check)
        await self.session.flush()
        return check

    async def test_deepseek(
        self,
        settings: AgentGlobalSettings,
        *,
        check_type: Literal["manual_test", "active_probe"] = "manual_test",
    ) -> ServiceHealthCheck:
        credential, resolve_error = await resolve_active_agent_credential(self.session, settings)
        if credential is None:
            return await self.record(
                service_type=SERVICE_DEEPSEEK,
                check_type=check_type,
                credential_version=None,
                success=False,
                status=STATUS_UNCONFIGURED,
            )

        started_at = utc_now()
        timer = perf_counter()
        http_status: int | None = None
        success = False
        error_type: str | None = None
        summary: str | None = None
        try:
            url = f"{settings.base_url.rstrip('/')}/models"
            timeout = aiohttp.ClientTimeout(total=min(max(settings.request_timeout_seconds, 5), 120))
            async with aiohttp.ClientSession(timeout=timeout) as client:
                async with client.get(
                    url,
                    headers={"Authorization": f"Bearer {credential.api_key}", "Accept": "application/json"},
                    allow_redirects=False,
                ) as response:
                    http_status = response.status
            success = 200 <= (http_status or 0) < 300
            if not success:
                error_type = "http_error"
                summary = _safe_error_summary(None, http_status)
        except (asyncio.TimeoutError, TimeoutError) as exc:
            error_type = "timeout"
            summary = _safe_error_summary(exc)
        except aiohttp.ClientError as exc:
            error_type = "network_error"
            summary = _safe_error_summary(exc)
        except Exception as exc:  # 不把异常原文记录到数据库或 API。
            error_type = "request_error"
            summary = _safe_error_summary(exc)

        finished_at = utc_now()
        latency_ms = round((perf_counter() - timer) * 1000)
        status = STATUS_HEALTHY if success else STATUS_UNAVAILABLE
        check = await self.record(
            service_type=SERVICE_DEEPSEEK,
            check_type=check_type,
            credential_version=credential.credential_version,
            success=success,
            status=status,
            latency_ms=latency_ms,
            http_status=http_status,
            error_type=error_type,
            error_message_summary=summary,
            checked_at=finished_at,
        )
        await AgentProviderCallRecorder(self.session).record(
            settings, credential,
            request_type="connection_test",
            success=success,
            started_at=started_at,
            finished_at=finished_at,
            http_status=http_status,
            error_type=error_type,
            latency_ms=latency_ms,
            phase="health_check",
        )
        return check

    async def probe_product_intelligence(self) -> ServiceHealthCheck:
        settings = get_settings()
        base_url = settings.product_intelligence_base_url.strip().rstrip("/")
        if not base_url:
            return await self.record(
                service_type=SERVICE_PRODUCT,
                check_type="active_probe",
                credential_version=None,
                success=False,
                status=STATUS_UNKNOWN,
            )

        timer = perf_counter()
        http_status: int | None = None
        success = False
        error_type: str | None = None
        summary: str | None = None
        try:
            headers = {"Accept": "application/json"}
            if settings.product_intelligence_api_key:
                headers["X-API-Key"] = settings.product_intelligence_api_key
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=10),
                trust_env=settings.product_intelligence_trust_env,
            ) as client:
                async with client.get(f"{base_url}/api/health", headers=headers, allow_redirects=False) as response:
                    http_status = response.status
            success = 200 <= (http_status or 0) < 300
            if not success:
                error_type = "http_error"
                summary = _safe_error_summary(None, http_status)
        except (asyncio.TimeoutError, TimeoutError) as exc:
            error_type = "timeout"
            summary = _safe_error_summary(exc)
        except aiohttp.ClientError as exc:
            error_type = "network_error"
            summary = _safe_error_summary(exc)
        except Exception as exc:
            error_type = "request_error"
            summary = _safe_error_summary(exc)
        return await self.record(
            service_type=SERVICE_PRODUCT,
            check_type="active_probe",
            credential_version=None,
            success=success,
            status=STATUS_HEALTHY if success else STATUS_UNAVAILABLE,
            latency_ms=round((perf_counter() - timer) * 1000),
            http_status=http_status,
            error_type=error_type,
            error_message_summary=summary,
        )

    async def _recent_checks(self, service_type: str, credential_version: int | None, limit: int = 3) -> list[ServiceHealthCheck]:
        stmt = select(ServiceHealthCheck).where(ServiceHealthCheck.service_type == service_type)
        if credential_version is not None:
            stmt = stmt.where(ServiceHealthCheck.credential_version == credential_version)
        stmt = stmt.order_by(ServiceHealthCheck.checked_at.desc()).limit(limit)
        return list((await self.session.execute(stmt)).scalars())

    async def summary(self, service_type: str, credential_version: int | None = None) -> HealthCheckSummary:
        checks = await self._recent_checks(service_type, credential_version, limit=3)
        if not checks:
            return HealthCheckSummary(service_type=service_type, status=STATUS_UNKNOWN, credential_version=credential_version)
        latest = checks[0]
        last_success = next((check for check in checks if check.success), None)
        last_error = next((check for check in checks if not check.success), None)
        status = latest.status
        if len(checks) == 3 and all(not check.success for check in checks):
            status = STATUS_UNAVAILABLE
        return HealthCheckSummary(
            service_type=service_type,
            status=status,
            checked_at=_as_utc(latest.checked_at),
            last_success_at=_as_utc(last_success.checked_at) if last_success else None,
            last_error_at=_as_utc(last_error.checked_at) if last_error else None,
            error_message_summary=latest.error_message_summary if not latest.success else None,
            credential_version=credential_version,
        )

    async def deepseek_summary(self, settings: AgentGlobalSettings) -> HealthCheckSummary:
        credential, _ = await resolve_active_agent_credential(self.session, settings)
        if credential is None:
            return HealthCheckSummary(service_type=SERVICE_DEEPSEEK, status=STATUS_UNCONFIGURED, credential_version=None)
        if not settings.enabled:
            return HealthCheckSummary(service_type=SERVICE_DEEPSEEK, status=STATUS_DISABLED, credential_version=credential.credential_version)

        summary = await self.summary(SERVICE_DEEPSEEK, credential.credential_version)
        if summary.status == STATUS_UNKNOWN:
            return summary
        start = utc_now() - timedelta(hours=1)
        logs = list((await self.session.execute(
            select(AgentProviderCallLog).where(
                AgentProviderCallLog.request_type == BUSINESS_PROVIDER_REQUEST_TYPE,
                AgentProviderCallLog.started_at >= start,
            )
        )).scalars())
        if logs:
            success_rate = sum(1 for log in logs if log.success) / len(logs)
            latencies = [log.latency_ms for log in logs if log.latency_ms is not None]
            average_latency = sum(latencies) / len(latencies) if latencies else 0
            if success_rate < HEALTHY_PROVIDER_SUCCESS_RATE or average_latency > DEGRADED_LATENCY_MS:
                return summary.model_copy(update={"status": STATUS_DEGRADED})
            if len(logs) >= 3 and all(not log.success for log in logs[-3:]):
                return summary.model_copy(update={"status": STATUS_UNAVAILABLE})
        return summary.model_copy(update={"status": STATUS_HEALTHY if summary.status == STATUS_HEALTHY else summary.status})

    async def overview(self, settings: AgentGlobalSettings) -> AgentHealthOverviewResponse:
        return AgentHealthOverviewResponse(
            deepseek=await self.deepseek_summary(settings),
            product_intelligence=await self.summary(SERVICE_PRODUCT),
        )


async def get_global_agent_runtime_config(session: AsyncSession) -> GlobalAgentRuntimeConfig:
    """后续 WebSocket Agent 的统一预检入口；未配 Key 时不会产生 HTTP 请求。"""
    settings = await AgentGlobalSettingsService(session).get_or_create()
    credential, credential_error = await resolve_active_agent_credential(session, settings)
    health = await AgentHealthService(session).deepseek_summary(settings)
    if not settings.enabled:
        code = "AGENT_DISABLED"
    elif credential is None:
        code = credential_error or "AGENT_NO_ACTIVE_CREDENTIAL"
    elif health.status == STATUS_UNAVAILABLE:
        code = "AGENT_PROVIDER_UNHEALTHY"
    else:
        code = "AGENT_AVAILABLE"
    return GlobalAgentRuntimeConfig(code=code, settings=settings, credential=await session.get(AgentProviderCredential, credential.credential_id) if credential else None, health_status=health.status)


async def get_agent_public_status(session: AsyncSession) -> AgentRuntimeStatusResponse:
    runtime = await get_global_agent_runtime_config(session)
    return AgentRuntimeStatusResponse(
        enabled=runtime.settings.enabled,
        configured=runtime.configured,
        available=runtime.available,
        health_status=runtime.health_status,
        default_model=runtime.settings.default_model,
        trigger_mode=runtime.settings.trigger_mode if runtime.settings.trigger_mode in {"manual", "incoming_draft"} else "manual",
    )


class AgentObservabilityService:
    def __init__(self, session: AsyncSession):
        self.session = session

    @staticmethod
    def _range_definition(range_name: str) -> tuple[int, timedelta]:
        mapping = {
            "24h": (24, timedelta(hours=1)),
            "7d": (21, timedelta(hours=8)),
            "30d": (30, timedelta(days=1)),
        }
        if range_name not in mapping:
            raise ValueError("range 仅支持 24h、7d 或 30d")
        return mapping[range_name]

    @staticmethod
    def _percentile_95(values: list[int]) -> float | None:
        if not values:
            return None
        ordered = sorted(values)
        return float(ordered[max(0, (95 * len(ordered) + 99) // 100 - 1)])

    @classmethod
    def _metric_bucket(
        cls,
        start_at: datetime,
        end_at: datetime,
        logs: list[AgentProviderCallLog],
        runs: list[AgentRun],
        tools: list[AgentToolCall],
        tool_timestamps: dict[int, datetime] | None = None,
    ) -> MetricsBucket:
        calls = len(logs)
        success_count = sum(1 for log in logs if log.success)
        failed_count = calls - success_count
        provider_latencies = [log.latency_ms for log in logs if log.latency_ms is not None]
        run_success = sum(1 for run in runs if run.status in {"generated", "draft_pending", "completed"})
        run_failed = sum(1 for run in runs if run.status in {"provider_failed", "tool_failed", "validation_failed", "failed"})
        run_latencies = [int(run.total_duration_ms) for run in runs if run.total_duration_ms is not None]
        tool_success = sum(1 for tool in tools if tool.success)
        tool_latencies = [int(tool.latency_ms) for tool in tools if tool.latency_ms is not None]
        result_count = 0
        tool_names: dict[str, int] = {}
        for tool in tools:
            tool_names[tool.tool_name] = tool_names.get(tool.tool_name, 0) + 1
            summary = tool.result_summary_json if isinstance(tool.result_summary_json, dict) else {}
            value = summary.get("result_count")
            if isinstance(value, int) and value > 0:
                result_count += value
        prompt_tokens = sum(log.prompt_tokens or 0 for log in logs)
        cached_tokens = sum(log.cached_prompt_tokens or 0 for log in logs)
        agent_completed_values = [value for run in runs if (value := _as_utc(run.completed_at or run.finished_at)) is not None]
        provider_completed_values = [value for log in logs if (value := _as_utc(log.finished_at)) is not None]
        tool_completed_values = [
            value
            for tool in tools
            if (
                value := (tool_timestamps or {}).get(getattr(tool, "id", -1))
                or _as_utc(tool.created_at)
            ) is not None
        ]
        completed_values = agent_completed_values + provider_completed_values + tool_completed_values
        return MetricsBucket(
            start_at=start_at,
            end_at=end_at,
            provider_calls=calls,
            provider_success_count=success_count,
            provider_failed_count=failed_count,
            provider_success_rate=success_count / calls if calls else None,
            agent_runs=len(runs),
            agent_success_count=run_success,
            agent_failed_count=run_failed,
            agent_success_rate=run_success / len(runs) if runs else None,
            tool_calls=len(tools),
            tool_success_count=tool_success,
            tool_failed_count=len(tools) - tool_success,
            tool_success_rate=tool_success / len(tools) if tools else None,
            tool_result_count=result_count,
            tool_name_summary=tool_names,
            prompt_tokens=prompt_tokens,
            completion_tokens=sum(log.completion_tokens or 0 for log in logs),
            cached_prompt_tokens=cached_tokens,
            cache_rate=cached_tokens / prompt_tokens if prompt_tokens else None,
            total_tokens=sum(log.total_tokens or 0 for log in logs),
            average_latency_ms=sum(provider_latencies) / len(provider_latencies) if provider_latencies else None,
            provider_average_latency_ms=sum(provider_latencies) / len(provider_latencies) if provider_latencies else None,
            tool_average_latency_ms=sum(tool_latencies) / len(tool_latencies) if tool_latencies else None,
            agent_average_latency_ms=sum(run_latencies) / len(run_latencies) if run_latencies else None,
            agent_p95_latency_ms=cls._percentile_95(run_latencies),
            provider_p95_latency_ms=cls._percentile_95(provider_latencies),
            tool_p95_latency_ms=cls._percentile_95(tool_latencies),
            agent_last_completed_at=max(agent_completed_values) if agent_completed_values else None,
            provider_last_completed_at=max(provider_completed_values) if provider_completed_values else None,
            tool_last_completed_at=max(tool_completed_values) if tool_completed_values else None,
            last_completed_at=max(completed_values) if completed_values else None,
        )

    async def metrics(self, range_name: str, platform_user_id: int, credential_id: int | None = None) -> AgentObservabilityMetricsResponse:
        bucket_count, bucket_width = self._range_definition(range_name)
        now = utc_now()
        start = now - bucket_width * bucket_count
        stmt = select(AgentProviderCallLog).where(
                AgentProviderCallLog.platform_user_id == platform_user_id,
                AgentProviderCallLog.agent_run_id.is_not(None),
                AgentProviderCallLog.started_at >= start,
            )
        if credential_id is not None:
            stmt = stmt.where(AgentProviderCallLog.credential_id == credential_id)
        logs = list((await self.session.execute(stmt.order_by(AgentProviderCallLog.started_at.asc()))).scalars())
        run_time_condition = or_(
            AgentRun.started_at >= start,
            and_(AgentRun.started_at.is_(None), AgentRun.created_at >= start),
        )
        runs = list((await self.session.execute(
            select(AgentRun).where(
                AgentRun.platform_user_id == platform_user_id,
                run_time_condition,
            ).order_by(AgentRun.created_at.asc())
        )).scalars())
        tools = list((await self.session.execute(
            select(AgentToolCall).join(AgentRun, AgentRun.id == AgentToolCall.agent_run_id).where(
                AgentRun.platform_user_id == platform_user_id,
                run_time_condition,
            ).order_by(AgentToolCall.created_at.asc())
        )).scalars())
        run_timestamps = {
            run.id: _as_utc(run.started_at or run.created_at)
            for run in runs
        }
        tool_timestamps = {
            tool.id: run_timestamps.get(tool.agent_run_id) or _as_utc(tool.created_at)
            for tool in tools
        }
        logs = [log for log in logs if start <= _as_utc(log.started_at) < now]
        runs = [run for run in runs if (timestamp := run_timestamps.get(run.id)) is not None and start <= timestamp < now]
        tools = [tool for tool in tools if (timestamp := tool_timestamps.get(tool.id)) is not None and start <= timestamp < now]
        buckets: list[MetricsBucket] = []
        for index in range(bucket_count):
            bucket_start = start + bucket_width * index
            bucket_end = bucket_start + bucket_width
            bucket_logs = [
                log for log in logs
                if bucket_start <= _as_utc(log.started_at) < bucket_end
            ]
            bucket_runs = [run for run in runs if bucket_start <= run_timestamps[run.id] < bucket_end]
            bucket_tools = [tool for tool in tools if bucket_start <= tool_timestamps[tool.id] < bucket_end]
            buckets.append(self._metric_bucket(bucket_start, bucket_end, bucket_logs, bucket_runs, bucket_tools, tool_timestamps))
        total = self._metric_bucket(start, now, logs, runs, tools, tool_timestamps)
        setting = await AgentGlobalSettingsService(self.session).get_or_create()
        last_success = next((log for log in reversed(logs) if log.success), None)
        last_error = next((log for log in reversed(logs) if not log.success), None)
        return AgentObservabilityMetricsResponse(
            range=range_name,
            start_at=start,
            **total.model_dump(exclude={"start_at"}),
            last_success_at=_as_utc(last_success.finished_at) if last_success else None,
            last_error_at=_as_utc(last_error.finished_at) if last_error else None,
            buckets=buckets,
            health=await AgentHealthService(self.session).overview(setting),
        )

    async def failures(self, platform_user_id: int, limit: int = 50) -> list[AgentProviderFailureResponse]:
        logs = list((await self.session.execute(
            select(AgentProviderCallLog).where(
                AgentProviderCallLog.platform_user_id == platform_user_id,
                AgentProviderCallLog.agent_run_id.is_not(None),
                AgentProviderCallLog.success.is_(False),
            ).order_by(AgentProviderCallLog.started_at.desc()).limit(limit)
        )).scalars())
        return [
            AgentProviderFailureResponse(
                id=log.id,
                started_at=_as_utc(log.started_at),
                model=log.model,
                error_type=log.error_type,
                http_status=log.http_status,
                latency_ms=log.latency_ms,
                request_type=log.request_type,
                credential_version=log.credential_version,
            )
            for log in logs
        ]


async def run_deepseek_active_probe() -> None:
    """供 scheduler 调用的独立事务入口。"""
    async with async_session_maker() as session:
        settings = await AgentGlobalSettingsService(session).get_or_create()
        await AgentHealthService(session).test_deepseek(settings, check_type="active_probe")
        await session.commit()


async def run_product_intelligence_active_probe() -> None:
    """供 scheduler 调用的独立事务入口。"""
    async with async_session_maker() as session:
        await AgentHealthService(session).probe_product_intelligence()
        await session.commit()
