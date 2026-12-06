---
id: 2026-12-07-mail-case-files
title: 邮件按申请的案卷归属
phase: deciding
updated: 2026-12-07
executor: claude-code / opus
prs: []
---

<!-- 这是一份“现状”文档：直接重写，不要越积越长。之后的会话只靠这一份文件接着干。 -->

## 进度

- brief、gap-scan、contract（draft）、decisions 已写。
- Agent A（地基）已按 lead 的指示先于 contract 确认实现：`backend/autoapply/mail_cases.py`（案卷、事实 schema 与核对、`CaseIndex`、`associate`/`decide`、`context_for`、`record_placed`/`learn_from_link`/`forget_mail`/`backfill`）、`models.MailCaseEntry`、`mail_events.facts`/`placement`、`db._NEW_COLUMNS`、`api/main.py` 启动时 `backfill()`、`tests/test_mail_cases.py`（13 个测试）。
- `mail.py` 还没有接入：到达时的归属仍是旧逻辑，案卷只在启动时回填，`link`/`unlink` 还不更新案卷。

## 下一步

- 负责人回答 gap-scan Q1–Q9，确认 contract（D 档：改为 confirmed）。
- Agent B：按 contract“给 Agent B 的接口”第 1–13 条接入管线、定性、删除 `_RECRUITING_PARENTS`、卡片、fragment。
- Agent C：按 contract“给 Agent C 的接口”写 `scripts/mail_replay.py`。

## 阻塞项

- `tests/test_mail_match.py` 的 4 处断言在删除 `_RECRUITING_PARENTS` 后必然失败，需负责人批准改写（Q6）；B 在批准前不要删表。

## 备注

- 回放的输入数据和输出不进仓库；脚本只接受数据库副本。
