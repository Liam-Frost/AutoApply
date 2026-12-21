---
id: 2026-12-21-follow-up-runs-keep-limits-9a32
type: fixed
scope: agent
summary:
  en: "A run that goes on by itself keeps its limits; unticked attachments, refused passwords and a slow window no longer block"
  zh: "自动跟进的运行不再重置上限；未勾选的附件、被网站拒绝的密码、窗口放置超时不再导致误判或失败"
  fr: "Une reprise automatique garde ses limites ; pièces non cochées, mots de passe refusés et fenêtre lente ne bloquent plus"
---

After you pressed apply or continue, every follow-up the program queued by itself counted as you asking again: the budget was given anew and the count of 'the same place again' was cleared, so an application the agent could not finish went on without end. Only your own press does that now. An attachment row whose box is not ticked is no longer read back as attached, and a row that only holds an empty, hidden error placeholder can be verified. A password the site refused during registration can be made again in the same run. On Windows, a browser window that is not found in time to be put behind is restored in place instead of failing the run.
