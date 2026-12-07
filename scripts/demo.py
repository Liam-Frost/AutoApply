"""A demo installation with made-up data: for trying the program without touching your own data, for screenshots, for demos.

Everything in it is fictional - the applicant, the employers (all on .example addresses), the postings, the mail.

    uv run python scripts/demo.py --serve 8020 [--lang zh|en]         start a demo copy (no background work, no AI calls)
    uv run python scripts/demo.py --shots docs/images [--lang zh|en]  take the screenshots used in the README

The demo lives in a temporary folder with its own keyring namespace, so it cannot read or change a real installation.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

L = {  # text the program (or its AI) would have written, in the two interface languages
    "zh": {
        "reasons": ["目标方向完全吻合，要求的 SQL 和 Tableau 都在简历里；应届可投，地点在温哥华。", "岗位和目标方向一致，但要求 2 年经验，略高于现有经历。", "数据分析岗，行业是医疗，简历里的实习经历对口。",
                    "运营分析，偏流程改进；技能匹配，薪资在期望范围内。", "要求有金融建模经验，简历里只有课程项目。", "岗位偏销售支持，和目标方向只有部分重合。"],
        "basis": {"name": "个人资料：姓名", "email": "个人资料：邮箱", "phone": "个人资料：电话", "resume": "材料库里的简历", "cover": "为这个岗位写的求职信",
                  "auth": "个人资料：加拿大公民，可以合法工作", "sponsor": "个人资料：不需要签证担保", "linkedin": "个人资料：LinkedIn", "heard": "岗位来自公司招聘页",
                  "why": "根据简历里的 Lumen Health 实习和岗位说明写的，没有添加简历以外的经历", "start": "个人资料：2027 年 5 月毕业，6 月可以到岗"},
        "why": "Northwind 把运营数据直接用来改善门店体验，这正是我在 Lumen Health 实习时最喜欢做的事：我搭的周报看板把预约爽约率的分析时间从两天缩短到两小时。我想在一个数据会被真正用起来的团队里继续做这件事。",
        "mail": ["Harbor Bank 确认已收到你对 Junior Data Analyst 的申请，会在两周内回复。", "Kestrel Systems 邀请你参加 11 月 20 日上午 10 点的线上面试（45 分钟）。", "Pinecrest Labs 表示这次不再推进你的申请。"],
        "unplaced": "Clearpath Screening 代 Harbor Bank 招聘团队请你在 5 天内登录并填写背景调查资料，否则这次核查会被取消。",
        "todo_login": "这个网站登录时要输入发到手机上的验证码，Agent 做不了这一步。请登录一次，程序会记住登录状态，之后它接着做。",
        "unresolved": "第 2 步“Compensation”，必填。资料里没有写期望薪资。",
        "answer_body": "1 个问题需要你回答：\n· What are your salary expectations?",
        "budget_title": "这份申请的预算用完了",
        "budget_body": "已经用了 400 步、约 41 分钟，分 2 次运行，还没有做完。Agent 最后记下的是：工作经历一共 6 段，已填好 4 段，第 5 段的结束日期控件不接受键盘输入，正在换一种方式。\n要继续的话，再给它一份预算。",
        "summary": "申请表 3 步都填好了，停在最后的“Review”页，没有点提交。简历解析把两个课程项目当成了工作经历，已经删掉；求职信是为这个岗位写的。",
        "journal": ["打开岗位页，点 Apply；这个网站不需要账号", "上传简历后表单自动填了姓名和邮箱；解析把两个课程项目当成了工作经历，已删除", "第 2 步的问题都按个人资料填好，“Why are you interested”按简历和岗位说明写了 60 词",
                    "到了 Review 页，从头核对了一遍，和准备提交的内容一致"],
        "site_notes": [("generic:careers.alder.example", ["简历在第一步上传，表单会从里面填姓名和邮箱，但会把课程项目当成工作经历：上传后要检查“Experience”。", "电话区号列表选中之后只显示区号本身，看上去像没选上，其实选上了。",
                                                        "第 2 步的前进按钮叫“Save and continue”，不是“Next”。"]),
                       ("system:workday", ["这家的 Workday 在“My Experience”里把学校名称做成了要搜索的列表：输入学校名的前几个词，等下拉出现再选。"])],
        "profile": "# 个人资料\n\n## 身份与联系方式\n\n- 姓名：Alex Chen（证件上的名字是 Alexander Chen）\n- 邮箱：alex.chen@example.com\n- 电话：+1 604-555-0142\n- 所在地：加拿大温哥华\n- LinkedIn：https://www.linkedin.com/in/alex-chen-example\n\n## 教育\n\n- Example University，商学学士（商业分析方向），2023 年 9 月 – 2027 年 5 月\n\n## 工作许可\n\n- 加拿大公民，可以合法工作；不需要签证担保。\n\n## 到岗\n\n- 2027 年 5 月毕业，6 月可以到岗。\n",
    },
    "en": {
        "reasons": ["Matches the target role exactly; the SQL and Tableau it asks for are on the résumé; open to new graduates; Vancouver.", "On target, but asks for two years of experience, slightly more than the résumé shows.",
                    "Data analysis in healthcare; the internship on the résumé is directly relevant.", "Operations analysis with a process-improvement angle; skills match and the salary is in range.",
                    "Asks for financial modelling experience; the résumé only has course projects.", "Leans towards sales support; only partly the target direction."],
        "basis": {"name": "Profile: name", "email": "Profile: e-mail", "phone": "Profile: phone", "resume": "Résumé from the materials library", "cover": "Cover letter written for this posting",
                  "auth": "Profile: Canadian citizen, legally able to work", "sponsor": "Profile: no sponsorship needed", "linkedin": "Profile: LinkedIn", "heard": "The posting came from the company's careers page",
                  "why": "Written from the Lumen Health internship on the résumé and the posting; nothing added that is not on the résumé", "start": "Profile: graduates May 2027, can start in June"},
        "why": "Northwind uses its operations data to improve what happens in stores, which is the part of my Lumen Health internship I enjoyed most: the weekly dashboard I built cut the no-show analysis from two days to two hours. I want to keep doing that on a team where the numbers actually get used.",
        "mail": ["Harbor Bank confirmed it received your application for Junior Data Analyst and will reply within two weeks.", "Kestrel Systems invites you to a 45-minute online interview on 20 November at 10:00.", "Pinecrest Labs is not moving forward with your application this time."],
        "unplaced": "Clearpath Screening asks you to sign in and complete your background check profile within 5 days, on behalf of the Harbor Bank recruiting team; otherwise the check is cancelled.",
        "todo_login": "Signing in to this site asks for a code sent to your phone, which the agent cannot enter. Sign in once; the program keeps the sign-in and the agent goes on from there.",
        "unresolved": "Step 2, “Compensation”, required. The profile does not state a salary expectation.",
        "answer_body": "1 question needs your answer:\n· What are your salary expectations?",
        "budget_title": "the budget of this application is used up",
        "budget_body": "400 steps and about 41 minutes were used over 2 runs, and it is not finished. The agent's last note: of six work entries four are in; the end-date control of the fifth does not take typing, trying another way.\nGive it another budget to have it go on.",
        "summary": "All three steps of the form are filled in; stopped on the final Review page without pressing submit. The résumé parser had turned two course projects into jobs: removed. The cover letter was written for this posting.",
        "journal": ["Opened the posting and pressed Apply; this site needs no account", "After the résumé upload the form filled in name and e-mail; the parser had turned two course projects into jobs - removed",
                    "Step 2 answered from the profile; “Why are you interested” written in 60 words from the résumé and the posting", "On the Review page: went through the whole form again; it matches what is to be sent"],
        "site_notes": [("generic:careers.alder.example", ["The résumé is uploaded on the first step and the form takes name and e-mail from it, but it turns course projects into jobs: check Experience after the upload.",
                                                        "The phone code list shows only the code once an entry is chosen; it looks unset and is not.", "The forward button on step 2 is called “Save and continue”, not “Next”."]),
                       ("system:workday", ["On this employer's Workday the school name under My Experience is a list that searches: type the first words of the name and wait for the entries."])],
        "profile": "# Profile\n\n## Identity and contact\n\n- Name: Alex Chen (name on documents: Alexander Chen)\n- E-mail: alex.chen@example.com\n- Phone: +1 604-555-0142\n- Location: Vancouver, Canada\n- LinkedIn: https://www.linkedin.com/in/alex-chen-example\n\n## Education\n\n- Example University, Bachelor of Commerce (Business Analytics), Sept 2023 – May 2027\n\n## Work authorisation\n\n- Canadian citizen, legally able to work; no sponsorship needed.\n\n## Availability\n\n- Graduates May 2027; can start in June.\n",
    },
}

JOBS = [  # company, title, location, score, source, application status
    ("Northwind Analytics", "Data Analyst, Store Operations (New Grad)", "Vancouver, BC, Canada", 9.2, "greenhouse", "draft_ready"),
    ("Harbor Bank", "Junior Data Analyst", "Toronto, ON, Canada", 8.8, "workday", "confirmed"),
    ("Kestrel Systems", "Business Intelligence Analyst I", "Vancouver, BC, Canada", 8.6, "ashby", "interview"),
    ("Lumen Health", "Analyst, Clinical Operations", "Burnaby, BC, Canada", 8.4, "greenhouse", "failed"),
    ("Aurora Robotics", "Operations Analyst", "Seattle, WA, USA", 8.1, "page", "needs_human"),
    ("Pinecrest Labs", "Associate Analyst, Finance", "Calgary, AB, Canada", 7.9, "lever", "rejected"),
    ("Meridian Foods", "Supply Chain Analyst (Entry Level)", "Richmond, BC, Canada", 7.7, "workday", "needs_input"),
    ("Cobalt Insurance", "Reporting Analyst", "Remote, Canada", 7.4, "feed", "submitted"),
    ("Tidewater Energy", "Business Analyst, Commercial", "Calgary, AB, Canada", 7.1, "workday", ""),
    ("Orchard Retail", "Pricing Analyst", "Toronto, ON, Canada", 6.8, "greenhouse", ""),
    ("Summit Logistics", "Data Coordinator", "Delta, BC, Canada", 6.2, "feed", ""),
    ("Vantage Media", "Sales Operations Associate", "Vancouver, BC, Canada", 5.6, "lever", ""),
]


def page_pdf(path: Path, lines: list[str]) -> Path:
    """A one-page PDF with a few lines of text on it - the files of the invented applicant (no Word needed)."""
    esc = lambda t: t.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")  # noqa: E731
    text = "BT /F1 11 Tf 72 720 Td 16 TL " + " ".join(f"({esc(ln)}) Tj T*" for ln in lines) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(text)} >>\nstream\n{text}\nendstream", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, at = "%PDF-1.4\n", []
    for n, o in enumerate(objs, 1):
        at.append(len(out))
        out += f"{n} 0 obj\n{o}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n" + "".join(f"{a:010d} 00000 n \n" for a in at) + f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(out.encode("latin-1"))
    return path


def seed(lang: str) -> None:
    """Fill the current (empty) data folder. Call with AUTOAPPLY_DATA / AUTOAPPLY_KNOWLEDGE pointing at it."""
    sys.path.insert(0, str(ROOT / "backend"))
    from autoapply import config, db, knowledge, persona
    from autoapply.models import Application, Document, Draft, Job, MailEvent, Todo

    t = L[lang]
    db.init_db()
    db.set_setting("ui.lang", lang)
    who = {"stage": "new_grad", "field": "business", "targets": ["data analyst", "business analyst", "operations analyst"], "countries": ["CA", "US"], "sponsorship": False,
           "portal": "", "strategy": "focused"}
    persona.apply(who, persona.template(who), persona.default_scoring(who))
    knowledge.write("profile", t["profile"], source="user", note="demo")
    now = datetime.utcnow()
    soon = int(time.time()) + 3 * 3600
    week = int(time.time()) + 4 * 86400
    db.set_setting("llm.provider", "claude_subscription")
    # the employers that are watched, and what the last scans read from each (the page "sources and watched employers")
    watched = [("Northwind Analytics", "greenhouse", True), ("Lumen Health", "greenhouse", True), ("Orchard Retail", "greenhouse", False), ("Kestrel Systems", "ashby", False),
               ("Pinecrest Labs", "lever", False), ("Vantage Media", "lever", False)]
    db.set_setting("employers", [{"id": f"demo-{name.split()[0].lower()}", "name": name, "url": f"https://careers.{name.split()[0].lower()}.example/jobs", "kind": kind,
                                  "ref": {"board": name.split()[0].lower()}, "priority": prio, "enabled": True} for name, kind, prio in watched])
    seen = lambda hours: (now - timedelta(hours=hours)).isoformat()  # noqa: E731
    db.set_setting("sources.history", {
        "Northwind Analytics": {"last_at": seen(2), "ok_at": seen(2), "error": "", "error_at": "", "fails": 0, "read": 46, "kept": 3, "new": 1, "screened": True, "dropped": {"kind": 31, "role": 7, "country": 5}},
        "Lumen Health": {"last_at": seen(2), "ok_at": seen(2), "error": "", "error_at": "", "fails": 0, "read": 118, "kept": 4, "new": 0, "screened": True, "dropped": {"kind": 83, "excluded": 19, "role": 12}},
        "Orchard Retail": {"last_at": seen(2), "ok_at": seen(2), "error": "", "error_at": "", "fails": 0, "read": 64, "kept": 2, "new": 1, "screened": True, "dropped": {"kind": 40, "country": 14, "old": 8}},
        "Kestrel Systems": {"last_at": seen(2), "ok_at": seen(2), "error": "", "error_at": "", "fails": 0, "read": 22, "kept": 1, "new": 0, "screened": True, "dropped": {"kind": 15, "role": 6}},
        "Pinecrest Labs": {"last_at": seen(2), "ok_at": seen(26), "error": "ConnectTimeout: timed out", "error_at": seen(2), "fails": 2, "read": 37, "kept": 2, "new": 0, "screened": True, "dropped": {"kind": 29, "excluded": 6}},
        "Vantage Media": {"last_at": seen(2), "ok_at": seen(2), "error": "", "error_at": "", "fails": 0, "read": 15, "kept": 1, "new": 0, "screened": True, "dropped": {"kind": 9, "excluded": 5}},
    })
    db.set_setting("llm.providers", {"deepseek": {"base_url": "", "model": "deepseek-chat", "small_model": "deepseek-chat"}})
    db.set_setting("llm.failover", [{"provider": "chatgpt", "model": "", "small_model": ""}])
    from autoapply.say import say as T

    db.set_setting("llm.quota", {
        "claude_subscription": {"provider": "claude_subscription", "supported": True, "checked_at": int(time.time()) + 86400, "kind": "windows", "blocked": False, "windows": [
            {"key": "five_hour", "label": T("server.quota.hourAllowance"), "used": 62, "resets_at": soon, "blocked": False}, {"key": "seven_day", "label": T("server.quota.weeklyAllowance"), "used": 41, "resets_at": week, "blocked": False}]},
        "chatgpt": {"provider": "chatgpt", "supported": True, "checked_at": int(time.time()) + 86400, "kind": "windows", "blocked": False, "plan": "plus", "windows": [
            {"key": "primary", "label": T("server.quota.hourAllowance"), "used": 88, "resets_at": soon + 1800, "blocked": False}, {"key": "secondary", "label": T("server.quota.weeklyAllowance"), "used": 47, "resets_at": week, "blocked": False}]},
        "deepseek": {"provider": "deepseek", "supported": True, "checked_at": int(time.time()) + 86400, "kind": "balance", "blocked": False, "balances": [{"currency": "USD", "amount": 12.4}]},
    })
    questions = [("first_name", "First Name", "text", "Alex", "name"), ("last_name", "Last Name", "text", "Chen", "name"), ("email", "Email", "text", "alex.chen@example.com", "email"),
                 ("phone", "Phone", "text", "+1 604-555-0142", "phone"), ("resume", "Resume/CV", "file", "Alex_Chen_Resume.pdf", "resume"), ("cover", "Cover Letter", "file", "Northwind_Analytics_Cover_Letter.pdf", "cover"),
                 ("linkedin", "LinkedIn Profile", "text", "https://www.linkedin.com/in/alex-chen-example", "linkedin"),
                 ("auth", "Are you legally authorized to work in Canada?", "select", "Yes", "auth"), ("sponsor", "Will you now or in the future require sponsorship?", "select", "No", "sponsor"),
                 ("start", "Earliest start date", "text", "June 2027", "start"), ("heard", "How did you hear about this role?", "select", "Company website", "heard"),
                 ("why", "Why are you interested in this role at Northwind?", "textarea", t["why"], "why")]

    def schema(host: str) -> dict:      # (a record the agent wrote has no form structure behind it)
        return {"ats": "agent", "tenant": host, "url": f"https://{host}/jobs/1", "source": "agent", "pages": [], "questions": [], "extra": {"agent": True}}

    def answers(unresolved: bool = False) -> list[dict]:
        rows = [{"id": f"a{k}", "label": lab, "type": typ, "options": [], "required": False, "page": 0, "value": val, "basis": t["basis"][b],
                 "confidence": "medium" if i in ("why", "start") else "high", "source": "agent"} for k, (i, lab, typ, val, b) in enumerate(questions, 1) if typ != "file"]
        if unresolved:
            rows.append({"id": "q1", "label": "What are your salary expectations?", "type": "text", "options": [], "required": True, "page": 0, "value": "", "basis": t["unresolved"],
                         "confidence": "low", "source": "unresolved", "about": "applicant"})
        return rows

    def journal(app_id: int, at: datetime, *, asked: bool = False, runs: int = 1, steps: int = 96, minutes: float = 12.5) -> None:
        """What the agent wrote down while it worked this application, as its folder holds it (agent/work.py reads it)."""
        import json

        folder = config.DATA / "agent" / f"app_{app_id}"
        folder.mkdir(parents=True, exist_ok=True)
        lines = [{"at": at.isoformat(timespec="seconds"), "kind": "run", "mode": "prepare"}]
        for k, text in enumerate(t["journal"]):
            lines += [{"at": (at + timedelta(minutes=2 + 3 * k)).isoformat(timespec="seconds"), "kind": "tool", "tool": "steps", "ok": True, "output": ""}] * 12
            lines.append({"at": (at + timedelta(minutes=3 + 3 * k)).isoformat(timespec="seconds"), "kind": "log", "text": text})
        if asked:
            lines.append({"at": (at + timedelta(minutes=9)).isoformat(timespec="seconds"), "kind": "ask", "question": "What are your salary expectations?", "about": "applicant"})
        lines.append({"at": (at + timedelta(minutes=minutes)).isoformat(timespec="seconds"), "kind": "report", "outcome": "needs_you" if asked else "ready", "summary": t["summary"], "open": int(asked), "sent": False})
        (folder / "journal.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n", encoding="utf-8")
        (folder / "spent.json").write_text(json.dumps({"steps": steps, "seconds": minutes * 60, "runs": runs, "granted": 1}), encoding="utf-8")

    with db.session() as s:
        ids = {}
        cv = Document(kind="resume_site", name="Alex_Chen_Resume.pdf", active=1, meta={"pages": 1},
                      path=str(page_pdf(config.FILES / "Alex_Chen_Resume.pdf", ["Alex Chen", "alex.chen@example.com | +1 604-555-0142 | Vancouver, BC", "", "EDUCATION",
                                                                                 "B.Com., Business Analytics - Pacific Coast University, 2027", "", "EXPERIENCE",
                                                                                 "Operations Analyst Intern - Harbour Grocers (2026)", "Built a weekly store-performance report used by 14 store managers."])))
        s.add(cv)
        s.flush()

        def letter(job_id: int, company: str, title: str, n: int, current: bool) -> Document:
            """A cover letter for a posting: every writing in a folder of its own, the last one in use."""
            name = f"{company.replace(' ', '_')}_Cover_Letter.pdf"
            body = ["Alex Chen", "", f"Re: {title}", "", "Dear Hiring Team:", "", f"I am writing to apply for the {title} role at {company}.",
                    "At Harbour Grocers I built the weekly store-performance report that 14 store managers use." if n == 1 else
                    "At Harbour Grocers I built the weekly store-performance report that 14 store managers use, and cut its preparation from a day to an hour.",
                    "", "Sincerely,", "Alex Chen"]
            d = Document(kind="cover_letter", name=name, job_id=job_id, active=int(current), meta={"pages": 1, "problems": [], "letter": {"paragraphs": body[6:8]}},
                         path=str(page_pdf(config.MATERIALS / f"job_{job_id}" / f"cover_letter_v{n}" / name.removesuffix(".pdf") / name, body)), created_at=now - timedelta(hours=30 - 6 * n))
            s.add(d)
            s.flush()
            return d
        for n, (company, title, loc, score, source, st) in enumerate(JOBS):
            host = f"careers.{company.split()[0].lower()}.example"
            j = Job(source=source if source != "page" else "manual", source_id=f"demo{n}", company=company, title=title, location=loc, score=score, score_reason=t["reasons"][min(n // 2, 5)],
                    apply_url=f"https://{host}/jobs/{100 + n}", channel="employer site", ats="greenhouse" if source in ("greenhouse", "feed", "page", "lever") else source, tenant=host.split(".")[1],
                    deadline=(now + timedelta(days=4 + n * 2)).strftime("%Y-%m-%d 23:59"), posted=(now - timedelta(days=n + 1)).strftime("%Y-%m-%d"), status="scored", jd_text="x" * 400,
                    salary="CAD 62,000–70,000" if n % 3 == 0 else "", first_seen=now - timedelta(days=n + 1),
                    jd_partial="summary" if company == "Summit Logistics" else "")      # (a job board's feed gave a teaser, and its page could not be read)
            s.add(j)
            s.flush()
            ids[company] = j.id
            if not st:
                continue
            a = Application(job_id=j.id, status=st, channel="employer site", created_at=now - timedelta(days=n, hours=3))
            if st in ("confirmed", "interview", "rejected", "submitted"):
                a.submitted_at = now - timedelta(days=n + 2)
                a.evidence = {"text": "Thank you for applying", "url": f"https://{host}/jobs/{100 + n}/confirmation"}
            s.add(a)
            s.flush()
            if st in ("draft_ready", "needs_input"):
                rows = answers(unresolved=st == "needs_input")
                if not n:      # the first posting's letter was rewritten once: the earlier writing is kept beside the one in use
                    letter(j.id, company, title, 1, False)
                cl = letter(j.id, company, title, 2 if not n else 1, True)
                d = Draft(application_id=a.id, version=1, schema=schema(host), answers=rows, unresolved=[r for r in rows if r["source"] == "unresolved"],
                          materials=[{"slot": "Resume/CV", "label": "Resume/CV", "document_id": cv.id, "kind": "file", "name": cv.name, "path": cv.path},
                                     {"slot": "Cover Letter", "label": "Cover Letter", "document_id": cl.id, "kind": "file", "name": cl.name, "path": cl.path}],
                          review_status="pending", notes=[t["summary"]], plan=[])
                s.add(d)
                s.flush()
                journal(a.id, now - timedelta(hours=5 + n), asked=st == "needs_input")
                if st == "needs_input":
                    s.add(Todo(kind="answer", ref=f"draft:{d.id}", title=f"{company} · {title}", body=t["answer_body"], payload={"draft_id": d.id}))
            title_ = f"{company} · {title}"
            if st == "failed":       # an application whose budget is used up: the applicant is asked whether to give it another
                a.last_event = t["budget_title"]
                journal(a.id, now - timedelta(hours=9), runs=2, steps=400, minutes=41)
                s.add(Todo(kind="failed", ref=f"application:{a.id}", title=f"{title_}：{t['budget_title']}" if lang == "zh" else f"{title_}: {t['budget_title']}", body=t["budget_body"],
                           payload={"application_id": a.id, "budget": True}))
            if st == "needs_human":
                s.add(Todo(kind="takeover", ref=f"account:generic:{host}", title=title_, body=t["todo_login"],
                           payload={"tenant_key": f"generic:{host}", "url": f"https://{host}/login", "job_url": f"https://{host}/jobs/{100 + n}"}))
        from autoapply.models import Site

        for key, notes in t["site_notes"]:      # what the agent wrote down about the sites it worked (Analysis -> Site notes)
            s.add(Site(key=key, facts={}, notes=[{"at": (now - timedelta(days=3 * k + 1)).date().isoformat(), "text": x} for k, x in enumerate(notes)], steps={}))
        apps = {a.job.company: a for a in s.query(Application)}
        for k, (company, cat, subj) in enumerate([("Harbor Bank", "confirmation", "Thank you for applying to Harbor Bank"), ("Kestrel Systems", "interview", "Interview invitation - Business Intelligence Analyst I"),
                                                   ("Pinecrest Labs", "rejection", "Update on your application")]):
            apps[company].last_event = f"{cat}: {t['mail'][k]}"
            s.add(MailEvent(message_id=f"demo-mail-{k}", sender=f"careers@{company.split()[0].lower()}.example", subject=subj, received_at=now - timedelta(hours=5 + 20 * k), category=cat,
                            application_id=apps[company].id, company_guess=company, summary=t["mail"][k]))
        # A mail the case files could not place by themselves: a screening company that Kestrel's file names (and waits
        # for), writing on behalf of Harbor Bank - both fit as well, so the applicant is asked (the card "which
        # application is this?" with each candidate's reasons and why none was taken).
        from autoapply import messages
        from autoapply.i18n import tr

        kestrel, harbor = apps["Kestrel Systems"].id, apps["Harbor Bank"].id
        subj = "Action required: complete your background check profile"
        s.add(MailEvent(message_id="demo-mail-unplaced", sender="Clearpath Screening <noreply@clearpath-screening.example>", subject=subj,
                        received_at=now - timedelta(hours=3), category="info_request", company_guess="Clearpath Screening", summary=t["unplaced"],
                        placement={"application_id": None, "how": "none", "evidence": "", "reason": "ambiguous", "suggested": kestrel,
                                   "candidates": [{"application_id": kestrel, "score": 9.0, "reasons": ["third_party", "waiting_for"], "label": "Kestrel Systems"},
                                                  {"application_id": harbor, "score": 3.0, "reasons": ["employer"], "label": "Harbor Bank"}]}))
        s.add(Todo(kind="mail_unmatched", ref="mail:demo-mail-unplaced", title=subj, body=f"{tr(messages.mail_label('info_request')[1], lang)}：{t['unplaced']}",
                   payload={"message_id": "demo-mail-unplaced", "category": "info_request"}))
        s.flush()
        seed_prep(s, now, apps)
        seed_history(s, now, lang)


def seed_prep(s, now: datetime, apps: dict) -> None:  # noqa: ANN001
    """The preparation pages' made-up rounds, so that every state has something to show: an interview on the calendar
    with no preparation yet; an online assessment researched (conflicting reports, an unverified claim, a corrected one,
    sources read, refused, seen in search results only and failed, what is still unknown); a recorded video assessment
    with a plan, two pieces of material (one with answers kept apart) and a practice answer with feedback; a round that
    is over and waits for its debrief; a past round with a confirmed, reusable debrief; one with a very long name and
    no date. ``now`` is UTC (as the program stores times); dates of rounds are local wall-clock (as Todo.due_at)."""
    from autoapply.models import PrepArtifact, PrepAttempt, PrepClaim, PrepExperience, PrepSession, PrepSource, Task, Todo

    local = datetime.now().replace(second=0, microsecond=0)
    day = lambda n: (local + timedelta(days=n)).replace(hour=0, minute=0)  # noqa: E731
    at = lambda minutes: (now - timedelta(minutes=minutes)).isoformat(timespec="seconds")  # noqa: E731
    research_none = {"state": "none", "mode": "", "provider": "", "started_at": None, "finished_at": None, "error": "", "steps": [], "queries": [], "unknown": [], "task_id": None}

    # an interview on the calendar, no preparation yet (the hub's "Start preparing")
    kestrel = apps["Kestrel Systems"]
    s.add(Todo(kind="followup", ref="mail:demo-mail-1", title="Kestrel Systems · Business Intelligence Analyst I：Interview", body="45-minute video interview with the BI team lead.",
               due_at=(local + timedelta(days=3)).replace(hour=10, minute=0),
               payload={"category": "interview", "application_id": kestrel.id, "message_id": "demo-mail-1", "link": "https://meet.kestrel.example/bi-interview", "due_text": "20 November at 10:00"}))

    # an online assessment, researched
    harbor = apps["Harbor Bank"]
    oa = PrepSession(key=f"application:{harbor.id}:oa", application_id=harbor.id, company="Harbor Bank", role="Junior Data Analyst", stage="oa", components=["sql", "tech_knowledge"],
                     role_family="data_science", level="entry", due_at=day(5), date_only=True, budget_minutes=90, plan=[],
                     notes="Ask whether the assessment allows a second attempt.",
                     research={**research_none, "state": "done", "mode": "quick", "provider": "browser", "started_at": at(130), "finished_at": at(128),
                               # (the steps as research.py writes them - "<code>" or "<code>: <detail>" - worded by the page)
                               "steps": [{"at": at(130), "text": t} for t in ("started: quick browser", "invitation: 1", "queries: 2", "searching: 1/2", "searching: 2/2",
                                                                               "reading: 1/3 careers.harbor.example", "reading: 2/3 support.assess.example",
                                                                               "reading: 3/3 forum.candidates.example")]
                                        + [{"at": at(128), "text": t} for t in ("extracting: 6", "stored: 6 claims", "checking: 3", "checked: 2 verified", "done")],
                               "queries": ["Harbor Bank Junior Data Analyst online assessment", "Harbor Bank data analyst SQL assessment questions"],
                               "unknown": ["How many attempts are allowed", "Whether the webcam is on during the assessment"]})
    s.add(oa)
    s.flush()
    src = {}
    for key, url, title, kind, read, published, excerpt in [
        ("employer", "https://careers.harbor.example/students/assessments", "Assessments at Harbor Bank - what to expect", "employer", "ok", "2026-09-14",
         "Our online assessment for analyst roles takes about 75 minutes. You will work through SQL tasks and a short set of questions on data handling. You can pause between sections but not within one."),
        ("platform", "https://support.assess.example/candidates/sql-tasks", "SQL tasks - candidate guide", "platform", "ok", "",
         "SQL tasks run against a sample database. You can run your query as often as you like before you submit. Standard SQL; window functions are supported."),
        ("forum", "https://forum.candidates.example/t/harbor-bank-analyst-oa-2026", "Harbor Bank analyst OA (2026) - my experience", "candidate", "blocked", "", ""),
        ("blog", "https://blog.example.net/harbor-bank-oa-notes", "Harbor Bank OA notes", "candidate", "search_only", "2026-03-02", ""),
        ("guide", "https://guides.example.org/very/long/path/to/an/article/about/online/assessments/for/data/analysts/in/banking/and/insurance/2026?ref=search&utm_source=demo",
         "A guide to data analyst assessments in banking and insurance, with practice tasks and a long title that does not fit", "guide", "error", "", ""),
    ]:
        x = PrepSource(session_id=oa.id, url=url, final_url=url, title=title, kind=kind, read=read, published=published, excerpt=excerpt,
                       fetched_at=now - timedelta(minutes=129) if read in ("ok", "blocked", "error") else None)
        s.add(x)
        s.flush()
        src[key] = x.id
    claim_ids = []
    for topic, statement, status, key, quote, verified, scope, said_on, correction in [
        ("format", "About 75 minutes, in sections; you can pause between sections but not within one.", "confirmed", "employer",
         "Our online assessment for analyst roles takes about 75 minutes.", True, "Analyst roles", "2026-09-14", None),
        ("format", "Taken on the assessment platform within five days of the invitation.", "confirmed", None, "", False, "", "", None),
        ("questions", "Three SQL tasks, the last one with window functions.", "reported", "forum", "three SQL questions, the last needed a window function", False, "2026", "", None),
        ("questions", "Two SQL tasks and ten multiple-choice questions on statistics.", "reported", "blog", "", False, "2026", "2026-03-02", None),
        ("sql", "Queries can be run against a sample database before submitting.", "confirmed", "platform", "You can run your query as often as you like before you submit.", True, "", "", None),
        ("sql", "Window functions such as RANK are expected.", "inferred", "platform", "window functions are always required", False, "", "",
         {"statement": "Window functions are supported; whether they are needed is not known.", "status": "inferred", "reason": "The platform's page only says they are supported.", "at": at(60)}),
        ("time", "Most candidates ran short of time in the last section.", "reported", "guide", "", False, "", "", None),
        ("situational", "A section of workplace scenarios: pick the most and the least effective response.", "reported", "forum", "", False, "2026", "", None),
        ("games", "It opens with a short pattern game of about ten minutes.", "reported", "blog", "", False, "2026", "2026-03-02", None),
    ]:
        c = PrepClaim(session_id=oa.id, topic=topic, statement=statement, status=status, source_id=src.get(key) if key else None, quote=quote, verified=verified, scope=scope,
                      said_on=said_on, correction=correction)
        s.add(c)
        s.flush()
        claim_ids.append(c.id)
    seed_prep_typed(s, now, oa, claim_ids)

    # a recorded video assessment entered by hand: a plan, material, practice
    va = PrepSession(key="manual:demo-video-assessment", company="Aurora Robotics", role="Operations Analyst", stage="va", components=["behavioral", "motivation", "communication"],
                     role_family="business_analysis", level="entry", due_at=(local + timedelta(days=2)).replace(hour=23, minute=59), date_only=False, budget_minutes=45,
                     notes="Camera at eye level; keep answers under two minutes.",
                     research={**research_none, "state": "failed", "mode": "quick", "provider": "browser", "started_at": at(300), "finished_at": at(299),
                               "error": "The search engine showed a check page, so nothing was read. Try again later or choose another search in Settings.",
                               "steps": [{"at": at(300), "text": t} for t in ("started: quick browser", "invitation: 0", "queries: 2", "searching: 1/2")]
                                        + [{"at": at(299), "text": "blocked: every search engine showed a check page in this run"}]})
    s.add(va)
    s.flush()
    guide = PrepArtifact(session_id=va.id, kind="va_guide", title="How this video assessment works", objective="Know the format and practise the timing", by="model", version=1,
                         body=("## What to expect\n\nThe invitation says each question gives you **30 seconds to prepare** and **2 minutes to answer**; you cannot record again.\n\n"
                               "## A shape for each answer\n\n1. The situation, in one sentence\n2. What *you* did\n3. What came of it - add a figure you can stand behind\n\n"
                               "| Part | Time |\n| --- | --- |\n| Situation | 15 s |\n| Action | 60 s |\n| Result | 30 s |\n| Close | 15 s |\n\n"
                               "## Original practice, based on the reported topic \"working with operations data\"\n\n- Tell us about a time you found a problem in a process using data.\n"
                               "- Why operations analysis at Aurora Robotics?\n\n```\nSituation -> Action -> Result\n```\n"),
                         answers="### Common mistakes\n\n- Spending the 30 seconds writing a script: note three words instead.\n- Ending without a result.\n\n### A model answer to the first question\n\nAt Harbour Grocers the weekly report showed ...",
                         basis={"claims": [], "materials": ["profile", "stories"]})
    s.add(guide)
    s.flush()
    q1 = PrepArtifact(session_id=va.id, kind="questions", title="Behavioural questions for an operations analyst", by="model", version=1, current=False,
                      body="1. Tell us about a time you improved a process.\n2. Describe a disagreement with a colleague.")
    s.add(q1)
    s.flush()
    q2 = PrepArtifact(session_id=va.id, kind="questions", title="Behavioural questions for an operations analyst", by="user", version=2, replaces_id=q1.id,
                      body="Original practice questions - not the real ones.\n\n1. Tell us about a time you improved a process.\n2. Describe a disagreement with a colleague and how it ended.\n3. What would you look at first in a warehouse's pick times?")
    s.add(q2)
    s.flush()
    seed_prep_guide(s, va)
    va.plan = [{"id": "t1", "title": "Read how the video assessment works", "why": "The invitation gives 30 s to prepare and 2 min to answer; done when you can say the shape of an answer.", "minutes": 10,
                "artifact_id": guide.id, "done": True},
               {"id": "t2", "title": "Practise three answers against the clock", "why": "The posting asks for clear communication; done when each answer fits in 2 minutes.", "minutes": 25,
                "artifact_id": q2.id, "done": False},
               {"id": "t3", "title": "Prepare why Aurora Robotics", "why": "Motivation is reported in most video assessments; done when you have two reasons from the posting.", "minutes": 10,
                "artifact_id": None, "done": False}]
    first = {"by": "model", "at": at(200), "summary": "A clear situation and action; the result has no figure.", "limits": "The AI's judgement of your text only - not of how it would sound or look.",
             "items": [{"point": "Situation in one sentence", "quote": "The weekly pick report was always two days late.", "feedback": "Clear and short."},
                       {"point": "What you did", "quote": "I rebuilt the report as a query that ran every morning.", "feedback": "Says what you did yourself - keep it."},
                       {"point": "Result with a figure", "quote": "", "feedback": "Not shown: add a figure you can stand behind (how much earlier, for how many people)."}]}
    s.add(PrepAttempt(session_id=va.id, artifact_id=q2.id, question="Tell us about a time you improved a process.", mode="va", seconds_allowed=120, seconds_used=134,
                      answer="The weekly pick report was always two days late. I rebuilt the report as a query that ran every morning, and showed the managers how to read it.",
                      started_at=now - timedelta(minutes=210), submitted_at=now - timedelta(minutes=205), evaluation=first,
                      evaluations=[{**first, "at": at(204), "summary": "Too short to judge the result.", "items": []}, first]))

    # a round that is over and waits for its debrief
    cobalt = apps["Cobalt Insurance"]
    s.add(PrepSession(key=f"application:{cobalt.id}:oa", application_id=cobalt.id, company="Cobalt Insurance", role="Reporting Analyst", stage="oa", components=["sql"],
                      role_family="data_science", level="entry", due_at=(local - timedelta(days=2)).replace(hour=14, minute=0), date_only=False, budget_minutes=60, plan=[],
                      research={**research_none, "state": "cancelled", "mode": "standard", "provider": "browser", "started_at": at(4000), "finished_at": at(3998)}))

    # a past round with its confirmed, reusable debrief - and an earlier one kept for the applicant only
    pine = apps["Pinecrest Labs"]
    past = PrepSession(key=f"application:{pine.id}:screen", application_id=pine.id, company="Pinecrest Labs", role="Associate Analyst, Finance", stage="screen", components=["motivation"],
                       role_family="finance", level="entry", due_at=(local - timedelta(days=20)).replace(hour=14, minute=30), status="done", budget_minutes=30, plan=[],
                       research=dict(research_none))
    s.add(past)
    s.flush()
    s.add(PrepExperience(session_id=past.id, application_id=pine.id, company="Pinecrest Labs", role_family="finance", stage="screen", topics=["motivation", "salary expectations", "start date"],
                         facts="A 20-minute call with a recruiter: why finance, the start date, salary expectations. No technical questions.",
                         feelings="Relaxed; the salary question came earlier than expected.", employer_said="The recruiter said the next step would be a case study with the team.",
                         advice="Have a salary range ready before the first call.", reusable=True, confirmed_at=now - timedelta(days=19), created_at=now - timedelta(days=19)))
    s.add(PrepExperience(company="Meridian Foods", role_family="business_analysis", stage="oa", topics=["Excel", "logic puzzles"], facts="Excel tasks and a timed logic section.",
                         feelings="The logic section was hard to pace.", employer_said="", advice="Practise timed logic puzzles.", reusable=False,
                         confirmed_at=now - timedelta(days=40), created_at=now - timedelta(days=40)))

    # a round typed in by hand, with a very long name and no date yet
    # (researched when no way of searching was set up: what is known is the invitation's, and the page says why)
    s.add(PrepSession(key="manual:demo-long-name", company="Tidewater Energy Commercial Analytics and Trading Operations Division of North America",
                      role="Senior Business Analyst, Commercial Contracts, Pricing and Customer Lifetime Value Modelling", stage="case", components=["case"],
                      role_family="business_analysis", level="senior", budget_minutes=120, plan=[],
                      research={**research_none, "state": "done", "mode": "quick", "provider": "none", "started_at": at(900), "finished_at": at(900),
                                "steps": [{"at": at(900), "text": t} for t in ("started: quick none", "invitation: 0", "no_search: brave_key_missing", "done")],
                                "unknown": ["Web search was not available for this research (brave_key_missing); what is known comes from the invitation only."]}))
    # work that failed: a piece of material the AI could not write (the page says why and offers to try again)
    s.add(Task(kind="prep_generate", ref=f"prep:{va.id}:artifact:checklist", status="failed", attempts=1, priority=50,
               payload={"what": "artifact", "session_id": va.id, "kind": "checklist", "objective": "What to check before recording"},
               error="LLMUnavailable: the AI service could not be reached", created_at=now - timedelta(minutes=95), started_at=now - timedelta(minutes=95),
               finished_at=now - timedelta(minutes=94)))


# --- the preparation's typed content (prep/content.py): written here as the model would, and checked the same way ---------

def _demo_piece(s, session, ctype: str, title: str, content: dict, claims: list[int], **kw):  # noqa: ANN001, ANN201
    """A typed piece of the demo, checked by the program's own check (the demo's content passes it as written)."""
    from autoapply.models import PrepArtifact
    from autoapply.prep import content as C

    clean, problems = C.validate_content(ctype, content, claim_ids=set(claims))
    assert not problems, problems
    a = PrepArtifact(session_id=session.id, kind=ctype, ctype=ctype, schema_version=1, title=title, content=clean, version=1, current=True, by="model",
                     basis={"claims": [c for c in C.cited(clean) if c in claims], "materials": ["posting"]}, **kw)
    s.add(a)
    s.flush()
    return a


def _demo_set(s, session, title: str, questions: list[dict], claims: list[int], *, intro: str = "", config: dict | None = None, **kw):  # noqa: ANN001, ANN201
    """A question set and its questions (each checked by content.validate_question)."""
    from autoapply.models import PrepArtifact, PrepQuestion
    from autoapply.prep import content as C

    a = PrepArtifact(session_id=session.id, kind="question_set", ctype="question_set", schema_version=1, title=title, content={}, version=1, current=True, by="model",
                     basis={"claims": [], "materials": []}, **kw)
    s.add(a)
    s.flush()
    rows = []
    for n, q in enumerate(questions, 1):
        clean, problems = C.validate_question(q, claim_ids=set(claims))
        assert clean is not None and not problems, (q.get("title"), problems)
        r = PrepQuestion(session_id=session.id, set_id=a.id, key=f"demo{a.id}q{n}", version=1, current=True, **clean)
        s.add(r)
        rows.append(r)
    s.flush()
    a.content, _ = C.validate_content("question_set", {"intro": intro, "question_keys": [r.key for r in rows], "config": config or {}, "module_ids": []}, claim_ids=set(claims))
    return a, rows


def _opts(*texts: str) -> list[dict]:
    return [{"id": chr(97 + i), "text": t} for i, t in enumerate(texts)]


SJT = [  # (title, scenario, prompt, options, most, least, why most, why least)
    ("A report due today", "Your manager asks for a branch report by 5 pm. At 3 pm you find that one branch's figures are missing from the source table.",
     "What would you do?", ("Tell your manager now, say what is missing and when you can have it", "Send the report on time without that branch and say nothing",
                            "Estimate the branch from last month and mark it as an estimate", "Wait until 5 pm in case the data arrives"), "a", "b",
     "It keeps the manager able to decide, with the facts.", "A report that silently leaves out a branch misleads whoever reads it."),
    ("A colleague's query", "A colleague's query that feeds a weekly dashboard double-counts refunds. They are on holiday this week.",
     "What would you do?", ("Fix it in the shared code without telling anyone", "Tell the dashboard's owner, propose the fix and note it for your colleague",
                            "Leave it until your colleague is back", "Post about the error in the team chat with a screenshot of their code"), "b", "d",
     "The owner decides; the fix is not lost; your colleague learns of it.", "It points at a person instead of solving the problem."),
    ("Unclear request", "A stakeholder asks for 'the numbers on customer churn' with no more detail.", "What would you do?",
     ("Ask two or three questions on the period, the definition and the use", "Send every churn table you can find", "Pick the definition you like best and send it",
      "Wait for them to send a clearer request"), "a", "d", "A short question saves a wrong answer.", "Nothing moves and the stakeholder does not know why."),
    ("Two deadlines", "Two managers each ask for a task by Friday. You can only finish one well.", "What would you do?",
     ("Do both quickly and hope nobody notices the quality", "Tell both, and ask your own manager which comes first", "Do the one for the more senior manager",
      "Do the one you find more interesting"), "b", "a", "The trade-off is made by the person who can make it.", "Work of poor quality is a hidden cost for both."),
    ("Sensitive data", "You receive a spreadsheet with customer account numbers by mistake.", "What would you do?",
     ("Delete it and tell the sender and the data protection contact", "Keep it in case it is useful later", "Forward it to the person it was meant for",
      "Delete it and say nothing"), "a", "b", "It follows the rule and lets the sender fix the cause.", "Keeping data you should not have is the worst risk."),
    ("Feedback in a meeting", "In a team meeting a senior colleague says your analysis is wrong. You believe it is right.", "What would you do?",
     ("Insist in the meeting until they agree", "Say what your figures rest on and offer to go through it together afterwards",
      "Say nothing and change the analysis", "Complain to your manager after the meeting"), "b", "c", "It keeps the discussion on the evidence.",
     "Changing a right analysis to avoid friction gives the team a wrong one."),
    ("A tool you do not know", "Your team moves its reports to a tool you have not used.", "What would you do?",
     ("Wait for formal training", "Take a short course and rebuild one small report in it this week", "Keep using the old tool for your own reports",
      "Ask a colleague to build your reports in the new tool"), "b", "c", "Learning by doing one real piece is the fastest.", "It splits the team's reports in two."),
    ("An error you made", "After sending a report you notice that one total in it is wrong.", "What would you do?",
     ("Send a corrected version at once and say what changed", "Correct it quietly in next week's report", "Wait to see if anyone notices",
      "Ask a colleague whether it matters"), "a", "c", "People may act on the figure: they need the right one now.", "Hoping nobody notices is the opposite of owning it."),
]


def _sjt_questions(component: str, claim: int) -> list[dict]:
    out = []
    for n, (title, scenario, prompt, options, most, least, why_most, why_least) in enumerate(SJT):
        out.append({"qtype": "sjt", "title": title, "prompt": prompt + (f" {{{{claim:{claim}}}}}" if n == 0 else ""), "difficulty": "medium", "minutes": 2,
                    "competencies": ["judgement", "communication" if n % 2 else "ownership"], "component": component, "provenance": "original_reported_topic",
                    "provenance_note": "Original practice, based on the reported topic: workplace scenarios.",
                    "payload": {"scenario": scenario, "options": _opts(*options), "ask": "most_least"},
                    "solution": {"most": most, "least": least, "why": [{"id": most, "text": why_most}, {"id": least, "text": why_least}],
                                 "explanation": "The reference judgement here is the AI's, not the employer's key."}})
    return out


def _tech_questions(claims: list[int]) -> list[dict]:
    starter_py = "def longest_rise(balances: list[int]) -> int:\n    # return the length of the longest run of strictly rising balances\n    pass\n"
    starter_java = "class Solution {\n    int longestRise(int[] balances) {\n        // the length of the longest run of strictly rising balances\n        return 0;\n    }\n}\n"
    ref_py = ("def longest_rise(balances: list[int]) -> int:\n    best = run = 1 if balances else 0\n    for prev, cur in zip(balances, balances[1:]):\n"
              "        run = run + 1 if cur > prev else 1\n        best = max(best, run)\n    return best\n")
    ref_java = ("class Solution {\n    int longestRise(int[] b) {\n        if (b.length == 0) return 0;\n        int best = 1, run = 1;\n"
                "        for (int i = 1; i < b.length; i++) {\n            run = b[i] > b[i - 1] ? run + 1 : 1;\n            best = Math.max(best, run);\n        }\n        return best;\n    }\n}\n")
    return [
        {"qtype": "single_choice", "title": "Filtering groups", "prompt": "Which clause keeps only the groups whose total is above 1,000?", "difficulty": "easy", "minutes": 1,
         "competencies": ["sql aggregation"], "component": "sql-tasks", "provenance": "original",
         "payload": {"options": _opts("WHERE", "HAVING", "GROUP BY", "ORDER BY")},
         "solution": {"correct": "b", "why": [{"id": "a", "text": "WHERE filters rows before they are grouped."}, {"id": "b", "text": "HAVING filters after aggregation."}],
                      "explanation": "Aggregates exist only after GROUP BY, so the condition on them goes in HAVING."}},
        {"qtype": "single_choice", "title": "ROW_NUMBER", "prompt": f"What does `ROW_NUMBER() OVER (PARTITION BY customer_id ORDER BY order_date DESC) = 1` keep? {{{{claim:{claims[5]}}}}}",
         "difficulty": "medium", "minutes": 2, "competencies": ["window functions"], "component": "sql-tasks", "provenance": "original_reported_topic",
         "provenance_note": "Original practice, based on the reported topic: window functions.",
         "payload": {"options": _opts("The first order of each customer", "The latest order of each customer", "Every order of the latest customer", "One random order per customer")},
         "solution": {"correct": "b", "why": [{"id": "b", "text": "Descending order puts the newest first in each partition."}], "explanation": "Row 1 of each partition, newest first."}},
        {"qtype": "multiple_choice", "title": "Measures of spread", "prompt": "Which of these describe how spread out a set of values is?", "difficulty": "easy", "minutes": 1,
         "competencies": ["statistics"], "component": "data-questions", "provenance": "original",
         "payload": {"options": _opts("Standard deviation", "Interquartile range", "Median", "Variance"), "min": 1},
         "solution": {"correct": ["a", "b", "d"], "why": [{"id": "c", "text": "The median is a measure of the centre."}], "explanation": "Spread: standard deviation, IQR, variance."}},
        {"qtype": "coding", "title": "Longest rise", "prompt": "Given a customer's daily balances, return the length of the longest run of strictly rising balances.",
         "difficulty": "medium", "minutes": 15, "competencies": ["arrays", "loops"], "component": "sql-tasks", "provenance": "original",
         "payload": {"languages": ["python", "java"], "starter": [{"language": "python", "code": starter_py}, {"language": "java", "code": starter_java}],
                     "input": "A list of integers (may be empty).", "output": "An integer.",
                     "examples": [{"input": "[3, 4, 5, 2, 3]", "output": "3", "explanation": "3, 4, 5 rise three days in a row."},
                                  {"input": "[5, 5, 5]", "output": "1", "explanation": "Equal is not rising."}],
                     "constraints": ["0 <= n <= 100000", "-10^9 <= balance <= 10^9"]},
         "solution": {"approach": "One pass: count the current run, reset it when the balance does not rise, keep the best.",
                      "code": [{"language": "python", "code": ref_py}, {"language": "java", "code": ref_java}], "complexity": {"time": "O(n)", "space": "O(1)"},
                      "tests": [{"input": "[]", "output": "0"}, {"input": "[1]", "output": "1"}, {"input": "[1, 2, 1, 2, 3, 4]", "output": "4"}],
                      "points": ["handles the empty list", "strictly rising: equal resets the run", "a single pass"]}},
        {"qtype": "sql", "title": "Deposits by branch", "prompt": f"For each branch, the total of the deposits (positive amounts) in March 2026, highest first. {{{{claim:{claims[4]}}}}}",
         "difficulty": "medium", "minutes": 10, "competencies": ["sql joins", "sql aggregation"], "component": "sql-tasks", "provenance": "original_reported_topic",
         "provenance_note": "Original practice, based on the reported topic: SQL tasks on a sample database.",
         "payload": {"dialect": "Standard SQL", "expected_columns": ["branch", "total"],
                     "tables": [{"name": "accounts", "columns": [{"name": "account_id", "type": "INTEGER"}, {"name": "branch", "type": "TEXT"}],
                                 "rows": [[1, "Harbourside"], [2, "Old Town"], [3, "Harbourside"]]},
                                {"name": "transactions", "columns": [{"name": "txn_id", "type": "INTEGER"}, {"name": "account_id", "type": "INTEGER"},
                                                                     {"name": "amount", "type": "DECIMAL"}, {"name": "txn_date", "type": "DATE"}],
                                 "rows": [[10, 1, 500, "2026-03-02"], [11, 1, -120, "2026-03-05"], [12, 2, 300, "2026-03-09"], [13, 3, 250, "2026-03-15"],
                                          [14, 2, 80, "2026-04-01"]]}]},
         "solution": {"query": "SELECT a.branch, SUM(t.amount) AS total\nFROM transactions t\nJOIN accounts a ON a.account_id = t.account_id\n"
                               "WHERE t.amount > 0 AND t.txn_date >= DATE '2026-03-01' AND t.txn_date < DATE '2026-04-01'\nGROUP BY a.branch\nORDER BY total DESC;",
                      "result": {"columns": ["branch", "total"], "rows": [["Harbourside", "750"], ["Old Town", "300"]]},
                      "explanation": "Join to get the branch, keep March's positive amounts, group by branch.",
                      "points": ["joins on account_id", "a half-open date range", "filters amount > 0 before summing"]}},
        {"qtype": "behavioral", "title": "An error in someone's data", "prompt": "Tell us about a time you found an error in data that other people relied on.",
         "difficulty": "medium", "minutes": 5, "competencies": ["ownership", "communication"], "component": "", "provenance": "original_posting",
         "provenance_note": "Original practice, based on the posting's 'attention to detail'.", "payload": {"star": True, "context": "Answer in about two minutes."},
         "solution": {"points": ["what the error was and how you noticed", "what you did yourself", "who you told and how", "what changed afterwards"],
                      "outline": "Situation in one sentence; the check that found it; the fix and who you told; a result you can stand behind.",
                      "follow_ups": ["How did you make sure it did not happen again?"], "pitfalls": ["blaming the colleague", "no result"]}},
    ]


def seed_prep_typed(s, now: datetime, oa, claims: list[int]) -> None:  # noqa: ANN001
    """The researched online assessment, as the workspace shows it: the summary of what is known (components, one
    conflict, what is unknown), a module, two question sets, a checklist, a finished practice and a mock still going, and
    a plan whose tasks lead to them. ``claims``: the session's claim ids in the order seed_prep adds them."""
    from autoapply.models import PrepAttempt, PrepPractice
    from autoapply.prep import content as C

    at = lambda minutes: (now - timedelta(minutes=minutes)).isoformat(timespec="seconds")  # noqa: E731
    fmt, sql_run, three, two, sjt, game = claims[0], claims[4], claims[2], claims[3], claims[7], claims[8]
    oa.assessment = {"made_at": at(120), "from_claims": list(claims),
                     "overview": [{"field": "format", "label": "Format", "value": "Online, in sections; a pause is possible between sections only", "status": "confirmed", "claim_ids": [fmt]},
                                  {"field": "duration", "label": "Duration", "value": "About 75 minutes", "status": "confirmed", "claim_ids": [fmt]},
                                  {"field": "platform", "label": "Platform", "value": "The assessment platform; queries run against a sample database", "status": "confirmed",
                                   "claim_ids": [claims[1], sql_run]},
                                  {"field": "count", "label": "SQL tasks", "value": "Three SQL tasks - or two, with ten multiple-choice questions", "status": "conflict",
                                   "claim_ids": [three, two]},
                                  {"field": "structure", "label": "Order", "value": "A pattern game first, then scenarios, then the SQL tasks", "status": "reported", "claim_ids": [game, sjt]},
                                  {"field": "scoring", "label": "Scoring", "value": "Not known", "status": "unknown", "claim_ids": []}],
                     "components": [{"key": "pattern-game", "name": "Pattern game", "summary": "A short game of spotting rules in shapes and sequences.", "format": "Game-based, timed",
                                     "minutes": 10, "areas": ["pattern recognition", "speed"], "status": "reported", "claim_ids": [game]},
                                    {"key": "work-scenarios", "name": "Work scenarios", "summary": "Workplace situations: the most and the least effective response.",
                                     "format": "Situational judgement", "minutes": 20, "areas": ["judgement", "communication"], "status": "reported", "claim_ids": [sjt]},
                                    {"key": "sql-tasks", "name": "SQL tasks", "summary": "Queries written and run against a sample database.", "format": "Coding (SQL)",
                                     "minutes": 40, "areas": ["joins", "aggregation", "window functions"], "status": "conflict", "claim_ids": [three, two, sql_run]},
                                    {"key": "data-questions", "name": "Data questions", "summary": "Multiple-choice questions on statistics and data handling.",
                                     "format": "Multiple choice", "minutes": None, "areas": ["statistics"], "status": "reported", "claim_ids": [two]}],
                     "unknown": ["How many attempts are allowed", "Whether the webcam is on during the assessment", "How the pattern game is scored"]}
    sjt_set, sjt_rows = _demo_set(s, oa, "Work scenarios: most and least effective", _sjt_questions("work-scenarios", sjt), claims,
                                  intro=f"Eight original scenarios in the style reported for this assessment {{{{claim:{sjt}}}}}. The reference judgement is the AI's, not the employer's key.",
                                  config={"minutes": 16, "allow_back": True}, summary="Practise choosing the most and the least effective response.", minutes=16,
                                  component="work-scenarios", objectives=["Explain why one response works better than another"])
    tech_set, tech_rows = _demo_set(s, oa, "SQL and data: a mixed set", _tech_questions(claims), claims, intro="Two quick checks, a statistics question, a coding task, an SQL task and one behavioural question.",
                                    config={"minutes": 30, "allow_back": True}, summary="A mock of the technical part.", minutes=30, component="sql-tasks")
    sql_key = next(r.key for r in tech_rows if r.qtype == "sql")
    module = _demo_piece(s, oa, "knowledge_module", "Window functions for the SQL tasks", {
        "prerequisites": ["SELECT, WHERE, GROUP BY"], "set_ids": [tech_set.id], "sections": [
            {"id": "s1", "title": "What the SQL part looks like", "blocks": [
                {"id": "s1a", "type": "context_ref", "what": "due"},
                {"id": "s1b", "type": "markdown", "text": f"You write queries against a sample database and can run them as often as you like before you submit {{{{claim:{sql_run}}}}}. "
                                                         f"Reports differ on how many tasks there are {{{{claim:{three}}}}} {{{{claim:{two}}}}}."},
                {"id": "s1c", "type": "context_ref", "what": "component", "component": "sql-tasks"},
                {"id": "s1d", "type": "table", "caption": "What each report says", "columns": ["Source", "SQL tasks", "Other questions"],
                 "rows": [["A candidate's forum post", "3", "-"], ["A candidate's blog", "2", "10 multiple choice"]]},
                {"id": "s1e", "type": "takeaway", "text": "Prepare for three tasks; if there are two, you have time left for checking."}]},
            {"id": "s2", "title": "Window functions in one page", "blocks": [
                {"id": "s2a", "type": "definition", "term": "Window function", "text": "A function computed over a set of rows related to the current row, without collapsing them into one."},
                {"id": "s2b", "type": "code", "language": "sql", "caption": "The latest order of each customer",
                 "code": "SELECT *\nFROM (\n  SELECT o.*, ROW_NUMBER() OVER (PARTITION BY customer_id ORDER BY order_date DESC) AS rn\n  FROM orders o\n) x\nWHERE rn = 1;"},
                {"id": "s2c", "type": "example", "title": "Ranking branches", "problem": "Rank branches by deposits within each region.",
                 "steps": ["Sum deposits per branch", "RANK() OVER (PARTITION BY region ORDER BY total DESC)", "Ties share a rank"], "result": "One row per branch with its rank in its region."},
                {"id": "s2d", "type": "pitfalls", "items": ["Filtering on a window function in WHERE: use a subquery", "ROW_NUMBER vs RANK on ties", "Forgetting PARTITION BY"]}]},
            {"id": "s3", "title": "Reading a task before writing a query", "blocks": [
                {"id": "s3a", "type": "steps", "items": [{"title": "Name the output", "text": "Which columns, one row per what?"},
                                                         {"title": "Find the tables", "text": "Which tables hold them, and how are they joined?"},
                                                         {"title": "Write and run small", "text": "Run the join first, then add the filter and the grouping."}]},
                {"id": "s3b", "type": "question_ref", "key": sql_key},
                {"id": "s3c", "type": "resource", "title": "SQL tasks - candidate guide", "url": "https://support.assess.example/candidates/sql-tasks", "note": "The platform's own page."}]},
            {"id": "s4", "title": "Check yourself", "blocks": [
                {"id": "s4a", "type": "markdown", "text": "Try the mixed set below in learning mode, then once as a timed mock."},
                {"id": "s4b", "type": "set_ref", "set_id": tech_set.id},
                {"id": "s4c", "type": "takeaway", "text": "Most candidates ran short of time in the last section: keep ten minutes for it."}]}]},
        claims, summary="Enough window functions for the SQL tasks, with what is known about them.", minutes=25, component="sql-tasks",
        objectives=["Write ROW_NUMBER and RANK queries", "Read a task before writing the query"])
    tech_set.content = {**tech_set.content, "module_ids": [module.id]}
    checklist = _demo_piece(s, oa, "checklist", "Before the assessment", {"items": [
        {"id": "power", "text": "Laptop charged and on mains power", "required": True, "group": "The day before"},
        {"id": "room", "text": "A quiet room for 90 minutes", "required": True, "group": "The day before"},
        {"id": "check", "text": "Run the platform's system check", "required": True, "claim_ids": [claims[1]], "group": "The day before"},
        {"id": "pause", "text": "Plan the pause between sections", "required": False, "claim_ids": [fmt], "group": "On the day"},
        {"id": "paper", "text": "Scratch paper and a pen", "required": False, "group": "On the day"}]}, claims, summary="What to have ready.", minutes=5)
    oa.progress = {"study": {str(module.id): {"sections": ["s1", "s2"], "done": False, "at": at(90)}},
                   "checklists": {str(checklist.id): {"checked": ["power", "paper"], "extra": [{"id": "xwater", "text": "A glass of water"}], "done": False,
                                                      "history": []}}}
    # a finished learning practice of the scenarios: every one answered, two wrong
    started = now - timedelta(minutes=180)
    lp = PrepPractice(session_id=oa.id, set_id=sjt_set.id, mode="learning", question_ids=[r.id for r in sjt_rows], state="finished", position=7, drafts={}, flags=[],
                      started_at=started, finished_at=started + timedelta(minutes=19))
    s.add(lp)
    s.flush()
    points, wrong = 0, []
    for n, r in enumerate(sjt_rows):
        resp = {"most": r.solution["most"], "least": r.solution["least"]} if n not in (2, 5) else {"most": r.solution["most"], "least": "c" if r.solution["least"] != "c" else "b"}
        sc = C.score("sjt", r.payload, r.solution, resp)
        points += sc["points"]
        if not sc["correct"]:
            wrong.append(r.id)
        s.add(PrepAttempt(session_id=oa.id, artifact_id=sjt_set.id, kind="question", question_id=r.id, practice_id=lp.id, question=r.title, response=resp, answer="", score=sc,
                          mode="text", started_at=started, submitted_at=started + timedelta(minutes=2 * n + 2), evaluations=[]))
    lp.result = {"answered": 8, "total": 8, "points": points, "max_points": 16, "scored": 8, "seconds": 19 * 60, "wrong": wrong, "weak": ["judgement", "communication"]}
    # a mock of the mixed set still going: one answer given (its score not shown yet), a draft of the coding task, one flagged
    mstart = now - timedelta(minutes=8)
    mock = PrepPractice(session_id=oa.id, set_id=tech_set.id, mode="mock", question_ids=[r.id for r in tech_rows], state="active", position=3, flags=[tech_rows[1].id],
                        drafts={str(tech_rows[3].id): {"language": "python", "code": "def longest_rise(balances):\n    best = 0\n"}},
                        seconds_allowed=30 * 60, started_at=mstart, deadline_at=mstart + timedelta(minutes=30))
    s.add(mock)
    s.flush()
    first = tech_rows[0]
    s.add(PrepAttempt(session_id=oa.id, artifact_id=tech_set.id, kind="question", question_id=first.id, practice_id=mock.id, question=first.title, response={"choice": "b"},
                      answer="", score=C.score("single_choice", first.payload, first.solution, {"choice": "b"}), mode="timed", seconds_allowed=30 * 60, seconds_used=50,
                      started_at=mstart, submitted_at=mstart + timedelta(minutes=1), evaluations=[]))
    act = lambda kind, art=None: {"type": kind, "artifact_id": art}  # noqa: E731
    oa.plan = [{"id": "p1", "title": "Read what is known about the assessment", "summary": "The summary, the conflict on the SQL tasks and what nobody says.",
                "why": "Two candidates' reports disagree.", "minutes": 10, "artifact_id": None, "done": True, "done_when": "You can say the parts in order.",
                "basis": "employer_ask", "locked": False, "activity": act("intel")},
               {"id": "p2", "title": "Study window functions", "summary": "Two sections of four read.", "why": "Window functions are supported on the platform.", "minutes": 25,
                "artifact_id": module.id, "done": False, "done_when": "Every section marked done.", "basis": "unverified_topic", "locked": False, "activity": act("study", module.id)},
               {"id": "p3", "title": "Practise the work scenarios", "summary": "", "why": "A scenarios section is reported.", "minutes": 20, "artifact_id": sjt_set.id, "done": True,
                "done_when": "A practice with every scenario answered.", "basis": "unverified_topic", "locked": False, "activity": act("practice", sjt_set.id)},
               {"id": "p4", "title": "Take the technical mock", "summary": "Timed, 30 minutes.", "why": "Most candidates ran short of time.", "minutes": 30, "artifact_id": tech_set.id,
                "done": False, "done_when": "A mock finished.", "basis": "employer_ask", "locked": True, "activity": act("mock", tech_set.id)},
               {"id": "p5", "title": "Get ready the day before", "summary": "", "why": "The platform asks for a system check.", "minutes": 5, "artifact_id": checklist.id,
                "done": False, "done_when": "Every required item ticked.", "basis": "final_check", "locked": False, "activity": act("checklist", checklist.id)}]


