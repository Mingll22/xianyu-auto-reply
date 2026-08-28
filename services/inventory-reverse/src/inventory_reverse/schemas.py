from __future__ import annotations

from dataclasses import dataclass
import json


TREE_NODE_ID_PREFIX = "tree:"
TREE_ROOT_PARENT_ID = ""
ROOT_SOURCE_PARENT_IDS = frozenset({"", "0"})


def category_tree_node_id(source_id: object, fallback: object = "") -> str:
    """Return the internal identifier used only to link category tree nodes."""
    source_key = str(source_id or "").strip() or str(fallback or "").strip()
    return f"{TREE_NODE_ID_PREFIX}{source_key}"


def is_category_tree_root_parent(parent_node_id: object) -> bool:
    return str(parent_node_id or "").strip() == TREE_ROOT_PARENT_ID


@dataclass(slots=True)
class CategoryNode:
    text: str
    data_id: str
    typeid: str
    partypeid: str
    parid: str
    fullname: str
    path: str
    leveal: str = ""
    isclass: bool | None = None
    sonnum: int | None = None
    raw_json: str = ""
    page_id: str | None = None

    @property
    def node_key(self) -> str:
        return self.data_id or f"{self.typeid}:{self.fullname}"

    @property
    def source_node_id(self) -> str:
        return self.data_id

    @property
    def source_parent_node_id(self) -> str:
        return self.parid

    @property
    def is_uncategorized(self) -> bool:
        return self.typeid.strip() == "-2"

    @property
    def is_virtual_root(self) -> bool:
        return self.source_node_id == "0" and self.source_parent_node_id == "0"

    @property
    def is_tree_root(self) -> bool:
        return self.source_parent_node_id in ROOT_SOURCE_PARENT_IDS

    @property
    def tree_node_id(self) -> str:
        return category_tree_node_id(self.source_node_id, self.node_key)

    @property
    def tree_parent_node_id(self) -> str:
        if self.is_tree_root:
            return TREE_ROOT_PARENT_ID
        return category_tree_node_id(self.source_parent_node_id)

    @property
    def node_id(self) -> str:
        """Compatibility alias for the persisted internal tree identifier."""
        return self.tree_node_id

    @property
    def parent_node_id(self) -> str:
        """Compatibility alias for the persisted internal tree parent identifier."""
        return self.tree_parent_node_id

    @property
    def level_int(self) -> int:
        try:
            return int(self.leveal or 0)
        except (TypeError, ValueError):
            return 0

    def to_record(self) -> dict[str, str | None]:
        return {
            "_text": self.text,
            "_data": {
                "id": self.data_id,
                "typeid": self.typeid,
                "partypeid": self.partypeid,
                "parid": self.parid,
                "fullname": self.fullname,
                "leveal": self.leveal,
                "isclass": self.isclass,
                "sonnum": self.sonnum,
            },
            "path": self.path,
            "page_id": self.page_id,
        }

    @property
    def raw_json_compact(self) -> str:
        if self.raw_json:
            return self.raw_json
        return json.dumps(self.to_record(), ensure_ascii=False, sort_keys=True)
