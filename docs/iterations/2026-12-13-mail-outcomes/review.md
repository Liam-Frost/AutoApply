---
id: 2026-12-13-mail-outcomes
depth: standard
round: 2
reviewer: Codex / GPT-6
---

# 审查结果：招聘邮件结果与验证提醒

## 结论

第二轮通过，可按合同进行本机交付。8 项阻断和 2 项重要发现均已处理，无拒绝或推迟的发现。首轮中历史预演有 C-1、C-2 两项缺口，独立验收 AC-3 有一项失败，见 C-5。首轮原始证据保留在下文。

## 第二轮复核

合同层确认 C-1 和 C-2 原场景已消除。旧记录按预演的当前动作筛选，只有明确指定且适用的邮件可补证，不可用时禁止凭旧引句继续执行。预演与批准值使用同一份有序待办编号列表。命令入口覆盖缺旧信号、忽略、原信获取失败和等量替换待办。

代码层独立复测原有 10 个场景，均通过。F-1 先核对对象和更正、补件、重考等上下文。F-2 保留按周获取，整段进展处理后才判定申请级结果，缺页保留复核，中断不提交待决结果。F-3 保留 HTML 回复引用边界，兼顾被压成一行的转述标记。

F-4 和 F-5 在本轮另发现正文写明地点、抽取只给出基础名的变体。主审补入主题与当前正文共用的限定词核验。8 个交叉用例修前复现 6 项，修后全部通过。联合原阻断场景复跑 32 项通过。此最后一步由主审验证，未另开第三轮。

C-3 和 C-4 的行为取舍已登记到 [决策记录](decisions.md)，请求与失败处理见 [操作说明](operations.md)。前端补充实际确认、取消、版本传递及稍后提醒的事件测试。临时副本未带仓库的 Vitest 配置，主目录复跑时不能直接导入 Vue。改用已有编译器装载真实组件，保留所有断言。C-5 原失败函数在独立桌面按两个浏览器后端重跑，2 项通过。未改接管测试、参数或接管代码，未确定偶发失败的原因。

最终在主目录运行 `node scripts/workflow/verify.mjs --iteration 2026-12-13-mail-outcomes`，退出 0。AC-1 通过 194 项，AC-2 通过 377 项，AC-3 通过 954 项、跳过 3 项，含原接管测试通过。AC-4 通过，另用双工作进程核实 34 个文件共 529 项。AC-5 中英法均为 100%。AC-6 构建通过，保留 500 kB 分块警告。AC-7 共 192 个片段、5 个待发布、11 个发行版，0 错误、0 警告。专项不重复计入合计。

## 发现

### 合同层

#### C-1 旧拒信被列为待复核时，指定补证仍可能被跳过

- 级别为 blocker。对应 `contract.md:46,49`、`scripts/mail_outcomes.py:54-65`、`backend/autoapply/mail_outcomes.py:47-55,237-250`。
- 已复现。合成两封已关联的普通拒信，第一封没有旧信号，第二封存有 `disposition=review`，两封都缺引句。预演对两封均返回 `review`。显式指定两个 `--original` 时仅对第二封调用取信函数，第一封没有诊断提示。未保存信号的旧拒信形态也见 `tests/test_mail_outcomes.py:467-476`。
- 建议按当前只读预演结论和显式 ID 筛选可补证邮件，保留人工决定与已处理记录的保护，明确告知未读取的原因。用合成信箱覆盖命令入口。

#### C-2 预演无法列出将停用的待办

- 级别为 blocker。对应 `contract.md:49`、`backend/autoapply/mail_outcomes.py:251-255`、`backend/autoapply/reminders.py:563-573`。
- 已复现。分别把两组不同的待办交给同一拟拒绝记录，令牌不同，但除令牌以外的输出完全一致。预演仅给出总数，负责人无法逐项核对哪些待办会停用。令牌能阻止集合变化后沿用原批准。
- 建议保留总数并一并返回参与令牌计算的有序本地待办 ID，避免输出待办正文。测试应核对等量替换后的可见差异和旧令牌失效。

#### C-3 需要登记历史操作与结果判定中的取舍

- 级别为 major。对应 `decisions.md:13-43`、`scripts/mail_outcomes.py:27-36,44-80`、`backend/autoapply/mail_recruitment.py:94-115,208-253`。
- 代码先核对所有批准项，再逐封提交。若第二封在两次核验之间变化，第一封可能已提交。操作人需要知道如何重新预演剩余项。其余取舍及定位见第 2 节。
- 建议在迭代决策中登记适用范围、失败后保留的结果和重跑方式。

#### C-4 复核请求的兼容条件缺少配套说明

