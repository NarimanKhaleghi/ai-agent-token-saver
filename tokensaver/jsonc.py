"""Comment-preserving JSONC reader/editor.

Only the spans that are edited are rewritten.  Comments, formatting and
unrelated keys are preserved byte-for-byte.  The parser accepts // comments,
/* */ comments and trailing commas.  Every edit is validated by re-parsing
the resulting document.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable


class JSONCError(ValueError):
    pass


_WS = " \t\r\n"
_NUMBER_RE = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?")


@dataclass
class Node:
    start: int
    end: int
    kind: str
    value: Any = None


@dataclass
class Prop:
    key: str
    key_start: int
    key_end: int
    value: Node
    start: int
    end: int


@dataclass
class ObjectNode(Node):
    props: list[Prop] = field(default_factory=list)


@dataclass
class ArrayNode(Node):
    items: list[Node] = field(default_factory=list)


def skip_trivia(text: str, i: int) -> int:
    """Advance past whitespace and comments."""
    n = len(text)
    while i < n:
        c = text[i]
        if c in _WS:
            i += 1
        elif c == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i + 2)
            i = n if j == -1 else j + 1
        elif c == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            if j == -1:
                raise JSONCError("unterminated block comment")
            i = j + 2
        else:
            break
    return i


def _skip_string(text: str, i: int) -> int:
    # text[i] == '"'
    n = len(text)
    i += 1
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == '"':
            return i + 1
        if c == "\n":
            raise JSONCError("newline in string")
        i += 1
    raise JSONCError("unterminated string")


def _parse_value(text: str, i: int) -> Node:
    i = skip_trivia(text, i)
    if i >= len(text):
        raise JSONCError("unexpected end of input")
    c = text[i]
    if c == "{":
        return _parse_object(text, i)
    if c == "[":
        return _parse_array(text, i)
    if c == '"':
        j = _skip_string(text, i)
        try:
            val = json.loads(text[i:j])
        except json.JSONDecodeError as e:
            raise JSONCError(f"invalid string at {i}: {e}") from e
        return Node(i, j, "string", val)
    m = _NUMBER_RE.match(text, i)
    if m:
        raw = m.group(0)
        val = float(raw) if any(ch in raw for ch in ".eE") else int(raw)
        return Node(i, m.end(), "number", val)
    for lit, val in (("true", True), ("false", False), ("null", None)):
        if text.startswith(lit, i):
            return Node(i, i + len(lit), "literal", val)
    raise JSONCError(f"unexpected character {c!r} at {i}")


def _parse_object(text: str, start: int) -> ObjectNode:
    assert text[start] == "{"
    node = ObjectNode(start, start, "object")
    i = start + 1
    while True:
        i = skip_trivia(text, i)
        if i >= len(text):
            raise JSONCError("unterminated object")
        if text[i] == "}":
            node.end = i + 1
            return node
        if text[i] != '"':
            raise JSONCError(f"expected property name at {i}")
        kstart = i
        kend = _skip_string(text, i)
        key = json.loads(text[kstart:kend])
        i = skip_trivia(text, kend)
        if i >= len(text) or text[i] != ":":
            raise JSONCError(f"expected ':' at {i}")
        i += 1
        val = _parse_value(text, i)
        node.props.append(Prop(key, kstart, kend, val, kstart, val.end))
        i = skip_trivia(text, val.end)
        if i >= len(text):
            raise JSONCError("unterminated object")
        if text[i] == ",":
            i += 1
            continue
        if text[i] == "}":
            node.end = i + 1
            return node
        raise JSONCError(f"expected ',' or '}}' at {i}")


def _parse_array(text: str, start: int) -> ArrayNode:
    assert text[start] == "["
    node = ArrayNode(start, start, "array")
    i = start + 1
    while True:
        i = skip_trivia(text, i)
        if i >= len(text):
            raise JSONCError("unterminated array")
        if text[i] == "]":
            node.end = i + 1
            return node
        val = _parse_value(text, i)
        node.items.append(val)
        i = skip_trivia(text, val.end)
        if i >= len(text):
            raise JSONCError("unterminated array")
        if text[i] == ",":
            i += 1
            continue
        if text[i] == "]":
            node.end = i + 1
            return node
        raise JSONCError(f"expected ',' or ']' at {i}")


def parse(text: str) -> Node:
    root = _parse_value(text, 0)
    i = skip_trivia(text, root.end)
    if i != len(text):
        raise JSONCError(f"trailing content at {i}")
    return root


def loads(text: str) -> Any:
    return to_python(parse(text))


def to_python(node: Node) -> Any:
    if isinstance(node, ObjectNode):
        return {p.key: to_python(p.value) for p in node.props}
    if isinstance(node, ArrayNode):
        return [to_python(x) for x in node.items]
    return node.value


def line_indent(text: str, pos: int) -> str:
    """Leading whitespace of the line containing pos."""
    ls = text.rfind("\n", 0, pos) + 1
    i = ls
    while i < len(text) and text[i] in " \t":
        i += 1
    return text[ls:i]


def _indent_unit(text: str) -> str:
    for line in text.splitlines():
        m = re.match(r"^([ \t]+)\S", line)
        if m:
            return m.group(1)
    return "  "


def _next_structural(text: str, i: int) -> tuple[int, str]:
    """Return index and char of next structural token skipping trivia."""
    j = skip_trivia(text, i)
    return j, (text[j] if j < len(text) else "")


def _prev_comma(text: str, before: int) -> int | None:
    i = before - 1
    while i >= 0:
        if text[i] in _WS:
            i -= 1
            continue
        if i >= 1 and text[i] == "/" and text[i - 1] == "*":
            j = text.rfind("/*", 0, i - 1)
            if j == -1:
                return None
            i = j - 1
            continue
        if text[i] == "/" and i >= 1 and text[i - 1] == "/":
            j = text.rfind("\n", 0, i - 1)
            i = j - 1 if j != -1 else -1
            continue
        return i if text[i] == "," else None
    return None


def dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _child_object(text: str, path: Iterable[str], create: bool = False) -> tuple[ObjectNode, str]:
    """Locate object at key path.  If create=True, missing intermediate objects
    are created by simple __insert__ traversal (not used by current callers)."""
    node = parse(text)
    cur: Node = node
    for key in path:
        if not isinstance(cur, ObjectNode):
            raise JSONCError(f"path segment {key!r} is not inside an object")
        prop = next((p for p in cur.props if p.key == key), None)
        if prop is None:
            raise JSONCError(f"missing key {key!r}")
        cur = prop.value
    if not isinstance(cur, ObjectNode):
        raise JSONCError("target is not an object")
    return cur, text


def find(text: str, *path: Any) -> Any:
    cur: Node = parse(text)
    for seg in path:
        if isinstance(cur, ObjectNode) and isinstance(seg, str):
            prop = next((p for p in cur.props if p.key == seg), None)
            if prop is None:
                return _MISSING
            cur = prop.value
        elif isinstance(cur, ArrayNode) and isinstance(seg, int):
            if seg < 0 or seg >= len(cur.items):
                return _MISSING
            cur = cur.items[seg]
        else:
            return _MISSING
    return to_python(cur)


class _Missing:
    pass


_MISSING = _Missing()


def get_object_path(text: str, path: Iterable[str]) -> Any:
    """Return python value at object key path or _MISSING."""
    return find(text, *path)


def _resolve_parent_object(text: str, keys: list[str], create: bool = False) -> tuple[ObjectNode, str]:
    """Return (object_node, text) at keys. If create, missing keys are created
    as empty objects through edits."""
    cur_text = text
    for depth in range(len(keys)):
        try:
            obj, _ = _child_object(cur_text, keys[: depth + 1])
        except JSONCError:
            if not create:
                raise
            cur_text = set_object_key(cur_text, keys[:depth], {}) if depth > 0 else cur_text
            # create this key as {} inside parent
            cur_text = _insert_object_key(cur_text, keys[:depth], keys[depth], {})
    obj, _ = _child_object(cur_text, keys)
    return obj, cur_text


def _object_indent(text: str, obj: ObjectNode) -> str:
    if obj.props:
        return line_indent(text, obj.props[0].start)
    base = line_indent(text, obj.start)
    return base + _indent_unit(text)


def _parent_object(text: str, keys: list[str]) -> ObjectNode:
    if not keys:
        node = parse(text)
        if not isinstance(node, ObjectNode):
            raise JSONCError("root is not an object")
        return node
    obj, _ = _child_object(text, keys)
    return obj


def _insert_object_key(text: str, keys: list[str], key: str, value: Any) -> str:
    obj = _parent_object(text, keys)
    if any(p.key == key for p in obj.props):
        raise JSONCError(f"key already exists: {key!r}")
    val_raw = dump(value)
    ind = _object_indent(text, obj)
    if obj.props:
        last = obj.props[-1]
        j, ch = _next_structural(text, last.end)
        if ch == ",":
            # trailing comma present: insert right after comma
            ins = f"\n{ind}{json.dumps(key, ensure_ascii=False)}: {val_raw}"
            return text[: j + 1] + ins + text[j + 1 :]
        ins = f",\n{ind}{json.dumps(key, ensure_ascii=False)}: {val_raw}"
        return text[: last.end] + ins + text[last.end :]
    # empty object
    base_ind = line_indent(text, obj.start)
    inner = base_ind + _indent_unit(text)
    ins = f"\n{inner}{json.dumps(key, ensure_ascii=False)}: {val_raw}\n{base_ind}"
    return text[: obj.start + 1] + ins + text[obj.start + 1 :]


def set_object_key(text: str, keys: list[str], value: Any) -> str:
    """Set object property at keys (last key is property name). Creates missing
    intermediate objects.  Replaces the value span in place when it exists."""
    if not keys:
        raise JSONCError("empty key path")
    cur = text
    for i, key in enumerate(keys):
        parent_keys = keys[:i]
        obj = _parent_object(cur, parent_keys)
        prop = next((p for p in obj.props if p.key == key), None)
        last = i == len(keys) - 1
        if prop is None:
            cur = _insert_object_key(cur, parent_keys, key, value if last else {})
            if last:
                parse(cur)
                return cur
            continue
        if last:
            cur = cur[: prop.value.start] + dump(value) + cur[prop.value.end :]
            parse(cur)
            return cur
        if not isinstance(prop.value, ObjectNode):
            raise JSONCError(f"key {key!r} exists and is not an object")
    return cur


def _remove_span_with_comma(text: str, span_start: int, span_end: int) -> str:
    """Remove a list/object member span, handling the adjacent comma."""
    j, ch = _next_structural(text, span_end)
    if ch == ",":
        end = j + 1
        # swallow following spaces/tabs and a single newline if the remainder of line is blank
        k = end
        while k < len(text) and text[k] in " \t":
            k += 1
        if k < len(text) and text[k] == "\r":
            k += 1
        if k < len(text) and text[k] == "\n":
            end = k + 1
        return text[:span_start] + text[end:]
    cpos = _prev_comma(text, span_start)
    if cpos is not None:
        start = cpos
        # also remove preceding same-line whitespace? keep simple
        return text[:start] + text[span_end:]
    return text[:span_start] + text[span_end:]


def remove_object_key(text: str, keys: list[str]) -> str:
    if not keys:
        raise JSONCError("empty key path")
    obj, _ = _child_object(text, keys[:-1])
    prop = next((p for p in obj.props if p.key == keys[-1]), None)
    if prop is None:
        return text
    new_text = _remove_span_with_comma(text, prop.start, prop.value.end)
    parse(new_text)
    return new_text


def _child_array(text: str, keys: list[str]) -> ArrayNode:
    node = parse(text)
    cur: Node = node
    for key in keys:
        if not isinstance(cur, ObjectNode):
            raise JSONCError("not an object while walking to array")
        prop = next((p for p in cur.props if p.key == key), None)
        if prop is None:
            raise JSONCError(f"missing key {key!r}")
        cur = prop.value
    if not isinstance(cur, ArrayNode):
        raise JSONCError("target is not an array")
    return cur


def array_items(text: str, keys: list[str]) -> list[Any]:
    try:
        arr = _child_array(text, keys)
    except JSONCError:
        return []
    return [to_python(x) for x in arr.items]


def array_remove(text: str, keys: list[str], match: Callable[[Any], bool]) -> str:
    try:
        arr = _child_array(text, keys)
    except JSONCError:
        return text
    new_text = text
    # remove from last to first so spans stay valid
    for item in reversed(list(arr.items)):
        if match(to_python(item)):
            new_text = _remove_span_with_comma(new_text, item.start, item.end)
    parse(new_text)
    return new_text


def array_add_unique(text: str, keys: list[str], value: Any, match: Callable[[Any], bool]) -> str:
    """Add value to array at keys unless any existing item matches."""
    new_text = text
    for _depth in range(6):
        try:
            arr = _child_array(new_text, keys)
        except JSONCError:
            # create array key (and missing parents)
            new_text = set_object_key(new_text, keys, [value])
            parse(new_text)
            return new_text
        if any(match(to_python(it)) for it in arr.items):
            return new_text
        val_raw = dump(value)
        ind = line_indent(new_text, arr.items[0].start) if arr.items else line_indent(new_text, arr.start) + _indent_unit(new_text)
        if arr.items:
            last = arr.items[-1]
            j, ch = _next_structural(new_text, last.end)
            if ch == ",":
                ins = f"\n{ind}{val_raw}"
                new_text2 = new_text[: j + 1] + ins + new_text[j + 1 :]
            else:
                ins = f",\n{ind}{val_raw}"
                new_text2 = new_text[: last.end] + ins + new_text[last.end :]
        else:
            base_ind = line_indent(new_text, arr.start)
            inner = base_ind + _indent_unit(new_text)
            if "\n" in new_text[arr.start : arr.end]:
                ins = f"\n{inner}{val_raw}\n{base_ind}"
            else:
                ins = f"\n{inner}{val_raw}\n{base_ind}"
            new_text2 = new_text[: arr.start + 1] + ins + new_text[arr.start + 1 :]
        parse(new_text2)
        return new_text2
    raise JSONCError("array_add_unique loop limit")


def remove_empty_key(text: str, keys: list[str]) -> str:
    """Remove an object key whose value is an empty list/dict."""
    try:
        obj, _ = _child_object(text, keys[:-1])
    except JSONCError:
        return text
    prop = next((p for p in obj.props if p.key == keys[-1]), None)
    if prop is None:
        return text
    val = to_python(prop.value)
    if val in ([], {}):
        return remove_object_key(text, keys)
    return text
