---
id: 2026-12-13-mail-outcomes
status: confirmed
summary: 统一招聘邮件结果的判定、复核与历史预演，让验证恢复的稍后提醒可配置。
touch:
  - backend/autoapply/mail.py
  - backend/autoapply/mail_outcomes.py
  - backend/autoapply/mail_recruitment.py
  - backend/autoapply/mail_cases.py
  - backend/autoapply/applications.py
  - backend/autoapply/recruitment.py
  - backend/autoapply/reminders.py
  - backend/autoapply/lifecycle.py
  - backend/autoapply/config.py
  - backend/autoapply/api/main.py
  - backend/autoapply/verification_recovery.py
  - scripts/mail_outcomes.py
  - frontend/src/views/RecruitmentPipeline.vue
  - frontend/src/views/ApplicationDetail.vue
  - frontend/src/views/SettingsView.vue
  - frontend/src/components/VerificationRecovery.vue
  - frontend/src/recruitment.js
  - frontend/src/locales/*.json
  - frontend/src/locales/server/*.json
  - tests/test_mail_outcomes*.py
  - tests/test_recovery_reminder.py
  - frontend/tests/mail-outcomes.test.js
  - frontend/tests/recovery-reminder.test.js
  - changes/fragments/*.md
  - docs/iterations/2026-12-13-mail-outcomes/*.md
preapproved: []
protected_tests:
  - tests/test_recruitment_mail.py
  - tests/test_mail_pipeline.py
  - tests/test_interview_scheduling.py
  - tests/test_verification_recovery.py
  - frontend/tests/interview-scheduling.test.js
  - frontend/tests/verification-recovery.test.js
---

# 招聘邮件结果与验证提醒

## 范围

1. 设置页提供验证恢复的“稍后提醒”间隔。前后端校验，申请与待办显示实际时长，提醒到期仍只提醒。不得改变自动重试、截止保护、已排时间或投递授权。
2. 按 [方案 3](../../decisions/briefs/D-20261213-rejection-scope.md) 在现有一次分类中分开抽取结果对象、决定及可核实的原文依据，兼容旧版引句。统一普通拒信、带轮次结果的拒信、其他明确结果、新收、补关联、复核和历史预演。禁止摘要替代原文。先判断申请归属，再按原文判结果范围，只有单轮结果需要轮次。保留可检查的最小证据、判定版本和原因。支持中英法与双语，区分引用、条件、人才库、问卷、岗位关闭、暂停、面试取消、可重试及多岗位。
3. 仅在唯一归属、已投递、明确整份被拒、有证据、无时序或状态冲突时自动结案，保护更新进展、录用、终态、人工纠正和忽略。禁止通过旧路径或多选关联直接批量改状态。已有生命周期统一写状态、摘要、来源、复核和历史，同事务校验，提交后沿用可重试清理，仅影响对应申请。重复处理不重复写入或通知。
4. 扩展原有复核接口和界面，展示疑点、依据、操作后果，支持无需轮次确认申请被拒、忽略、适用时仅记录轮次，以及更正关联和误判。保护并发更改，保留更正历史，不自动恢复可能过期的快照。三语同步。
5. 默认只读预演两条路径的漏判和疑似误关，输出拟变化、证据缺口、冲突和涉及的待办。聚焦 6 封待复核信，必要时按原邮件 ID 只读补证。获准后按明确范围重新核验并安全执行，保护人工决定，不补发旧通知。再预演核对幂等。加入合成回归、隔离无头浏览器验收和变更片段。

## 非目标

不改变数据库结构，不自动重写整个历史，不更改邮箱或外部日历，不改变提交或自动重试策略。不推送、不发布、不修改已有冻结文件。

## 硬约束

遵守 [项目宪章](../../governance/PROJECT_CONTRACT.md)、CONTRIBUTING.md、docs/component-guidelines.md、docs/ux-writing-glossary.md。读邮件时不改动邮箱（IMAP 只读打开、正文用 `BODY.PEEK[]` 取）。测试不调用真实的 AI 服务，不打开真实的网站。禁止放松“这次运行能不能发送”的规则，或它要求的确认。禁止把密钥或个人数据（姓名、邮箱地址、申请记录）提交进仓库，代码、测试、截图、日志都算。

## 依赖的决策

D-20261213-rejection-scope、D-20261213-remind-interval、D-20261213-interview-scheduling、D-20261213-recovery-evidence 的其余部分。

## 显式假设（需要确认）

在 AutoApply-New 的 local/run 工作区保留面试修复及既有改动。间隔按整分钟设置 1 至 10080，默认 60，仅作用于下一次点击。旧设计冻结草稿保持不动。验证通过且获准后滚动更新本机，保留回退版本并复查。历史预览与实际写入分开授权。

## 未决问题

超出上述范围时停下询问。历史预览不能证明结论时保留人工复核。

## PR 计划

本机交付，分开记录两项用户可见变更。未来可按提醒、邮件分别提交，不在本次创建 PR。

## 验收标准

- AC-1 核对提醒设置、非法值、时间计算、邮件证据与范围、复核、历史重放、冲突及事务回滚，不代表真实分类准确率。
- AC-2、AC-3 全量后端分两组，按测试文件名分组以适应每条命令 15 分钟上限，不验证真实网站或通知送达。
- AC-4 前端交互与文案回归，不代替视觉核查。
- AC-5 翻译键完整，不判断翻译语义。
- AC-6 构建成功，不代表已切换本机。
- AC-7 片段有效，不生成发行版。
- 人工复核三语桌面或窄屏下设置、申请、待办、邮件复核、日历与处理后刷新。真实历史仅预览，按获准范围复查。

```wf-verify
AC-1: uv run pytest -q tests/test_mail_outcomes.py tests/test_recovery_reminder.py
AC-2: uv run pytest -q --ignore-glob=tests/test_[m-z]*.py
AC-3: uv run pytest -q --ignore-glob=tests/test_[a-l]*.py
AC-4: cd frontend && npm test
AC-5: cd frontend && npm run i18n:status
AC-6: cd frontend && npm run build
AC-7: uv run python scripts/release.py validate
```
