---
id: ADR-0008
title: 多成稿推荐与按需编排
status: accepted
date: 2026-12-12
summary: 多份成稿按岗推荐，保留直接用成稿和仅调整原稿，按需开启跨项目选材与填模板。本次换件不修改默认。
read_when: 调整材料候选、简历定制、求职信、模板或表单时
paths:
  - backend/autoapply/materials.py
  - backend/autoapply/tailor.py
  - frontend/src/views/FilesView.vue
---

# ADR-0008 多成稿推荐与按需编排

## 背景

单个启用文件不能同时服务多个方向，原稿重排无法按岗从八个项目中选出三个。

## 决策内容

多份成稿按岗推荐，保留直接用成稿和仅调整原稿，按需开启跨项目选材与填模板。本次换件不修改默认。

## 决策理由

> 选 C，解决之前提到的用户多份文件的需求，也保留按需启用编排

## 后果与影响范围

三种方式共用实际使用的清单。用户可锁定、排除和覆盖。新选材方式需要按项目证明来源及确认许可，未授权不能默认扩大使用。

## 实现与核查

[test_onboarding_selection.py](../../tests/test_onboarding_selection.py) · [test_onboarding_render_journey.py](../../tests/test_onboarding_render_journey.py) · [隔离走查](../agent-setup.zh-CN.md#可选的隔离走查)
