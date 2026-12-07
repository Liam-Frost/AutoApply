# 决策记录：邮件按申请的案卷归属

本轮迭代过程中做出的决策。只追加：要改变一条决策，把它的 `status` 改为 `superseded`，再追加一条新的。

### D-20261207-case-file-schema 案卷存为新表 `mail_case_entries`，`mail_events` 加 `facts`、`placement` 两列；申请自己的记录不存、现读
- tier: C
- decided_by: agent
- reviewed: true
- status: superseded
- rejected: 不建表、案卷全部从 `mail_events` 现算（无法记住“申请人说这个地址不是这个申请的”，以后也无法让申请人编辑案卷）；把申请的雇主名、编号也存进表（会和申请记录不一致）
- paths: backend/autoapply/models.py, backend/autoapply/db.py, backend/autoapply/mail_cases.py

  按 lead 的指示已先实现（只加表、加列）。形状见 contract“数据模型”。等负责人确认（gap-scan Q1）。

### D-20261207-facts-in-triage 第一步的事实并入 triage 的同一次模型调用，定性的第二次调用只在案卷改变含义时发生
- tier: C
- decided_by: agent
- reviewed: true
- status: superseded
- rejected: 每封邮件单独一次事实抽取调用（成本加倍）；归属后对每封都重新定性（同上）
- paths: backend/autoapply/mail.py, backend/autoapply/mail_cases.py

  是建议，不是已做的决定（gap-scan Q2）。`mail_cases.extract_facts` 两种方式都支持。

### D-20261207-address-keys-guarded 地址、域名只在“该雇主只有这一个已投申请、发件方不是别的案卷里的第三方、邮件没点名别的申请的雇主”时才是确定的键
- tier: B
- decided_by: agent
- reviewed: true
- status: active
- why: 地址说明的是“哪个雇主”，不是“这个雇主的哪个申请”；同一个招聘人员会为同一雇主的第二个申请写信，同一家供应商会为多个雇主工作。不加条件，手动挂一次就可能把以后别的申请的信都挂错。编号和会话是申请自己的，不受这个限制。
- rejected: 地址一律是确定的键（会挂错同一雇主的第二个申请）；地址一律不是确定的键（做不到“手动挂一次后同一发件人自动归属”）；只信手动挂学到的地址（旧匹配器归属正确的雇主地址占大多数，丢掉可惜）
- paths: backend/autoapply/mail_cases.py

### D-20261207-party-overrides-name 另一个案卷把发件方列为第三方（或正在等它）、而旧匹配器的选择只靠雇主名时，不直接采用旧答案，交给模型在候选里选
- tier: B
- decided_by: agent
- reviewed: true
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
- reviewed: true
- status: active
- why: Agent C 在真实数据副本上回放发现的唯一一封挂错：会话属于申请 X，邮件里有同一雇主申请 Y 的招聘编号，新逻辑按编号挂到 Y；旧匹配器因两者冲突不挂。lead 给出规则：键冲突时去问。
- rejected: 编号永远优先于会话（就是那封挂错的原因）；会话永远优先（同一会话里雇主可能转到另一个职位）
- paths: backend/autoapply/mail_cases.py

### D-20261207-address-not-for-foreign-employer 邮件点名了一个雇主、而它不是该申请的（雇主、投递表单、案卷里的机构/第三方/等待）时，地址和域名不作为确定的键
- tier: B
- decided_by: agent
- reviewed: true
- status: active
- why: 已有测试 `test_mail_from_before_the_program_read_it_is_read_back_to_before_the_first_application` 里，一个共用发件地址（jobs@）为三个雇主发信；接入后按地址把另一个雇主（程序里没有它的申请）的拒信挂到了第一个申请上、状态变成 rejected。`contradicted` 只看“点名的是不是别的申请的雇主”，漏了“点名的雇主根本没有申请”。
- rejected: 只靠 `contradicted`（上述挂错）；共用地址一律不当键（做不到手动挂一次后自动归属）
- paths: backend/autoapply/mail_cases.py

