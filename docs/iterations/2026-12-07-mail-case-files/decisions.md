# 决策记录：邮件按申请的案卷归属

本轮迭代过程中做出的决策。只追加：要改变一条决策，把它的 `status` 改为 `superseded`，再追加一条新的。

### D-20261207-case-file-schema 案卷存为新表 `mail_case_entries`，`mail_events` 加 `facts`、`placement` 两列；申请自己的记录不存、现读
- tier: C
- decided_by: agent
- reviewed: false
- status: superseded
- rejected: 不建表、案卷全部从 `mail_events` 现算（无法记住“申请人说这个地址不是这个申请的”，以后也无法让申请人编辑案卷）；把申请的雇主名、编号也存进表（会和申请记录不一致）
- paths: backend/autoapply/models.py, backend/autoapply/db.py, backend/autoapply/mail_cases.py

  按 lead 的指示已先实现（只加表、加列）。形状见 contract“数据模型”。等负责人确认（gap-scan Q1）。

### D-20261207-facts-in-triage 第一步的事实并入 triage 的同一次模型调用，定性的第二次调用只在案卷改变含义时发生
- tier: C
- decided_by: agent
- reviewed: false
- status: superseded
- rejected: 每封邮件单独一次事实抽取调用（成本加倍）；归属后对每封都重新定性（同上）
- paths: backend/autoapply/mail.py, backend/autoapply/mail_cases.py

  是建议，不是已做的决定（gap-scan Q2）。`mail_cases.extract_facts` 两种方式都支持。

### D-20261207-address-keys-guarded 地址、域名只在“该雇主只有这一个已投申请、发件方不是别的案卷里的第三方、邮件没点名别的申请的雇主”时才是确定的键
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 地址说明的是“哪个雇主”，不是“这个雇主的哪个申请”；同一个招聘人员会为同一雇主的第二个申请写信，同一家供应商会为多个雇主工作。不加条件，手动挂一次就可能把以后别的申请的信都挂错。编号和会话是申请自己的，不受这个限制。
- rejected: 地址一律是确定的键（会挂错同一雇主的第二个申请）；地址一律不是确定的键（做不到“手动挂一次后同一发件人自动归属”）；只信手动挂学到的地址（旧匹配器归属正确的雇主地址占大多数，丢掉可惜）
- paths: backend/autoapply/mail_cases.py

### D-20261207-party-overrides-name 另一个案卷把发件方列为第三方（或正在等它）、而旧匹配器的选择只靠雇主名时，不直接采用旧答案，交给模型在候选里选
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 这正是 `_RECRUITING_PARENTS` 处理的情况：母公司测试中心的信按名字属于母公司，按案卷属于正在等它的子公司申请。不这样做，删掉手写表后这类信会被挂到母公司自己的申请上。旧答案仍在候选里；没有模型或模型证据不足时去问申请人，不会挂到别处。
- rejected: 旧答案永远优先（删表后母子公司场景挂错）；案卷依据永远优先于旧答案（会改动大量原本正确的按名归属）
- paths: backend/autoapply/mail_cases.py

### D-20261207-case-file-schema-accepted 案卷表 `mail_case_entries` 与 `mail_events.facts` / `placement` 两列按已实现的形状接受（取代 D-20261207-case-file-schema）
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: 负责人 2026-12-07 答 Q1（经 lead 转达）：“the schema as built is accepted”。
- paths: backend/autoapply/models.py, backend/autoapply/db.py, backend/autoapply/mail_cases.py

### D-20261207-facts-in-same-call 事实在 triage 的同一次模型调用里读出（取代 D-20261207-facts-in-triage）
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: 负责人 2026-12-07 答 Q2（经 lead 转达）：“facts are read in the same model call as triage”。
- paths: backend/autoapply/mail.py, backend/autoapply/prompts.py

### D-20261207-replay-both-modes 回放报告 oracle 和 self 两种口径
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: 负责人 2026-12-07 答 Q3（经 lead 转达）：“the replay reports both modes”。
- paths: scripts/mail_replay.py

