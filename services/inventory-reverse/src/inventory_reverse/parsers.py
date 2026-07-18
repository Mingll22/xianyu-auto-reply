from __future__ import annotations

import html
import json
import re
from datetime import UTC, datetime
from typing import Any

from inventory_reverse.schemas import CategoryNode


PAGE_ID_RE = re.compile(r"pageId\s*\|\s*([A-Za-z0-9]+)")
DIRECT_PAGE_ID_RE = re.compile(r'"pageId"\s*:\s*"([A-Za-z0-9]+)"')
DATE_RE = re.compile(r"new\s+Date\((\d+)\)")
DOTNET_DATE_RE = re.compile(r"(?:\\?/Date\((\d+)\)\\?/)")
COUNT_KEYS = {"itemcount", "totalcount", "rowcount", "recordcount", "total", "count"}
TREEVIEW_CREATE_RE = re.compile(r"\$create\(\s*Sys\.UI\.Controls\.TreeView\s*,")
CARPA_LANGUAGE_RE = re.compile(r"var\s+CarpaLanguage\s*=\s*{")
HEADER_CAPTION_RE = re.compile(
    r'id="\$[A-Za-z0-9]+\$grid_column\d+"[^>]*><div class="GridHeaderCaptionText">(.+?)</div>',
    re.IGNORECASE,
)

FIELD_LABELS = {
    "typeid": "商品类型编号",
    "id": "商品ID",
    "ucode": "单位换算编号",
    "partypeid": "父级分类编号",
    "leveal": "层级",
    "namepy": "拼音",
    "isstop": "是否停用",
    "sonnum": "子级数量",
    "isclass": "是否分类",
    "usercode": "商品编号",
    "fullname": "商品名称",
    "standard": "规格",
    "type": "型号",
    "area": "产地",
    "unit1": "单位",
    "barcode": "条码",
    "preprice": "批发价格",
    "preprice2": "最低卖价",
    "preprice3": "预设售价3",
    "preprice4": "代理价格",
    "preprice5": "预设售价4",
    "preprice6": "预设售价5",
    "preprice_6": "预设售价6",
    "preprice_7": "预设售价7",
    "preprice_8": "预设售价8",
    "preprice_9": "预设售价9",
    "preprice_10": "预设售价10",
    "retailprice": "零售价",
    "minprice": "最低售价",
    "recprice": "参考成本价",
    "recpricebase": "参考成本基价",
    "costprice": "商品成本",
    "dprecprice": "最近折后进价",
    "grossprofit": "毛利率",
    "qty": "数量",
    "urate": "单位换算率",
    "brandname": "品牌",
    "comment": "商品备注",
    "ptypecomment": "商品备注",
    "pname": "商品简名",
    "ptypeweight": "重量",
    "pic_url": "图片",
    "modifiedtime": "修改时间",
    "fullbarcode": "完整条码",
}

HEADER_TO_FIELD = {
    "商品编号": "usercode",
    "商品名称": "fullname",
    "商品简名": "pname",
    "条码": "barcode",
    "产地": "area",
    "规格": "standard",
    "型号": "type",
    "重量": "ptypeweight",
    "品牌": "brandname",
    "商品备注": "ptypecomment",
    "单位": "unit1",
    "批发价格": "preprice",
    "预设售价1": "preprice",
    "最低卖价": "preprice2",
    "预设售价2": "preprice2",
    "预设售价3": "preprice3",
    "代理价格": "preprice4",
    "预设售价4": "preprice5",
    "预设售价5": "preprice6",
    "预设售价6": "preprice_6",
    "最近折前进价": "preprice_6",
    "预设售价7": "preprice_7",
    "预设售价8": "preprice_8",
    "预设售价9": "preprice_9",
    "预设售价10": "preprice_10",
    "零售价": "retailprice",
    "最低售价": "minprice",
    "商品成本": "costprice",
    "最近折前进价": "preprice_6",
    "最近折后进价": "dprecprice",
    "参考成本价": "recprice",
    "毛利率": "grossprofit",
    "数量": "qty",
}

