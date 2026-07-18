from inventory_reverse.parsers import (
    collect_matched_text_nodes,
    extract_column_mapping,
    extract_page_id,
    normalize_field_label,
    parse_carpa_language,
    parse_price_manage_category_tree,
    parse_product_items,
    resolve_primary_price_config,
)


PRICE_MANAGE_SAMPLE = """
8 | pageId | 10344046 | 6 | pageTitle | 商品物价管理 |
<td id="$10344046$grid_column2" class="GridHeaderCaption"><div class="GridHeaderCaptionText">商品编号</div></td>
<td id="$10344046$grid_column3" class="GridHeaderCaption"><div class="GridHeaderCaptionText">商品名称</div></td>
<td id="$10344046$grid_column24" class="GridHeaderCaption"><div class="GridHeaderCaptionText">最低售价</div></td>
<td id="$10344046$grid_column25" class="GridHeaderCaption"><div class="GridHeaderCaptionText">商品成本</div></td>
<td id="$10344046$grid_column29" class="GridHeaderCaption"><div class="GridHeaderCaptionText">毛利率</div></td>
Sys.Application.add_init(function $10344046$__init() {
  $create(Sys.UI.Controls.TreeView,
    {"expandLevel":1,"dataSource":[
      [{"_text":"全部分类","_data":{"typeid":"00000","partypeid":"-1","leveal":0,"id":"root","parid":0,"fullname":"全部分类","isclass":true}},
        [{"_text":"Wilson威尔胜","_data":{"typeid":"00003","partypeid":"00000","leveal":1,"id":"brand","parid":"root","fullname":"Wilson威尔胜","isclass":true}},
          [{"_text":"wilson网球拍","_data":{"typeid":"0000300011","partypeid":"00003","leveal":2,"id":"cate-1","parid":"brand","fullname":"wilson网球拍","isclass":true}}],
          [{"_text":"羽毛球拍","_data":{"typeid":"0000300012","partypeid":"00003","leveal":2,"id":"cate-2","parid":"brand","fullname":"羽毛球拍","isclass":true}}]
        ]
      ]
    ]},
    "$10344046$tvCate",
    null,
    form
  );
});
"""

PRODUCT_PAGE_A_SAMPLE = """
{
  "itemList": {
    "dataType": 1,
    "fields": ["typeid", "id", "usercode", "fullname", "unit1", "qty", "costprice", "minprice", "grossprofit", "modifiedtime", "fullbarcode"],
    "rows": [
      ["0000300011000010019200001", "7992818666060690603", "WR201610U2", "Wilson PRO STAFF", "支", 345, 708.8146, 0, 5.49, new Date(1781494567000), 0],
      ["0000300011000010019200002", "7992818666060690604", "WR201610U3", "Wilson PRO STAFF 2", "支", 0, 700, 10, 4.1, "\\/Date(1782713220000)\\/", "ABC"]
    ]
  }
}
"""

CARPA_LANGUAGE_SAMPLE = """
var CarpaLanguage = {
    "BaseInfo_PType_PrePrice4": "代理价格",
    "BaseInfo_PType_PrePrice": "批发价格",
    "BaseInfo_PType_PrePrice2": "最低卖价",
    "BaseInfo_PType_PrePrice3": "预设售价3",
    "BaseInfo_PType_PrePrice5": "预设售价4",
    "BaseInfo_PType_PrePrice6": "预设售价5",
    "BaseInfo_PType_PrePrice_6": "预设售价6",
    "BaseInfo_PType_PrePrice_7": "预设售价7",
    "BaseInfo_PType_PrePrice_8": "预设售价8",
    "BaseInfo_PType_PrePrice_9": "预设售价9",
    "BaseInfo_PType_PrePrice_10": "预设售价10",
    "ptype": {
        "usercode": "商品编号",
        "fullname": "商品名称",
        "area": "参考零售报价",
        "standard": "规格",
        "type": "型号",
        "comment": "商品备注"
    }
};
"""


def test_extract_page_id_from_price_manage() -> None:
    assert extract_page_id(PRICE_MANAGE_SAMPLE) == "10344046"


def test_parse_price_manage_tree() -> None:
    tree = parse_price_manage_category_tree(PRICE_MANAGE_SAMPLE)
    assert tree[0][0]["_text"] == "全部分类"


def test_collect_matched_nodes_from_price_manage_tree() -> None:
    tree = parse_price_manage_category_tree(PRICE_MANAGE_SAMPLE)[0]
    nodes = collect_matched_text_nodes(tree, "网球拍", "10344046")
    assert len(nodes) == 1
    assert nodes[0].page_id == "10344046"
    assert nodes[0].path.endswith("Wilson威尔胜 / wilson网球拍")


def test_parse_a_version_product_items_with_dates() -> None:
    items = parse_product_items(PRODUCT_PAGE_A_SAMPLE)
    assert len(items) == 2
    assert items[0]["usercode"] == "WR201610U2"
    assert items[0]["modifiedtime_ms"] == 1781494567000
    assert items[1]["modifiedtime_ms"] == 1782713220000
    assert items[1]["fullbarcode"] == "ABC"


def test_extract_column_mapping_falls_back_to_headers() -> None:
    mapping = extract_column_mapping(PRICE_MANAGE_SAMPLE)
    assert mapping["usercode"] == "商品编号"
    assert mapping["fullname"] == "商品名称"
    assert mapping["costprice"] == "商品成本"
    assert mapping["minprice"] == "最低售价"


def test_parse_carpa_language_extracts_field_labels() -> None:
    mapping = parse_carpa_language(CARPA_LANGUAGE_SAMPLE)
    assert mapping["preprice"] == "批发价格"
    assert mapping["preprice2"] == "最低卖价"
    assert mapping["preprice4"] == "代理价格"
    assert mapping["usercode"] == "商品编号"
    assert mapping["fullname"] == "商品名称"
    assert mapping["area"] == "参考零售报价"


def test_primary_price_config_falls_back_to_preprice_when_no_wholesale_label() -> None:
    config = resolve_primary_price_config(extract_column_mapping(PRICE_MANAGE_SAMPLE))
    assert config["field"] == "preprice"
    assert config["label"] == "批发价格"
    assert config["has_explicit_wholesale_price"] is True


def test_primary_price_config_keeps_preprice_as_primary_wholesale_field() -> None:
    config = resolve_primary_price_config({"preprice2": "批发价"})
    assert config["field"] == "preprice"
    assert config["label"] == "批发价格"
    assert config["has_explicit_wholesale_price"] is True


def test_custom_fields_mapping_overrides_price_manage_headers() -> None:
    merged = extract_column_mapping(PRICE_MANAGE_SAMPLE)
    merged.update(parse_carpa_language(CARPA_LANGUAGE_SAMPLE))
    config = resolve_primary_price_config(merged)
    assert merged["preprice"] == "批发价格"
    assert merged["preprice2"] == "最低卖价"
    assert config["field"] == "preprice"
    assert config["label"] == "批发价格"


def test_normalize_field_label_falls_back_from_mojibake() -> None:
    assert normalize_field_label("preprice", "Åú·¢¼Û¸ñ") == "批发价格"
    assert normalize_field_label("preprice2", "×îµÍÂô¼Û") == "最低卖价"
    assert normalize_field_label("preprice4", "´úÀí¼Û¸ñ") == "代理价格"
