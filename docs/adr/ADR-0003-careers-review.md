---
id: ADR-0003
title: 分开处理岗位核实与人工重复判定
status: accepted
date: 2026-12-12
summary: 保留岗位编辑，另行处理证据复核和重复判定。
read_when: 修改岗位状态、人工复核或者去重时
paths:
  - backend/autoapply/api/main.py
  - frontend/src/views/JobsView.vue
---

# ADR-0003 岗位核实

## 背景

现有岗位 PATCH 只处理可编辑字段，无法表达异步任务和双边证据的时效。

## 决策内容

采用 [D7](../decisions/briefs/D-20261212-careers-job-review.md) B，保留旧岗位接口，单独受理复核与配对判定。

## 决策理由

> 推荐B就选B

## 后果与影响范围

界面需刷新过期证据。判定不改变双方已有申请，不授予发送权限。

## 关联引用

[执行合同](../iterations/2026-12-10-careers-page-sources/contract.md)