- 级别为 major。对应 `backend/autoapply/mail_recruitment.py:749-755,767-791`、`backend/autoapply/api/main.py:1184-1190,1305-1314`、`decisions.md:29-35`。
- 旧客户端直接对结果信号发送 `ignore` 没有版本值时会收到 422。携带旧版本会收到 409。调用方仅看本轮说明无法确定何时应重新拉取版本、何时需要纠正请求。
- 建议在允许修改的迭代文档内说明复核、撤销和解除关联的请求字段、版本来源及失败处理。

#### C-5 独立复验中 AC-3 未通过

- 级别为 blocker。对应 `docs/iterations/2026-12-13-mail-outcomes/contract.md:78,88`。
- 实测 `tests/test_takeover.py::test_a_window_closed_before_anything_was_done_keeps_nothing[nodriver]` 失败。报告尾部没有具体断言，无法由此归因为邮件变更或环境波动。
- 建议在隔离桌面复现该项，保留断言和复验分组，修复后重跑合同检查。

### 代码层

按 standard 深度检查合同确认后的 `work.diff` 和直接调用链。以下五项均以合成岗位、邮件、内存 SQLite 和替代的收信、分类、通知函数复现，执行了实际的 `track` 或 `read_back`、状态写入和待办清理。未连接邮箱、外部模型或真实数据库，未实测客户端和通知送达。全量验收由合同层负责。

#### F-1 单轮失败和已撤回的拒绝表述导致整份申请结案

- 级别：blocker
- 位置：`backend/autoapply/mail_recruitment.py:218–236`
- 失败场景：收到“您的申请未通过本轮测试，可再次参加。”，分类为测评，结果明确为 `scope=round`、`result=failed`。中文模式命中“申请未通过”，`declines` 将范围改成整份申请。实际申请变为 `rejected`，待办变为 `done`。补件通知“您的申请材料未通过审核，请补交成绩单。”也会在分类误报时通过该检查。
- 英文反例为 “Your application was not selected for this placement. This was a mistake. We would like to invite you for a technical interview.”。分类器误报整份拒绝、选中首句时，后文的更正和技术面试邀请均未阻止结案。补读后实测为 `rejected`，待办为 `done`。
- 建议修法：约束否定谓词所指的对象。明确的单轮结果和重考、补件说明不能单凭“申请”一词升级为整份拒绝。后文更正决定、邀请继续面试或范围相冲突时转复核。

#### F-2 补读跨周时先执行旧拒信，随后到达的面试无法生效

- 级别：blocker
- 位置：`backend/autoapply/mail.py:1585–1602`，调用处 `mail.py:1564–1572`
- 失败场景：同一申请在第 T 天收到拒信，第 T+1 天收到明确的面试邀请。补读从 T−2 天开始时，申请进入 `interview`，待办保持开启。只将起点改成 T−6 天，邀请便落在下一批。前一批先执行拒信并停用待办，后一批将面试记为 `applied`，申请却仍为 `rejected`，待办已关闭。
- 建议修法：将待决的申请级结果保留至整个补读区间的进展都已入库，再按原信时间核验并结案。未读完整的区间保留复核。

#### F-3 纯 HTML 回复中的旧拒信成了新决定

- 级别：blocker
- 位置：`backend/autoapply/mail_recruitment.py:94–115`，正文来自 `mail.py:378–382`
- 失败场景：当前正文为 “We are pleased to move to the next stage.”，之后是 `gmail_quote` 中的 “On Monday someone wrote:” 和 `blockquote` 内的旧拒信。Gmail 纯 HTML 降级为一行，行首匹配漏掉引用边界。分类误选旧句时，系统把 “On Monday someone wrote: …” 保存为新决定的依据，拒绝申请并关闭待办。
- 建议修法：在 HTML 转纯文本时保留明确的引用边界，使分类、取句和岗位核验只使用当前来信。压平后仍可识别的转述标记也应阻止引用生效。

#### F-4 仅命中岗位基础名就能拒绝地点不同的申请

- 级别：blocker
- 位置：`backend/autoapply/mail_outcomes.py:76–91`，候选生成见 `mail_cases.py:708–723`
- 失败场景：系统仅有 `Prototype Systems Designer (West)`，拒信主题明确写 `Prototype Systems Designer (East)`。分类器未返回岗位名和岗位列表时，候选匹配只核对去括号的基础名，却把唯一的 `title` 标签作为结案依据，实际拒绝了 West 并停止其待办。给出 East 的完整岗位名时同一封邮件会转复核。
- 建议修法：自动结案依赖标题归属时，要求能核验完整岗位及已有的限定词。仅有宽松的标题候选且缺少其他唯一依据时转复核。

