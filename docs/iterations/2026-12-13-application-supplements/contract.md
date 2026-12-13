---
id: 2026-12-13-application-supplements
status: confirmed
summary: 每份申请按要求选件、生成、核对和交接，草案与材料库进入同一清单。
touch:
  - backend/autoapply/supplement*.py
  - backend/autoapply/api/supplement*.py
  - backend/autoapply/api/main.py
  - backend/autoapply/agent/*.py
  - backend/autoapply/models.py
  - backend/autoapply/db.py
  - backend/autoapply/chain.py
  - backend/autoapply/tasks.py
  - backend/autoapply/handlers.py
  - backend/autoapply/notify.py
  - backend/autoapply/messages.py
  - backend/autoapply/applications.py
  - backend/autoapply/actions.py
  - backend/autoapply/agenda.py
  - backend/autoapply/drafts.py
  - backend/autoapply/material*.py
  - backend/autoapply/delivery_review.py
  - backend/autoapply/verification_recovery.py
  - backend/autoapply/outbox.py
  - backend/autoapply/backup.py
  - backend/autoapply/chat.py
  - backend/autoapply/fact_review.py
  - backend/autoapply/lifecycle.py
  - frontend/src/main.js
  - frontend/src/api.js
  - frontend/src/supplement*.js
  - frontend/src/material*.js
  - frontend/src/draftsum.js
  - frontend/src/components/*Material*.vue
  - frontend/src/components/*Supplement*.vue
  - frontend/src/components/RecordPanel.vue
  - frontend/src/components/PdfAnswer.vue
  - frontend/src/views/ApplicationDetail.vue
  - frontend/src/views/ApplicationsView.vue
  - frontend/src/views/HomeView.vue
  - frontend/src/views/TodosView.vue
  - frontend/src/views/FilesView.vue
  - frontend/src/views/MailOut.vue
  - frontend/src/locales/*.json
  - frontend/src/locales/server/*.json
  - tests/test_supplement*.py
  - frontend/tests/supplement*.test.js
  - changes/fragments/*.md
  - docs/iterations/2026-12-13-application-supplements/*.md
preapproved: []
protected_tests:
  - tests/test_onboarding_approval.py
  - tests/test_onboarding_delivery.py
  - tests/test_onboarding_recovery.py
  - tests/test_application_recovery_upload.py
  - tests/test_pdf_redaction.py
  - tests/test_agent_work.py
  - tests/test_outbox.py
---

# 申请补材料执行合同

## 范围

基线 136a3b0。按[交互提案](../../design/2026-12-13-application-supplements.md)的第一版交付完整流程。

1. 每份申请按要求管理缺项和文件版本。从岗位材料要求、表单和门户缺项识别，保留证据和限制，可手动补充、纠正。区分必交、适用时提交、可选、待核实。复用旧卡片和问答上下文，保留手改与历史，防止重复恢复旧问题。
2. 待处理、概览、申请列表、通知、草案与材料库定位同一份清单。每项可预览、换件、从库选择或本机添加。入库后提示相关申请，允许主动指定。文件默认仅供本次使用，不改全局默认。普通问答及 PDF 复核独立计数。
3. 工作历史等本人可撰写材料由 Agent 基于已确认且获准使用的事实生成独立文件，支持核对、编辑、重新生成和选用。支持作品集成品和选定原作的目录汇编、链接要求和合并 PDF。官方及第三方证明只用真实文件。异步生成可恢复，旧结果不能覆盖新选择。
4. 用户明确交接后仅继续准备，校验版本与权限、目标和剩余阻塞项，同一版本只排队一次。官网记录附件回读，门户分辨资料区与申请包，邮件只更新草稿。撤权、过期、拒收、结果未知等按原有权限和恢复规则处理。换件不继承已批准内容。不会因上传、生成完成或答完最后一题而自动发送。
5. 中英法文、键盘、深浅色和窄屏。遵守组件与文案规范、发布片段与既有测试。

## 非目标

不引入跨申请自动绑定、批量投递或新服务。不修改已有测试、发布、部署或操作真实申请。

## 硬约束

- 关于申请人的内容只来自申请人自己的材料（简历、个人资料、本人的回答）；缺的去问，不猜。
- 申请只按用户选定的方式发送；拿到确认（确认页的文字、地址和它与岗位的对应）才记为已发送。
- 数据库只加表、加列；改已有的列（改名、改类型、改含义）、删列、删表之前先问负责人。
- 测试不调用真实的 AI 服务，不打开真实的网站。
- 禁止放松“这次运行能不能发送”的规则，或它要求的确认。

## 依赖的决策

D-20261213-application-supplements，C 为主，A、B 是同一要求的入口。沿用 ADR-0004、0005、0008、0009 和 0011。

## 显式假设（待确认）

新增申请级材料要求及其选择、生成、证据记录，仅增表或列。增加 /api/applications/{id}/supplements 及子操作和材料库反向匹配读取接口。沿用现有草案、文件版本、投递快照、任务和授权。新写操作核对目标、请求号和所见版本。无需新依赖或放宽发送规则。

## 未决问题

更改既有公开接口语义、依赖或验收范围前另行确认。无法判定要求时留待核实。

## PR 计划

一份变更覆盖前后端、兼容、测试和片段。当前只实施和验证。

## 验收标准

| 标识 | 通过可证明 | 不覆盖 |
|---|---|---|
| AC-1 | 合成申请的要求、旧卡转换、选件权限、生成与恢复、重复交接、版本变更、模拟网站和邮件的实际文件及未提交状态 | 真实招聘网站或模型 |
| AC-2 | 离线无头浏览器从三个入口完成补件并核对去向，含窄屏与多语言 | 真人可用性研究 |
| AC-3 | 前端全套测试、三语覆盖与生产构建 | 各平台安装 |
| AC-4 | 后端回归，记录跳过和超时 | 生产数据迁移 |
| AC-5 | 发布片段及文档一致性 | 发布 |

```wf-verify
AC-1: uv run pytest -q tests/test_supplements.py
AC-2: uv run pytest -q tests/test_supplement_journeys.py
AC-3: npm --prefix frontend test && npm --prefix frontend run i18n:status && npm --prefix frontend run build
AC-4: uv run pytest -q
AC-5: uv run python scripts/release.py validate && node scripts/workflow/build-index.mjs --check && node scripts/workflow/lint-docs.mjs
```
