---
id: ADR-0009
title: 复用已有资料并按用途确认
status: accepted
date: 2026-12-13
summary: 在原出处确认内容与用途，支持仅本次使用，不要求先手工整理完整 Profile。
read_when: 修改 Profile 初始化、导入、经历复用、设置预填或申请材料生成时
paths:
  - backend/autoapply/profile_init.py
  - backend/autoapply/prep/stories.py
  - backend/autoapply/facts.py
  - frontend/src/views/SettingsView.vue
---

# ADR-0009 复用已有资料并按用途确认

## 背景

用户可能已经有多份简历、项目和准备区故事。重录已有材料会增加首次使用成本，不同来源的内容也有不同的适用范围。

## 决策内容

采用[资料复用 B](../decisions/briefs/D-20261212-profile-use.md)。保留现有入口，按项目展示差异、来源和冲突。本人确认后用于所选范围，支持“仅本次”。未改变且用途一致的已确认内容可以预填或复用。准备故事要另选可对外使用的片段，范文和岗位描述不提供本人事实。

## 决策理由

> 需要用户本人先整理 Profile 可能体验不佳

## 后果与影响范围

首次使用可以直接利用已有成稿。复用经历时保存来源、版本、用途和撤回关系。建议、本人采纳、手填和明确留空分开处理。用途不明或内容冲突时只请用户核实相关部分。使用资料不授予投递权限。

## 实现与核查

[test_onboarding_facts.py](../../tests/test_onboarding_facts.py) · [test_onboarding_letters.py](../../tests/test_onboarding_letters.py) · [隔离走查](../agent-setup.zh-CN.md#可选的隔离走查)
