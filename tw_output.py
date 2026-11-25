"""Traditional Chinese at display boundaries; stored values stay unchanged."""
import re

from opencc import OpenCC

_converter = OpenCC("s2twp")
_protected = re.compile(r"https?://[^\s<>\"']+|data:[^\s\"']+|`[^`]*`|/[\w\u4e00-\u9fff]+|<[^>]*>|\{\{.*?\}\}|\{%.*?%\}", re.S)


def tw_output(value):
    if isinstance(value, dict):
        return {key: item if key in {"username", "user_name", "nickname", "name", "title", "author", "url"} else tw_output(item)
                for key, item in value.items()}
    if isinstance(value, list):
        return [tw_output(item) for item in value]
    if not isinstance(value, str):
        return value
    result, end = [], 0
    for match in _protected.finditer(value):
        result.extend((_converter.convert(value[end:match.start()]).replace("金幣", "白飯"), match.group()))
        end = match.end()
    result.append(_converter.convert(value[end:]).replace("金幣", "白飯"))
    return "".join(result)