def seed_prep_guide(s, va) -> None:  # noqa: ANN001
    """The recorded video assessment (a business role, nothing technical): an interview guide and a set of timed video
    questions beside its older Markdown pieces."""
    video = [{"qtype": "video", "title": t, "prompt": p, "difficulty": "medium", "minutes": 3, "competencies": c, "component": "", "provenance": "original_posting",
              "provenance_note": "Original practice, based on the posting.", "payload": {"prep_seconds": 30, "answer_seconds": 120},
              "solution": {"points": pts, "outline": "Situation, your action, a result, a close.", "follow_ups": [], "pitfalls": ["reading a script", "no result"]}}
             for t, p, c, pts in (("Why operations", "Why do you want to work in operations analysis at Aurora Robotics?", ["motivation"], ["two reasons from the posting", "one from your own work"]),
                                  ("A process you improved", "Tell us about a time you improved a process using data.", ["ownership"], ["the problem in one sentence", "what you did", "a figure"]),
                                  ("Pressure", "Describe a week when several deadlines met. What did you do?", ["prioritisation"], ["how you chose", "who you told", "what you learned"]))]
    vset, _ = _demo_set(s, va, "Video questions, timed", video, [], intro="Thirty seconds to prepare, two minutes to answer - as the invitation says.",
                        config={"minutes": None, "allow_back": False}, summary="Three questions with the real timing.", minutes=10)
    _demo_piece(s, va, "interview_guide", "The recorded video assessment", {
        "format": [{"label": "Format", "value": "Recorded video, one take per question", "status": "confirmed", "claim_ids": []},
                   {"label": "Timing", "value": "30 seconds to prepare, 2 minutes to answer", "status": "confirmed", "claim_ids": []},
                   {"label": "Number of questions", "value": "Not known", "status": "unknown", "claim_ids": []}],
        "set_ids": [vset.id], "sections": [
            {"id": "g1", "title": "When it is due", "blocks": [{"id": "g1a", "type": "context_ref", "what": "due"},
                                                               {"id": "g1b", "type": "markdown", "text": "Record when you are rested: the link stays open until the deadline."}]},
            {"id": "g2", "title": "Using the 30 seconds", "blocks": [
                {"id": "g2a", "type": "steps", "items": [{"title": "Pick the story", "text": "One example, not two."}, {"title": "Three words", "text": "Situation, action, result."},
                                                         {"title": "Look at the lens", "text": "Start when the timer starts."}]},
                {"id": "g2b", "type": "table", "caption": "Two minutes, roughly", "columns": ["Part", "Seconds"], "rows": [["Situation", "15"], ["Action", "60"], ["Result", "30"], ["Close", "15"]]}]},
            {"id": "g3", "title": "On camera", "blocks": [{"id": "g3a", "type": "checklist", "items": ["Camera at eye level", "Light in front of you", "Notifications off"]},
                                                          {"id": "g3b", "type": "pitfalls", "items": ["Reading from the screen", "Ending without a result"]},
                                                          {"id": "g3c", "type": "set_ref", "set_id": vset.id}]}]},
        [], summary="How this round works and how to practise it.", minutes=10, objectives=["Answer in two minutes with a result"])


