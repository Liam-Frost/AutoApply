"""Synthetic PDFs for the inspection, approval and resume path."""
from types import SimpleNamespace

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from autoapply.agent import pdf_redaction as pdf
from autoapply.agent.run import Desk


def transcript(path, *, blank=False, rotate=False, ambiguous=False):
    writer = PdfWriter()
    for n in range(2):
        page = writer.add_blank_page(width=300, height=200)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F"): font})})
        lines = ["Student ID: TEST-001", "Graduation date: 2026-06-01", "Date issued: 2026-06-02", "Algebra A"]
        if ambiguous:
            lines[0] += "  credits"
        content = "BT /F 10 Tf 10 160 Td " + " 0 -20 Td ".join(f"({s}) Tj" for s in lines) + " ET"
        stream = DecodedStreamObject()
        stream.set_data(b"" if blank and n else content.encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
        if rotate and n:
            page.rotate(90)
    writer.write(path)


def desk(tmp_path):
    obj = object.__new__(Desk)
    obj.folder = tmp_path
    obj.home = "example.test"
    obj.site = obj.home
    obj.asked, obj.answers = [], {}
    obj.write = lambda *args, **kwargs: None
    obj.hands = SimpleNamespace(files={"sample.pdf": str(tmp_path / "sample.pdf")})
    return obj


def test_nested_merge_revalidates_redactions_on_restore_and_upload(tmp_path, app_env):
    import json
    from autoapply.agent.run import made_files

    path = tmp_path / "sample.pdf"
    transcript(path)
    obj = desk(tmp_path)
    obj.job_id = None
    fields = ["student_id"]
    info = json.loads(obj.inspect_pdf(path.name, fields, False, True, True))
    obj.redact_pdf(path.name, info["version"], fields, [h["id"] for h in info["regions"]])
    copy = next((tmp_path / "redacted").glob("*.pdf"))
    obj.make_file("one", [{"file": copy.name}])
    obj.make_file("two", [{"file": "one.pdf", "pages": "1"}])
    originals = {path.name: str(path)}
    assert set(made_files(tmp_path, originals)) == {"one.pdf", "two.pdf"}
    obj.check_attachment("two.pdf")
    original = path.read_bytes()
    path.write_bytes(b"changed")
    assert not made_files(tmp_path, originals)
    path.write_bytes(original)
    obj.inspect_pdf(path.name, ["student_id", "graduation_date"], False, True, True)
    assert not made_files(tmp_path, originals)
    with pytest.raises(ValueError):
        obj.check_attachment("two.pdf")
    with pytest.raises(ValueError):
        obj.make_file("third", [{"file": "one.pdf"}])
    obj.mode, obj.material_task = "send", None
    obj.hands.uploaded = {"two.pdf": obj.hands.files["two.pdf"]}
    with pytest.raises(ValueError, match="no longer approved"):
        obj.sending()


def test_verified_output_and_resume(tmp_path):
    import json
    import pypdfium2 as engine

    path = tmp_path / "sample.pdf"
    transcript(path, rotate=True)
    source = path.read_bytes()
    obj = desk(tmp_path)
    fields = ["student_id", "graduation_date"]
    info = json.loads(obj.inspect_pdf("sample.pdf", fields, False, True, True))
    assert info["ready"] and len(info["regions"]) == 4
    obj.redact_pdf("sample.pdf", info["version"], fields, [h["id"] for h in info["regions"]])
    output = next((tmp_path / "redacted").glob("*.pdf"))
    obj.check_attachment(output.name)
    with pytest.raises(ValueError, match="requires redaction"):
        obj.check_attachment("sample.pdf")
    assert path.read_bytes() == source
    assert len(PdfReader(output).pages) == 2
    assert all(not page.extract_text() for page in PdfReader(output).pages)
    with engine.PdfDocument(path) as orig, engine.PdfDocument(output) as edited:
        for n in range(2):
            before = orig[n].render(scale=2).to_pil().convert("RGB")
            after = edited[n].render(scale=2).to_pil().convert("RGB")
            assert before.size == after.size
            from PIL import ImageChops, ImageStat
            page = orig[n]
            bitmap = page.render(scale=2)
            converter = bitmap.get_posconv(page)
            # The last two lines are the issue date and grade. Neither may be masked.
            points = [converter.to_bitmap(x, y) for x, y in [(8, 95), (150, 134)]]
            bounds = tuple(f(p[j] for p in points) for f, j in [(min, 0), (min, 1), (max, 0), (max, 1)])
            keep = before.crop(bounds)
            assert keep.convert("L").getextrema()[0] < 60
            assert max(ImageStat.Stat(ImageChops.difference(keep, after.crop(bounds))).mean) < 3
            for hit in (h for h in info["regions"] if h["page"] == n + 1):
                left, top, right, bottom = pdf._pixels(page, bitmap, hit["box"])
                assert after.crop((left + 1, top + 1, right, bottom)).convert("L").getextrema()[1] < 50
    assert output.name in pdf.restored(tmp_path, {"sample.pdf": str(path)})
    transcript(path, blank=True)
    assert not pdf.restored(tmp_path, {"sample.pdf": str(path)})
    with pytest.raises(ValueError, match="changed"):
        obj.redact_pdf("sample.pdf", info["version"], fields, [h["id"] for h in info["regions"]])


def test_optional_review_and_incomplete_page(tmp_path, monkeypatch):
    import json
    from autoapply import db
    monkeypatch.setattr(db, "get_setting", lambda key: None)
    path = tmp_path / "sample.pdf"
    transcript(path, ambiguous=True)
    obj = desk(tmp_path)
    args = ("sample.pdf", ["student_id"], True, True, False)
    assert not json.loads(obj.inspect_pdf(*args))["ready"]
    question = obj.asked.pop()
    assert question["options"] == ["Upload redacted copy", "Skip attachment"]
    obj.answers[question["question"]] = "Skip attachment"
    assert json.loads(obj.inspect_pdf(*args))["decision"] == "Skip attachment"
    obj.answers[question["question"]] = "Upload redacted copy"
    said = obj.inspect_pdf(*args)
    chosen = json.loads(said[0]["text"].split("\nThe regions marked", 1)[0])
    # the applicant chose the redacted copy: the uncertain regions are the agent's to judge - from a picture of each,
    # as the source shows it - and nothing more is asked
    assert chosen["ready"] and not obj.asked and any(hit["review"] for hit in chosen["regions"])
    pictures = [b for b in said if b["type"] == "image"]
    assert len(pictures) == sum(1 for hit in chosen["regions"] if hit["review"]) and pictures[0]["source"]["data"]
    transcript(path, blank=True)
    info = json.loads(obj.inspect_pdf(*args))
    assert info["unchecked_pages"] == [2] and not info["ready"]

def test_unlabelled_repeat_and_page_with_scanned_content(tmp_path):
    import io
    from PIL import Image
    from pypdf import PdfWriter

    path = tmp_path / "sample.pdf"
    transcript(path)
    writer = PdfWriter(path)
    extra = writer.add_blank_page(width=300, height=200)
    extra[NameObject("/Resources")] = writer.pages[0]["/Resources"]
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F 10 Tf 20 160 Td (TEST-001) Tj ET")
    extra[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(path)
    info = pdf.process(path, ["student_id"])
    repeat, = [h for h in info["regions"] if h.get("repeated")]
    assert repeat["review"] and repeat["page"] == 3
    scan = io.BytesIO()
    Image.new("RGB", (40, 40), "white").save(scan, "PDF")
    writer.append(io.BytesIO(scan.getvalue()))
    writer.write(path)
    assert pdf.process(path, ["student_id"])["unchecked_pages"] == [4]


def test_remembered_choice_is_scoped_and_signature_requirement_wins(tmp_path, monkeypatch):
    import json
    from autoapply import db

    path = tmp_path / "sample.pdf"
    transcript(path)
    obj = desk(tmp_path)
    preferences = {}
    monkeypatch.setattr(db, "get_setting", preferences.get)
    args = ("sample.pdf", ["student_id"], True, True, False)
    assert not json.loads(obj.inspect_pdf(*args))["ready"]
    preferences["pdf.choice." + obj.asked.pop()["pdf"]["scope"]] = "Upload redacted copy"
    assert json.loads(obj.inspect_pdf(*args))["ready"]
    assert not json.loads(obj.inspect_pdf("sample.pdf", ["student_id"], True, False, False))["ready"]
    obj.home = "other.test"
    assert not json.loads(obj.inspect_pdf(*args))["ready"]


def test_skip_during_region_review_revokes_previously_verified_copy(tmp_path, monkeypatch):
    import json
    from autoapply import db

    monkeypatch.setattr(db, "get_setting", lambda key: None)
    source = tmp_path / "sample.pdf"
    transcript(source, ambiguous=True)
    obj = desk(tmp_path)
    fields = ["student_id", "student_id"]
    args = (source.name, fields, True, True, True)
    ready = json.loads(obj.inspect_pdf(*args)[0]["text"].split("\nThe regions marked", 1)[0])
    # (a region the program is not sure of is covered and noted, never a question to the applicant for each one)
    assert ready["ready"] and not obj.asked and any(hit["review"] for hit in ready["regions"])
    obj.redact_pdf(source.name, ready["version"], fields, [hit["id"] for hit in ready["regions"]])
    files = {source.name: str(source)}
    copy, = pdf.restored(tmp_path, files)
    obj.check_attachment(copy)
    unchosen = (source.name, fields, True, True, False)
    obj.inspect_pdf(*unchosen)
    obj.answers[obj.asked[0]["question"]] = "Skip attachment"
    skipped = json.loads(obj.inspect_pdf(*unchosen))
    assert skipped["decision"] == "Skip attachment" and not skipped["ready"]
    assert not pdf.restored(tmp_path, files)
    with pytest.raises(ValueError, match="no longer approved"):
        obj.check_attachment(copy)


def test_failed_output_verification_does_not_register_a_copy(tmp_path, monkeypatch):
    import json
    from PIL import Image

    source = tmp_path / "sample.pdf"
    transcript(source)
    obj = desk(tmp_path)
    fields = ["student_id"]
    info = json.loads(obj.inspect_pdf(source.name, fields, False, True, False))
    save = Image.Image.save

    def drop_remaining_pages(image, output, format, **kwargs):
        return save(image, output, format, resolution=144)

    monkeypatch.setattr(Image.Image, "save", drop_remaining_pages)
    with pytest.raises(ValueError, match="page count changed"):
        obj.redact_pdf(source.name, info["version"], fields, [hit["id"] for hit in info["regions"]])
    assert list(obj.hands.files) == [source.name]
    assert not (tmp_path / "redacted").exists()
    with pytest.raises(ValueError, match="requires redaction"):
        obj.check_attachment(source.name)

def test_session_column_and_unlocated_field_review(tmp_path):
    source = tmp_path / "sample.pdf"
    transcript(source)
    writer = PdfWriter(source)
    page = writer.pages[0]
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F 10 Tf 10 160 Td (Session) Tj 90 0 Td (Course) Tj "
                    b"-90 -20 Td (2025W) Tj 90 0 Td (2024) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(source)
    fields = ["attendance_years", "birthdate"]
    info = pdf.process(source, fields)
    region, = info["regions"]
    assert region["field"] == "attendance_years" and region["page"] == 1
    assert info["missing"] == ["birthdate"]
    with pytest.raises(ValueError, match="Coverage incomplete"):
        pdf.process(source, fields, info["version"], [region["id"]])
    assert pdf.process(source, fields, info["version"], [region["id"]],
                       confirmed_absent=["birthdate"]).startswith(b"%PDF")


def test_resume_dates_are_separate_from_employment_and_projects(tmp_path):
    path = tmp_path / "resume.pdf"
    transcript(path)
    writer = PdfWriter(path)
    del writer.pages[1]
    page = writer.pages[0]
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F 9 Tf 10 165 Td (EDUCATION) Tj 0 -18 Td "
                    b"(Example University | Expected May 2031   Sept 2027 - Present) Tj "
                    b"0 -18 Td (WORK EXPERIENCE) Tj 0 -18 Td (University Lab Jan 2029 - Present) Tj "
                    b"0 -18 Td (Projects) Tj 0 -18 Td (Sample May 2031 - Present) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)
    writer.write(path)
    fields = ["attendance_years", "graduation_date", "birthdate"]
    info = pdf.process(path, fields)
    assert info["missing"] == ["birthdate"]
    hits = info["regions"]
    assert sorted(h["field"] for h in hits) == ["attendance_years", "graduation_date"]
    assert all(h["box"][1] > 140 and not h["review"] for h in hits)
    assert pdf.process(path, fields, info["version"], [h["id"] for h in hits],
                       confirmed_absent=["birthdate"]).startswith(b"%PDF")


def test_resume_slot_preserves_manual_kind_and_not_an_extra_posting_item():
    from autoapply import supplements as sup

    label = "Upload your resume (please remove graduation dates)"
    assert sup.requirement(label, "form")["kind"] == "resume"
    legacy = {"kind": "other", "source": "form", "label": label}
    assert sup.resume_request(legacy)
    assert not sup.resume_request(dict(legacy, corrected=True))
    assert not sup.posting_items(SimpleNamespace(docs_required="Resume"))

def test_rechecking_selected_redacted_copy_never_marks_it_as_an_original(tmp_path):
    import json
    source = tmp_path / "sample.pdf"
    transcript(source)
    obj = desk(tmp_path)
    obj.job_id = None
    fields = ["graduation_date"]
    info = json.loads(obj.inspect_pdf(source.name, fields, False, True, True))
    obj.redact_pdf(source.name, info["version"], fields, [h["id"] for h in info["regions"]])
    copy, = pdf.restored(tmp_path, {source.name: str(source)})
    inspected = json.loads(obj.inspect_pdf(copy, fields, False, True, True))
    assert inspected["verified_copy"] == copy and not obj.asked
    assert not obj._pdf_requirement(copy).exists()
    assert obj.check_attachment(copy)[copy]["masked_regions"]
    with pytest.raises(ValueError, match="original"):
        obj.inspect_pdf(copy, ["student_id"], False, True, True)
    with pytest.raises(ValueError, match="original"):
        obj.inspect_pdf(copy, fields, False, False, True)
    source.write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed"):
        obj.inspect_pdf(copy, fields, False, True, True)
