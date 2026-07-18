from pathlib import Path

from openpyxl import load_workbook

from inventory_reverse.exporters import export_products_csv, export_products_xlsx


def sample_rows() -> list[dict]:
    return [
        {
            "usercode": "编码1",
            "fullname": "网球拍 A",
            "unit1": "支",
            "qty": 8,
            "preprice": 480,
            "preprice2": 0,
            "preprice4": 465,
            "costprice": 363.89,
            "grossprofit": 24.19,
            "matched_category_path": ["全部分类 / Wilson威尔胜 / wilson网球拍"],
            "updated_at": "2026-01-01T00:00:00+00:00",
            "first_seen_at": "2026-01-01T00:00:00+00:00",
            "last_seen_at": "2026-01-01T00:00:00+00:00",
            "source_modifiedtime_iso": "2026-01-01T00:00:00+00:00",
        }
    ]


def test_csv_exports_chinese(tmp_path: Path) -> None:
    output = export_products_csv(sample_rows(), tmp_path / "products.csv")
    content = output.read_text(encoding="utf-8-sig")
    assert "网球拍 A" in content
    assert "编码1" in content
    assert "批发价格" in content
    assert "最低卖价" in content
    assert "毛利率" in content
    assert "24.19%" in content
    assert "2026-01-01 08:00:00" in content
    assert "+00:00" not in content
    assert "全部分类 /" not in content


def test_xlsx_generates_file(tmp_path: Path) -> None:
    output = export_products_xlsx(sample_rows(), tmp_path / "products.xlsx")
    assert output.exists()
    assert output.stat().st_size > 0
    workbook = load_workbook(output)
    sheet = workbook.active
    headers = [cell.value for cell in sheet[1]]
    assert "商品编号" in headers
    assert "批发价格" in headers
    assert sheet["J2"].value == "24.19%"
