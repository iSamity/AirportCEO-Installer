"""Minimal text-VDF (Valve Data Format) parser and serializer.

Steam's ``libraryfolders.vdf`` and ``localconfig.vdf`` are text VDF: a tree of
quoted-string keys mapping to either a nested block ``{ ... }`` or a quoted
string value. This parser handles exactly that dialect (quoted tokens,
backslash escapes, nested blocks, ``//`` line comments). It intentionally does
NOT handle the binary VDF format or ``#include`` macros, which these files do
not use.

We hand-roll this instead of depending on the ``vdf`` PyPI package so the whole
tool stays standard-library-only and bundles cleanly with PyInstaller.
"""

from __future__ import annotations

from collections import OrderedDict


class VDFError(ValueError):
    """Raised when a VDF document cannot be parsed."""


def loads(text: str) -> "OrderedDict[str, object]":
    """Parse a VDF document into nested OrderedDicts (order preserved)."""
    tokens = _tokenize(text)
    pos = 0
    root: "OrderedDict[str, object]" = OrderedDict()
    # A VDF file is a sequence of key/block pairs at the top level.
    while pos < len(tokens):
        pos, key, value = _parse_pair(tokens, pos)
        root[key] = value
    return root


def dumps(data: "OrderedDict[str, object]", indent: str = "\t") -> str:
    """Serialize nested dicts back to VDF text using tab indentation."""
    lines: list[str] = []
    _dump_block(data, 0, indent, lines)
    return "\n".join(lines) + "\n"


# --- internals -------------------------------------------------------------

def _tokenize(text: str) -> list[str]:
    """Split VDF into tokens: quoted strings and the braces ``{`` / ``}``."""
    tokens: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n":
            i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            # line comment
            while i < n and text[i] != "\n":
                i += 1
            continue
        if c in "{}":
            tokens.append(c)
            i += 1
            continue
        if c == '"':
            i += 1
            buf: list[str] = []
            while i < n:
                ch = text[i]
                if ch == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    buf.append({"n": "\n", "t": "\t", '"': '"', "\\": "\\"}.get(nxt, nxt))
                    i += 2
                    continue
                if ch == '"':
                    i += 1
                    break
                buf.append(ch)
                i += 1
            else:
                raise VDFError("unterminated quoted string")
            tokens.append('"' + "".join(buf))  # prefix marks it as a string token
            continue
        # Unquoted token (Steam sometimes writes bare keys). Read to whitespace/brace.
        buf = []
        while i < n and text[i] not in " \t\r\n{}\"":
            buf.append(text[i])
            i += 1
        tokens.append('"' + "".join(buf))
    return tokens


def _is_string(token: str) -> bool:
    return token.startswith('"')


def _sval(token: str) -> str:
    return token[1:]


def _parse_pair(tokens: list[str], pos: int) -> tuple[int, str, object]:
    if pos >= len(tokens) or not _is_string(tokens[pos]):
        raise VDFError(f"expected key at token {pos}")
    key = _sval(tokens[pos])
    pos += 1
    if pos >= len(tokens):
        raise VDFError(f"key {key!r} has no value")
    if tokens[pos] == "{":
        pos += 1
        block: "OrderedDict[str, object]" = OrderedDict()
        while pos < len(tokens) and tokens[pos] != "}":
            pos, k, v = _parse_pair(tokens, pos)
            block[k] = v
        if pos >= len(tokens):
            raise VDFError(f"unterminated block for key {key!r}")
        pos += 1  # consume '}'
        return pos, key, block
    if _is_string(tokens[pos]):
        return pos + 1, key, _sval(tokens[pos])
    raise VDFError(f"unexpected token {tokens[pos]!r} for key {key!r}")


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def _dump_block(data: "OrderedDict[str, object]", depth: int, indent: str, out: list[str]) -> None:
    pad = indent * depth
    for key, value in data.items():
        if isinstance(value, dict):
            out.append(f'{pad}"{_esc(str(key))}"')
            out.append(f"{pad}{{")
            _dump_block(value, depth + 1, indent, out)  # type: ignore[arg-type]
            out.append(f"{pad}}}")
        else:
            out.append(f'{pad}"{_esc(str(key))}"{indent}"{_esc(str(value))}"')
