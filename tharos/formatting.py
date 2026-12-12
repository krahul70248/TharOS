"""Markdown (as Claude writes it) -> Telegram HTML, chunking and small helpers."""
from __future__ import annotations

import html
import re

TG_LIMIT = 4096
CHUNK = 3500  # leave room for HTML escaping


def esc(text) -> str:
    return html.escape(str(text), quote=False)


def fmt_duration(seconds: float | None) -> str:
    if seconds is None:
        return "?"
    s = int(seconds)
    if s < 60:
        return f"{s}s"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m}m {s:02d}s"
    h, m = divmod(m, 60)
    if h < 48:
        return f"{h}h {m:02d}m"
    d, h = divmod(h, 24)
    return f"{d}d {h}h"


def _emphasis(escaped: str) -> str:
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped)
    escaped = re.sub(r"__(.+?)__", r"<b>\1</b>", escaped)
    escaped = re.sub(r"(?<![\w*])\*(?![\s*])(.+?)(?<![\s*])\*(?![\w*])", r"<i>\1</i>", escaped)
    return re.sub(r"~~(.+?)~~", r"<s>\1</s>", escaped)


def _spans(text: str) -> str:
    out = []
    for tok in re.split(r"(`[^`\n]+`)", text):
        if len(tok) >= 2 and tok.startswith("`") and tok.endswith("`"):
            out.append("<code>" + esc(tok[1:-1]) + "</code>")
            continue
        # Protect the link's escaped attribute from later Markdown substitutions.
        e = esc(tok)
        links = []
        marker = "\x00link"
        while marker in e:
            marker += "_"

        def save_link(match):
            url = html.escape(html.unescape(match[2]), quote=True)
            links.append(f'<a href="{url}">{_emphasis(match[1])}</a>')
            return f"{marker}{len(links) - 1}{marker}"

        e = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", save_link, e)
        e = _emphasis(e)
        for index, link in enumerate(links):
            e = e.replace(f"{marker}{index}{marker}", link)
        out.append(e)
    return "".join(out)

def md_to_html(md: str) -> str:
    """Convert common Markdown to Telegram-safe HTML (headings, bold, code, links, tables)."""
    lines = md.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    code: list[str] | None = None
    table: list[str] = []

    def flush_table():
        if table:
            out.append("<pre>" + esc("\n".join(table)) + "</pre>")
            table.clear()

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            if code is None:
                flush_table()
                code = []
            else:
                out.append("<pre>" + esc("\n".join(code)) + "</pre>")
                code = None
            continue
        if code is not None:
            code.append(line)
            continue
        if stripped.startswith("|") and stripped.endswith("|"):
            if not re.fullmatch(r"\|[\s:|-]+\|", stripped):   # drop |---|---| separator rows
                table.append(stripped)
            continue
        flush_table()
        m = re.match(r"^\s{0,3}#{1,6}\s+(.*)$", line)
        if m:
            out.append("<b>" + _spans(m.group(1)) + "</b>")
            continue
        m = re.match(r"^(\s*)[-*+]\s+(.*)$", line)
        if m:
            out.append(m.group(1) + "• " + _spans(m.group(2)))
            continue
        if re.fullmatch(r"\s*([-*_])\s*\1\s*\1[\s\-*_]*", line):
            out.append("──────────")
            continue
        out.append(_spans(line))
    if code is not None:
        out.append("<pre>" + esc("\n".join(code)) + "</pre>")
    flush_table()
    return "\n".join(out).strip()


def split_markdown(md: str, limit: int = CHUNK) -> list[str]:
    """Split Markdown into chunks at line boundaries, re-opening code fences across chunks."""
    chunks: list[str] = []
    cur: list[str] = []
    size = 0
    in_code = False
    for line in md.replace("\r\n", "\n").split("\n"):
        while len(line) > limit:              # hard-wrap giant lines
            head, line = line[:limit], line[limit:]
            if cur:
                if in_code:
                    cur.append("```")
                chunks.append("\n".join(cur))
                cur, size = (["```"] if in_code else []), 0
            chunks.append(("```\n" + head + "\n```") if in_code else head)
        if size + len(line) + 1 > limit and cur:
            if in_code:
                cur.append("```")
            chunks.append("\n".join(cur))
            cur = ["```"] if in_code else []
            size = sum(len(x) + 1 for x in cur)
        cur.append(line)
        size += len(line) + 1
        if line.strip().startswith("```"):
            in_code = not in_code
    if cur and "".join(cur).strip():
        chunks.append("\n".join(cur))
    return chunks or [""]


def split_plain(text: str, limit: int = 4000) -> list[str]:
    parts = []
    while text:
        if len(text) <= limit:
            parts.append(text)
            break
        cut = text.rfind("\n", 0, limit)
        cut = cut if cut > limit // 2 else limit
        parts.append(text[:cut])
        text = text[cut:].lstrip("\n")
    return parts or [""]