WHOLESALE_PRICE_KEYWORDS = ("批发价", "批发价格", "批发售价", "批发单价")
CARPA_LANGUAGE_FIELD_MAP = {
    "BaseInfo_PType_PrePrice": "preprice",
    "BaseInfo_PType_PrePrice2": "preprice2",
    "BaseInfo_PType_PrePrice3": "preprice3",
    "BaseInfo_PType_PrePrice4": "preprice4",
    "BaseInfo_PType_PrePrice5": "preprice5",
    "BaseInfo_PType_PrePrice6": "preprice6",
    "BaseInfo_PType_PrePrice_6": "preprice_6",
    "BaseInfo_PType_PrePrice_7": "preprice_7",
    "BaseInfo_PType_PrePrice_8": "preprice_8",
    "BaseInfo_PType_PrePrice_9": "preprice_9",
    "BaseInfo_PType_PrePrice_10": "preprice_10",
}
MOJIBAKE_MARKERS_RE = re.compile(r"[ÃÂ�]")
LATIN1_MOJIBAKE_RE = re.compile(r"[À-ÿ]")


def normalize_js_dates(text: str) -> str:
    normalized = DATE_RE.sub(r"\1", text)
    return normalized


def extract_js_array(text: str, key: str) -> str:
    return _extract_js_container(text, key, "[", "]")


def extract_js_object(text: str, key: str) -> str:
    return _extract_js_container(text, key, "{", "}")


def _extract_js_container(text: str, key: str, left: str, right: str) -> str:
    pattern = r'["\']?' + re.escape(key) + r'["\']?\s*:\s*' + re.escape(left)
    match = re.search(pattern, text)
    if not match:
        raise ValueError(f"找不到 {key}")
    start = text.find(left, match.start())
    return _extract_bracketed(text, start, left, right)


def _extract_bracketed(text: str, start: int, left: str, right: str) -> str:
    depth = 0
    in_string = False
    escape = False

    for index in range(start, len(text)):
        char = text[index]

        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue

        if char == '"':
            in_string = True
        elif char == left:
            depth += 1
        elif char == right:
            depth -= 1
            if depth == 0:
                return text[start : index + 1]

    raise ValueError("JS 片段没有正确闭合")


def parse_data_source(raw_text: str) -> list[Any]:
    normalized = normalize_js_dates(raw_text)
    parsed = _try_parse_json_container(normalized)
    if parsed is not None:
        data_source = _find_key(parsed, "dataSource")
        if isinstance(data_source, list):
            return data_source
    return json.loads(extract_js_array(normalized, "dataSource"))


def parse_category_tree(raw_text: str) -> tuple[Any, str | None]:
    page_id = extract_page_id(raw_text)
    if "tvCate" in raw_text or "PriceManage" in raw_text:
        items = parse_price_manage_category_tree(raw_text)
        if not items:
            raise ValueError("PriceManage 分类树为空")
        return items[0], page_id

    items = parse_data_source(raw_text)
    if not items:
        raise ValueError("分类响应里没有 dataSource 内容")
    return items[0], page_id


def extract_page_id(raw_text: str) -> str | None:
    match = PAGE_ID_RE.search(raw_text)
    if match:
        return match.group(1)
    direct_match = DIRECT_PAGE_ID_RE.search(raw_text)
    if direct_match:
        return direct_match.group(1)
    return None


def parse_price_manage_category_tree(raw_text: str) -> list[Any]:
    config = _extract_tree_view_config(raw_text)
    data_source = config.get("dataSource")
    if not isinstance(data_source, list):
        raise ValueError("PriceManage TreeView 里没有 dataSource")
    return data_source


def extract_column_mapping(raw_text: str) -> dict[str, str]:
    mapping = dict(FIELD_LABELS)

    columns_params = _extract_columns_params(raw_text)
    if columns_params:
        for item in columns_params:
            data_field = str(item.get("dataField", "")).strip()
            caption = normalize_field_label(data_field, item.get("designCaption", ""))
            if data_field and caption:
                mapping[data_field] = caption
        return mapping

    for caption in _extract_grid_header_captions(raw_text):
        field_name = HEADER_TO_FIELD.get(caption)
        if field_name:
            mapping[field_name] = normalize_field_label(field_name, caption)
    return mapping