SERVE = """
import os, sys
sys.path.insert(0, r'{backend}')
import uvicorn
from autoapply import access
access.enforced = lambda: False      # the demo copy holds made-up data and is opened by the screenshot script
from autoapply import db, net, persona
db.init_db(); net.apply()
uvicorn.run('autoapply.api.main:app', host='127.0.0.1', port={port}, log_level='warning', lifespan='off')
"""


def start(lang: str, port: int) -> tuple[subprocess.Popen, Path]:
    home = Path(tempfile.mkdtemp(prefix="autoapply-demo-"))
    (home / "data").mkdir()
    (home / "knowledge").mkdir()
    env = {**os.environ, "AUTOAPPLY_DATA": str(home / "data"), "AUTOAPPLY_KNOWLEDGE": str(home / "knowledge"), "AUTOAPPLY_KEYRING_SERVICE": "autoapply-demo", "PYTHONIOENCODING": "utf-8"}
    subprocess.run([sys.executable, __file__, "--seed", lang], env=env, check=True)
    p = subprocess.Popen([sys.executable, "-c", SERVE.format(backend=str(ROOT / "backend"), port=port)], env=env)
    import urllib.request

    for _ in range(60):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/overview", timeout=2)  # noqa: S310
            return p, home
        except OSError:
            time.sleep(0.5)
    p.kill()
    raise RuntimeError("the demo server did not start")


