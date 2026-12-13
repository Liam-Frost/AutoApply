---
id: 2026-12-13-application-continuity
status: confirmed
summary: 处理跨操作弹窗，修复历史附件、审批、运行清单和重复推送，切换本机服务并后台验证。
touch:
  - backend/autoapply/agent/*.py
  - backend/autoapply/browser.py
  - backend/autoapply/nodriver_backend.py
  - backend/autoapply/application_continuity.py
  - backend/autoapply/applications.py
  - backend/autoapply/delivery_review.py
  - backend/autoapply/material_inputs.py
  - backend/autoapply/material_plans.py
  - backend/autoapply/material_versions.py
  - backend/autoapply/material_selection.py
  - backend/autoapply/supplements.py
  - backend/autoapply/tasks.py
  - backend/autoapply/verification_recovery.py
  - backend/autoapply/notify.py
  - backend/autoapply/drafts.py
  - backend/autoapply/handlers.py
  - backend/autoapply/api/*.py
  - tests/test_application_continuity.py
  - scripts/repair_application_continuity.py
  - changes/fragments/*.md
  - docs/iterations/2026-12-13-application-continuity/*.md
preapproved: []
protected_tests: []
---
## 范围
1. 两种驱动在 Agent 控制页面期间处理跨操作原生提示，传回原因，保留原短名重传。确认框不代同意。
2. 合入远端并保留本机其他改动。修复旧版材料和历史审批恢复，统一阅读和可用文件，缺必填附件时避免无效前进。
3. 同次失败只发一次可操作通知。
4. 备份、预演、幂等修复全部未完成记录，切换托盘，后台重试指定两份申请并核查。
## 非目标与约束
允许开一个 PR，不合并、标签或发布。不降低提交和确认要求，不写用户答案，不将个人资料入库到 Git。任何测试均隔离，无可见 CLI。
## 依据和假设
D-20261213-application-continuity。仅对仍能核实同一份文件、版本及批准的申请延续批准。证据不全保留可复核状态。指定的两份申请 各重试一次，按已有批准范围处理。其它申请只修复不重投。需本人接管时通知。
## 未决问题
若需新授权停止相关动作。
## 验收
AC-1 专项验证原生弹窗、历史附件恢复及通知去重，不覆盖外站。
AC-2 后端全量验证集成，不保证真实表单通过。
AC-3 前端回归，不覆盖托盘。
AC-4 本机核对默认端口、实际活动版本、批量记录和两次重试结果，需人工复核，外站允许提交及收件不保证。
```wf-verify
AC-1: uv run pytest -q tests/test_application_continuity.py
AC-2: uv run pytest -q
AC-3: npm --prefix frontend test
```