### D-20261207-replay-threshold 回放验收：原本挂对的邮件 0 封挂到别的申请；15 封手动挂的至少 10 封被新逻辑挂对
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: 负责人 2026-12-07 答 Q5（经 lead 转达）：“zero mails that were placed right go to a different application, and at least 10 of the 15 hand-linked mails are placed right by the new logic”。
- paths: scripts/mail_replay.py

### D-20261207-parent-table-removed 删除 `_RECRUITING_PARENTS` / `recruiting_parent` / related 分支；改写 `test_parent_and_provider_mail_lists_subsidiary_beyond_sixty_choices` 的 4 处断言为经案卷达到同样效果；测试和 `mail_identity.py` 里的真实雇主名换成虚构名
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: 负责人 2026-12-07 答 Q6（经 lead 转达）：批准删除并改写这 4 处断言，真实雇主名换成虚构名（`.example` 域名）。
- paths: backend/autoapply/mail_identity.py, backend/autoapply/mail.py, backend/autoapply/api/main.py, tests/test_mail_match.py

### D-20261207-receipt-completes-step 第三方的“已收到你的材料”= 申请人在该轮的这一步已完成、等结果，并关闭要求这一步的卡片；申请状态不变
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: 负责人 2026-12-07 答 Q7（经 lead 转达）：“marks the applicant's step of that round as done, result awaited, and closes the card that asked for it; the application's status does not change”。
- paths: backend/autoapply/mail.py, backend/autoapply/mail_recruitment.py

  开关是 `mail.receipt_completes_step()` 一个函数（False：只把邮件挂到该轮，不改轮次）。

### D-20261207-keys-disagree-ask 确定的键指向不同申请（会话 vs 编号，或任意两个键）时不挂、不问模型，带着两个候选和理由 `conflict` 去问申请人
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: Agent C 在真实数据副本上回放发现的唯一一封挂错：会话属于申请 X，邮件里有同一雇主申请 Y 的招聘编号，新逻辑按编号挂到 Y；旧匹配器因两者冲突不挂。lead 给出规则：键冲突时去问。
- rejected: 编号永远优先于会话（就是那封挂错的原因）；会话永远优先（同一会话里雇主可能转到另一个职位）
- paths: backend/autoapply/mail_cases.py

### D-20261207-address-not-for-foreign-employer 邮件点名了一个雇主、而它不是该申请的（雇主、投递表单、案卷里的机构/第三方/等待）时，地址和域名不作为确定的键
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 已有测试 `test_mail_from_before_the_program_read_it_is_read_back_to_before_the_first_application` 里，一个共用发件地址（jobs@）为三个雇主发信；接入后按地址把另一个雇主（程序里没有它的申请）的拒信挂到了第一个申请上、状态变成 rejected。`contradicted` 只看“点名的是不是别的申请的雇主”，漏了“点名的雇主根本没有申请”。
- rejected: 只靠 `contradicted`（上述挂错）；共用地址一律不当键（做不到手动挂一次后自动归属）
- paths: backend/autoapply/mail_cases.py

### D-20261207-card-suggestion-held 卡片的“预选”只来自旧匹配器对存档邮件的答案；案卷因冲突或另一案卷点名发件方而没有采用的选择不预选，只排在前面并显示理由
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: contract 第 11 条建议 `suggested` 取 `placement.suggested`；但 `ambiguous` / `conflict` 恰恰说明另一个申请同样符合，预选会把申请人引向其中一个。母子公司场景里旧匹配器的答案（母公司）正是错的那个。
- rejected: 预选 `placement.suggested`（见上）
- paths: backend/autoapply/api/main.py

### D-20261207-hint-only-without-candidates 保留 `mail.model_match_hint`，只在案卷没有任何候选（`no_candidate`）时调用，结果只用于排序
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: contract 第 6 条要删除它，但受保护测试 `test_mail_match.py::test_small_model_can_suggest_an_unresolved_mail_without_applying_it` 直接调用它并断言到达时的提示（`asks["match_hint"]`）。`associate` 的模型步骤只在有候选时调用；没有候选时这是唯一的提示。每封邮件仍最多一次归属调用（`decide` 或它，二选一）。
- rejected: 删除（受保护测试的断言要改，属 C 档）
- paths: backend/autoapply/mail.py
