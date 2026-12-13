"""Untrusted TeX trees. Import is read-only; only the isolated runner sees project bytes."""
from __future__ import annotations

import hashlib
import io
import re
import stat
import unicodedata
import zipfile
from pathlib import Path, PurePosixPath
from uuid import uuid4

from pypdf import PdfReader

MIB = 1024 * 1024
ALLOWED = set("tex ltx cls sty cfg def clo fd bib bst bbx cbx lbx bbl png jpg jpeg pdf eps otf ttf ttc pfb afm tfm map enc tikz pgf csv dat txt xml svg icc".split())
OMIT = set("aux out toc lof lot blg synctex gz log fls fdb_latexmk bcf nav snm vrb xdv dvi idx ilg ind".split())
ENTRY = re.compile(r"\\documentclass\b")
BODY = re.compile(r"\\begin\s*\{document\}")
END = re.compile(r"\\end\s*\{document\}")
HEADING = re.compile(r"\\(?:section|subsection|chapter|cvsection|resumesection|sectiontitle)\*?\s*(?:\[[^]]*\])?\{([^{}]{1,140})\}")
LINK = re.compile(r"\\(input|include|subfile|includegraphics|bibliography|documentclass|usepackage|addbibresource)\*?\s*(?:\[[^]]*\])?\{([^{}]+)\}")
_DEVICE_NAMES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    prefix + digit for prefix in ("COM", "LPT") for digit in "123456789¹²³"
}
CONTROL = re.compile(r"[\x00-\x1f\x7f<>:\"|?*\\]")
TOKENS = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
          "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def is_device_name(name: str) -> bool:
    """Check one path component using Windows rules, even when importing on another OS."""
    return name.partition(".")[0].rstrip(" ").upper() in _DEVICE_NAMES


def _validate(name):
    if not name or len(name) > 220 or CONTROL.search(name) or len(name.split("/")) > 12:
        raise ValueError("unsafe_path")
    if any(p in ("", ".", "..") or p.endswith((" ", ".")) or is_device_name(p) or p.startswith(".") for p in name.split("/")):
        raise ValueError("unsafe_path")


def read_project(path: Path) -> dict[str, bytes]:
    path = Path(path)
    if path.stat().st_size > 32 * MIB:
        raise ValueError("too_large")
    if path.suffix.lower() == ".tex":
        _validate(path.name)
        if path.stat().st_size > 12 * MIB:
            raise ValueError("too_large")
        return {path.name: path.read_bytes()}
    files, seen, total = {}, set(), 0
    with zipfile.ZipFile(path) as z:
        if len(z.infolist()) > 256:
            raise ValueError("too_large")
        for info in z.infolist():
            name = info.orig_filename.removesuffix("/") if info.is_dir() else info.orig_filename
            _validate(name)
            mode = stat.S_IFMT(info.external_attr >> 16)
            if info.flag_bits & 1 or mode not in (0, stat.S_IFREG, stat.S_IFDIR) or info.external_attr & 0x400:
                raise ValueError("unsafe_path")
            key = unicodedata.normalize("NFC", name).casefold()
            if key in seen:
                raise ValueError("duplicate_path")
            seen.add(key)
            if info.is_dir():
                continue
            ext = PurePosixPath(name).suffix[1:].lower()
            if ext in OMIT:
                continue
            if ext not in ALLOWED:
                raise ValueError("unsupported_resource")
            total += info.file_size
            if info.file_size > 12 * MIB or total > 32 * MIB or info.file_size > 1000 * max(info.compress_size, 1):
                raise ValueError("too_large")
            files[name] = z.read(info)
    for name in files:
        if any(str(p) in files for p in PurePosixPath(name).parents):
            raise ValueError("unsafe_path")
    return files


def _uncomment(text):
    # Keep exact offsets for controlled edits, including CRLF and escaped percent signs.
    return re.sub(r"(?<!\\)(?:\\\\)*%[^\r\n]*", lambda m: " " * len(m[0]), text)


