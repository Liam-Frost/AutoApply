---
id: 2026-12-12-retry-rejected-resume-filename-5172
type: fixed
scope: agent
summary:
  en: "Retry long filenames, restore verified approvals, separate review from form questions and diagnose failed submissions"
  zh: "文件名过长时自动重传，分离审核与表单提问，恢复已核实的旧批准并记录脱敏提交诊断"
---

An upload can retry the same attachment bytes with a shorter filename after a site rejects the name. An application task that read an older draft cannot replace a newly approved version with a pending draft.

Final clicks check the target and wait up to two minutes for form or network results. Diagnostics distinguish cross-origin writes, incomplete requests and connection failures without storing payloads.

When verification interrupts an application, the applicant can take over the original page. After a final click the agent only checks the outcome.

Temporary outages and verification interruptions now show the next check and pause controls. A blocked application keeps its browser preference. Uncertain verification handoffs wait for receipt checks. Ordinary automatic forms retain their bounded retries.

On Windows, unattended Chrome sessions start minimized without requesting focus. If the browser cannot be placed in the background, the session stops. An explicit handoff still shows the original window.

On Windows, open the waiting Chrome window from the application or task list. Refresh checks handoff status without reloading the form.

Submission diagnostics link each response to a redacted route and explain verification handoff decisions. Check for verification before the final click and when a rejection appears.

After an application request completes without an error, background verification traffic alone no longer prompts a takeover. The agent checks for a receipt before marking the application as delivered.

Radio selections are checked against the approved group question. Editing a paused draft allows a new approval without losing the site's waiting period. Time spent on verification is excluded from the agent's time budget.

The agent now reports native validation dialogs between actions, reuses verified application attachments, and sends one actionable failure notification. PDFs that open without a password are checked for readable content even when editing is restricted.

Background-only retries stay hidden even for sites that normally request a window. A single run pauses for review instead of scheduling further attempts. Cover letters can read a marked form name without including profile instructions.

A positive upload alert no longer counts as a rejection. An approved form can be compared with its saved record before the single submission request. Differences are located by field number without recording the field value in the diagnostic.
