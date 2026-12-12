---
id: ADR-0002
title: 关注雇主的站点修改与后台任务接口
status: accepted
date: 2026-12-12
summary: 保留已有雇主接口，独立处理站点修改、重新识别、试读与历史查询。
read_when: 修改雇主操作、后台任务或相关客户端时
paths:
  - backend/autoapply/api/main.py
  - frontend/src/components/EmployersPanel.vue
---

# ADR-0002 站点与后台操作

## 背景

旧雇主 PATCH 忽略未知字段，无法说明任务是否受理。

## 决策内容

采用 [D6](../decisions/briefs/D-20261212-careers-api.md) 的 B。站点 PATCH 使用版本，两个 POST 按请求号去重并返回 202，历史 GET 分页。旧客户端保留原操作。写回前复核关注批次、版本与顺序。

## 决策理由

> 我的考虑是保证旧客户端兼容性，明确区分配置修改和后台任务，避免并发冲突、过期任务覆盖和误报成功。

## 后果与影响范围

新客户端能区分受理和完成，须处理 409 并刷新。旧请求无版本，无法识别旧页面提交。服务端须原子核对版本，保留必要的请求记录。

## 关联引用

[执行合同](../iterations/2026-12-10-careers-page-sources/contract.md) · [ADR-0001](ADR-0001-careers-sources.md)
