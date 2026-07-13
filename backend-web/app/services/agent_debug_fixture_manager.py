"""Owner-scoped development fixture for exercising the real product tool chain."""
from __future__ import annotations

import os
import re

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from common.models import AgentDebugFixture, AgentProductSource, AgentUserSettings
from common.services.agent_user_config_resolver import AgentUserConfigResolver


TOOLS = ("product.list_categories", "product.search_products", "product.get_product_detail")
MODES = frozenset({"success", "timeout", "schema_invalid", "upstream_500"})
_NAMESPACE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}$")


class DebugFixtureError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def debug_fixture_runtime_allowed() -> bool:
    return (os.getenv("ENVIRONMENT") or os.getenv("APP_ENV") or "production").casefold() in {"development", "dev", "test", "testing"}


def _mapping() -> tuple[dict, dict]:
    parameters = {
        "categories": {},
        "search": {"query": "query", "brand": "brand", "category_id": "category_id", "limit": "limit"},
        "detail": {"product_id": "product_id"},
    }
    product_fields = {
        "product_id": "id", "title": "title", "brand": "brand", "model_or_sku": "sku",
        "category_id": "category_id", "category_path": "category_path", "specification": "specification",
        "image_available": "image", "availability_state": "availability", "updated_at": "updated_at",
    }
    responses = {
        "categories": {"items_path": "items", "fields": {"category_id": "id", "name": "name", "path": "path", "parent_id": "parent_id", "level": "level"}},
        "search": {"items_path": "items", "fields": product_fields},
        "detail": {"items_path": "data", "fields": product_fields},
    }
    return parameters, responses


class AgentDebugFixtureManager:
    def __init__(self, session: AsyncSession):
        self.session = session

    @staticmethod
    def _guard(namespace: str) -> str:
        if not debug_fixture_runtime_allowed():
            raise DebugFixtureError("debug_fixture_disabled")
        normalized = namespace.strip()
        if not _NAMESPACE.fullmatch(normalized):
            raise DebugFixtureError("debug_fixture_namespace_invalid")
        return normalized

    async def _row(self, platform_user_id: int, namespace: str) -> AgentDebugFixture | None:
        return (await self.session.execute(select(AgentDebugFixture).where(
            AgentDebugFixture.platform_user_id == platform_user_id,
            AgentDebugFixture.namespace == namespace,
        ))).scalar_one_or_none()

    async def initialize(self, *, platform_user_id: int, namespace: str) -> dict:
        namespace = self._guard(namespace)
        existing = await self._row(platform_user_id, namespace)
        settings = await AgentUserConfigResolver(self.session).get_or_create_settings(platform_user_id)
        if existing:
            source = await self.session.get(AgentProductSource, existing.product_source_id)
            if source is None:
                raise DebugFixtureError("debug_fixture_source_missing")
            settings.active_product_source_id = source.id
            settings.allowed_tools_json = list(dict.fromkeys([*(settings.allowed_tools_json or []), *TOOLS]))
            await self.session.commit()
            return await self.status(platform_user_id=platform_user_id, namespace=namespace)

        parameters, responses = _mapping()
        source = AgentProductSource(
            platform_user_id=platform_user_id,
            name=f"开发调试数据 · {namespace}",
            source_type="debug_fixture_v1",
            base_url="debug-fixture://local",
            enabled=True,
            categories_endpoint="/categories",
            search_endpoint="/products",
            detail_endpoint="/products/{product_id}",
            parameter_mapping_json=parameters,
            response_mapping_json=responses,
            protected_price_mapping_json={"cost_price": "internal.cost_fen"},
            authentication_type="none",
            timeout_seconds=1,
            last_test_status="healthy",
        )
        self.session.add(source)
        await self.session.flush()
        fixture = AgentDebugFixture(
            platform_user_id=platform_user_id,
            namespace=namespace,
            product_source_id=source.id,
            previous_active_product_source_id=settings.active_product_source_id,
            previous_allowed_tools_json=list(settings.allowed_tools_json or []),
        )
        self.session.add(fixture)
        settings.active_product_source_id = source.id
        settings.allowed_tools_json = list(dict.fromkeys([*(settings.allowed_tools_json or []), *TOOLS]))
        settings.settings_version += 1
        await self.session.commit()
        return await self.status(platform_user_id=platform_user_id, namespace=namespace)

    async def status(self, *, platform_user_id: int, namespace: str, missing_ok: bool = False) -> dict:
        namespace = self._guard(namespace)
        row = await self._row(platform_user_id, namespace)
        if row is None:
            if missing_ok:
                return {
                    "namespace": namespace,
                    "mode": "success",
                    "active": False,
                    "product_source": None,
                    "tools": [],
                    "notice": "开发调试数据未初始化",
                }
            raise DebugFixtureError("debug_fixture_not_found")
        source = await self.session.get(AgentProductSource, row.product_source_id)
        return {
            "namespace": namespace,
            "mode": row.mode,
            "active": bool(source and source.enabled),
            "product_source": {"id": source.id, "name": source.name, "status": source.last_test_status} if source else None,
            "tools": list(TOOLS),
            "notice": "开发调试数据，不会发送至真实闲鱼",
        }

    async def set_mode(self, *, platform_user_id: int, namespace: str, mode: str) -> dict:
        namespace = self._guard(namespace)
        if mode not in MODES:
            raise DebugFixtureError("debug_fixture_mode_invalid")
        row = await self._row(platform_user_id, namespace)
        if row is None:
            raise DebugFixtureError("debug_fixture_not_found")
        row.mode = mode
        await self.session.commit()
        return {"namespace": namespace, "mode": mode}

    async def cleanup(self, *, platform_user_id: int, namespace: str) -> dict:
        namespace = self._guard(namespace)
        row = await self._row(platform_user_id, namespace)
        if row is None:
            return {"namespace": namespace, "already_clean": True, "removed": {"sources": 0, "fixtures": 0}}
        settings = (await self.session.execute(select(AgentUserSettings).where(AgentUserSettings.platform_user_id == platform_user_id))).scalar_one_or_none()
        if settings and settings.active_product_source_id == row.product_source_id:
            settings.active_product_source_id = row.previous_active_product_source_id
            settings.allowed_tools_json = list(row.previous_allowed_tools_json or [])
            settings.settings_version += 1
        await self.session.execute(delete(AgentProductSource).where(
            AgentProductSource.id == row.product_source_id,
            AgentProductSource.platform_user_id == platform_user_id,
            AgentProductSource.source_type == "debug_fixture_v1",
        ))
        await self.session.delete(row)
        await self.session.commit()
        return {"namespace": namespace, "already_clean": False, "removed": {"sources": 1, "fixtures": 1}}
