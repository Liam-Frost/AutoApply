# 招聘邮件结果与验证提醒决策记录

沿用 [D-20261213-rejection-scope 和 D-20261213-remind-interval](../../decisions/log.md)，[方案 3](../../decisions/briefs/D-20261213-rejection-scope.md) 已由负责人选定。

### D-20261213-mail-outcomes-contract 确认执行合同与本机更新
- tier: D
- decided_by: human
- reviewed: true
- status: active
- why: 确认合同，本会话执行，验证通过后滚动更新本机并复查
- paths: docs/iterations/2026-12-13-mail-outcomes/contract.md

### D-20261213-outcome-chronology 已投递事实与投递日期分别核验
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 导入或人工登记的已投递申请可能没有确切日期。可用已存在的投递记录和先后顺序核验，保持原日期为空。仅收到拒信不足以证明已投递。
- paths: backend/autoapply/mail_outcomes.py

### D-20261213-outcome-proof 自动结案要求原文与唯一岗位同时成立
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 旧信仅有经过核验的引句，新信可按本次正文句号编号取回依据。编号不证明语义，须排除条件和相反决定。同一岗位在不同地点可能同时申请，曾手工归入其中一个仍不等于已确认拒绝结果。
- paths: backend/autoapply/mail_outcomes.py, backend/autoapply/mail_recruitment.py

### D-20261213-outcome-review 预演、复核与撤销均检查当前记录
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 邮件、申请、轮次或新进展可能在页面打开后变化。对旧页面提交拒绝更改，保留来源；更正只回到之前的状态，不重开已停止的日程或自动任务。预演还需核对证据及将停用的待办。
- paths: backend/autoapply/mail_outcomes.py, scripts/mail_outcomes.py

### D-20261213-outcome-batch 先处理同批邮件中的进展
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 如果按收信时间立即结案，同一批较新的面试还没入库就会被旧拒信停用。只将可能结束申请的结果留在本批末尾重新核对，其余邮件保留时间顺序，分类不重复调用。
- paths: backend/autoapply/mail.py, tests/test_mail_outcomes.py

### D-20261213-outcome-boundary 分类与证据核验共用当前正文
- tier: B
- decided_by: agent
- reviewed: false
- found_by: review
- status: active
- why: 保持模型所见和本地取句一致，避免旧信或签名中的决定被当作新决定。所有分类共用当前正文的前 8000 字符和编号，回复标题不作结果证据。允许从原文直接定位明确的拒绝，但对象矛盾须复核。旧引句达到截断上限 300 字符或新证据超过 600 字符时不能据此自动结案。同版本已核验结果在无新原文时复用。
- paths: backend/autoapply/mail.py, backend/autoapply/mail_recruitment.py, backend/autoapply/mail_outcomes.py

### D-20261213-outcome-manual 人工确认与更正保留来源
- tier: B
- decided_by: agent
- reviewed: false
- found_by: review
- status: active
- why: 自动判定优先核实岗位标识符，再核实标题，不能丢弃明确不同的岗位限定。用户可在核对原信后确认活跃申请的结果，即使旧信缺引句。多选、已知单轮或职位本身的结果不能这样结案。已被拒的申请不沿用旧入口更新摘要或通知。更正后保留原邮件类别，忽略其自动结论，保留人工记录。历史补读不为未归属的普通拒信另建待办。
- paths: backend/autoapply/mail.py, backend/autoapply/mail_outcomes.py, backend/autoapply/mail_cases.py

### D-20261213-outcome-replay 先核对全组选项再逐封提交
- tier: B
- decided_by: agent
- reviewed: false
- found_by: review
- status: active
- why: 原文只从已配置的 Gmail 按指定 ID 只读取得，核对已存主题与发件人。指定补证失败即保留复核，避免按旧引句执行。先核对整组选项和待办标识，再逐封加锁复查并提交，避免持有跨邮箱读取的长写锁。中断时保留已提交部分，只对剩余项重新预演。跨周补读按完整时段处理，缺页时不自动结案。
- paths: scripts/mail_outcomes.py, backend/autoapply/mail_outcomes.py, backend/autoapply/mail.py

### D-20261213-outcome-revision 复核令牌保护已显示的决定
- tier: B
- decided_by: agent
- reviewed: false
- found_by: review
- status: active
- why: 复核或撤销时要求当前版本，关联邮件、申请事件和轮次发生变化也要刷新。兼容普通邮件原有的解除关联操作，界面对可复核或可撤销的决定同时传入版本。遇到失效版本重新读取，避免重放旧操作。
- paths: backend/autoapply/api/main.py, backend/autoapply/applications.py, backend/autoapply/mail_recruitment.py, frontend/src/views/RecruitmentPipeline.vue