def seed_history(s, now: datetime, lang: str = "zh") -> None:  # noqa: ANN001
    """What the analysis page shows: four months of earlier applications, five weeks of the program's tasks, and the
    model requests those tasks made. Made up like everything else here, and drawn from a fixed seed so that two demo
    copies look the same. Costs are computed from the built-in price list, exactly as for real requests."""
    import random

    from autoapply import metering
    from autoapply.models import Application, ApplicationEvent, Job, LLMRequest, MailEvent, Task

    rnd = random.Random(7)
    firms = ["Alder", "Birchwood", "Cedar Point", "Dunmore", "Eastgate", "Fairhaven", "Glenrock", "Highfield", "Ironbridge", "Juniper", "Kingsley", "Larkspur"]
    kinds = ["Analytics", "Logistics", "Health", "Energy", "Retail", "Software"]
    # (a posting's field is a key of the fixed list - directions.py - and the page names it in its language)
    roles = [("Data Analyst", "data.analytics"), ("Business Analyst", "product.analysis"), ("Operations Analyst", "business.operations"), ("Reporting Analyst", "data.analytics"),
             ("BI Developer", "data.analytics")]
    n = 0
    for month_back, count in ((4, 6), (3, 11), (2, 16), (1, 13)):
        for _ in range(count):
            n += 1
            firm, (title, direction) = f"{firms[n % len(firms)]} {kinds[(n * 5) % len(kinds)]}", roles[n % len(roles)]
            score = rnd.choice([6.0, 6.5, 7.0, 7.5, 7.5, 8.0, 8.0, 8.5, 9.0, 9.5])
            sent = now - timedelta(days=month_back * 30 - rnd.randint(0, 27), hours=rnd.randint(0, 9))
            roll = rnd.random() + (score - 7.5) * 0.06          # better-scored postings answer a little more often
            status = "interview" if roll > 0.97 else "assessment" if roll > 0.93 else "rejected" if roll > 0.62 else "confirmed" if roll > 0.36 else "submitted"
            j = Job(source="greenhouse" if n % 3 else "lever", source_id=f"demo-old{n}", company=firm, title=title, direction=direction, location="Vancouver, BC", score=score,
                    apply_url=f"https://careers.{firm.split()[0].lower()}.example/jobs/{n}", channel="employer site", ats="greenhouse" if n % 3 else "lever", status="applied", online=0,
                    jd_text="x" * 300, first_seen=sent - timedelta(days=rnd.randint(1, 9)), archived_at=now - timedelta(days=5))
            s.add(j)
            s.flush()
            a = Application(job_id=j.id, status=status, channel="employer site", submitted_at=sent, created_at=sent - timedelta(hours=2),
                            evidence={"text": "Thank you for applying. We have received your application.", "url": j.apply_url or ""})      # (what the agent kept of the confirmation page)
            s.add(a)
            s.flush()
            if status != "submitted":
                s.add(MailEvent(message_id=f"demo-old-c{n}", sender="careers@employer.example", subject="Application received", received_at=sent + timedelta(minutes=3), category="confirmation", application_id=a.id))
            if status in ("rejected", "interview", "assessment"):
                went_far = status != "rejected" or rnd.random() < 0.15       # some rejections came after an interview
                if went_far:
                    s.add(MailEvent(message_id=f"demo-old-i{n}", sender="careers@employer.example", subject="Next step", received_at=sent + timedelta(days=rnd.randint(4, 12)),
                                    category="interview" if status != "assessment" else "assessment", application_id=a.id))
                    s.add(ApplicationEvent(application_id=a.id, at=sent + timedelta(days=6), old="confirmed", new="interview" if status != "assessment" else "assessment"))
                if status == "rejected":
                    s.add(MailEvent(message_id=f"demo-old-r{n}", sender="careers@employer.example", subject="Update on your application", received_at=sent + timedelta(days=rnd.randint(9, 30)),
                                    category="rejection", application_id=a.id))

    for k, (firm, title, score, days_ago, gone) in enumerate([("Marlow Analytics", "Junior Data Analyst", 9.0, 12, "deadline"), ("Northgate Health", "Reporting Analyst", 8.5, 20, "offline"),
                                                              ("Orchard Logistics", "Operations Analyst", 8.0, 31, "deadline"), ("Peregrine Software", "BI Analyst", 7.5, 44, "offline")]):
        s.add(Job(source="greenhouse", source_id=f"demo-missed{k}", company=firm, title=title, direction=roles[0][1], location="Vancouver, BC", score=score, status="scored",
                  apply_url=f"https://careers.{firm.split()[0].lower()}.example/jobs/{k}", channel="employer site", ats="greenhouse", online=0 if gone == "offline" else 1,
                  deadline=(now - timedelta(days=days_ago - 9)).strftime("%Y-%m-%d 23:59"), jd_text="x" * 300, first_seen=now - timedelta(days=days_ago)))

    # --- the program's tasks of the last five weeks, and their model requests --------------------------------------------
    OPUS, HAIKU, SONNET = "claude-opus-5-5", "claude-haiku-5-5", "claude-sonnet-5-5"
    job_ids = [j.id for j in s.query(Job).order_by(Job.id)]

    def request(task: Task, at: datetime, feature: str, model: str, kind: str, tokens: tuple[int, int, int, int], *, turns: int = 1, ok: bool = True, backup: bool = False, call: str = "") -> None:
        provider = "anthropic" if backup else "claude_subscription"
        tk = metering.Tokens(*tokens) if ok else metering.Tokens(detail="none")
        price = metering.price_for(provider, model)
        cost = metering.cost_micros(tk, price, turns=turns)
        s.add(LLMRequest(request_id=f"demo-{task.id}-{feature}-{rnd.random()}", call_id=call or f"demo-{task.id}-{feature}-{rnd.random()}", attempt=1 if backup else 0, started_at=at,
                         latency_ms=int(900 * turns * rnd.uniform(0.7, 1.6)), provider=provider, model=model, billing="metered" if backup else "subscription", kind=kind, feature=feature,
                         task_id=task.id, workflow=task.kind, ref=task.ref, status="ok" if ok else "rate_limited", error="" if ok else "usage limit reached", turns=turns,
                         input_tokens=tk.input, cache_read_tokens=tk.cache_read, cache_write_tokens=tk.cache_write, output_tokens=tk.output, detail=tk.detail,
                         cost_micros=cost, cost_source="list_price" if cost is not None else "", pricing_version=price["version"] if price and cost is not None else "", source="live"))

    def task(kind: str, ref: str, at: datetime, status: str, minutes: float, *, result: dict | None = None, error: str = "", stages: list[str] | None = None) -> Task:
        t_ = Task(kind=kind, ref=ref, status=status, result=result or {}, error=error, attempts=1, created_at=at, started_at=at, finished_at=at + timedelta(minutes=minutes),
                  stages=[{"stage": x, "at": at.isoformat()} for x in (stages or [])])
        s.add(t_)
        s.flush()
        return t_

    for day in range(34, -1, -1):
        base = now - timedelta(days=day, hours=rnd.randint(1, 6))
        busy = 0.55 + 0.45 * (1 - day / 34)                                   # the program is used a little more as the weeks go by
        if day % 2 == 0:                                                        # scan and score
            task("discover", "schedule", base, "done", rnd.uniform(1, 3), result={"total": {"seen": 40, "new": rnd.randint(2, 9)}})
            n_scored = rnd.randint(3, 12)
            t_ = task("score", "unscored", base + timedelta(minutes=4), "done", n_scored * 0.3, result={"scored": n_scored})
            for i in range(n_scored):
                request(t_, base + timedelta(minutes=4, seconds=18 * i), "scoring", OPUS, "json", (rnd.randint(300, 700), rnd.randint(5200, 6400), rnd.randint(0, 400), rnd.randint(350, 620)))
        new_mail = rnd.randint(0, 4)
        t_ = task("mail", "schedule", base + timedelta(hours=2), "done", 0.6, result={"new_mail": new_mail})
        for i in range(new_mail):
            request(t_, t_.started_at + timedelta(seconds=9 * i), "mail_triage", HAIKU, "json", (rnd.randint(900, 2200), 0, 0, rnd.randint(120, 260)))
        for _ in range(rnd.choice([0, 1, 1, 2]) if rnd.random() < busy else 0):           # applications worked by the agent
            jid = rnd.choice(job_ids)
            at = base + timedelta(hours=rnd.uniform(2.5, 7))
            roll = rnd.random()
            if roll < 0.07:
                err = rnd.choice(["网站暂时打不开：ERR_CONNECTION_TIMED_OUT；30 分钟后自动重试", "Claude subscription usage limit reached: resets 3pm"])
                t_ = task("apply", f"job:{jid}", at, "failed", rnd.uniform(0.5, 2), error=err)
                if "usage" in err:
                    request(t_, at, "apply", OPUS, "agent", (0, 0, 0, 0), ok=False)
                continue
            status = "submitted" if roll < 0.62 else "ready" if roll < 0.76 else "needs_input" if roll < 0.88 else "goes_on" if roll < 0.95 else "cannot"
            turns = rnd.randint(45, 140) if status != "goes_on" else 400
            minutes = min(44.0, turns * rnd.uniform(0.09, 0.14))
            t_ = task("apply", f"job:{jid}", at, "done", minutes, result={"status": status, "steps": turns, "seconds": minutes * 60})
            if rnd.random() < 0.35:
                request(t_, at, "cover_letter", OPUS, "json", (rnd.randint(2500, 4000), rnd.randint(3000, 5000), 0, rnd.randint(900, 1400)))
            if rnd.random() < 0.3:
                request(t_, at + timedelta(seconds=40), "tailor_resume", OPUS, "json", (rnd.randint(2800, 4200), rnd.randint(3000, 5000), 0, rnd.randint(1200, 2100)))
            call = f"demo-apply-{t_.id}"
            if rnd.random() < 0.06:                                             # the subscription ran out: the run goes on with the backup
                request(t_, at + timedelta(minutes=1), "apply", OPUS, "agent", (0, 0, 0, 0), ok=False, call=call)
                request(t_, at + timedelta(minutes=1, seconds=20), "apply", SONNET, "agent", (turns * 700, turns * 16000, turns * 900, turns * 260), turns=turns, backup=True, call=call)
            else:
                request(t_, at + timedelta(minutes=1), "apply", OPUS, "agent", (turns * 600, turns * 19000, turns * 700, turns * 240), turns=turns, call=call)