def parse_carpa_language(raw_text: str) -> dict[str, str]:
    match = CARPA_LANGUAGE_RE.search(raw_text)
    if not match:
        raise ValueError("找不到 CarpaLanguage")
    start = raw_text.find("{", match.start())
    if start < 0:
        raise ValueError("CarpaLanguage 对象缺少起始括号")
    payload = json.loads(_extract_bracketed(raw_text, start, "{", "}"))

    mapping: dict[str, str] = {}
    for source_key, field_name in CARPA_LANGUAGE_FIELD_MAP.items():
        value = normalize_field_label(field_name, payload.get(source_key, ""))
        if value:
            mapping[field_name] = value

    ptype = payload.get("ptype")
    if isinstance(ptype, dict):
        for field_name, label in ptype.items():
            normalized_field = str(field_name or "").strip()
            normalized_label = normalize_field_label(normalized_field, label)
            if normalized_field and normalized_label:
                mapping[normalized_field] = normalized_label
    return mapping


def looks_like_mojibake(value: object) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    if MOJIBAKE_MARKERS_RE.search(text):
        return True
    if re.search(r"[\u4e00-\u9fff]", text):
        return False
    return len(LATIN1_MOJIBAKE_RE.findall(text)) >= 2


def normalize_field_label(field_name: str, label: object) -> str:
    normalized_field = str(field_name or "").strip()
    text = str(label or "").strip()
    fallback = FIELD_LABELS.get(normalized_field, normalized_field)
    if not text:
        return fallback
    if looks_like_mojibake(text):
        return fallback
    return text


def resolve_primary_price_config(mapping: dict[str, str] | None = None) -> dict[str, Any]:
    effective_mapping = dict(FIELD_LABELS)
    if mapping:
        effective_mapping.update(
            {
                field_name: normalize_field_label(field_name, caption)
                for field_name, caption in mapping.items()
            }
        )
    for field_name, caption in effective_mapping.items():
        caption_text = str(caption or "").strip()
        if caption_text and any(keyword in caption_text for keyword in WHOLESALE_PRICE_KEYWORDS):
            return {
                "field": field_name,
                "label": caption_text,
                "has_explicit_wholesale_price": True,
                "note": f"当前语言映射已确认主价格列：{caption_text}",
            }
    return {
        "field": "preprice",
        "label": effective_mapping.get("preprice", "批发价格"),
        "has_explicit_wholesale_price": True,
        "note": "字段中文优先来自 CustomFieldsScript.gspx；主价格列默认展示“批发价格”。",
    }


def _extract_tree_view_config(raw_text: str) -> dict[str, Any]:
    normalized = normalize_js_dates(raw_text)
    for match in TREEVIEW_CREATE_RE.finditer(normalized):
        brace_start = normalized.find("{", match.end())
        if brace_start < 0:
            continue
        config_text = _extract_bracketed(normalized, brace_start, "{", "}")
        tail = normalized[brace_start : brace_start + len(config_text) + 200]
        if "tvCate" not in tail:
            continue
        parsed = json.loads(config_text)
        if isinstance(parsed, dict) and isinstance(parsed.get("dataSource"), list):
            return parsed
    raise ValueError("无法从 PriceManage 页面提取 tvCate TreeView 配置")


def _extract_columns_params(raw_text: str) -> list[dict[str, Any]]:
    normalized = normalize_js_dates(raw_text)
    try:
        raw_array = extract_js_array(normalized, "columnsParams")
    except ValueError:
        return []
    try:
        parsed = json.loads(raw_array)
    except json.JSONDecodeError:
        return []
    if isinstance(parsed, list):
        return [item for item in parsed if isinstance(item, dict)]
    return []


def _extract_grid_header_captions(raw_text: str) -> list[str]:
    captions: list[str] = []
    for raw_caption in HEADER_CAPTION_RE.findall(raw_text):
        caption = html.unescape(raw_caption).replace("\xa0", " ").strip()
        caption = caption.replace("&nbsp;", "").strip()
        if not caption or caption == "图":
            continue
        captions.append(caption)
    return captions


def is_node_list(value: Any) -> bool:
    return bool(
        isinstance(value, list)
        and value
        and isinstance(value[0], dict)
        and "_text" in value[0]
    )


def filter_tree_by_text(value: Any, text_re: str | None = None) -> Any | None:
    if not text_re:
        return value

    pattern = re.compile(text_re)

    def matches(node: dict[str, Any]) -> bool:
        return bool(pattern.search(str(node.get("_text", ""))))

    if isinstance(value, dict):
        return value if "_text" in value and matches(value) else None

    if is_node_list(value):
        node = value[0]
        if matches(node):
            return value
        children = [
            child
            for child in (filter_tree_by_text(item, text_re) for item in value[1:])
            if child is not None
        ]
        return [node, *children] if children else None

    if isinstance(value, list):
        items = [
            item
            for item in (filter_tree_by_text(child, text_re) for child in value)
            if item is not None
        ]
        return items or None

    return None


