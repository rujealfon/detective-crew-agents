"""Edit the managed agent settings in opencode.jsonc and leave every other byte alone."""

import json
import re

_DECODER = json.JSONDecoder()
_SKIP = re.compile(r"(?:[ \t\r\n]+|//[^\r\n]*|/\*.*?\*/)*", re.DOTALL)
_COMMENT = re.compile(r"//[^\r\n]*|/\*.*?\*/", re.DOTALL)
_BOM = "\ufeff"
_MISSING = object()


class CustomizedAgent(ValueError):
    """A managed agent has values that no release shipped."""


class _Node:
    """A parsed value with its text span. Objects also map each key to a _Member."""

    def __init__(self, start, end, value, members=None):
        self.start, self.end, self.value, self.members = start, end, value, members


class _Member:
    def __init__(self, start, node, comma):
        self.start, self.node, self.comma = start, node, comma


def _skip(text, position):
    return _SKIP.match(text, position).end()


def _parse_value(text, position):
    opener = text[position : position + 1]
    if opener not in ("{", "["):
        value, end = _DECODER.raw_decode(text, position)
        return _Node(position, end, value)
    closer = "}" if opener == "{" else "]"
    start = position
    members, items = {}, []
    position = _skip(text, position + 1)
    while text[position : position + 1] != closer:
        entry = position
        if opener == "{":
            if text[position : position + 1] != '"':
                raise ValueError(f"Expected a key at offset {position}")
            key, position = _DECODER.raw_decode(text, position)
            if key in members:
                raise ValueError(f"Duplicate key {key!r}")
            position = _skip(text, position)
            if text[position : position + 1] != ":":
                raise ValueError(f"Expected ':' at offset {position}")
            position = _skip(text, position + 1)
        node = _parse_value(text, position)
        position = _skip(text, node.end)
        comma = position if text[position : position + 1] == "," else None
        if comma is not None:
            position = _skip(text, position + 1)
        elif text[position : position + 1] != closer:
            raise ValueError(f"Expected ',' or {closer!r} at offset {position}")
        if opener == "{":
            members[key] = _Member(entry, node, comma)
        else:
            items.append(node.value)
    if opener == "{":
        value = {key: member.node.value for key, member in members.items()}
        return _Node(start, position + 1, value, members)
    return _Node(start, position + 1, items)


def _parse(text):
    """Parse JSONC, including comments and trailing commas. Raise ValueError when invalid."""
    try:
        root = _parse_value(text, _skip(text, len(_BOM) if text.startswith(_BOM) else 0))
    except RecursionError:
        raise ValueError("Nested too deeply") from None
    if _skip(text, root.end) != len(text):
        raise ValueError("Unexpected text after the config")
    if root.members is None:
        raise ValueError("The config is not an object")
    return root


def _object_at(text, path):
    node = _parse(text)
    for key in path:
        node = node.members[key].node
    return node


def _line_indent(text, position):
    line = text[text.rfind("\n", 0, position) + 1 : position]
    return line[: len(line) - len(line.lstrip(" \t"))]


def _set(text, path, key, value):
    """Replace one value, or append the member to the object at path."""
    parent = _object_at(text, path)
    newline = "\r\n" if "\r\n" in text else "\n"
    if key in parent.members:
        node = parent.members[key].node
        return text[: node.start] + json.dumps(value, ensure_ascii=False) + text[node.end :]

    close = parent.end - 1
    members = list(parent.members.values())
    outer = _line_indent(text, parent.start)
    first_line = text[text.rfind("\n", 0, members[0].start) + 1 : members[0].start] if members else ""
    inline = bool(members) and "\n" not in text[parent.start : parent.end]
    if members and not inline and not first_line.strip():
        indent = first_line
    else:
        indent = outer + ("\t" if outer.startswith("\t") else "  ")
    unit = indent[len(outer) :] if indent.startswith(outer) and indent != outer else "  "
    rendered = json.dumps(value, ensure_ascii=False, indent=None if inline else unit)
    rendered = rendered.replace("\n", newline + indent)
    member = f"{json.dumps(key)}: {rendered}"

    # Insert after the last comment, so comments stay with the member they follow.
    tail_start = len(text[:close].rstrip())
    before, after = text[:tail_start], text[tail_start:]
    if members:
        last = members[-1]
        if last.comma is None:
            before = text[: last.node.end] + "," + text[last.node.end : tail_start]
        else:
            member += ","
    if inline:
        return before + " " + member + after
    if "\n" not in after[: close - tail_start]:
        after = newline + outer + text[close:]
    return before + newline + indent + member + after


