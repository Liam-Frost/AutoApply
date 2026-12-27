---
id: 2026-12-27-site-wait
status: confirmed
summary: 网站受限时只读检查，恢复后自动继续申请，浏览器切换交给 Agent，后台命令不弹窗。
touch:
  - backend/autoapply/*.py
  - backend/autoapply/agent/*.py
  - backend/autoapply/agent/apply.md
  - frontend/src/components/VerificationRecovery.vue
  - frontend/src/views/ApplicationDetail.vue
  - frontend/src/locales/*.json
  - frontend/src/locales/server/*.json
  - frontend/tests/*.js
  - tests/*.py
  - changes/fragments/*.md
  - scripts/workflow/lib/delivery.mjs
  - scripts/workflow/lib/core.mjs
  - scripts/workflow/verify.mjs
  - scripts/workflow/test/*.mjs
  - docs/iterations/2026-12-27-site-wait/*.md
  - docs/decisions/briefs/D-20261227-site-wait.md
  - docs/governance/DECISION_INDEX.md
preapproved: []
protected_tests: []
---

# 网站恢复与后台执行
## 范围（冻结）
1. 修复网页工具、提示、等待与预算、任务调度、待办和三语文案。受限时只读检查，恢复后自动续跑，切换浏览器交给 Agent 判断。
2. 仅替换强制拦截浏览器切换、受限时反复扣预算或要求人工恢复的冲突断言。添加相关测试和发布片段。
3. Windows 下隐藏刷新时启动的 gh、git 和验收命令窗口，覆盖子进程回归测试。保持 CI 和验收要求。
4. 申请详情页的现有轮询同步恢复状态与按钮，保留网站等待、用户暂停和原验收。
5. 修复 Codex 工具交接，空转不扣申请预算。仅返还指定三笔申请在本轮有明确零步超时证据的时间，不改变模型设置、授权或投递记录。更新本机和本轮 PR。
## 非目标
不改变他人或其他申请的暂停选择，不合并或发布。
## 硬约束
- 申请只按用户选定的方式发送；拿到确认（确认页的文字、地址和它与岗位的对应）才记为已发送。
- 测试不调用真实的 AI 服务，不打开真实的网站。
- 保留站点要求的等待、用户暂停和人机验证。
## 依赖的决策
D-20261227-site-wait
## 显式假设
恢复三份负责人指定的现有申请，沿用原授权。
## 未决问题
无。
## 用户触点
```wf-touchpoints
- | 网站受限后重复要求人工恢复
```
净增：-1

## 真实产出验收
### R-1 本机更新与申请恢复
- 场景：更新运行版本后恢复指定的三份申请并复查队列
- 模型：本机已配置的模型，保留发送方式
- 产物：本机版本、服务健康、申请及预算记录
- 谁来看：负责人

## PR 计划
推送一个包含上述修复的 PR。

## 验收标准
AC-1 后端全量回归覆盖受限页只读检查、恢复续跑、站点等待与用户暂停、浏览器选择、人机验证、预算和发送方式。回归覆盖 Codex 工具与通知异序或缺失、同一轮拒绝与后续恢复、空转计费和返还幂等性。
AC-2 前端全量测试覆盖恢复提示和操作。
AC-3 验证发布片段。
AC-4 验证 Windows 工作流子进程隐藏窗口的选项。
```wf-verify
AC-1: uv run pytest -q
AC-2: npm --prefix frontend test
AC-3: uv run python scripts/release.py validate
AC-4: node --test scripts/workflow/test/subprocess.test.mjs
```
