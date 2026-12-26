---
id: 2026-12-24-recovery-ownership
status: confirmed
summary: 由 Agent 判断网页投递，保持备份恢复与升级切换中的关联和执行状态。
touch:
  - backend/autoapply/*.py
  - backend/autoapply/agent/*.py
  - backend/autoapply/sources/*.py
  - tests/*.py
  - changes/fragments/*.md
  - docs/iterations/2026-12-24-recovery-ownership/*.md
  - docs/decisions/briefs/D-20261224-recovery-ownership.md
  - docs/governance/DECISION_INDEX.md
preapproved: []
protected_tests: []
---

# 网页投递和恢复

## 范围（冻结）
1. 按模型响应处理发送被拒后的同批操作。统一普通及恢复回执，区分岗位号和申请确认号。让后续明确报告结清接管，保留站点要求的等待和自动重试。
2. 恢复分叉及旧备份时正确关联申请、邮件、尝试、清单、审批、历史材料和回执，重复恢复不重复发信。
3. 招聘扫描同源 HTTP 链接含站点地图，升级失败保留旧版历史、任务和通知，删除和重试不能被迁移撤销。核对重定向。
4. 仅替换与按模型轮次处理拒绝、Agent 判定回执和明确未提交相冲突的旧断言。

## 非目标
不改用户的发送方式，不新增审批，不发真实测试申请，不合并或发布。

## 硬约束
- 网页投递由 Agent 判断继续、核实或重投，不限制点击次数或工具顺序。保留用户发送方式、事实、凭据隔离、人机验证和邮件防重复。
- 测试不调用真实的 AI 服务，不打开真实的网站。
- 申请只按用户选定的方式发送；拿到确认（确认页的文字、地址和它与岗位的对应）才记为已发送。

## 依赖的决策
D-20261224-recovery-ownership

## 显式假设
本地运行版本沿用现有数据和设置，隔离验证不产生真实投递。

## 未决问题
无。出现范围外决策时先询问负责人。

## 用户触点
```wf-touchpoints
# +/- | 触点 | 硬限制 | 负责人的原话
```
净增：0

## 真实产出验收
### R-1 本机版本和任务状态
- 场景：本机运行版本切换和队列检查
- 模型：沿用本机配置，禁止真实测试投递
- 产物：本机服务健康状态、实例版本和任务状态
- 谁来看：负责人

## PR 计划
一次提交本轮修复与测试，推送并开一个 PR。

## 验收标准
AC-1 后端全量回归覆盖投递、恢复、扫描和升级的隔离复现，不覆盖真实收件或招聘网站。
AC-2 前端全量测试，不覆盖真实用户浏览器。
AC-3 验证发布片段，不覆盖发版。
```wf-verify
AC-1: uv run pytest -q
AC-2: npm --prefix frontend test
AC-3: uv run python scripts/release.py validate
```
