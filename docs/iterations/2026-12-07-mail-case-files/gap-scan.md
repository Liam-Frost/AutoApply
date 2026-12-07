---
id: 2026-12-07-mail-case-files
---

# Gap Scan：邮件按申请的案卷归属

在写 Contract 之前对 Brief 做一次盲点扫描。它只列出未知，不给实现方案。下面每个问题都是 `status: open`，没有替负责人作答；“建议”只是 agent 的倾向，供负责人参考。

## 1. 缺失信息

- **回放时邮件正文从哪里来。** `mail_events` 只存了 subject、summary（中文摘要）、sender、company_guess 等，没有正文。回放要么只用存下来的摘要（模型读到的是摘要，和到达时不一样），要么按 message id 只读地从邮箱重新取正文（邮箱不被修改，但真实正文会再送一次给 AI 服务，和到达时一样）。status: open
- **回放是否调用真实的 AI 服务，以及预算。** 333 封邮件 × 每封 1–3 次小模型调用。status: open
- **“明显上升”的阈值。** 验收 (a) 需要一个数字（例如归属正确数至少增加 N 封，或未归属的 90 封里至少 X% 被正确归属）。status: decided（负责人 2026-12-07，见 decisions.md `D-20261207-replay-threshold`）
- **案卷里“在等什么”何时过期。** 现在只在等的那一方来信时关闭；一个永远不来的等待会一直留在案卷里，持续影响候选排序。status: open

## 2. 冲突与取舍

- **“原来对的一封也不能挂错”与“母子公司场景要改挂”。** 旧匹配器按雇主名把母公司测试中心的信放到母公司自己的申请上（`_RECRUITING_PARENTS` 存在之前就是这样）；要让它去子公司的申请，就必须在某些情况下不采用旧匹配器的答案。已实现的规则：只有当**另一个**申请的案卷把发件方列为第三方或正在等它、而旧答案的案卷里没有任何同类依据时，才不直接采用旧答案，交给模型在候选里选（旧答案也在候选里）。这可能让极少数原本对的归属变成“去问申请人”（不是挂错），会体现在回放指标里。
- **成本与先归属后定性。** 先归属后定性意味着同一封信可能要两次模型调用。建议：第一步的事实并进现有 triage 的同一次调用（`TRIAGE_SCHEMA` 加一个 `facts` 字段，值是 `mail_cases.FACTS_SCHEMA`），第二次调用只在案卷让这封信的含义不同（发件方是案卷里的第三方或被等待的一方）时才发生。
- **自动归属挂上的地址是否也当作确定的键。** 旧匹配器挂错的信会把错的地址带进案卷。已实现：自动挂和手动挂的地址都进案卷，但地址/域名只有在“该雇主只有这一个已投申请、发件方不是别的案卷里的第三方、邮件没有点名别的申请的雇主”时才是确定的键（决策 D-20261207-address-keys-guarded，B 档）。

## 3. 拒绝默认补全的假设

- 没有假设供应商的 “Received!” 在招聘轮次上应记成哪种事实（`completion`：申请人这一步做完、等结果；还是只是“关联”而不改轮次状态）。这影响轮次的下一步动作（等反馈 vs 提供材料）。status: decided（负责人 2026-12-07，见 decisions.md `D-20261207-receipt-completes-step`）
- 没有假设回放的案卷状态口径（见第 4 节 Q3）。
- 没有假设现有测试里出现的两个真实雇主名应如何处理（见第 4 节 Q6）。

## 4. 需要负责人确认的问题

- [C] Q1 数据模型：新表 `mail_case_entries` 和 `mail_events` 的两列 `facts`、`placement`（已按 lead 的指示先实现，见 contract“数据模型”）。是否接受这个形状？值得写决策简报：否（contract 里已写清）。status: decided（负责人 2026-12-07，见 decisions.md `D-20261207-case-file-schema-accepted`）
- [C] Q2 第一步事实抽取：并入 triage 的同一次调用（建议），还是单独一次调用（`mail_cases.extract_facts`）？值得写决策简报：是（涉及每封邮件的调用成本）。status: decided（负责人 2026-12-07，见 decisions.md `D-20261207-facts-in-same-call`）
- [C] Q3 回放口径：案卷按“之前邮件的最终归属（含后来的手动更正）”构建（teacher forcing，偏乐观），还是按“新逻辑自己的归属”构建（自喂，更接近真实）？建议两种都报。status: decided（负责人 2026-12-07，见 decisions.md `D-20261207-replay-both-modes`）
- [C] Q4 回放的正文来源和是否调用真实 AI、预算（第 1 节）。status: open
- [C] Q5 验收 (a) 的阈值数字。status: decided（负责人 2026-12-07，见 decisions.md `D-20261207-replay-threshold`）
- [C] Q6 测试断言变更：`tests/test_mail_match.py::test_parent_and_provider_mail_lists_subsidiary_beyond_sixty_choices` 依赖 `_RECRUITING_PARENTS`，删除这张表后它的 4 处断言必然失败（见 contract“需负责人批准的断言变更”）。另外这个测试和 `mail_identity.py` 里都写着两个真实雇主名，很可能是负责人自己投过的雇主——改写时是否换成虚构名字？status: decided（负责人 2026-12-07，见 decisions.md `D-20261207-parent-table-removed`）
- [C] Q7 供应商 “Received!” 在轮次上记成什么（第 3 节）。status: decided（负责人 2026-12-07，见 decisions.md `D-20261207-receipt-completes-step`）
- [B] Q8 案卷里“在等什么”的过期规则（第 1 节）。status: open
- [B] Q9 “这封信是哪个申请的？”卡片上显示的理由文字（i18n 键、措辞，按 `docs/ux-writing-glossary.md`）。由 Agent B 起草，负责人过目。status: drafted（Agent B 起草 `todos.mailReason.*` / `todos.mailWhy.*`，待负责人过目）

## 5. 风险点

- **第三方给多个雇主做事。** 同一家背景调查公司可能同时为两个申请工作；它的地址被一个案卷学到后，若另一个案卷也提到它，地址就不再是确定的键（已实现并有测试），但若另一个雇主的邮件**没有**提到它，供应商的信可能被挂到第一个申请上。回放要专门看这类变化。
- **展示名当机构名。** 旧邮件没有事实，回填时用发件人展示名和 company_guess 作为“写信机构”；展示名可能是人名。它们只参与候选排序，不是确定的键。
- **回放泄漏真值。** `CaseIndex.load(as_of=...)` 只读 `seen_at`/`received_at` 早于该邮件的条目，但条目来自最终归属（含事后手动挂）。自喂口径用 `CaseIndex.from_placements`。
- **事务。** `record_placed`/`learn_from_link`/`forget_mail` 写在调用方的事务里，必须和归属本身同一次写入，否则案卷和归属会不一致。
- **性能。** `CaseIndex.load` 每次读全部申请和案卷条目；`mail.track` 一轮只应加载一次，再用 `add_mail` 增量更新。
