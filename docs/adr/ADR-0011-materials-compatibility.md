---
id: ADR-0011
title: 原库增量迁移与统一版本核验
status: accepted
date: 2026-12-13
summary: 保留原编号和可兼容读取，统一核对界面、通知及后台实际使用的内容版本。
read_when: 修改材料数据、升级回退、草案审批及后台外发时
paths:
  - backend/autoapply/models.py
  - backend/autoapply/db.py
  - backend/autoapply/api/main.py
  - frontend/src/api.js
---

# ADR-0011 原库增量迁移与统一版本核验

## 背景

旧通知和批量操作可能只有申请或草案编号。相同路径也可能先后对应多份文件。升级需要保留旧用户的记录，又要能辨别请求当时指向的内容。

## 决策内容

采用[兼容方案 B](../decisions/briefs/D-20261212-materials-contracts.md)。在现有单体和 SQLite 中只增加表和列，保留岗位、申请、草案及文件的原编号。保留能够准确展示的旧读取。关键写入、批准、发送、恢复及批量操作逐项核对所见版本，过期时请用户看差异。缺版本的旧请求不能自动指向最新稿。

## 决策理由

> 尽可能降低老用户的迁移成本，同时保证数据一致性和长期可维护性。

## 后果与影响范围

升级可重复执行，不要求用户重录已有资料。明确的旧授权和可核实原件依照原限制使用。当前文件摘要不能证明历史批准，缺证据时暂停相应项。迁移前后核对记录、附件引用、未知外发和权限。回退必须防止旧程序接管无法理解的新数据，不能重放已发生的外部动作。

## 调用与恢复

所有接口相对 `/api`。关键写入缺版本时返回 428，冲突返回 409。只重试原请求，发生冲突时请先显示最新差异。

每个预览页面用随机数生成只保存在内存的 16 至 128 字符 X-Preview-Session，同源登录 Cookie 和这一请求头一起绑定该页的 POST、GET、DELETE。GET /persona 取得 profile_revision 后请在 POST /onboarding/previews 里提交 {"request_id":"sample_preview_101", "posting":"API developer", "material":{"kind":"profile","revision":"<profile_revision>"}}。请求号为 12 至 80 位字母、数字、下划线或连字符。收到 202 可按同一编号读进度。退出执行 DELETE，超时十分钟，关闭后只保留短期防重复信息。缺页凭据返回 400，过期重建，409 先读取差异，429 等待容量释放。相同内容重试保留原请求号，不把凭据或个人片段放入 URL。

GET /settings 的 company_revision 用作 PUT /settings 顶层 expected_revision，另附唯一 request_id 和 settings 中的 policy.manual_companies。letter_preview 返回模板编号和摘要，保存时回传至 settings.letter_preview。已改版重读再确认。邮件详情仅在资料改变时提供 profile_review。显式核对在 PATCH /mail/out/{id} 里带 profile_reviewed 为 true、profile_digest 和原邮件的 expected_revision、manifest_id、digest、request_id，不能与编辑合并。核对只记新版本，发送独立进行。

material_inputs 的 renderer_json.name 为 application 时 file_refs_json 是含 document_id 和 version_id 的对象列表，记录计划。交付快照中的 file_refs_json 是材料版本编号列表，必要时由 constraints_json.plan_id 回到计划。恢复时按该标记读取，不能用文件名猜测版本。

## 实现与核查

[test_onboarding_migration.py](../../tests/test_onboarding_migration.py) · [test_onboarding_recovery.py](../../tests/test_onboarding_recovery.py) · [隔离走查](../agent-setup.zh-CN.md#可选的隔离走查)
