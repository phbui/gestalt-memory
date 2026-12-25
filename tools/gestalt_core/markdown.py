"""The one frontmatter parser and the one wikilink regex.

The ranker (gestalt_rank), the index builder and the public export (publish-public) all read links and frontmatter through this module,
so the link graph, the ranker and the export agree on what a link and a field are.

A wikilink is `[[slug]]`, `[[slug#anchor]]`, `[[slug#^block]]`, `[[slug|alias]]` or a combination. The slug starts with a letter or digit and continues
with letters, digits, `_`, `.` or `-`. Spaces around the slug are allowed. The anchor may hold spaces. `[[]]` and `[[two words]]` are not links.
"""
import re

WIKILINK_RE = re.compile(r"\[\[\s*([A-Za-z0-9][A-Za-z0-9_.-]*)\s*(?:#([^\]|]*))?(?:\|([^\]]*))?\]\]")

_BLOCK_SCALARS = (">", "|", ">-", "|-", ">+", "|+")


def wikilinks(text: str) -> list[tuple[str, str, str]]:
    """Every link in order as (slug, anchor, alias), with "" for a missing part."""
    return [(m.group(1), m.group(2) or "", m.group(3) or "") for m in WIKILINK_RE.finditer(text or "")]


def wikilink_slugs(text: str) -> list[str]:
    """The slugs a text links to, in order and without repeats."""
    return list(dict.fromkeys(m.group(1) for m in WIKILINK_RE.finditer(text or "")))


def strip_wikilinks(text: str) -> str:
    return WIKILINK_RE.sub("", text)


def split_frontmatter(text: str) -> tuple[str, str]:
    """(frontmatter, body). The frontmatter is the text between the opening `---` and the closing fence, which is a line of its own.
    A text with no opening fence, or an opening fence with no closing one, has empty frontmatter and the whole text as its body."""
    if not text.startswith("---"):
        return "", text
    end = text.find("\n---", 3)
    if end == -1:
        return "", text
    return text[3:end], text[end + 4:]


def frontmatter_fields(front: str) -> dict[str, str]:
    """The flat `key: value` lines of a frontmatter block. Only a column-0 key counts, and the first occurrence wins.
    One matching pair of surrounding quotes is removed. A folded or block scalar indicator reads as an empty value."""
    out: dict[str, str] = {}
    for line in front.splitlines():
        if not line or line[0] in " \t-#":
            continue
        key, sep, val = line.partition(":")
        key = key.strip()
        if not sep or not key or key in out:
            continue
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        out[key] = "" if val in _BLOCK_SCALARS else val
    return out


def frontmatter_value(text: str, key: str, default: str = "") -> str:
    """The value of `key` in a whole document's frontmatter, or `default` when the key is absent."""
    return frontmatter_fields(split_frontmatter(text)[0]).get(key, default)