### D-20261207-card-suggestion-held 卡片的“预选”只来自旧匹配器对存档邮件的答案；案卷因冲突或另一案卷点名发件方而没有采用的选择不预选，只排在前面并显示理由
- tier: B
- decided_by: agent
- reviewed: true
- status: active
- why: contract 第 11 条建议 `suggested` 取 `placement.suggested`；但 `ambiguous` / `conflict` 恰恰说明另一个申请同样符合，预选会把申请人引向其中一个。母子公司场景里旧匹配器的答案（母公司）正是错的那个。
- rejected: 预选 `placement.suggested`（见上）
- paths: backend/autoapply/api/main.py

### D-20261207-hint-only-without-candidates 保留 `mail.model_match_hint`，只在案卷没有任何候选（`no_candidate`）时调用，结果只用于排序
- tier: B
- decided_by: agent
- reviewed: true
- status: active
- why: contract 第 6 条要删除它，但受保护测试 `test_mail_match.py::test_small_model_can_suggest_an_unresolved_mail_without_applying_it` 直接调用它并断言到达时的提示（`asks["match_hint"]`）。`associate` 的模型步骤只在有候选时调用；没有候选时这是唯一的提示。每封邮件仍最多一次归属调用（`decide` 或它，二选一）。
- rejected: 删除（受保护测试的断言要改，属 C 档）
- paths: backend/autoapply/mail.py

### D-20261207-sending-window 程序正在提交某个申请时到达的“已收到申请”类邮件归到那个申请；同一雇主两个提交时间重叠则去问
- tier: B
- decided_by: agent
- reviewed: true
- status: active
- why: 网站在点击提交时发确认信，程序读完确认页才记 `submitted_at`，信常常比记录早几分钟（回放里 3 封同一雇主的确认信、1 封问卷、1 封确认信都是这样，信里没有职位名）。按状态变更记录（`application_events`）算出每次提交的运行区间：从提交前那次状态变更（最多 1 小时前）到记下提交的时刻，之后再给 5 分钟送达、之前 2 分钟时钟误差；运行还没结束（最后一次变更进入 recon/executing）也算。只对确认、info_request、assessment 这类点击时就发的信，只对邮件所指雇主的申请（employer/made_to/organisation/domain/address 理由）；两个申请的区间都含这封信、或职位名指向另一个申请时不挂（交给模型或申请人）。手动记的提交、由邮件改的状态没有可用的时间，不算。
- rejected: 以 `submitted_at` 为中心的对称时间窗（同一雇主 11 分钟间隔的两次提交里，必须把窗定在 8.6 到 10.8 分钟之间才能分开，太脆）；最近的一次提交（信晚到时会挂到下一个正在提交的申请）；对任何类别都用（别的申请的拒信可能恰好在提交时到达）
- paths: backend/autoapply/mail_cases.py

### D-20261207-title-reason 邮件写出了该雇主某个申请的职位名（括号里的内容可省）时，这是案卷依据 `title`；该雇主只有一个申请符合时直接归属
- tier: B
- decided_by: agent
- reviewed: true
- status: active
- why: 旧匹配器只在“写出的职位名与申请的完全相同”时按职位名放，而且雇主名对不上已知雇主时整段放弃；职位名写在摘要/正文里（工作流的每日摘要）、或申请的职位名带“(4-months contract)”这类括号时都放不了，新逻辑也没有把它当成依据（只是按名字排序，被“有案卷依据的候选”过滤掉）。只对邮件所指雇主的申请算（“Software Developer Co-op”是每个雇主的），职位名去掉通用词后至少两个词。与确定的键（编号、会话、地址）指向不同申请时按 D-20261207-keys-disagree-ask 去问。
- rejected: 职位名当成跨雇主的确定键（通用职位名会挂错雇主）；只交给模型（无模型时一封也放不了，而且被候选过滤丢掉）
- paths: backend/autoapply/mail_cases.py