def render_tree(value: Any, text_re: str | None = None) -> str:
    filtered = filter_tree_by_text(value, text_re)
    if filtered is None:
        return ""
    return "\n".join(_render_any(filtered))


def _render_any(value: Any, prefix: str = "", is_last: bool = True) -> list[str]:
    if isinstance(value, dict):
        connector = "└── " if is_last else "├── "
        return [prefix + connector + str(value.get("_text", ""))]

    if is_node_list(value):
        node = value[0]
        connector = "└── " if is_last else "├── "
        lines = [prefix + connector + str(node.get("_text", ""))]
        child_prefix = prefix + ("    " if is_last else "│   ")
        for index, child in enumerate(value[1:]):
            lines.extend(_render_any(child, child_prefix, index == len(value[1:]) - 1))
        return lines

    if isinstance(value, list):
        lines: list[str] = []
        for index, item in enumerate(value):
            lines.extend(_render_any(item, prefix, index == len(value) - 1))
        return lines

    return []


def collect_matched_text_nodes(
    tree: Any,
    text_re: str,
    page_id: str | None = None,
) -> list[CategoryNode]:
    pattern = re.compile(text_re)
    return [node for node in collect_category_nodes(tree, page_id=page_id) if pattern.search(node.text)]


def collect_category_nodes(
    tree: Any,
    *,
    page_id: str | None = None,
) -> list[CategoryNode]:
    collected: list[CategoryNode] = []

    def walk(item: Any, path_parts: list[str]) -> None:
        if isinstance(item, dict):
            text = str(item.get("_text", ""))
            current_path = path_parts + ([text] if text else [])
            if "_text" in item:
                collected.append(_build_category_node(item, current_path, page_id))
            return

        if is_node_list(item):
            node = item[0]
            text = str(node.get("_text", ""))
            current_path = path_parts + [text]
            collected.append(_build_category_node(node, current_path, page_id))
            for child in item[1:]:
                walk(child, current_path)
            return

        if isinstance(item, list):
            for child in item:
                walk(child, path_parts)

    walk(tree, [])
    unique: list[CategoryNode] = []
    seen: set[str] = set()
    for node in collected:
        if node.node_key in seen:
            continue
        seen.add(node.node_key)
        unique.append(node)
    return unique


def _build_category_node(
    node: dict[str, Any],
    path_parts: list[str],
    page_id: str | None,
) -> CategoryNode:
    node_data = node.get("_data") or {}
    return CategoryNode(
        text=str(node.get("_text", "")),
        data_id=str(node_data.get("id", "")),
        typeid=str(node_data.get("typeid", "")),
        partypeid=str(node_data.get("partypeid", "")),
        parid=str(node_data.get("parid", "")),
        fullname=str(node_data.get("fullname", "")),
        path=" / ".join(part for part in path_parts if part),
        leveal=_as_text(node_data.get("leveal")),
        isclass=_coerce_bool(node_data.get("isclass")),
        sonnum=_coerce_int(node_data.get("sonnum")),
        raw_json=json.dumps(node, ensure_ascii=False, sort_keys=True),
        page_id=page_id,
    )


def build_product_query_payload(
    node: CategoryNode | dict[str, Any],
    first: int = 0,
    count: int = 100,
    page_id: str | None = None,
) -> dict[str, Any]:
    if isinstance(node, CategoryNode):
        typeid = node.typeid
        level = node.level_int
        effective_page_id = page_id or node.page_id or "ae2fff49"
    else:
        node_data = node.get("_data", {})
        typeid = _as_text(node_data.get("typeid"))
        level = _coerce_int(node_data.get("leveal")) or 0
        effective_page_id = page_id or node.get("page_id") or "ae2fff49"

    if not typeid:
        raise ValueError("节点缺少 _data.typeid，无法构造 A 版 typeid")

    return {
        "pagerId": f"${effective_page_id}$grid_pager1",
        "queryParams": {
            "typeid": typeid,
            "filtermode": "fullname",
            "filtertext": "",
            "filter": "",
            "isshowstop": True,
            "level": level,
        },
        "orders": None,
        "filter": None,
        "first": first,
        "count": count,
    }


