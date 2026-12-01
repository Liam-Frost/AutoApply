---
id: 2026-12-02-tray-health-check-484d
type: fixed
scope: ui
summary:
  en: "A restart no longer falls back to the previous release because a busy server answered slowly"
  zh: "重启时不再因为服务繁忙、回应稍慢而退回上一个版本"
  fr: "Un redémarrage ne revient plus à la version précédente parce qu’un serveur occupé répondait lentement"
---

The tray asked /api/overview with a two-second limit to tell whether a server was up; a busy instance took two to three seconds, so a restart into a new release judged it dead after a minute and started the previous release again - on every restart, the new page for a minute, then the old one. The tray now asks /api/health (no work), allows ten seconds per answer and three minutes for a server to come up; a release from before /api/health is asked for its overview.
