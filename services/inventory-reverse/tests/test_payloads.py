from inventory_reverse.parsers import build_legacy_product_query_payload, build_product_query_payload
from inventory_reverse.schemas import CategoryNode


def test_build_product_payload_uses_a_version_fields() -> None:
    node = CategoryNode(
        text="wilson网球拍",
        data_id="271659701571267057",
        typeid="0000300011",
        partypeid="00003",
        parid="271659701571264359",
        fullname="wilson网球拍",
        path="全部分类 / Wilson威尔胜 / wilson网球拍",
        leveal="2",
        page_id="10344046",
    )
    payload = build_product_query_payload(node)
    assert payload["count"] == 100
    assert payload["pagerId"] == "$10344046$grid_pager1"
    assert payload["queryParams"]["typeid"] == "0000300011"
    assert payload["queryParams"]["level"] == 2
    assert payload["queryParams"]["filtermode"] == "fullname"


def test_build_legacy_product_payload_kept_for_fallback() -> None:
    node = CategoryNode(
        text="网球拍",
        data_id="271659701571267057",
        typeid="0000300011",
        partypeid="00000",
        parid="0",
        fullname="网球拍",
        path="全部商品 / 网球拍",
        page_id="ae2fff49",
    )
    payload = build_legacy_product_query_payload(node)
    assert payload["count"] == 100
    assert payload["queryParams"]["parid"] == "271659701571267057"
    assert payload["queryParams"]["parTypeId"] == "0000300011"
