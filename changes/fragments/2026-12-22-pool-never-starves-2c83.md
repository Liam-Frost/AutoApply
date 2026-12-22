---
id: 2026-12-22-pool-never-starves-2c83
type: fixed
scope: server
summary:
  en: "The program no longer stops answering when many pages ask at once"
  zh: "多个页面同时请求时，程序不会再整体无响应"
  fr: "Le programme ne cesse plus de répondre quand plusieurs pages demandent en même temps"
---

Requests that read a setting inside their own database session needed a second connection; with a capped pool they waited for each other until all timed out, and the pages' polling kept it that way. Connections beyond the five kept open are now made as needed.
