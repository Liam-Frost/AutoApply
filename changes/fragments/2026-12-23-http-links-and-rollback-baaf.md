---
id: 2026-12-23-http-links-and-rollback-baaf
type: fixed
scope: postings
summary:
  en: "Careers pages that write posting links as http are read; an update that is rolled back keeps its scan tasks"
  zh: "岗位链接写成 http 的招聘页能读到岗位；升级回退后原有的扫描任务仍可执行"
  fr: "Les pages carrières avec des liens http sont lues ; une mise à jour annulée garde ses tâches d'analyse"
---

Nothing read from an employer unfollowed after the upgrade is brought back by the delayed migration.
