---
id: 2026-12-13-interview-scheduling
status: confirmed
summary: 可靠关联跨会话面试确认，同步申请摘要和日程，让用户发现并处理待复核邮件。
touch:
  - backend/autoapply/mail_recruitment.py
  - backend/autoapply/mail_identity.py
  - backend/autoapply/mail.py
  - backend/autoapply/reminders.py
  - backend/autoapply/applications.py
  - backend/autoapply/recruitment.py
  - frontend/src/recruitment.js
  - frontend/src/views/ApplicationsView.vue
  - frontend/src/views/ApplicationDetail.vue
  - frontend/src/views/RecruitmentPipeline.vue
  - frontend/src/locales/*.json
  - tests/test_interview_scheduling.py
  - frontend/tests/interview-scheduling.test.js
  - changes/fragments/*.md
  - docs/iterations/2026-12-13-interview-scheduling/*.md
preapproved: []
protected_tests:
  - tests/test_recruitment_mail.py
  - tests/test_recruitment_integration.py
  - tests/test_reminders.py
  - frontend/tests/recruitment.test.js
---

# 面试确认与复核

## 范围

1. 保留现有强标识匹配。对已归入申请但无法识别轮次的首次面试确认，要求唯一相容待排、先前邀请与来信发件地址及岗位相符、时间和时区明确、来信更新、无相反证据。允许发件地址大小写和岗位附带的明确编号差异。冲突、信息不足或多解交给复核。保护手动日期、已排场次、终态及历史，补充路径不猜改期或取消。
2. 收信、后续归入申请、人工关联或新建复用同一事务，仅以生效的面试安排同步摘要、轮次、待办、日程。保留历史和会议入口，重复不增加日程或提醒，旧信不覆盖新事实。提醒在提交后处理。
3. 现有申请响应增加只读复核数量和详情邮件对应的复核信息。列表批量读取，详情顶部、邮件行直达招聘流程，说明原因和未生效状态。覆盖既有待复核邮件、成功后清除、失败保留和忽略不改期。按组件指南和文案表提供中英法三语。
4. 添加合成回归与变更片段。在隔离环境用无头浏览器验收列表、详情、复核、日程和窄屏。用户授权本机切换后才在托盘滚动更新，保留回退版本并复核运行实例。

## 非目标

不改库结构、不批量重放或改写历史、不变更投递授权或外部日历、不发版。

## 硬约束

引用项目宪章。读邮件时不改动邮箱（IMAP 只读打开、正文用 `BODY.PEEK[]` 取）。测试不调用真实的 AI 服务，不打开真实的网站。禁止把密钥或个人数据（姓名、邮箱地址、申请记录）提交进仓库，代码、测试、截图、日志都算。

## 依赖的决策

D-20261213-interview-scheduling，方案 3。按 docs/component-guidelines.md、docs/ux-writing-glossary.md 和 CONTRIBUTING.md 执行。

## 显式假设（需要确认）

在 AutoApply-New 的 local/run 上开发，已有设计冻结草稿保持原样。本次只对新处理的邮件应用自动规则。已有待复核邮件由用户决定。

## 未决问题

范围外的新问题停下询问。

## PR 计划

作为一组完整改动交付。本次不推送、不创建 PR。

## 验收标准

- AC-1 检查合成成功、冲突、重复、旧信、人工复核和事务失败，不能证明真实模型提取正确。
- AC-2 检查后端全量回归，不验证外部服务或提醒实际送达。
- AC-3 检查前端复核路径与既有交互，不证明布局与跨端兼容。
- AC-4 检查翻译完整性，不判断语义。
- AC-5 检查可构建性，不证明已切换本机服务。
- AC-6 检查发布片段格式，不生成发行版。
- 人工检查用合成数据在桌面和窄屏查三语、复核跳转、处理后刷新，不能覆盖所有屏幕或邮箱。

```wf-verify
AC-1: uv run pytest -q tests/test_interview_scheduling.py
AC-2: uv run pytest -q
AC-3: cd frontend && npm test
AC-4: cd frontend && npm run i18n:status
AC-5: cd frontend && npm run build
AC-6: uv run python scripts/release.py validate
```
