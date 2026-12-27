# 决策记录

### D-20261227-site-wait 网站恢复和后台命令
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: 从根本上修复这个问题，网站受限就等恢复后自动继续，不要反复消耗申请预算，切换浏览器也交给Agent自己判断。
- rejected: 用相同的整轮申请来检查网站是否恢复
- paths: backend/autoapply/*.py, backend/autoapply/agent/*.py, frontend/src/locales/server/*.json, scripts/workflow/lib/delivery.mjs, scripts/workflow/lib/core.mjs, scripts/workflow/verify.mjs, tests/*.py
- brief: docs/decisions/briefs/D-20261227-site-wait.md

### D-20261227-wait-budget 把等待检查留在原申请
- tier: B
- status: active
- reviewed: false
- decided_by: agent
- why: 岗位详情与表单可能分别可用。限制页按一、二、四小时逐步延长检查间隔，网关短暂故障较早检查。临近截止时缩短系统安排的间隔，始终遵守网站要求的时间。无提交的受限运行和只读检查不消耗申请预算，真实提交尝试照常计入。检查到恢复后沿用原任务输入和浏览器选择，不重新授权。
- paths: backend/autoapply/verification_recovery.py, backend/autoapply/agent/work.py, backend/autoapply/agent/site_wait.py

### D-20261227-codex-tools 工具调用与模型回复
- tier: B
- status: active
- reviewed: false
- decided_by: agent
- why: Codex 的一个外层调用可以产生多次独立的网页请求，通知也可能晚于请求。等待两个编号匹配会使请求一直挂起。由浏览器线程按队列执行，回复标识只用于区分同轮操作。没有动作、结果或提交尝试的空转保留耗时记录，计费为零，连续空转沿用自动退避。历史返还不扩大到其他申请。
- paths: backend/autoapply/llm_codex.py, backend/autoapply/toolbridge.py, backend/autoapply/agent/run.py, backend/autoapply/agent/work.py
