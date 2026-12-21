---
id: 2026-12-21-followed-sites-read-again-1fb2
type: fixed
scope: postings
summary:
  en: "Followed sites with an http address, a www redirect or rewritten posting addresses are read again"
  zh: "以 http 保存的雇主地址、会跳到 www 的订阅源、会改写岗位地址的网站，现在都能正常读取"
  fr: "Les sites suivis en http, avec redirection www ou adresses d’offres réécrites sont de nouveau lus"
---

An employer kept with an http:// address was an error at every scan; it is read over HTTPS. A feed that redirects between its address with and without www is followed. A posting whose page opens at a rewritten address (the title added after the number, a language before the path) keeps its description and is scored; a posting that sends back to the list still does not take the list's text.
