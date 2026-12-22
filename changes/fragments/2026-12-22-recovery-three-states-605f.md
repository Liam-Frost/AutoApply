---
id: 2026-12-22-recovery-three-states-605f
type: changed
scope: applications
summary:
  en: "An interrupted application is retried at a time, needs you, or its outcome is unknown - nothing else"
  zh: "被网站打断的申请只有三种状态：定时重试、需要你、结果未知"
  fr: "Une candidature interrompue est réessayée, vous attend, ou son résultat est inconnu"
---

The thirteen recovery phases are three states with a reason. The 'remind me in N minutes' button and its setting are gone; a waiting retry can still be cancelled and a waiting application continued. A recovery is no longer paused because the approval or the sending setting changed since: the run that takes the application up reads them as they are.