#### F-5 单轮判定绕过了已知的岗位冲突

- 级别：blocker
- 位置：`backend/autoapply/mail_outcomes.py:126–133`
- 失败场景：West 岗位有编号 1 的在线测评。邮件主题和分类器均明确为同名 East 岗位，正文为 “You failed assessment 1.”，轮次类型和编号均已提取。宽松匹配先选出 West，`evaluate` 在检查岗位矛盾前就返回 `round`，实际将 West 的测评改成 `failed` 并关闭其待办。
- 建议修法：把明确岗位冲突和多岗位检查移至自动单轮写入之前。归属有疑点时先复核，确认归属后再解析轮次编号。

```wf-findings
# id | severity | location | disposition
F-1 | blocker | backend/autoapply/mail_recruitment.py:232 | fixed
F-2 | blocker | backend/autoapply/mail.py:1602 | fixed
F-3 | blocker | backend/autoapply/mail_recruitment.py:103 | fixed
F-4 | blocker | backend/autoapply/mail_outcomes.py:91 | fixed
F-5 | blocker | backend/autoapply/mail_outcomes.py:126 | fixed
C-1 | blocker | scripts/mail_outcomes.py:61 | fixed
C-2 | blocker | backend/autoapply/mail_outcomes.py:254 | fixed
C-3 | major | scripts/mail_outcomes.py:73 | fixed
C-4 | major | backend/autoapply/mail_recruitment.py:785 | fixed
C-5 | blocker | docs/iterations/2026-12-13-mail-outcomes/contract.md:88 | fixed
```

## 合约审查

### 1. 项目宪章

未发现违反宪章的改动。核对了 `backend/autoapply/mail.py:128-175,219-230` 的 Gmail 只读取信与预演期间的凭据处理，`backend/autoapply/verification_recovery.py:202-230` 的提醒计时和继续条件，以及 `backend/autoapply/mail_outcomes.py:194-223` 的拒绝与更正。差异未修改数据库结构、IMAP、发信权限、提交确认或生成文件。新增测试使用虚构记录和替换的收信、模型与通知接口。两项可感知变更各有一个三语片段。

### 2. 未登记的决策

`decisions.md:13-43` 已解释缺投递日期、原文与唯一岗位、当前记录核验、同批进展优先。下列选择在差异中可见，建议按 C-3 补记。

- `backend/autoapply/mail.py:644-648`、`backend/autoapply/mail_recruitment.py:94-115,208-253`、`backend/autoapply/mail_outcomes.py:47-65`。全部分类共用当前正文边界和编号，最多读取 8000 字符，回复标题不参与编号。即便没有模型选句也可采用首个明确拒绝句。旧引句达到 300 字符或新证据超过 600 字符时转复核。同版本结果无补证时直接复用。
- `backend/autoapply/mail_outcomes.py:72-96,105-138`、`backend/autoapply/mail_cases.py:524-528`。岗位限定可省略但不能双方相异，标识符命中优先于标题。人工确认允许缺证据或自动判定有疑点，仍限于活跃申请，排除多选、单轮和岗位级结果。
- `backend/autoapply/mail.py:1132-1138,1699-1705`、`backend/autoapply/mail_outcomes.py:194-223`。已拒申请跳过旧路径的摘要更新和相应提醒。历史补读对未归属的普通拒信不建选申请卡片。确认统一改为拒信类别，撤销后保留该类别、将结果标成忽略。
- `scripts/mail_outcomes.py:27-36,50-80`、`backend/autoapply/mail.py:219-228`。按 ID 补证限 Gmail，校验主题和发件人前缀，失败时回到已存证据。先核对整组选项，再逐封加锁、复核、提交。中途变化可留下已提交的前缀，重跑前需重新预演。
- `backend/autoapply/mail_outcomes.py:168-191,207-213`、`backend/autoapply/applications.py:602-614`。复核版本绑定申请、邮件、最新事件和轮次，新增关联邮件也会使撤销入口失效。解除关联仅在传入版本时校验，与结果复核的必传规则不同。

### 3. 过期的文档

无表或列变更。接口缺口见 C-4。复核列表增加 `scope`、`outcome`、`can_reject`、`revision` 等字段。详情增加 `rejection_correction` 与 `can_reassign_to_round`，见 `backend/autoapply/applications.py:495-509`。撤销使用更正对象的版本，其他结果复核使用当前信号的版本。差异中的决策及状态文件没有说明请求兼容边界。未据此推断仓库其他文档的内容。

### 4. 验收证据

2026-12-13 16:52 至 17:07 在 AutoApply-New 独立运行 `node scripts/workflow/verify.mjs --iteration 2026-12-13-mail-outcomes`，退出码 1。报告确认 Windows 测试桌面隔离。以下为修复前首轮结果。