### D-20261207-ended-is-no-rival 拒信不归到收到时已经结束（rejected/withdrawn）的申请，只要还有别的申请符合；结束时间按状态变更记录算
- tier: B
- decided_by: agent
- reviewed: true
- status: active
- why: 同一雇主两个职位名几乎相同的申请（一个带“(AI)”），拒信写的职位名两个都符合，其中一个早已被拒。按“现在的状态”判断在回放里会泄漏未来（被这封信拒掉的申请现在是 rejected），所以用 `application_events` 取邮件到达时的状态；没有变更记录时才用现在的状态。只作为两个以上候选之间的取舍（`by_record` 的职位名、`decide` 的对手），不单独挂信；`DECIDE_RULES` 加了一句同样的话。
- rejected: 用现在的状态（回放中会把正确的申请排除掉）；不处理（这类信永远要申请人选）
- paths: backend/autoapply/mail_cases.py

### D-20261207-record-dates 没有提交日期、但已是已投状态的申请（事后手动记录或导入）不按记录创建时间排除更早的邮件；只有日期没有时间的提交日期按整天算
- tier: B
- decided_by: agent
- reviewed: true
- status: active
- why: `eligible` 和旧匹配器都按 min(创建时间, 提交时间) 排除“申请开始前”的邮件。事后录入的申请创建时间晚于真正投递几周，它自己的两封测评邀请因此从候选里消失。提交日期是 00:00:00（手填的日期）时，那一天按申请人所在时区可能从前一天 UTC 下午就开始了，同一天的确认信被排除。改为 `mail.began_at`：无提交日期且已投 → 不限；整点日期 → 提前一天。
- rejected: 一律不按开始时间排除（会把早于程序自己创建的申请的旧邮件挂上去）
- paths: backend/autoapply/mail.py, backend/autoapply/mail_cases.py

### D-20261207-number-digits 带前缀的招聘编号（“ACME-482913”）也按它的数字部分（≥5 位）在邮件里找；职位名括号里的机构名算该申请的雇主
- tier: B
- decided_by: agent
- reviewed: true
- status: active
- why: 手动记录的申请把雇主名加在编号前，雇主的邮件只写数字，编号这个最强的依据就丢了。5 位以上的数字和已有的 4–12 位编号规则同样具体。一个职位挂在别的机构名下、括号里写着真正的雇主（数据里的“X Co-op (某公司)”），邮件只提那家公司时，`made_to` 理由和 `contradicted`/`foreign` 都把括号里的名字当成这个申请的。
- rejected: 让负责人改数据（同样的录入方式会再出现）
- paths: backend/autoapply/mail.py, backend/autoapply/mail_cases.py

### D-20261207-title-outweighs-thread 邮件写出的职位名属于该雇主的另一个申请时，会话（和只按雇主名的旧答案）不再决定归属：去问；读信时给出的职位名与会话所属申请不符时，会话不算依据
- tier: B
- decided_by: agent
- reviewed: true
- status: active
- why: 回放发现同一网站的自动确认信主题相同，邮箱把它们放进同一个会话，不管各自是哪个职位的；旧匹配器按会话把一封写明另一个职位名的确认信挂到了会话所属的申请上（真值说是邮件写明的那个）。与 D-20261207-keys-disagree-ask 同理：一个申请的会话/旧答案、另一个申请的职位名 → 不挂，两个都排在前面问申请人。读信（triage 的 job_title 或事实里的 job_titles）明确写出一个具体职位名、而它不是会话所属申请的职位名时，旧匹配器不拿会话补信息。
- rejected: 职位名直接压过会话自动挂（同一会话里雇主也可能真的换了职位，挂错的代价比问一次大）；不处理（旧匹配器会把整串自动确认信都挂到第一封的申请上）
- paths: backend/autoapply/mail_cases.py