def shots(out: Path, lang: str, port: int = 8021, only: str = "") -> None:
    from PIL import Image
    from playwright.sync_api import sync_playwright

    out.mkdir(parents=True, exist_ok=True)
    p, _home = start(lang, port)
    base = f"http://127.0.0.1:{port}"
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            ctx = b.new_context(viewport={"width": 1360, "height": 860}, device_scale_factor=2, color_scheme="light", locale="zh-CN" if lang == "zh" else "en-US")
            ctx.add_init_script(f"try {{ localStorage.setItem('lang', '{lang}'); localStorage.setItem('theme', 'light') }} catch (e) {{}}")
            page = ctx.new_page()

            def snap(name: str, path: str, *, element: str = "", before=None, full: bool = False) -> None:  # noqa: ANN001
                if only and name != only:
                    return
                page.goto(base + path, wait_until="networkidle")
                page.wait_for_timeout(1500)       # the English dictionary is applied after the page has drawn
                if before:
                    before()
                    page.wait_for_timeout(900)
                png = out / f"_{name}.png"
                if element:
                    page.locator(element).first.screenshot(path=str(png))
                else:
                    page.screenshot(path=str(png), full_page=full)
                Image.open(png).convert("RGB").save(out / f"{name}-{lang}.webp", "WEBP", quality=88, method=6)
                png.unlink()
                print(out / f"{name}-{lang}.webp")

            did = page.request.get(base + "/api/drafts").json()[0]["id"]
            snap("overview", "/home")
            snap("jobs", "/jobs?group=started")      # (the postings an application was begun for: each leads to it)
            page.set_viewport_size({"width": 1360, "height": 1180})
            snap("draft", f"/drafts/{did}")      # (the application's page, at its record)
            snap("todos", "/todos")
            page.set_viewport_size({"width": 1360, "height": 860})

            def to_ai() -> None:
                page.add_style_tag(content=".pr-nav { visibility: hidden }")    # the side list is sticky and would cover the corner of the card

            snap("failover", "/settings/accounts/ai", element=".pr > .card:last-child", before=to_ai)
            page.set_viewport_size({"width": 1360, "height": 1040})
            snap("analytics", "/analytics?view=ai")
            b.close()
    finally:
        p.kill()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", metavar="LANG")
    ap.add_argument("--serve", type=int, metavar="PORT")
    ap.add_argument("--shots", metavar="DIR")
    ap.add_argument("--lang", default="zh", choices=["zh", "en"])
    ap.add_argument("--only", default="", metavar="NAME", help="with --shots: take only this screenshot (overview, jobs, draft, todos, failover, analytics)")
    a = ap.parse_args()
    if a.seed:
        seed(a.seed)
    elif a.shots:
        shots(Path(a.shots), a.lang, only=a.only)
    elif a.serve:
        p, home = start(a.lang, a.serve)
        print(f"demo at http://127.0.0.1:{a.serve}  (data in {home}; Ctrl+C stops it)")
        try:
            p.wait()
        except KeyboardInterrupt:
            p.kill()
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
