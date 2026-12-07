---
id: 2026-12-07-mail-case-files
title: 邮件按申请的案卷归属
phase: reviewing
updated: 2026-12-07
executor: claude-code / opus
prs: []
---

<!-- 这是一份“现状”文档：直接重写，不要越积越长。之后的会话只靠这一份文件接着干。 -->

## 进度

- brief、gap-scan、contract（draft）、decisions 已写。负责人 2026-12-07 答了 Q1、Q2、Q3、Q5、Q6、Q7（见 decisions.md）；Q4（回放正文来源与预算）、Q8（等待的过期规则）仍 open，Q9 的文字已起草待过目。
- Agent A（地基）：`mail_cases.py`、`models.MailCaseEntry`、`mail_events.facts`/`placement`、启动时 `backfill()`、`tests/test_mail_cases.py`。
- Agent B（管线）已完成，未提交：
  - `mail.track`：每轮 `CaseIndex.load()` 一次；事实并入 triage（`TRIAGE_SCHEMA["facts"] = FACTS_SCHEMA`，`TRIAGE_RULES` 加一段，`prompts` 的 mail_triage 加一条固定规则，max_tokens 1450→2400）→ `facts_from` 核对 → `associate`（读回历史不调模型）→ 有归属时 `context_for` + `characterise` → 原有轮次/记录/卡片路径 → `MailEvent.facts`/`placement` → 同一事务 `record_placed` → 提交后 `index.add_mail`。
  - `mail.characterise`（纯函数）：只在发件方是案卷里的第三方或被等待的一方时调用模型（`CHARACTERISE_SCHEMA`）；第三方的“已收到”定为该步骤所在轮次的 `completion`（类别 info_request / assessment，`received=False`），绝不是申请确认。无模型时只用这条收据规则。Q7 的开关是 `mail.receipt_completes_step()`（True，已按负责人决定）；False 时 `acknowledged_only` 让 `mail_recruitment.apply` 只把信挂到该轮。
  - `mail_recruitment._identity`：带 `via_party` 的非开场信，取该类型唯一未关闭的轮次；还没有该类型轮次时新建。
  - `link`：`by == "user"` → `learn_from_link`，否则 `record_placed`；从别的申请移来时先 `forget_mail`。`applications.unlink_mail` → `forget_mail`。`rematch_unplaced` 改用 `associate(..., model=None)`。
  - `model_match_hint` 保留（受保护测试直接调用它），只在案卷没有任何候选时调用（D-20261207-hint-only-without-candidates）。
  - 卡片：`placement.candidates`（带 `reasons`）在前，其余已投申请在后；`why` = `placement.reason`；`placement` 为 ambiguous/conflict 时不预选（D-20261207-card-suggestion-held）。前端 `TodosView.vue` 在选项后显示理由、卡片上显示 why；i18n `todos.mailReason.*`（9 个）、`todos.mailWhy.*`（9 个）。
  - `_RECRUITING_PARENTS` / `recruiting_parent` / related 分支已删除（负责人批准 Q6）；`test_parent_and_provider_mail_lists_subsidiary_beyond_sixty_choices` 改写为经案卷，真实雇主名换成虚构名。
  - `mail_cases.py` 的改动（B）：`CaseIndex.load` 把已归属邮件的会话加入索引（同 `of_thread`）；新增 `CaseIndex.foreign`（邮件点名的雇主不是该申请的 → 地址/域名不算确定键）、`CaseIndex.keys`；`decisive`/`associate`：确定的键指向不同申请时不挂，`reason=conflict`（C 的回放发现）。冻结的签名未改。
  - `scripts/mail_replay.py` 不进发布包：`scripts/make_release.py` 的 `LEAVE_OUT` 和 `.dockerignore`。
  - change fragment `changes/fragments/2026-12-07-mail-case-files-af11.md`。

## 下一步

- 2026-12-07：负责人过目了 agent 的 6 条 B 档决策（全部认可），契约改为 confirmed。
- 第一次 `--model small` 回放（671 封全跑）在 Claude 订阅 5 小时额度用完后失败（809 次调用、约 283 万输入 token；备用的 ChatGPT 也没有额度），结果作废。
- 回放加了 `--known-only`：模型只用在有已知答案的邮件上（251 封，最多 753 次调用），其余走确定性步骤。用它重跑 self 模式，对照 D-20261207-replay-threshold。
- 达标后：合到 `local/run` 实测 → PR → 合并 → 发 v2.2.0（负责人已同意“验收通过后发版”）。
- 仍 open：Q4（回放正文来源）、Q8（等待的过期规则）。

