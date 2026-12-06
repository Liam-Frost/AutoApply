# 决策记录：邮件按申请的案卷归属

本轮迭代过程中做出的决策。只追加：要改变一条决策，把它的 `status` 改为 `superseded`，再追加一条新的。

### D-20261207-case-file-schema 案卷存为新表 `mail_case_entries`，`mail_events` 加 `facts`、`placement` 两列；申请自己的记录不存、现读
- tier: C
- decided_by: agent
- reviewed: false
- status: open
- rejected: 不建表、案卷全部从 `mail_events` 现算（无法记住“申请人说这个地址不是这个申请的”，以后也无法让申请人编辑案卷）；把申请的雇主名、编号也存进表（会和申请记录不一致）
- paths: backend/autoapply/models.py, backend/autoapply/db.py, backend/autoapply/mail_cases.py

  按 lead 的指示已先实现（只加表、加列）。形状见 contract“数据模型”。等负责人确认（gap-scan Q1）。

### D-20261207-facts-in-triage 第一步的事实并入 triage 的同一次模型调用，定性的第二次调用只在案卷改变含义时发生
- tier: C
- decided_by: agent
- reviewed: false
- status: open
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