def _remove(text, path, key):
    """Remove one member and its separating comma. Comments stay."""
    parent = _object_at(text, path)
    names = list(parent.members)
    index = names.index(key)
    member = parent.members[key]
    start, end = member.start, member.node.end
    # Only comments and the colon can sit between a key and its value.
    key_end = _DECODER.raw_decode(text, start)[1]
    newline = "\r\n" if "\r\n" in text else "\n"
    comments = "".join(
        comment + (newline if comment.startswith("//") else " ")
        for comment in _COMMENT.findall(text, key_end, member.node.start)
    )
    if member.comma is not None:
        text = text[: member.comma] + text[member.comma + 1 :]
    elif index:
        comma = parent.members[names[index - 1]].comma
        text = text[:comma] + text[comma + 1 :]
        start, end = start - 1, end - 1
    if comments:
        return text[:start] + comments + text[end:].lstrip(" \t")
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", end)
    if line_end != -1 and not (text[line_start:start] + text[end:line_end]).strip():
        return text[:line_start] + text[line_end + 1 :]
    while text[end : end + 1] in (" ", "\t"):
        end += 1
    return text[:start] + text[end:]


def _read(contents):
    text = contents.decode("utf-8")
    root = _parse(text)
    agents = root.value.get("agents", {})
    if not isinstance(agents, dict):
        raise ValueError("'agents' is not an object")
    return text, agents


def _managed_keys(name, desired, released):
    return {key for settings in (desired[name], *released.get(name, [])) for key in settings}


def _is_shipped(installed, versions, keys):
    """Check that the managed fields are all absent or equal one complete shipped version."""
    if not isinstance(installed, dict):
        return False
    if not keys & installed.keys():
        return True
    return any(
        all(installed.get(key, _MISSING) == version.get(key, _MISSING) for key in keys)
        for version in versions
    )


def update_agents(contents, desired, released):
    """Return contents with the desired agent settings.

    Raise CustomizedAgent when an agent's managed fields match no release, and
    ValueError when the file can't be parsed.
    """
    text, agents = _read(contents)
    for name, settings in desired.items():
        if name not in agents:
            if "agents" not in _parse(text).members:
                text = _set(text, (), "agents", {name: settings})
            else:
                text = _set(text, ("agents",), name, settings)
            continue
        installed = agents[name]
        keys = _managed_keys(name, desired, released)
        if isinstance(installed, dict) and all(
            installed.get(key, _MISSING) == settings.get(key, _MISSING) for key in keys
        ):
            continue
        if not _is_shipped(installed, released.get(name, []), keys):
            raise CustomizedAgent(name)
        for key in sorted(keys - settings.keys()):
            if key in installed:
                text = _remove(text, ("agents", name), key)
        for key, value in settings.items():
            if installed.get(key, _MISSING) != value:
                text = _set(text, ("agents", name), key, value)
    return text.encode("utf-8")


def remove_agents(contents, desired, released):
    """Return contents without the managed agent settings. Raises like update_agents."""
    text, agents = _read(contents)
    changed = False
    for name, settings in desired.items():
        if name not in agents:
            continue
        keys = _managed_keys(name, desired, released)
        if not _is_shipped(agents[name], [settings, *released.get(name, [])], keys):
            raise CustomizedAgent(name)
        managed = sorted(keys & agents[name].keys())
        for key in managed:
            text = _remove(text, ("agents", name), key)
        if managed:
            changed = True
            text = _remove_if_empty(text, ("agents",), name)
    if changed:
        text = _remove_if_empty(text, (), "agents")
    return text.encode("utf-8")


def _remove_if_empty(text, path, key):
    """Drop an object with nothing left in it. One that still holds comments stays."""
    node = _object_at(text, (*path, key))
    if text[node.start + 1 : node.end - 1].strip():
        return text
    return _remove(text, path, key)