### D-20261208-characterise-on-late-placement 事后归属的邮件（手动挂、`rematch_unplaced`、网站查到）在改状态、记轮次之前按所属申请定性；不调用模型，只用收据规则
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: PR #190 评审发现：两个申请都在等同一家供应商时，它的“Received!”先不归属、保留初读的 `confirmation`；之后由申请人或 `rematch_unplaced` 挂上时只有案卷学到，`_record` 把它当成雇主的确认（写确认证据、可能 submitted → confirmed），背景调查轮次仍开着。`mail.link` 里调用 `_characterise_stored`：以这封信之前的案卷（`CaseIndex.load(exclude_mail=...)`，等待还开着）调 `context_for` + `characterise`，改写 category/event/招聘信号，再走原来的轮次/状态路径。卡片上的点击不应等一次 AI 调用，收据规则（初读为确认 = 收据）已覆盖这个错误；模型只在到达时用。
- rejected: 调用小模型（点击卡片时多一次 AI 调用、可能失败）；只在 `by == "user"` 时定性（`rematch_unplaced` 走同一个 `link`，同样会错）
- paths: backend/autoapply/mail.py

### D-20261208-wait-recomputed-on-forget 取下一封信时，等待是否结束按仍挂在该申请上的信重新算
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: PR #190 评审发现：雇主的信建立 `waiting_for`，误挂的供应商来信把它关闭；取下或移走那封信后，等待行的 `source_mail_id` 是雇主的信，不会被撤回，`_upsert` 也只在更新的邀请晚于 `closed_at` 时重开，于是一直是关闭的。`forget_mail` 在把其余信重新记一遍之后，对每条已关闭的等待检查是否还有一封挂在该申请上的、被等一方在等待开始后发来的信（与 `record_placed` 关闭时的条件相同，抽成 `_ends_wait`）；没有就重开。
- rejected: 记下是哪封信关闭的（要加列，数据模型属 C 档）
- paths: backend/autoapply/mail_cases.py

### D-20261208-thread-before-party-round 第三方的信先按会话找轮次，“该类型唯一未关闭的轮次”只在会话找不到时才用
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: PR #190 评审发现：一轮测评已结束、同类型的新一轮已邀请时，供应商在旧一轮会话里发来的结果带 `via_party`，被放到唯一未关闭的新一轮上，跳过了能找到旧一轮的会话检查。`_identity` 里把 `via_party` 分支移到会话检查之后；编号、标识符仍在最前。
- rejected: 只在 `via_party` 分支里另查会话（同一检查写两遍）
- paths: backend/autoapply/mail_recruitment.py

### D-20261208-latest-message-for-keys 编号、职位名和模型引文只按最新一封（引用的旧信截掉）核对；事实里的编号也只保留最新一封里有的
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: PR #190 评审发现：`CaseIndex.reasons` 把整封正文（含引用的旧信）接回 `mail.text` 去找编号，只出现在引用旧信里的另一个申请的编号成了确定的键，把会话给出的正确答案变成 `conflict`。`reasons`、`titled` 改为只看 `mail.text`；`decide` 的引文按给模型看的 `mail.text[:3000]` 核对。事实在 triage 里按整封核对（contract），模型可能从引用部分抄出编号，所以 `mail.track` 在 `facts_from` 之后只保留在最新一封里出现的 `identifiers`（第三方、等待等其余事实不变）。
- rejected: 在 `facts_from` 里整体改为只按最新一封核对（改变 contract 规定的核对文本，第三方名常在被转述的旧信里）
- paths: backend/autoapply/mail_cases.py, backend/autoapply/mail.py

### D-20261208-replay-sent-threads-in-time 回放中程序自己发出的信的会话，到了发出时间才加入案卷
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: PR #190 评审发现：`CaseIndex.load(as_of=None, learned=False)` 在回放开始前就加入了所有已发 `Outgoing` 的会话，11 月 3 日发的回复决定了 11 月 1 日的信（未来信息）。回放脚本把这些 `source="application"` 的会话条目从载入的索引里取出，按 `sent_at` 排序，在回放到收到时间晚于它的信之前再加回（`mail_cases.py` 不改，contract 规定 C 不改它）。
- rejected: `load(as_of=最早一封)`（同时截掉了状态变更记录，`status_at`、发送区间会变）
- paths: scripts/mail_replay.py