| 检查 | 结果 | 用时 | 输出摘要 |
|---|---|---:|---|
| AC-1 | 通过 | 24.4 秒 | 129 通过 |
| AC-2 | 通过 | 338.9 秒 | 377 通过，292 警告 |
| AC-3 | 失败 | 539.4 秒 | 888 通过，3 跳过，1 失败，177 警告。失败项详见 C-5 |
| AC-4 | 通过 | 3.3 秒 | 34 个工作进程，报告尾部未列出测试总数 |
| AC-5 | 通过 | 0.5 秒 | 中英法三语均为 100% |
| AC-6 | 通过 | 1.7 秒 | 构建产物有分块超过 500 kB 的警告 |
| AC-7 | 通过 | 0.6 秒 | 192 个片段，其中 5 个待发布，11 个发行版，0 错误、0 警告 |

另从本轮差异提取命令入口和预演函数，用内存对象替代数据库及取信函数，未连接外部服务。C-1 的两封待复核信都在请求中，实际只调用了一次取信函数。C-2 固定拟拒绝结论和复核版本，替换同样数量的待办，只观察到令牌变更。这两个探针分别验证命令筛选和预演输出。

### 5. 改动清单之外的修改

无。逐一将 `work.diff` 的 32 个目标路径与 `contract.md:5-30` 的 25 个路径模式匹配，含尾部追加的 `decisions.md`、`state.md`。全部命中，`contract.md:32-38` 列出的 6 个受保护测试均未改变。本次审查文件也在迭代目录的允许范围内。

### 6. 检查漏掉了什么

- AC-1 对真实分类准确率的限制准确。另有命令层缺口。`tests/test_mail_outcomes.py:233-260` 直接传入原文并断言待办数量，绕过命令的取信筛选和分笔提交。即使出现 C-1、C-2 也能通过。`tests/test_recovery_reminder.py:27-60` 直接检查到期任务的认领结果，未验证通知送达。
- AC-2、AC-3 的限制准确。两组按文件名分开，专项与全量会重复运行相同测试，不能相加为独立覆盖数。真实网站、模型和外部通知均在范围之外。
- AC-4 对视觉核查的限制准确。首轮 `frontend/tests/mail-outcomes.test.js:5-15`、`frontend/tests/recovery-reminder.test.js:7-23` 只验证疑点文案和固定状态的服务端渲染。若移除 `frontend/src/views/RecruitmentPipeline.vue:243` 的版本传递或 `frontend/src/components/VerificationRecovery.vue:19` 的提醒事件绑定，这两份新增测试仍能通过。建议补带版本的确认、取消和提醒事件断言。
- AC-5 的限制准确。翻译键覆盖不能证明动态状态名和操作后果在各语言下表达准确。
- AC-6 的限制准确。构建没有验证运行中的本机版本或切换后的服务健康。
- AC-7 的限制准确。片段校验不生成发行版，也无法评价发布说明是否完整解释行为变化。
- 人工项只见 `state.md:14-24` 记录的合成数据和三语无头验收。此处未独立复做界面、真实历史预览或部署。

## 负责人必读

- `backend/autoapply/mail_recruitment.py:101-280` 说明怎样从当前原文确认结果范围及冲突。
- `backend/autoapply/mail_outcomes.py:84-186` 决定何时允许人工确认，以及哪些状态和时序禁止自动结案。
- `backend/autoapply/mail_outcomes.py:215-246` 展示拒信落库和撤销后保留哪些信息。
- `scripts/mail_outcomes.py:50-100` 与 `backend/autoapply/mail_outcomes.py:247-286` 界定补证、预演、批准范围和逐封提交顺序。
- `backend/autoapply/verification_recovery.py:202-230` 区分手动提醒计时与继续投递的授权条件。

## 没有检查的部分

两项独立审查均未检查快照之外的既有修改，未接入真实邮箱或申请记录，未执行历史写入、滚动更新或发版。其后由执行者完成获准的只读补证、本机切换与定向历史修复，复查结果见 [本机交付](state.md#本机交付)。未验证真实模型总体准确率或外部提醒送达。

## PR #196 复查

- P1 已修复。声明测评未通过后明确否定整份申请被拒时，不能让否定句覆盖轮次证据。当前信件与历史补证共用否定判断，覆盖中英法。
- P2 已修复。旧结果缺少范围时，以原有引句与结果重新核实。只允许移动已经生效或已关联且范围明确的轮次证据。详情入口和重分配操作共用判定，不修改原始证据。
- 专项测试修复前 7 项失败、3 项通过，修复后 10 项通过。
