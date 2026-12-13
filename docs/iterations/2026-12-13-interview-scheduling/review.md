---
id: 2026-12-13-interview-scheduling
depth: standard
round: 1
reviewer: Codex / GPT-6
---

# 审查结果：面试确认与复核

## 结论

初审发现两项阻断，修复后已复查。以下发现保留初审时的行号和场景。两层审查均使用独立上下文，合成测试与浏览器实测由执行方完成。全部验收命令通过，其中 AC-2 需在脚本外单独完成。

## 发现

### C-1 无时区的确认信可以直接排期

- 级别：blocker
- 位置：`contract.md:33`，`backend/autoapply/mail_recruitment.py:155,346-350`，`tests/test_interview_scheduling.py:25-39,45-56`
- 失败场景：成功用例里的邮件只有不带偏移的日期时间，分类结果单独填入上海时区。时间文本命中原信，解析器也有可用时区，测试要求自动换算并写入日历。若实际是另一时区，用户会收到错误的面试时间。`backend/autoapply/mail.py:549-557` 允许依据办公室或签名地址给出时区，不能只凭分类结果有值判断面试时区明确。
- 建议修法：首次补充匹配要求用于换算的时区有原信依据。成功样本提供该依据，保留现有无时区正文并单独断言即使分类给出时区仍待复核，日程不变。

### C-2 自动关联、摘要排序和复核入口的选择未完整登记

- 级别：major
- 位置：`decisions.md:3-27`，`backend/autoapply/mail_recruitment.py:287-357`，`backend/autoapply/mail.py:1048-1058`，`frontend/src/views/RecruitmentPipeline.vue:84-91`
- 失败场景：同一轮有两封邀请时只认最新一封，较早发件人的确认会转人工。另一个轮次较新的非提醒邮件也能抑制当前确认摘要。维护者若只读决策记录，无法判断这两种结果是否符合预期。
- 建议修法：登记下列取舍及原因，保留人工复核标记。

### C-3 新增只读响应字段缺少具体约定

- 级别：minor
- 位置：`backend/autoapply/applications.py:239-243,280,494-497`，`contract.md:35`，`decisions.md:21-27`
- 失败场景：详情消费者若将邮件的字符串 message_id 当成复核 id，链接找不到指定邮件，会落到首封。
- 建议修法：在迭代记录写明 pending_recruitment_count 默认 0，mails[].review 为 null 或含内部数字 id、可空 reason 的对象，以及用于定位的 id。

### C-4 复核入口断开也能通过新增前端测试

- 级别：major
- 位置：`contract.md:66,70,75`，`frontend/tests/interview-scheduling.test.js:5-21`，`frontend/src/views/ApplicationDetail.vue:276-281,414-417`
- 失败场景：删除详情页的两处链接，或复核失败后错误移除提示，链接构造和文本映射测试仍会通过。
- 建议修法：补充组件交互或留存隔离浏览器验证证据，包含失败保留、成功清除以及两封待复核邮件中第二封的定位。

```wf-findings
# id | severity | location | disposition
C-1 | blocker | backend/autoapply/mail_recruitment.py:348 | fixed
C-2 | major | backend/autoapply/mail_recruitment.py:341 | fixed
C-3 | minor | backend/autoapply/applications.py:496 | listed
C-4 | major | frontend/tests/interview-scheduling.test.js:5 | fixed
F-1 | blocker | backend/autoapply/mail_recruitment.py:467 | fixed
F-2 | major | backend/autoapply/mail.py:1052 | fixed
F-3 | major | backend/autoapply/mail_recruitment.py:413 | fixed
F-4 | major | backend/autoapply/mail_recruitment.py:312 | fixed
```

## 修复后复核

