"""Reading parts of a document and editing it by exact text, like an editor's Read and Edit."""
import difflib
import re

DEFAULT_LIMIT = 200
MAX_CHARS = 20_000
SEARCH_CONTEXT = 3
MAX_MATCHES = 20


class EditError(ValueError):
    pass


def _numbered(lines: list[str], numbers) -> str:
    """'12<TAB>text' rows for the given 1-based line numbers, with ... between gaps."""
    out, previous = [], None
    for n in numbers:
        if previous is not None and n > previous + 1:
            out.append("...")
        out.append(f"{n}\t{lines[n - 1]}")
        previous = n
    return "\n".join(out)


def _cap(text: str) -> tuple[str, bool]:
    if len(text) <= MAX_CHARS:
        return text, False
    cut = text.rfind("\n", 0, MAX_CHARS)
    return text[: cut if cut > 0 else MAX_CHARS], True


def read_lines(markdown: str, offset: int = 1, limit: int = DEFAULT_LIMIT) -> dict:
    lines = markdown.split("\n")
    if offset > len(lines):
        raise EditError(f"offset {offset} is past the end; the document has {len(lines)} lines.")
    last = min(offset + limit - 1, len(lines))
    content, cut = _cap(_numbered(lines, range(offset, last + 1)))
    if cut:
        last = offset + content.count("\n")
    result = {"content": content}
    if cut or last < len(lines):
        result["note"] = f"Showing lines {offset}-{last} of {len(lines)}. Continue with offset={last + 1}."
        if cut:
            result["note"] += " Output hit the size limit; a very long line may be cut."
    return result


def search_lines(markdown: str, needle: str) -> dict:
    lines = markdown.split("\n")
    hits = [n for n, line in enumerate(lines, 1) if needle.lower() in line.lower()]
    if not hits:
        return {"content": "", "note": "No matches. Search is plain text on one line, ignoring case."}
    shown = sorted({
        n for hit in hits[:MAX_MATCHES]
        for n in range(max(1, hit - SEARCH_CONTEXT), min(len(lines), hit + SEARCH_CONTEXT) + 1)
    })
    content, cut = _cap(_numbered(lines, shown))
    result = {"content": content, "matching_lines": hits[:MAX_MATCHES]}
    if cut or len(hits) > MAX_MATCHES:
        result["note"] = f"{len(hits)} matching lines; not all are shown. Use a longer search text."
    return result


def outline(markdown: str) -> dict:
    """Headings, plus diagrams and charts with their line ranges."""
    lines = markdown.split("\n")
    rows, fence = [], None  # fence = (marker, language, first line)
    for n, line in enumerate(lines, 1):
        text = line.strip()
        if fence:
            marker, language, start = fence
            if text.startswith(marker) and not text.strip(marker[0]):
                if language in ("mermaid", "vega-lite"):
                    rows.append((start, f"{start}-{n}\t{language} block"))
                fence = None
        elif m := re.match(r"(`{3,}|~{3,})\s*([^\s`]*)", text):
            fence = (m[1], m[2].lower(), n)
        elif re.match(r"#{1,6}\s", text):
            rows.append((n, f"{n}\t{text}"))
    content, cut = _cap("\n".join(row for _, row in sorted(rows)))
    result = {"content": content}
    if not rows:
        result["note"] = "No headings, diagrams or charts. Read by lines or search instead."
    elif cut:
        result["note"] = "Outline hit the size limit."
    return result


def apply_edits(markdown: str, edits: list) -> str:
    """Applies edits in order. Any problem raises, so the caller saves nothing."""
    for i, edit in enumerate(edits, 1):
        old, new = edit.old_text, edit.new_text
        if old == new:
            raise EditError(f"Edit {i}: old_text and new_text are the same.")
        count = markdown.count(old)
        if count == 0:
            raise EditError(
                f"Edit {i}: old_text was not found. Read the document again with get_render and copy the "
                "text exactly, without the line numbers."
            )
        if count > 1 and not edit.replace_all:
            found = [markdown.count("\n", 0, m.start()) + 1 for m in re.finditer(re.escape(old), markdown)]
            raise EditError(
                f"Edit {i}: old_text matched {count} times, at lines {', '.join(map(str, found[:10]))}. "
                "Include more surrounding text, or set replace_all."
            )
        markdown = markdown.replace(old, new)
    return markdown


def changed_lines(before: str, after: str, context: int = 2) -> str:
    """The changed parts of the new document with line numbers, so there is no need to read it again."""
    lines = after.split("\n")
    matcher = difflib.SequenceMatcher(a=before.split("\n"), b=lines, autojunk=False)
    shown = set()
    for tag, _, _, start, end in matcher.get_opcodes():
        if tag != "equal":
            shown.update(range(max(1, start + 1 - context), min(len(lines), end + context) + 1))
    rows = sorted(shown)
    text = _numbered(lines, rows[:60])
    return _cap(text)[0] + ("\n..." if len(rows) > 60 else "")
