"""Inspect labelled transcript fields and rebuild verified, application-local image PDFs."""
import hashlib
import io
import json
import re
import tempfile
import threading
from pathlib import Path

from PIL import ImageChops, ImageDraw, ImageStat

# PDFium does not support concurrent calls in one process.
_lock = threading.Lock()
LABELS = {
    "student_id": r"(?:student|pupil)\s*(?:ID|number|no\.?)",
    "birthdate": r"(?:date of birth|birth\s*date|DOB)",
    "graduation_date": r"(?:graduation date|date of graduation|degree awarded on)",
    "attendance_years": r"(?:years? of attendance|attendance years?|dates of attendance|period of study)",
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def atomic_write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temp = Path(output.name)
        output.write(data)
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def requirement_path(folder, file):
    return folder / "pdf-requirements" / (digest(file.encode()) + ".json")


def verified_source(folder, files, name):
    target = folder / "redacted" / name
    meta = json.loads(target.with_suffix(".json").read_text(encoding="utf-8"))
    requirement = json.loads(requirement_path(folder, meta["source"]).read_text(encoding="utf-8"))
    if (requirement.get("allowed") != name or requirement["fields"] != meta["fields"]
            or digest(Path(files[meta["source"]]).read_bytes()) != meta["version"]
            or digest(target.read_bytes()) != meta["output"]):
        raise ValueError("This redacted attachment changed or is no longer approved. Inspect the current file.")
    # Old image copies can have a matching checksum yet predate resume date detection.
    if "masked_regions" not in meta and {"graduation_date", "attendance_years"}.intersection(meta["fields"]):
        info = process(files[meta["source"]], meta["fields"])
        if any(hit.get("education") for hit in info["regions"]):
            raise ValueError("Inspect this resume again to cover education dates.")
    return meta


def restored(folder, files):
    result = {}
    for manifest in (folder / "redacted").glob("Redacted-*.json"):
        target = manifest.with_suffix(".pdf")
        try:
            if target.name not in files:
                meta = verified_source(folder, files, target.name)
                result[target.name] = str(target), ", ".join(meta["fields"])
        except (ValueError, OSError, KeyError, TypeError):
            continue
    return result


_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?"
_YEAR = r"(?:19|20)\d{2}"
_DATE = rf"(?:(?:{_MONTH}|0?[1-9]|1[0-2])[\s,/.-]+)?{_YEAR}(?:[-/](?:0[1-9]|1[0-2]))?"
_PERIOD = re.compile(rf"\b{_DATE}\s*(?:[-–—−]|\bto\b)\s*(?:{_DATE}|present|current|ongoing)\b", re.I)
_GRAD = re.compile(rf"\b(?:expected|anticipated|graduat(?:ion|ing|ed)|class of)(?:\s+(?:graduation|completion|date|in|of))*[ :,-]+({_DATE})\b", re.I)
_SCHOOL = re.compile(r"\b(?:university|college|school|bachelor|master|ph\.?d|b\.?sc|m\.?sc|b\.?eng)\b", re.I)
_EDUCATION = re.compile(r"(?:education(?:al background)?|academic (?:background|qualifications)|degrees?)[: ]*", re.I)
_NEXT = re.compile(r".*\b(?:experience|employment|history|projects|skills|awards|publications|activities|certifications|volunteering|interests|leadership|summary)\s*:?", re.I)


def _education_spans(content):
    """Use PDFium offsets, not the length of whitespace-normalized text."""
    education = None
    for line in re.finditer(r"[^\r\n]+", content):
        value = line[0].strip()
        if _EDUCATION.fullmatch(value):
            education = True
            continue
        if _NEXT.fullmatch(value):
            education = False
            continue
        if not (education or (education is None and _SCHOOL.search(value)) or re.search(r"\b(?:graduation|graduating|class of)\b", value, re.I)):
            continue
        periods = list(_PERIOD.finditer(line[0]))
        for period in periods:
            yield "attendance_years", line.start()+period.start(), line.start()+period.end()
        for grad in _GRAD.finditer(line[0]):
            if re.match(LABELS["graduation_date"], grad[0], re.I) and not periods:
                continue
            if not any(m.start() <= grad.start(1) < m.end() for m in periods):
                yield "graduation_date", line.start()+grad.start(1), line.start()+grad.end(1)


def _inspect(doc, fields, version):
    hits, unchecked = [], []
    values = set()
    located = set()
    for index in range(len(doc)):
        page = doc[index]
        try:
            text = page.get_textpage()
            try:
                count = text.count_chars()
                # Preserve PDFium character indices even when a glyph has no Unicode mapping.
                chars = [text.get_text_range(i, 1) for i in range(count)]
                content = "".join(c if len(c) == 1 else "\ufffd" for c in chars)
                width, height = page.get_size()
                if not content.strip():
                    unchecked.append(index + 1)
                else:
                    for n, image in enumerate(page.get_objects(filter=[3])):
                        left, bottom, right, top = image.get_bounds()
                        if (right-left)*(top-bottom) >= width*height/2:
                            unchecked.append(index + 1)
                            break
                        region = digest(f"{version}:{index}:image:{n}".encode())[:24]
                        hits.append(dict(id=region, page=index+1, field="image", review=True,
                                         box=[left,bottom,right,top]))
                for field, start, end in _education_spans(content):
                    if field not in fields:
                        continue
                    boxes = [text.get_charbox(i) for i in range(start, end) if content[i].strip()]
                    box = [min(b[0] for b in boxes), min(b[1] for b in boxes),
                           max(b[2] for b in boxes), max(b[3] for b in boxes)]
                    region = digest(f"{version}:{index}:{field}:{start}:{end}".encode())[:24]
                    hits.append(dict(id=region, page=index+1, field=field, box=box, review=False, education=True))
                    located.add((index, field, start))
                if "attendance_years" in fields:
                    headers = [text.get_charbox(m.start()) for m in re.finditer(r"\b(?:Session|Academic Year|Semester)\b", content, re.I)]
                    for m in re.finditer(r"\b(?:19|20)\d{2}(?:[WS]|[-/](?:\d{4}|\d{2}))?\b", content, re.I):
                        first = text.get_charbox(m.start())
                        if not any(abs(first[0]-h[0]) <= 4 and first[3] < h[1] for h in headers):
                            continue
                        boxes = [text.get_charbox(i) for i in range(*m.span())]
                        box = [min(b[0] for b in boxes), min(b[1] for b in boxes),
                               max(b[2] for b in boxes), max(b[3] for b in boxes)]
                        region = digest(f"{version}:{index}:session:{m.start()}".encode())[:24]
                        hits.append(dict(id=region, page=index+1, field="attendance_years", box=box, review=False))
                        values.add(("attendance_years", m.group()))
                        located.add((index, "attendance_years", m.start()))
                for field in fields:
                    pattern = rf"\b{LABELS[field]}\b[ \t:#.-]+([^\r\n]+)"
                    for match in re.finditer(pattern, content, re.I):
                        start, end = match.span(1)
                        if (index, field, start) in located:
                            continue
                        boxes = [text.get_charbox(i) for i in range(start, end) if content[i].strip()]
                        if not boxes:
                            continue
                        box = [min(b[0] for b in boxes), min(b[1] for b in boxes),
                               max(b[2] for b in boxes), max(b[3] for b in boxes)]
                        region = digest(f"{version}:{index}:{field}:{start}:{end}".encode())[:24]
                        value = match[1].strip()
                        values.add((field, value))
                        located.add((index, field, start))
                        simple = (r"[A-Z0-9-]{3,24}" if field == "student_id" else
                                  r"(?:[0-9./ -]|[A-Za-z]{3,9}(?=[ ,./-])|,)+")
                        hits.append(dict(id=region, page=index+1, field=field, box=box,
                                         review=not bool(re.fullmatch(simple, value, re.I)) or
                                         (field != "student_id" and not any(c.isdigit() for c in value))))
            finally:
                text.close()
        finally:
            page.close()
    # Find copies without a field label. Their meaning requires a local review.
    for index in range(len(doc)):
        page = doc[index]
        text = page.get_textpage()
        try:
            for field, value in sorted(values):
                if not value:
                    continue
                search = text.search(value, match_whole_word=True)
                try:
                    while found := search.get_next():
                        start, length = found
                        if (index, field, start) in located:
                            continue
                        boxes = [text.get_charbox(i) for i in range(start, start + length)]
                        box = [min(b[0] for b in boxes), min(b[1] for b in boxes),
                               max(b[2] for b in boxes), max(b[3] for b in boxes)]
                        region = digest(f"{version}:{index}:{field}:{start}:{length}:copy".encode())[:24]
                        hits.append(dict(id=region, page=index + 1, field=field, box=box, review=True, repeated=True))
                finally:
                    search.close()
        finally:
            text.close()
            page.close()
    return dict(version=version, fields=sorted(fields), regions=hits, unchecked_pages=unchecked,
                missing=sorted(set(fields)-{hit["field"] for hit in hits}))


def _pixels(page, bitmap, box):
    converter = bitmap.get_posconv(page)
    x1, y1 = converter.to_bitmap(*box[:2])
    x2, y2 = converter.to_bitmap(*box[2:])
    return (max(0, min(x1, x2) - 2), max(0, min(y1, y2) - 2),
            min(bitmap.width - 1, max(x1, x2) + 2), min(bitmap.height - 1, max(y1, y2) + 2))


def process(path, fields, expected=None, selected=(), preview=False, kept=(), confirmed_absent=()):
    import pypdfium2 as pdf

    if not fields or set(fields)-LABELS.keys():
        raise ValueError("Choose supported transcript fields: " + ", ".join(LABELS))
    data = Path(path).read_bytes()
    version = digest(data)
    if expected is not None and version != expected:
        raise ValueError("Source changed. Inspect this version again.")
    with _lock, pdf.PdfDocument(data) as doc:
        info = _inspect(doc, sorted(set(fields)), version)
        if expected is None:
            return info
        hits = [h for h in info["regions"] if h["id"] in selected]
        if preview and len(hits) == 1:
            hit = hits[0]
            page = doc[hit["page"]-1]
            bitmap = page.render(scale=2)
            left, top, right, bottom = _pixels(page, bitmap, hit["box"])
            marked = bitmap.to_pil().convert("RGB")
            ImageDraw.Draw(marked).rectangle((left, top, right, bottom), outline="red", width=2)
            crop = marked.crop((max(0,left-180), max(0,top-18), min(bitmap.width,right+28), min(bitmap.height,bottom+18)))
            result = io.BytesIO()
            crop.save(result,"PNG")
            return result.getvalue()
        all_ids = {h["id"] for h in info["regions"]}
        repeat_ids = {h["id"] for h in info["regions"] if h.get("repeated") or h["field"] == "image"}
        if (preview or info["unchecked_pages"] or set(info["missing"]) != set(confirmed_absent)
                or (not hits and not confirmed_absent)
                or (set(selected) | set(kept)) != all_ids or set(selected).intersection(kept) or not set(kept) <= repeat_ids):
            raise ValueError("Coverage incomplete. Choose another document or skip an optional attachment.")
        pages, rects = [], []
        for index in range(len(doc)):
            page = doc[index]
            bitmap = page.render(scale=2)
            image = bitmap.to_pil().convert("RGB")
            rect = [_pixels(page, bitmap, h["box"]) for h in hits if h["page"] == index+1]
            for bounds in rect:
                ImageDraw.Draw(image).rectangle(bounds, fill="black")
            pages.append(image)
            rects.append(rect)
            bitmap.close()
            page.close()
        out = io.BytesIO()
        pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], resolution=144, quality=98)
        result = out.getvalue()
        with pdf.PdfDocument(result) as check:
            if len(check) != len(pages):
                raise ValueError("Output page count changed.")
            for index, original in enumerate(pages):
                page = check[index]
                image = page.render(scale=2).to_pil().convert("RGB")
                if image.size != original.size or page.get_textpage().count_chars():
                    raise ValueError("Output page structure changed.")
                if max(ImageStat.Stat(ImageChops.difference(image, original)).mean) > 4:
                    raise ValueError("Rendered output differs from the prepared page.")
                for left, top, right, bottom in rects[index]:
                    if image.crop((left+1,top+1,right,bottom)).convert("L").getextrema()[1] > 48:
                        raise ValueError("Output masking could not be verified.")
        return result