- 最终版运行 node scripts/workflow/verify.mjs --iteration 2026-12-13-interview-scheduling。AC-1 为 22 passed，AC-2 在 900 秒时 ETIMEDOUT，AC-3 至 AC-6 通过。另在独立桌面直接运行 uv run pytest -q，1137 passed, 3 skipped, 469 warnings in 887.23s，退出 0。未修改任何检查。前端 npm test 共 32 个文件 513 项通过，三语覆盖 100%，构建有既有的大包提示。release.py validate 共 190 个片段、3 个待发布，0 错误 0 警告。
- 本机托盘滚动切换后，默认端口新接口与日历读回一致，待核对计数与数据库一致。主脚本内容与本机构建相同。新浏览器没有登录会话，未更改认证，使用相同前端构建和只读接口返回值在隔离无头页面核实详情时间及日历跳转，未保存页面或原始响应。

- 真实记录只读复查发现日历承载的开放待办仍会被详情误报为待选时。按活动面试事件编号区分后，两份前端专项 15 项通过。再次运行下述三语流程，核对原待办入口消失、详情时间范围可点击，实测链接打开对应日历页面。

- C-1 已核对原文及转换时刻的偏移。未提供时区、偏移不符、当地时间有歧义、只写 CST 等缩写均交人工。C-2、C-3 的决策与响应字段说明见 decisions.md。
- C-4 在临时合成库用无头 Chromium 核对中文和法文 1280px、英文 390px。均从列表聚焦首封，进入邮件页点击第二封，核对焦点，模拟一次 422 后两封和错误提示均保留，再忽略第二封并关联第一封。刷新后提示消失，申请摘要与日历均更新，日历接口只有一场，提醒已启用。无页面脚本错误。
- F-1 已由审查者静态复核，原信归入历史，保留新安排。F-2 较新普通信参与摘要顺序判断。F-3 终态前后台均不允许应用面试排期。F-4 严格比较岗位文字并保留技术符号。上述场景已加回归，首次修复后两份面试相关测试 35 项通过，其后增加了缩写与重复确认。

## 合约审查

### 1. 项目宪章

- 未见违反。核过邮件读取和投递权限、库结构、隐私、外部调用、发行生成物及片段。新增样本使用虚构雇主、保留域名和替换的取信及分类函数，包含 b6aa 变更片段。

### 2. 未登记的决策

- C-2。已登记批量读取和复用复核操作。尚缺的匹配取舍包括限定面试类型，按全部相容未关闭轮次判断唯一性，拒绝带轮次编号或已知会话的补充匹配，只取最新生效邀请，限定标题尾缀格式和编号一致性，只接受未来时间，允许零个或一个未定期待办（`backend/autoapply/mail_recruitment.py:287-357,425-428`）。
- 摘要以跨轮次、严格较新的已应用非提醒邮件为界，时间缺失或相等不会触发此处保护，空摘要不覆盖（`backend/autoapply/mail.py:1048-1058`）。
- 复核入口优先于下一动作，目标消失时聚焦首封，未知原因按轮次不明显示（`frontend/src/views/ApplicationsView.vue:276-282`，`frontend/src/views/RecruitmentPipeline.vue:84-91`，`frontend/src/recruitment.js:70-82`）。

### 3. 过期的文档

- C-3。未改数据库结构。响应字段和复核标识的具体类型在本次文档变更中未说明。新增信号 time_quoted 对既有记录缺省时按证据不足处理（`backend/autoapply/mail_recruitment.py:155,348`）。

### 4. 验收证据

- 实跑 `node scripts/workflow/verify.mjs` 退出 2，检测到 3 个活动迭代，提示传入 `--iteration <id>`。该次没有执行 AC-1 至 AC-6。执行方已在运行指定迭代的验证，待补原始结果。未把环境选择错误计作产品用例失败。
- `git diff --check HEAD` 无输出。未跟踪文件另行阅读。

### 5. 改动清单之外的修改

- 对照 `contract.md:5-26`，字面范围外有 `docs/decisions/briefs/D-20261213-interview-scheduling.md` 和 `docs/governance/DECISION_INDEX.md:12-14`。前者是合同第 48 行所依赖的决策简报，后者仅增加本轮三条决策的索引。两者均为工作流要求的记录，未发现越界实现或受保护测试改动。

### 6. 检查漏掉了什么