def _regions(name, text, plain):
    start, end = BODY.search(plain), END.search(plain)
    low, high = start.end() if start else 0, end.start() if end else len(text)
    heads = [h for h in HEADING.finditer(plain, low, high)]
    spans = [(h.group(1), h.end(), heads[i + 1].start() if i + 1 < len(heads) else high) for i, h in enumerate(heads)]
    if not spans:
        opening = re.search(r"\\opening\{[^{}]*\}", plain)
        closing = re.search(r"\\(?:closing|end\{letter\})", plain)
        spans = [("body", opening.end() if opening else low, closing.start() if closing else high)]
    for label, begin, end_pos in spans:
        if end_pos < begin:
            continue
        segment = text[begin:end_pos]
        yield {"id": _hash(f"{name}:{begin}:{end_pos}:{_hash(segment.encode())}".encode()), "file": name, "label": label,
               "start": begin, "end": end_pos, "from_line": text.count("\n", 0, begin) + 1,
               "to_line": text.count("\n", 0, end_pos) + 1, "sample": segment.strip()[:240]}


def _index(files):
    sources = {f: b.decode("utf-8") for f, b in files.items() if f.lower().endswith((".tex", ".ltx", ".sty", ".cls"))}
    clean = {f: _uncomment(t) for f, t in sources.items()}
    entries = sorted(f for f, t in clean.items() if ENTRY.search(t) and BODY.search(t) and END.search(t))
    if not entries:
        raise ValueError("no_entry")
    regions = [r for f, t in sources.items() if f.lower().endswith((".tex", ".ltx")) for r in _regions(f, t, clean[f])]
    graph = {}
    for entry in entries:
        pending, seen = [entry], set()
        while pending:
            name = pending.pop()
            if name in seen:
                continue
            seen.add(name)
            for link in LINK.finditer(clean.get(name, "")):
                for item in link[2].split(","):
                    part = item.strip()
                    if not part or "\\" in part:
                        continue
                    for parent in (PurePosixPath(entry).parent, PurePosixPath(name).parent):
                        ref = str(parent / part)
                        pending.extend(n for n in files if n == ref or n.startswith(ref + "."))
        graph[entry] = sorted(seen)
    for r in regions:
        r["entries"] = [entry for entry, paths in graph.items() if r["file"] in paths]
    return {"entries": entries, "files": [{"name": n, "size": len(b), "sha256": _hash(b)} for n, b in files.items()],
            "regions": regions, "dependencies": graph, "errors": []}


def inspect(path: Path):
    try:
        return _index(read_project(path))
    except (OSError, UnicodeError, zipfile.BadZipFile, RuntimeError, ValueError, EOFError) as error:
        reason = "unsupported_encoding" if isinstance(error, UnicodeError) else str(error) if type(error) is ValueError else "invalid_archive"
        return {"entries": [], "files": [], "regions": [], "errors": [reason if re.fullmatch("[a-z_]+", reason) else "invalid_archive"]}


def escape(txt):
    return "".join(TOKENS.get(x, x) for x in str(txt).replace("\r", " ").replace("\n", " "))


def _content(projects, body):
    if body is not None:
        return "\n\\par\n".join(escape(x) for x in body if x)
    result = []
    for item in projects:
        result += [r"\noindent\textbf{" + escape(item["title"]) + "}", r"\begin{itemize}"]
        result.extend(r"\item " + escape(point) for point in item["bullets"])
        result.append(r"\end{itemize}")
    return "\n".join(result)


