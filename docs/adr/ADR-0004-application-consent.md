---
id: ADR-0004
title: 单独确认自动操作与隔离首次预览
status: accepted
date: 2026-12-12
summary: 首次预览不访问雇主。各项自动操作独立确认，升级只暂停缺少明确依据的自动项。
read_when: 修改向导、自动操作、任务恢复、网页和邮件发送方式时
paths:
  - frontend/src/views/WelcomeView.vue
  - backend/autoapply/persona.py
  - backend/autoapply/agent/work.py
  - backend/autoapply/tasks.py
  - backend/autoapply/outbox.py
---

# ADR-0004 单独确认自动操作与隔离首次预览

## 背景

首次设置的岗位策略可能改变提交方式。旧设置值本身无法说明选择来自本人还是程序。正式填表可能在雇主处保存内容。

## 决策内容

- [试用 B](../decisions/briefs/D-20261212-setup-trial.md) 使用粘贴的岗位描述和本人所选资料预览，不访问雇主。
- [授权 A](../decisions/briefs/D-20261212-setup-consent.md) 新用户网页逐份批准，邮件先复核。单次查找、定时查找、自动准备和发送分开确认。重跑保留明确选择，升级保留严格限制，只暂停缺乏确认依据的自动项。

## 决策理由

试用的负责人原话

> 我觉得还是走B比较符合我的预期，之后看看用户反馈，不好再改

授权的负责人原话

> 不增加用户的迁移使用成本

## 后果与影响范围

预览不能进入正式任务，旧任务重试不能扩大权限。已有明确选择无需再填，来源不明的自动项可单独恢复。实际需要重新确认的数量取决于旧版本留下的证据。旧设置只存值时可能有多项受影响，需要逐项展示原值及原因。

新安装的默认提交方式见[冻结设计第 2 节](../spec/DESIGN_FREEZE.md)。邮件中的本人资料失效时，即使保存了编辑也要核对最新资料。核对操作本身不发送邮件。

## 实现与核查

[test_onboarding_consent.py](../../tests/test_onboarding_consent.py) · [test_onboarding_preview.py](../../tests/test_onboarding_preview.py) · [隔离走查](../agent-setup.zh-CN.md#可选的隔离走查)
