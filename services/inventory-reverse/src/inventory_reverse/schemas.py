from __future__ import annotations

from dataclasses import dataclass
import json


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
    def node_id(self) -> str:
        return self.data_id or self.node_key

    @property
    def parent_node_id(self) -> str:
        return self.parid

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