def build_legacy_product_query_payload(
    node: CategoryNode | dict[str, Any],
    first: int = 0,
    count: int = 100,
    page_id: str | None = None,
) -> dict[str, Any]:
    if isinstance(node, CategoryNode):
        node_data = {
            "id": node.data_id,
            "typeid": node.typeid,
        }
        effective_page_id = page_id or node.page_id or "ae2fff49"
    else:
        node_data = node.get("_data", {})
        effective_page_id = page_id or node.get("page_id") or "ae2fff49"

    parid = _as_text(node_data.get("id")).strip()
    par_type_id = _as_text(node_data.get("typeid")).strip()
    if not parid:
        raise ValueError("节点缺少 _data.id，无法构造 B 版 parid")
    if not par_type_id:
        raise ValueError("节点缺少 _data.typeid，无法构造 B 版 parTypeId")

    return {
        "pagerId": f"${effective_page_id}$grid_pager1",
        "queryParams": {
            "filtermode": "quickquery",
            "filterstr": "",
            "parid": parid,
            "partypeid": "00000",
            "isfilter": True,
            "orderStr": "",
            "isFilterPublish": False,
            "isshowvirtual": True,
            "isoutcommit": False,
            "isOnlyShowQty": True,
            "parTypeId": par_type_id,
            "showstop": False,
        },
        "orders": None,
        "filter": None,
        "first": first,
        "count": count,
    }


def parse_product_items(raw_text: str) -> list[dict[str, Any]]:
    items, _ = parse_product_page(raw_text)
    return items


def parse_product_page(raw_text: str) -> tuple[list[dict[str, Any]], int | None]:
    normalized = normalize_js_dates(raw_text)
    parsed = _try_parse_json_container(normalized)

    if parsed is None:
        item_list = _extract_item_list_container(normalized)
        if item_list is not None:
            parsed = {"itemList": item_list}

    item_count = _extract_item_count(parsed)
    if parsed is not None:
        item_list = _find_key(parsed, "itemList")
        if isinstance(item_list, dict) and isinstance(item_list.get("fields"), list) and isinstance(item_list.get("rows"), list):
            rows = _parse_fields_rows_items(item_list)
            return [normalize_product_item(item) for item in rows], item_count or len(rows)
        if isinstance(item_list, list) and all(isinstance(item, dict) for item in item_list):
            return [normalize_product_item(item) for item in item_list], item_count or len(item_list)

    candidates: list[list[dict[str, Any]]] = []
    if parsed is not None:
        _collect_product_lists(parsed, candidates)
    if not candidates:
        try:
            data_source = json.loads(extract_js_array(normalized, "dataSource"))
        except ValueError:
            data_source = []
        if isinstance(data_source, list) and all(isinstance(item, dict) for item in data_source):
            candidates.append(data_source)

    items = max(candidates, key=len, default=[])
    normalized_items = [normalize_product_item(item) for item in items]
    return normalized_items, item_count or (len(normalized_items) if normalized_items else None)


def _parse_fields_rows_items(item_list: dict[str, Any]) -> list[dict[str, Any]]:
    fields = [str(field).lower() for field in item_list.get("fields", [])]
    rows = item_list.get("rows", [])
    parsed_rows: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, list):
            continue
        parsed_rows.append(dict(zip(fields, row)))
    return parsed_rows


