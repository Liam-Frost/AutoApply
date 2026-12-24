# 决策记录

### D-20261224-recovery-ownership 按真实操作与恢复结果验收
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: 你把这次查出来的问题全部从根本上修复，不要再打补丁了，网页投递交给Agent自己判断，别再搞过度防御。
- rejected: 继续依赖工具次数、数字长度和本地行号判断
- paths: backend/autoapply/*.py, backend/autoapply/agent/*.py, backend/autoapply/sources/*.py, tests/*.py
- brief: docs/decisions/briefs/D-20261224-recovery-ownership.md

### D-20261224-response-id 用模型回复和工具调用编号识别同轮动作
- tier: B
- status: active
- reviewed: false
- decided_by: agent
- found_by: review
- why: 同一次运行可以有多轮回复，同一轮的工具也可能串行到达。使用锁定版 SDK 提供的原始响应事件与调用编号关联，保留 SDK 的用量和结束状态。不靠延时猜分界，不额外请求模型。无编号的旧桥只能关联同时在途的请求。
- paths: backend/autoapply/llm_codex.py, backend/autoapply/toolbridge.py, tests/test_tool_turn.py

### D-20261224-restored-attempts 区分同一申请在分叉库的发送
- tier: B
- status: active
- reviewed: false
- decided_by: agent
- found_by: review
- why: 同一草稿可能在两个分支独立修改或发出。各自保留发送、清单和回执，既有的申请级未提交确认绑定当时所有未决尝试。确认版本变化需要重新读取，网页结果不负责结清邮件。没有清单的旧邮件沿用内部 unknown 和原有失败卡的待核实说明，避免新加入口或伪造附件。
- paths: backend/autoapply/material_migration.py, backend/autoapply/delivery_review.py, backend/autoapply/outbox.py, tests/test_restore_ownership.py