- AC-1 已说明不验证真实模型。C-1 还显示成功样本把缺乏依据的时区当成正确输入。第 49-57 行只验证同一消息重复接收和提醒存在，未验证不同消息重复确认的提醒数量或提交前是否触发。第 87-110 行验证关联重试，未覆盖人工新建。
- AC-2 对外部服务和真实送达的限制准确。全量测试本身不能证明历史数据未被重放。
- AC-3 除布局和设备外，新增用例未覆盖实际点击、跳转、处理和刷新，见 C-4。
- AC-4、AC-5、AC-6 所述边界准确。翻译完整性不能证明原因映射正确，构建不能证明托盘运行版本，片段格式不能证明行为兑现。
- 人工检查的屏幕及邮箱限制合理。本轮合同审查未独立复现浏览器、回退版本和托盘切换。

## 负责人必读

- `backend/autoapply/mail_recruitment.py:319-358` 决定哪些确认应自动排期，哪些留给人工判断。
- `backend/autoapply/mail.py:1048-1058` 决定迟到的确认能否覆盖其他轮次的摘要。
- `tests/test_interview_scheduling.py:25-56` 对比原信与分类结果中时区的来源。
- `frontend/src/views/RecruitmentPipeline.vue:84-91` 核对指定邮件消失后的焦点去向。

## 没有检查的部分

- 未访问真实邮箱、外部服务或个人申请记录，未进行投递、部署或发版。代码质量由另一层审查。

## 代码审查

Codex / GPT-6，standard，第 1 轮。行号基于本轮开始时的差异。静态核对了工作树差异、两份新增专项测试、b6aa 变更片段和直接调用路径。未运行测试、浏览器或外部服务，未审查生成文件和后续修复。

### F-1 复核旧信会把面试时间改回去

- 级别为 blocker。
- 位置在 `backend/autoapply/mail_recruitment.py:421,467,571-574`、`backend/autoapply/mail.py:1052-1058`。
- 较早的确认因发件人不同而待复核，随后同轮的新确认已更新日历。此时手动关联旧信会跳过顺序检查，强制把待办日期改回旧时间，而摘要仍保留新确认。用户看到两个不同的时间。
- 建议在人工关联时也检查同一轮已有的较新排期，过期确认只作历史关联，或拒绝本次操作并保留待复核状态。

### F-2 后归入的旧确认会覆盖较新的录用摘要

- 级别为 major。
- 位置在 `backend/autoapply/mail.py:1052-1058,1105`。
- 申请收到录用邮件后，普通邮件处理路径已把录用信息写进摘要。随后补录较早的同一面试邀请线程中的确认，录用状态允许继续处理该确认。排序查询只识别标记为 applied 的招聘信号，漏掉写入摘要的普通录用邮件，导致摘要退回面试。
- 建议在判断摘要是否可更新时，一并考虑由普通邮件路径写入的较新事实。

### F-3 终态申请的复核仍可建出没有日程的已排期轮次

- 级别为 major。
- 位置在 `backend/autoapply/mail_recruitment.py:413-415,449-456`、`backend/autoapply/mail.py:1018`、`frontend/src/views/RecruitmentPipeline.vue:473,485-487`。
- 已拒绝的申请又收到面试确认时会转入复核。用户点击新建后，人工决定绕过终态判断，生成已排期轮次并清空复核，日程写入却因申请已终止而提前返回。
- 建议在后端禁止对终态申请生效新的面试安排，界面隐藏此时不可用的操作，保留忽略入口。

### F-4 岗位比较会合并不同技术方向

- 级别为 major。
- 位置在 `backend/autoapply/mail_recruitment.py:312`、`backend/autoapply/mail_identity.py:18-20`。
- 系统内只有同一招聘人发来的 C++ Developer 邀请时，另一线程中 C# Developer 的确认可因词元完全相同而归入该申请。补充判断再次使用丢弃加号和井号的分词，两个岗位都变成 c 和 developer，导致自动排期。
- 建议对补充匹配单独保留技术名中有意义的加号和井号，出现差异则交给人工复核。