def normalize_product_item(item: dict[str, Any]) -> dict[str, Any]:
    raw = {str(key).lower(): value for key, value in item.items()}
    modified_ms = _coerce_timestamp_ms(raw.get("modifiedtime"))
    modified_iso = (
        datetime.fromtimestamp(modified_ms / 1000, tz=UTC).isoformat()
        if modified_ms is not None
        else None
    )

    record = {
        "id": _as_text(raw.get("id")),
        "typeid": _as_text(raw.get("typeid")),
        "ucode": raw.get("ucode"),
        "partypeid": _as_text(raw.get("partypeid")),
        "leveal": _as_text(raw.get("leveal")),
        "namepy": _as_text(raw.get("namepy")),
        "isstop": raw.get("isstop"),
        "sonnum": raw.get("sonnum"),
        "isclass": raw.get("isclass"),
        "usercode": _as_text(raw.get("usercode")),
        "fullname": _as_text(raw.get("fullname")),
        "name": _as_text(raw.get("name")),
        "pname": _as_text(raw.get("pname")),
        "standard": _as_text(raw.get("standard")),
        "type": _as_text(raw.get("type")),
        "area": _as_text(raw.get("area")),
        "ptypeunit": _as_text(raw.get("ptypeunit") or raw.get("unit1")),
        "unit1": _as_text(raw.get("unit1")),
        "barcode": _as_text(raw.get("barcode")),
        "fullbarcode": _as_text(raw.get("fullbarcode")),
        "preprice": raw.get("preprice"),
        "preprice2": raw.get("preprice2"),
        "preprice3": raw.get("preprice3"),
        "preprice4": raw.get("preprice4"),
        "preprice5": raw.get("preprice5"),
        "preprice6": raw.get("preprice6"),
        "preprice_6": raw.get("preprice_6"),
        "preprice_7": raw.get("preprice_7"),
        "preprice_8": raw.get("preprice_8"),
        "preprice_9": raw.get("preprice_9"),
        "preprice_10": raw.get("preprice_10"),
        "retailprice": raw.get("retailprice"),
        "minprice": raw.get("minprice"),
        "recprice": raw.get("recprice"),
        "recpricebase": raw.get("recpricebase"),
        "costprice": raw.get("costprice"),
        "dprecprice": raw.get("dprecprice"),
        "grossprofit": raw.get("grossprofit"),
        "qty": raw.get("qty"),
        "qtyshow": raw.get("qtyshow"),
        "lockqty": raw.get("lockqty"),
        "surpqty": raw.get("surpqty"),
        "saleqty": raw.get("saleqty"),
        "urate": raw.get("urate"),
        "brandname": _as_text(raw.get("brandname")),
        "comment": _as_text(raw.get("comment")),
        "ptypecomment": _as_text(raw.get("ptypecomment")),
        "pic_url": _as_text(raw.get("pic_url")),
        "parid": _as_text(raw.get("parid")),
        "modifiedtime_ms": modified_ms,
        "modifiedtime_iso": modified_iso,
        "raw_json": json.dumps(item, ensure_ascii=False, sort_keys=True),
    }
    record["product_key"] = derive_product_key(record)
    return record


def derive_product_key(item: dict[str, Any]) -> str:
    return item.get("id") or ":".join(
        [
            item.get("typeid") or "",
            item.get("usercode") or "",
            item.get("fullname") or "",
        ]
    )


def _try_parse_json_container(raw_text: str) -> Any | None:
    stripped = raw_text.strip()
    if not stripped:
        return None
    candidates = [stripped]
    if stripped.startswith("while("):
        tail = stripped.split("\n", 1)[-1]
        candidates.append(tail)

    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    return None


def _extract_item_list_container(raw_text: str) -> Any | None:
    match = re.search(r'["\']?itemList["\']?\s*:\s*([\[{])', raw_text)
    if not match:
        return None
    open_char = match.group(1)
    close_char = "]" if open_char == "[" else "}"
    container_text = _extract_bracketed(raw_text, raw_text.find(open_char, match.start()), open_char, close_char)
    return json.loads(container_text)


def _find_key(value: Any, key: str) -> Any | None:
    if isinstance(value, dict):
        if key in value:
            return value[key]
        for child in value.values():
            found = _find_key(child, key)
            if found is not None:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _find_key(child, key)
            if found is not None:
                return found
    return None


def _collect_product_lists(value: Any, out: list[list[dict[str, Any]]]) -> None:
    if isinstance(value, list):
        if value and all(isinstance(item, dict) for item in value):
            if any(any(name in item for name in ("fullname", "usercode", "qty")) for item in value):
                out.append(value)
        for child in value:
            _collect_product_lists(child, out)
        return

    if isinstance(value, dict):
        for child in value.values():
            _collect_product_lists(child, out)


def _extract_item_count(value: Any) -> int | None:
    if isinstance(value, dict):
        for key, child in value.items():
            if key.lower() in COUNT_KEYS:
                number = _coerce_int(child)
                if number is not None:
                    return number
            nested = _extract_item_count(child)
            if nested is not None:
                return nested
    elif isinstance(value, list):
        for child in value:
            nested = _extract_item_count(child)
            if nested is not None:
                return nested
    return None


def _coerce_timestamp_ms(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isdigit():
            return int(stripped)
        match = DOTNET_DATE_RE.search(stripped)
        if match:
            return int(match.group(1))
    return None


def _coerce_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _coerce_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value in {0, 1}:
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes"}:
            return True
        if lowered in {"false", "0", "no"}:
            return False
    return None


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value)
