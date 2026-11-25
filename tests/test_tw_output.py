import ast
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tw_output import tw_output  # noqa: E402


def test_display_translation_preserves_links_commands_and_data():
    assert tw_output("签到成功，金币余额 20") == "簽到成功，白飯餘額 20"
    value = "图片 https://example.com/图片?q=标签 /签到帮助 `原始标签`"
    assert tw_output(value) == "圖片 https://example.com/图片?q=标签 /签到帮助 `原始标签`"
    data = {"username": "小云", "message": "连续签到", "count": 3}
    assert tw_output(data) == {"username": "小云", "message": "連續簽到", "count": 3}
    assert data["message"] == "连续签到"


def test_all_chat_text_and_render_boundaries_are_localized():
    count = 0
    for path in [ROOT / "main.py", *sum((list((ROOT / d).rglob("*.py")) for d in ("checkin",)), [])]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            args = node.args[:2] if name == "html_render" else node.args[:1] if name in ("plain_result", "Plain") else []
            if name == "Plain":
                args += [kw.value for kw in node.keywords if kw.arg == "text"]
            for arg in args:
                assert isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name) and arg.func.id == "tw_output", path
                count += 1
    assert count > 0


def test_rice_is_display_only_and_protects_identifiers():
    assert tw_output("金币 +72，金幣總共 72") == "白飯 +72，白飯總共 72"
    assert tw_output({"coins": 72, "username": "金幣", "message": "金幣餘額"}) == {"coins": 72, "username": "金幣", "message": "白飯餘額"}
    assert tw_output("/金幣 https://example.com/金幣 `金幣`") == "/金幣 https://example.com/金幣 `金幣`"