def _styled_content(original, projects, body):
    """Keep a homogeneous sequence of simple one/two-argument item commands.
    Never guess slots in mixed, nested or executable markup. The user can select a smaller range.
    """
    text = _uncomment(original).strip()
    if "\\" not in text:
        return _content(projects, body)
    wrappers = re.fullmatch(r"(\\begin\{(?:itemize|enumerate)\})\s*(.*?)\s*(\\end\{(?:itemize|enumerate)\})", text, re.S)
    if wrappers:
        text = wrappers[2]
    call = re.compile(r"(\\[a-zA-Z@]+)\s*\{([^{}\\]*)\}(?:\s*\{([^{}\\]*)\})?")
    commands = []
    while text:
        found = call.match(text)
        if not found or found[1] in {r"\begin", r"\end", r"\href", r"\url", r"\label", r"\vspace", r"\hspace",
                                     r"\color", r"\includegraphics", r"\cite", r"\ref", r"\setlength"}:
            raise ValueError("mapping")
        commands.append((found[1], 2 if found[3] is not None else 1))
        text = text[found.end():].lstrip()
    if not commands:
        raise ValueError("mapping")
    title, count = commands[0]
    if body is not None:
        if count != 1 or len(set(commands)) != 1:
            raise ValueError("mapping")
        lines = [title + "{" + escape(line) + "}" for line in body if line]
    else:
        bullet = None
        if len(set(commands)) > 1:
            bullet, args = commands[1]
            if count != 1 or args != 1 or title == bullet or len(set(commands)) != 2:
                raise ValueError("mapping")
        lines = []
        for item in projects:
            heading = title + "{" + escape(item["title"]) + "}"
            points = [escape(v) for v in item["bullets"]]
            if count == 2:
                lines.append(heading + "{" + r" \enspace ".join(points) + "}")
            elif bullet:
                lines.extend([heading, *(bullet + "{" + point + "}" for point in points)])
            else:
                lines.extend([heading, *(r"\par " + point for point in points)])
    if wrappers:
        lines = [wrappers[1], *lines, wrappers[3]]
    return "\n".join(lines)


def _range(text, region, lines):
    if not lines:
        return region["start"], region["end"]
    if not isinstance(lines, list) or len(lines) != 2 or any(type(n) is not int for n in lines):
        raise ValueError("mapping")
    first, last = lines
    starts = [0] + [m.end() for m in re.finditer("\n", text)]
    if not 1 <= first <= last <= len(starts):
        raise ValueError("mapping")
    low, high = starts[first - 1], starts[last] if last < len(starts) else len(text)
    if low < region["start"] or high > region["end"]:
        raise ValueError("mapping")
    return low, high


def edit(files, entry, fields, projects, identity, body=None):
    index = _index(files)
    if entry not in index["entries"] or not isinstance(fields, dict):
        raise ValueError("mapping")
    region_id = fields.get("body" if body is not None else "projects") or fields.get("body")
    region = next((r for r in index["regions"] if r["id"] == region_id and entry in r["entries"]), None)
    if not region:
        raise ValueError("mapping")
    name = region["file"]
    source = files[name].decode("utf-8")
    a, b = _range(source, region, fields.get("lines"))
    original = source[a:b]
    if region_id in fields.get("locked", []) or LINK.search(_uncomment(original)):
        raise ValueError("locked_region")
    if not fields.get("lines") and re.search(r"\\(?:newcommand|renewcommand|def|newenvironment|begin\{letter\}|maketitle|signature)\b", original):
        raise ValueError("mapping")
    replacement = _styled_content(original, projects, body)
    if not replacement:
        raise ValueError("empty_selection")
    if fields.get("identity"):
        if not identity.get("name"):
            raise ValueError("identity")
        replacement = r"\noindent\textbf{" + escape(identity["name"]) + r"}\par " + escape(identity.get("contact", "")) + "\\par\n" + replacement
    comments = [s for s in original.splitlines() if s.lstrip().startswith("%")]
    change = "\n" + "".join(c + "\n" for c in comments) + replacement + "\n"
    modified = dict(files)
    modified[name] = (source[:a] + change + source[b:]).encode()
    return modified, [{"file": name, "label": region["label"], "start": a, "end": b, "before": original, "after": change,
                       "entries": region["entries"], "before_sha256": _hash(files[name]), "after_sha256": _hash(modified[name])}]


