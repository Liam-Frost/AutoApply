### D-20261217-web-agent 网页投递由模型判断
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: 明明现在模型能力这么强，Claude在对话里就能帮我投递100多份申请，现在做成Agent，不仅没有给模型提供助力，反倒是越限制越紧，担心一些根本就不会发生或者根本就没有什么后果的事情
- rejected: 单次点击与按工具设例外会阻止验证码确认
- brief: docs/decisions/briefs/D-20261217-web-agent.md
- paths: backend/autoapply/**, tests/**

### D-20261217-login 账号按登录目标和租户选取
- tier: C
- status: active
- reviewed: true
- decided_by: human
- why: 你别只打个小补丁，要根本性修复，其他的申请也不能出现这种问题
- paths: backend/autoapply/agent/signin.py, backend/autoapply/agent/run.py, tests/test_agent_saved_signin.py
- rejected: 单独覆盖一个雇主的登录记录仍会导致下一次跳转丢失归属

### D-20261217-file-history 恢复网页申请时对照上传记录
- tier: B
- status: active
- reviewed: false
- decided_by: agent
- why: 雇主可能在解析后重命名文件。保留浏览器接收的文件名和内容摘要，恢复时比对当前版本。交给浏览器不代表网站接收成功，仍需核对网站附件栏。门户材料包和指定附件的独立核验继续生效。
- paths: backend/autoapply/agent/hands.py, backend/autoapply/agent/run.py, backend/autoapply/agent/brief.py

### D-20261217-retry-delay 网页无响应后的重试间隔
- tier: B
- status: active
- reviewed: false
- decided_by: agent
- found_by: review
- why: 网页没有回执时允许重试。为避免连续请求，每次间隔增加三分钟，最多六十分钟，站点要求更长时间时以站点为准。没有增加用户操作。
- paths: backend/autoapply/agent/work.py

### D-20261218-maintenance 维护和临时故障的恢复
- tier: C
- status: active
- reviewed: true
- decided_by: human
- why: 网站维护就等恢复后自动继续，别再让用户联系招聘方了。
- paths: backend/autoapply/agent/*.py, backend/autoapply/verification_recovery.py, backend/autoapply/tasks.py, frontend/src/components/VerificationRecovery.vue, frontend/src/locales/*.json, frontend/src/locales/server/*.json, frontend/tests/*.js, tests/*.py
- rejected: 把维护当作验证失败或因为近期有人机验证而禁止切换浏览器。按负责人确认，使用实际截止时间。

### D-20261218-network-schedule 等待期间保留申请的原始输入
- tier: B
- status: active
- reviewed: false
- decided_by: agent
- why: 沿用首次十五分钟、后续一小时的间隔，站方指定的更长等待优先。维护时不反复发失败待办。相同网址上的多步表单不能靠网址相同判断失败，改为在原申请预算内退避续跑。
- paths: backend/autoapply/agent/work.py, backend/autoapply/verification_recovery.py

### D-20261221-failover-notice 滚动更新时延续服务故障状态
- tier: B
- status: active
- reviewed: false
- decided_by: agent
- why: 多个工作进程各自通知会把同一次登录失效反复报告为新切换。共用本机冷却时间和通知标记，重试失败继续沿用。原服务恢复或用户重置后才重新提醒。只存原因类别，不保存原始报错。
- paths: backend/autoapply/llm.py, backend/autoapply/messages.py, tests/test_failover.py

### D-20261222-verification-signals 核实网页送达的时点
- tier: B
- status: active
- reviewed: false
- decided_by: agent
- why: 登录页验证完成、窗口曾在前台，都不能说明已经发出申请。用提交动作或终态提示区分核实回执和继续填表。短暂 HTTP 故障从一分钟开始逐次加倍，最长一小时，维护仍沿用原定间隔，服务器要求的等待优先。
- paths: backend/autoapply/agent/verification.py, backend/autoapply/agent/work.py, backend/autoapply/verification_recovery.py

### D-20261222-public-posting 岗位关联及招聘页完整性
- tier: B
- status: active
- reviewed: false
- decided_by: agent
- why: 网站公开编号与采集源内部编号不同，同名岗位无法靠标题区分。用公开编号关联邮件与网站状态。明确的统计端点被拦截不代表职位数据丢失，继续阻止跨域访问，未知数据请求失败仍视为不完整。
- paths: backend/autoapply/mail.py, backend/autoapply/sitestatus.py, backend/autoapply/sources/watch.py