## 2026-12-07 晚：15 封手动挂的信里只放对 4–6 封 → 机制修正（agent）

- 原因与修正（决策 D-20261207-sending-window / title-reason / ended-is-no-rival / record-dates / number-digits / title-outweighs-thread）：
  - 确认信在点击提交时发出，程序读完确认页才记 `submitted_at`：按 `application_events` 算每次提交的运行区间，区间内到达的确认/问卷/测评信归到那个申请（`how=sending`）；两个区间重叠则问。
  - 职位名不是依据：新增案卷理由 `title`（只对邮件所指雇主的申请，括号可省），该雇主只有一个申请符合时归属（`how=title`）；拒信不归到当时已结束的申请。
  - 事后手动记录、无提交日期的申请被“创建时间”排除：`mail.began_at`；只有日期的提交按整天。带前缀的编号也按数字找；职位名括号里的机构名算雇主。
  - 同一网站的自动确认信被邮箱放进同一会话：邮件写出另一个申请的职位名时，会话/旧答案不决定，去问。
  - 回放加 `--only <短 id,...>`。卡片理由加 `title`、`sending` 两个 i18n 键。
- 确定性回放（self，无模型）：已知 251 封，新逻辑正确 124 → 175，right→wrong 0；手动挂的 15 封放对 12 封。“挂错”8 封全部是真值本身有问题：邮件摘要写着被挂申请的完整职位名，真值来自程序当时（那些申请还没录入）或同一会话。详见 lead 的报告。
- 下一步：负责人跑一次 `--known-only` 小模型回放核对；看那 8 封“挂错”的真值。

## 2026-12-08：PR #190 评审的 5 条发现（agent）

- 全部属实并已修：事后归属时定性（`mail._characterise_stored`）、取下信时重算等待、第三方的信先按会话找轮次、编号/职位名/引文只看最新一封、回放中已发信的会话按发出时间加入。决策 D-20261208-*（B 档，待负责人过目）；fragment 已补充。

## 阻塞项

- 无（B 的部分）。

## 评估（Agent C）

- `scripts/mail_replay.py` + `tests/test_mail_replay.py`（4 个测试，虚构数据）已写。用法：`python scripts/mail_replay.py --db <副本> [--mode oracle|self|both] [--model none|stand-in|small] [--facts none|summary] [--out <仓库外的 json>] [--show]`。拒绝配置的数据目录里的 `app.db` 和任何 `data/app.db`；自己再复制一份到临时目录才导入程序；`--model small` 先报调用上限，要 `--yes`；`--facts mailbox` 未实现（明确报错）。
- 旧逻辑在每种口径下也按同样方式回放：oracle 时会话查的是最终归属，self 时是它自己之前的答案加申请人手动挂的。
- 2026-12-07 在负责人数据库的只读副本上跑了 `--model none --facts summary --mode both`（B 的管线改动进行中时的工作树）：671 封，真值 251 封（程序 210、会话 23、手动 15、match 3），从未归属 420 封（其中关于申请的 90 封），申请人说“都不是”0 封，存有事实的 0 封。
  - oracle：正确 旧 136 / 新 136；挂错 0 / 1；新的去问 97（正确的排第一 37）；未归属 115 / 17。right→wrong 0。
  - self：正确 124 / 124；挂错 0 / 1；去问 109（42）；未归属 127 / 17。right→wrong 0。
  - 从未归属的：新旧都放 2 封（都由旧匹配器），新逻辑另外去问 28 封。
  - 唯一挂错的一封（`281f45768e`）：真值按会话挂在一个申请上，邮件里有同一雇主另一个申请的招聘编号，新逻辑按编号挂到后者；旧逻辑因会话与编号冲突不挂。要么真值错（请负责人看），要么 `CaseIndex.decisive` 在编号和会话指向不同申请时应当去问而不是按编号挂。
- 局限：库里只有主题+摘要，没有正文——旧匹配器在摘要上只放对 136 封，而到达时程序放了 210 封；旧邮件没有事实（第三方、编号、等待都学不到）；无模型时第 4 步从不挂。所以这次的数字说明不了“明显增加”，只说明没有原本对的被挂错。要看增益需要 `--model small`（由 lead 在负责人答复费用后决定）。

## 备注

- 回放的输入数据和输出不进仓库；脚本只接受数据库副本。
