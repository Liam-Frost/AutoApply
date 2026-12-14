"""A table inside a résumé section: nothing crosses it when the section is tailored."""


def _resume_with_table(path):
    from docx import Document as Docx

    d = Docx()
    d.add_paragraph("Avery Example")
    d.add_paragraph("PROJECTS")
    d.add_paragraph("Lantern Tracker")
    d.add_paragraph("Built a lantern inventory tracker in Go.", style="List Bullet")
    d.add_paragraph("Wrote tests for the lantern tracker.", style="List Bullet")
    t = d.add_table(rows=1, cols=2)
    t.cell(0, 0).text = "Stack"
    t.cell(0, 1).text = "Go, Python"
    d.add_paragraph("Kettle Monitor")
    d.add_paragraph("Built a kettle monitor in Python.", style="List Bullet")
    d.add_paragraph("Logged kettle readings to a dashboard.", style="List Bullet")
    d.add_paragraph("EDUCATION")
    d.add_paragraph("Example University")
    d.save(path)


def _order(st):
    from autoapply import tailor

    out = []
    for el in st["doc"].element.body:
        if el.tag.endswith("}tbl"):
            out.append("<table>")
        elif el.tag.endswith("}p"):
            out.append(tailor._text(el).strip())
    return out


def test_an_empty_plan_moves_nothing_across_a_table(app_env, tmp_path):
    from autoapply import tailor

    f = tmp_path / "r.docx"
    _resume_with_table(f)
    st = tailor.parse(str(f))
    before = _order(st)
    tailor.apply(st, {}, {"mode": "select", "reorder_entries": "projects", "allow_drop": False, "min_bullets": 2})
    assert _order(st) == before


def test_reordering_stays_on_its_own_side_of_a_table(app_env, tmp_path):
    from autoapply import tailor

    f = tmp_path / "r.docx"
    _resume_with_table(f)
    st = tailor.parse(str(f))
    proj = next(s for s in st["sections"] if s["name"] == "PROJECTS")
    entries = [e["id"] for e in proj["entries"]]
    first = proj["entries"][0]
    bullets = [b["id"] for b in first["bullets"]]
    plan = {"entry_order": [{"section": proj["id"], "entries": entries[::-1]}],
            "bullets": [{"entry": first["id"], "keep": bullets[::-1]}]}
    tailor.apply(st, plan, {"mode": "select", "reorder_entries": "projects", "allow_drop": False, "min_bullets": 2})
    order = _order(st)
    table = order.index("<table>")
    # the bullets of the first project are reordered, but every part of it stays before the table
    assert order.index("Wrote tests for the lantern tracker.") < order.index("Built a lantern inventory tracker in Go.") < table
    assert order.index("Lantern Tracker") < table < order.index("Kettle Monitor") < order.index("Logged kettle readings to a dashboard.")
