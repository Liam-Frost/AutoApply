---
id: 2026-12-21-upgrade-unfinished-states-f710
type: fixed
scope: updates
summary:
  en: "Upgrading from 2.2.0 starts with a task cut off or an outcome not known; such backups restore"
  zh: "从 2.2.0 升级时，有被中断的任务或“结果待确认”的申请也能正常启动；这类备份也能恢复"
  fr: "La mise à niveau depuis 2.2.0 démarre même avec une tâche interrompue ou un résultat inconnu"
---

The program refused to start on a 2.2.0 library that held a task interrupted at closing, or an application whose outcome was not known. They are taken over: the task is recovered at the start as after any interruption, the outcome stays to be confirmed, and a mail cut off while it was being sent is shown as failed and is not sent again by itself. A backup made while a task was running can be restored. The about page no longer offers going back to a version that cannot use the upgraded library.