def _resolve_cid_fonts(page):
    """Decode glyphs actually drawn in the PDF, never strings from the TeX input or metadata."""
    from pypdf.generic import DecodedStreamObject, NameObject

    from . import latex_engine

    resources = page.get("/Resources")
    fonts = resources.get_object().get("/Font") if resources else None
    if not fonts:
        return
    for ref in fonts.get_object().values():
        font = ref.get_object()
        if "/ToUnicode" in font or font.get("/Encoding") not in ("/Identity-H", "/Identity-V"):
            continue
        # XeTeX can omit ToUnicode for fonts such as FandolSong. In an Identity CMap
        # codes are CIDs, not Unicode. Only a matching registered collection can decode them.
        children = font.get("/DescendantFonts")
        if font.get("/Subtype") != "/Type0" or not children or len(children.get_object()) != 1:
            raise ValueError("missing_text")
        child = children.get_object()[0].get_object()
        info = child.get("/CIDSystemInfo")
        if not info or info.get_object().get("/Registry") != "Adobe":
            raise ValueError("missing_text")
        info = info.get_object()
        supplement = info.get("/Supplement")
        if not isinstance(supplement, int):
            raise ValueError("missing_text")
        stream = DecodedStreamObject()
        stream.set_data(latex_engine.unicode_map(str(info.get("/Ordering")), supplement))
        # Only the reader's in-memory font dictionary changes. The deliverable stays byte-identical.
        font[NameObject("/ToUnicode")] = stream


def _verify(data, expected, *, letter=False):
    reader = PdfReader(io.BytesIO(data))
    try:
        for page in reader.pages:
            _resolve_cid_fonts(page)
    except ValueError:
        return len(reader.pages), ["missing_text"]
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    if letter:
        from .material_composition import text_problems

        return len(reader.pages), text_problems(text, expected)
    norm = lambda s: re.sub(r"\W+", "", unicodedata.normalize("NFKC", s).casefold())
    extracted = norm(text)
    missing = any(norm(s) not in extracted for s in expected)
    return len(reader.pages), ["missing_text"] if missing or not text.strip() else []


def baseline(path, entry, engine=""):
    from . import latex_engine

    files = read_project(path)
    if entry not in _index(files)["entries"]:
        raise ValueError("mapping")
    return latex_engine.compile_pdf(files, entry, engine)


def render(path: Path, target: Path, *, entry: str, fields: dict, projects: list[dict], identity: dict,
           pages: int = 1, engine: str = "", body=None) -> dict:
    from . import latex_engine

    files = read_project(path)
    modified, changes = edit(files, entry, fields, projects, identity, body)
    expected = body if body is not None else [s for p in projects for s in [p["title"], *p["bullets"]]]
    if identity.get("name"):
        expected = [*expected, identity["name"]]
    if fields.get("identity"):
        expected = [*expected, identity.get("contact", "")]
    affected = {}
    for root in changes[0]["entries"]:
        latex_engine.compile_pdf(files, root, engine)
        data = latex_engine.compile_pdf(modified, root, engine)
        count, problems = _verify(data, expected, letter=True) if body is not None else _verify(data, expected)
        if root == entry and count > pages:
            problems.append("overflow")
        affected[root] = {"pages": count, "sha256": _hash(data), "problems": problems}
        if root == entry:
            pdf = data
    target.mkdir(parents=True, exist_ok=True)
    output = target / ("Letter.pdf" if body is not None else "Resume.pdf")
    project = target / ("project-" + uuid4().hex + ".zip")
    with zipfile.ZipFile(project, "x", zipfile.ZIP_DEFLATED) as z:
        for name, data in modified.items():
            z.writestr(name, data)
    output.write_bytes(pdf)
    return {"pdf": str(output), "project": str(project), "changes": changes, "affected": affected, "entry": entry,
            "project_sha256": _hash(project.read_bytes()), "source_sha256": _hash(Path(path).read_bytes()),
            "engine": engine, "image": latex_engine.capabilities()["image"], "pages": affected[entry]["pages"],
            "problems": sorted({reason for item in affected.values() for reason in item["problems"]})}
