---
id: ADR-0005
title: 申请按变更影响复核
status: accepted
date: 2026-12-12
summary: 能证明无关时继续，实质变更或无法确定时只暂停受影响范围，已外发先核实。
read_when: 改动资料、材料、草案、审批、任务恢复或邮件发送时
paths:
  - backend/autoapply/drafts.py
  - backend/autoapply/facts.py
  - backend/autoapply/agent/**
  - backend/autoapply/outbox.py
---

# ADR-0005 申请按变更影响复核

## 背景

材料按名字读取或首次生成期间修改资料，都可能使看到的版本与最终执行版本不同。

## 决策内容

[变更处理 C](../decisions/briefs/D-20261212-draft-changes.md)。无关新增继续，实质变化或无法排除影响时暂停对应申请，保留手改并重新审阅。已发送或结果不明时先核实，不自动重发。

## 决策理由

> 选C，按影响分级，不增加使用成本

## 后果与影响范围

需要记录各份申请实际引用的依据、文件版本和已核实的审批内容。无关新增不弹窗。无法证明范围的旧记录可能需要一次复核。涉及网页、邮件、恢复、手动交接和旧版迁移。

## 实现与核查

[test_onboarding_versions.py](../../tests/test_onboarding_versions.py) · [test_onboarding_delivery.py](../../tests/test_onboarding_delivery.py) · [隔离走查](../agent-setup.zh-CN.md#可选的隔离走查)
