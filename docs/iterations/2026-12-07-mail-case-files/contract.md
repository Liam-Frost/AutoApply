---
id: 2026-12-07-mail-case-files
status: confirmed           # draft | confirmed。改为 confirmed 属于 D 档操作，agent 必须先问你。
summary: 每个申请一份由邮件累积的案卷；新邮件先抽事实、再按案卷归属、最后按所属申请定性；手动更正教会案卷；删除 _RECRUITING_PARENTS；在数据库副本上回放评估
touch:
  # Agent A（地基，已完成）
  - backend/autoapply/mail_cases.py
  - backend/autoapply/models.py
  - backend/autoapply/db.py
  - tests/test_mail_cases.py
  - docs/iterations/2026-12-07-mail-case-files/**
  # Agent B（管线）
  - backend/autoapply/mail.py
  - backend/autoapply/mail_identity.py
  - backend/autoapply/mail_recruitment.py
  - backend/autoapply/prompts.py
  - backend/autoapply/reminders.py
  - backend/autoapply/applications.py
  - backend/autoapply/sitestatus.py
  - backend/autoapply/api/main.py
  - frontend/src/views/TodosView.vue
  - frontend/src/locales/**
  - changes/fragments/**
  - tests/test_mail_pipeline.py
  # Agent C（评估）
  - scripts/mail_replay.py
  - tests/test_mail_replay.py
preapproved:
protected_tests:
  - tests/test_mail_cases.py
  - tests/test_mail_link.py
  - tests/test_mail_new.py
  - tests/test_mail_rules.py
  - tests/test_mail_to_calendar.py
  - tests/test_recruitment.py
  - tests/test_recruitment_integration.py
  - tests/test_recruitment_mail.py
  - tests/test_mail_match.py
---

# Implementation Contract：邮件按申请的案卷归属

执行阶段只读这一份文件。确认之后即冻结。所有例子里的雇主、供应商、域名都是虚构的。

## 范围（冻结）

1. **案卷（A，已完成）**：`backend/autoapply/mail_cases.py`、表 `mail_case_entries`、`mail_events.facts` / `mail_events.placement` 两列、启动时回填。
2. **两步读信接入（B）**：`mail.track` 到达时先抽事实、再 `mail_cases.associate`、再定性；`rematch_unplaced`、`link`、`applications.unlink_mail`、`sitestatus` 改为调用案卷的读写函数；去掉 `model_match_hint`。
3. **归属后定性（B）**：对“发件方是案卷里的第三方或被等待的一方”的邮件，按所属申请重新定性，并记到正确的招聘轮次。
4. **删除 `_RECRUITING_PARENTS`（B）**：`mail_identity.recruiting_parent` 和它在 `mail.candidates` / `mail._fit` 里的用处一起删除。
5. **卡片（B）**：“这封信是哪个申请的？”卡片显示案卷给出的候选顺序和理由。
6. **回放（C）**：`scripts/mail_replay.py`，只在数据库副本上跑，输出指标和变动清单，不输出正文。

## 非目标

- 不碰 `backend/autoapply/agent/apply.md`，不给申请 agent 加规则。
- 不改邮箱，不发信。
- 不改已有列的含义；不删列、不删表。
- 回放的数据、输出不进仓库。

## 硬约束

- PROJECT_CONTRACT：数据库只加表加列；读邮件不改邮箱；测试不调用真实 AI、不开真实网站；仓库不放个人数据；用户可感知的变更带 change fragment。
- `associate` 不写任何东西（回放靠这一点）；所有写案卷的函数都在调用方的事务里调用，和归属本身同一次写入。
- 小模型的输出一律按邮件原文核对（名字、编号、引文逐字在邮件里），核对不过的丢掉。

## 依赖的决策

- D-20261207-case-file-schema（C 档，open）：数据模型的形状。
- D-20261207-facts-in-triage（C 档，open）：事实抽取是否并入 triage。
- D-20261207-address-keys-guarded（B 档，agent）：地址/域名作为确定键的条件。
- D-20261207-party-overrides-name（B 档，agent）：案卷里的第三方优先于旧匹配器的“只按雇主名”答案。

## 数据模型（A 已实现）

### 表 `mail_case_entries`（`models.MailCaseEntry`）

| 列 | 类型 | 含义 |
|---|---|---|
| id | INTEGER PK | |
| application_id | FK applications.id | 案卷所属申请 |
| kind | VARCHAR | `address` / `domain` / `organisation` / `thread` / `identifier` / `third_party` / `waiting_for` / `not_address` |
| value | VARCHAR | 规范化后的值（小写地址；基础域名；`org_key(名字)`；去空格小写的编号；会话 id） |
| label | VARCHAR | 邮件里的原样写法 |
| role | VARCHAR | 发件方角色（`mail_cases.SENDER_ROLES`）；第三方做什么；等待的是什么；编号种类 |
| detail | TEXT | 学到它的那句原文（第三方、等待） |
| source | VARCHAR | `mail`（程序归属）/ `user`（申请人挂的、申请人说不是）/ `application`（程序自己发的信的会话） |
| source_mail_id | VARCHAR NULL | 学到它的邮件 |
| seen_at | DATETIME NULL | 那封邮件的收到时间（回放按时间截断用） |
| active | BOOLEAN | 被撤回时为 false（不删行） |
| closed_at | DATETIME NULL | `waiting_for`：被等的一方来信的时间 |
| created_at | DATETIME | |

唯一键 `(application_id, kind, value)`；索引 `(kind, value)`。申请自己的记录（雇主名、职位、招聘编号 `mail._numbers`、`mail.made_to`）不存，在 `CaseIndex.load` 时现读。`create_all` 建表，旧库无需迁移。

### `mail_events` 新增两列（`db._NEW_COLUMNS`）

- `facts JSON NULL`：`MailFacts.to_json()`，第一步的事实（已按原文核对）。旧邮件为 NULL。
- `placement JSON NULL`：`Association.to_json()`，怎么归属的或为什么没归属，卡片和回放读它。

## 函数（`backend/autoapply/mail_cases.py`，A 已实现，签名冻结）

```python
@dataclass class MailInput:            # 一封信，归属需要的部分
    message_id: str; sender: str = ""; subject: str = ""; body: str = ""; received_at: datetime | None = None
    thread_id: str = ""; company: str = ""; job_title: str = ""; category: str = ""; recruitment: bool = False
    text -> str                        # property：最新一封的正文（引用的旧信截掉），证据按它核对
    about -> bool                      # property：recruitment 或 category 不是 ""/"other"
    @classmethod from_message(msg: mailbox.Message, triage: dict | None = None, *, recruitment: bool = False) -> MailInput
    @classmethod from_event(e: MailEvent) -> MailInput     # 存档的信：body = summary

@dataclass class MailFacts:            # 第一步的事实
    about_application: bool; sender_organisation: str; sender_role: str   # SENDER_ROLES
    acting_for: str; employers: list[Party]; job_titles: list[str]; identifiers: list[Identifier]
    third_parties: list[Party]; asks: str; next: list[Next]
    to_json() -> dict; @classmethod from_json(d) -> MailFacts | None; named_employers() -> list[str]
Party(name, role, evidence); Identifier(kind, value); Next(what, party, evidence)

FACTS_SCHEMA: dict      # llm.obj(...)，可以原样放进 TRIAGE_SCHEMA 的 "facts" 字段
FACTS_RULES: str
facts_from(raw: Any, text: str) -> MailFacts            # 按原文核对，丢掉不在原文里的名字、编号、引文
extract_facts(mail: MailInput, *, model: Model | None = small_model) -> MailFacts | None   # 单独一次调用的版本
Model = Callable[[str, dict, str], Any]                 # (prompt, schema, system) -> dict
small_model(prompt, schema, system) -> Any              # llm.json(..., small=True)

@dataclass(frozen=True) class Entry: application_id, kind, value, label, role, detail, source, source_mail_id, seen_at, closed_at
entries_from_mail(application_id, mail: MailInput, facts: MailFacts | None, *, source="mail", own=()) -> list[Entry]

class CaseIndex:                       # 内存里的全部案卷；associate 在它里面查
    @classmethod load(session=None, *, as_of=None, exclude_mail=None, learned=True) -> CaseIndex
    @classmethod from_placements(session, placements: dict[str, int], *, as_of, user: Iterable[str] = ()) -> CaseIndex
    add(e: Entry) -> None
    add_mail(application_id, mail: MailInput, facts: MailFacts | None, *, source="mail", note=None) -> None   # 只在内存
    holders_of(kind, value) -> set[int]; thread_application(thread_id) -> int | None
    siblings(application_id) -> set[int]                 # 同一雇主的其他已投申请
    case(application_id) -> CaseFile                     # CaseFile.summary() 是给模型看的
    eligible(application_id, received) -> bool           # 已投、不是重复列表、收到时已开始
    reasons(mail, facts) -> dict[int, list[str]]         # 每个申请为什么符合：FILE_REASONS
    contradicted(application_id, mail, facts) -> bool    # 邮件点名了别的申请的雇主
    party_elsewhere(application_id, mail, facts) -> bool # 发件方是别的案卷里的第三方
    decisive(mail, facts, reasons=None) -> tuple[int, str] | None
    legacy(mail: MailInput) -> int | None                # 旧匹配器（mail._match_mail）的答案，会话按本索引
    candidates(mail, facts, reasons=None, *, first=None, limit=8) -> list[Candidate]

@dataclass class Candidate: application_id: int; score: float; reasons: list[str]; label: str; from_file -> bool
@dataclass class Association:
    application_id: int | None; how: str              # HOWS = legacy | identifier | thread | address | domain | case_model | none
    candidates: list[Candidate]; evidence: str; reason: str   # WHY_NOT（未归属时）
    suggested: int | None                              # 模型或旧匹配器的选择，未被自动采用时
    to_json() -> dict

DECIDE_SCHEMA, DECIDE_RULES
decide(index, mail, facts, candidates, model) -> Association
associate(mail, facts=None, *, index=None, model=None, session=None, legacy=True) -> Association   # 不写任何东西
context_for(index, application_id, mail, facts) -> dict   # {"case", "sender_is_third_party", "sender_is_awaited"}

record_placed(s, event: MailEvent, application_id, *, source=None) -> int     # 归属时调用，同一事务
learn_from_link(s, event: MailEvent, application_id) -> int                   # 申请人手动挂时调用
forget_mail(s, event: MailEvent, application_id, *, by_user=True) -> int      # 申请人取下、或信被移走时调用
backfill(*, force=False) -> int                                               # 启动时，已接在 api/main.py
```

### `associate` 的顺序（已实现）

1. 旧匹配器 `CaseIndex.legacy(mail)` 有答案时采用它，除非：
   - 只有另一个申请持有的**编号**指向别处 → 不挂，`reason=conflict`，`suggested`=旧答案；
   - 另一个申请的案卷把发件方列为第三方或正在等它，而旧答案的案卷里没有编号/会话/第三方/等待这类依据 → 交给第 4 步（无模型时 `reason=ambiguous`）。
2. 不是关于申请的信（category other、没有招聘信号、事实也说不是）→ 只按会话（旧答案）。
3. 只有一个申请持有、邮件里也没有反证的键：编号 → 会话 → 地址 → 域名。地址、域名还要求：该雇主只有这一个已投申请（`siblings` 为空）、发件方不是别的案卷里的第三方、邮件没点名别的申请的雇主。
4. 有案卷依据的候选交给 `model`：引文必须逐字在邮件里（≥12 字符），被选的候选要有案卷依据或引文里有它案卷的锚点（雇主名、职位、第三方名、编号…），并且要么没有别的有依据的候选，要么引文里有只属于它的锚点，要么它有别的候选没有的强依据（编号、会话、第三方、等待）。否则不挂，带上 `suggested` 和理由。

## 模型的输入和输出

- **第一步（事实）**：输入同 triage（From、Subject、Date 行、正文前 8000 字）；输出 `FACTS_SCHEMA`（见代码）；系统提示 `FACTS_RULES`。按 `facts_from(raw, sender + text + body)` 核对。
- **第二步（归属）**：输入 JSON `{"email": {"from", "subject", "received", "text"(前 3000), "facts"}, "applications": [CaseFile.summary(), ...]}`；`CaseFile.summary()` 含 `id, employer, title, stage, term, applied_on_the_form_of, references, has_written_as, has_written_from(域名，不含地址), identifiers, third_parties[{name, role}], waiting_for[{party, what}], recent_mail[{received, category, event, from, summary}]`；输出 `DECIDE_SCHEMA = {application_id:int, evidence:str, basis: identifier|employer|title|third_party|waiting_for|sender|none}`；系统提示 `DECIDE_RULES`。
- **第三步（定性，B 实现）**：建议的函数和输出：

```python
# mail.py（B）
def characterise(mail: mail_cases.MailInput, triage: dict, context: dict, *, model: mail_cases.Model | None) -> dict
# 返回与 triage 相同形状的 dict（category, event, recruitment, summary, action, due…），只在
# context["sender_is_third_party"] 或 context["sender_is_awaited"] 非空时调用模型，否则原样返回 triage。
# 纯函数：不读写数据库（context 由调用方用 mail_cases.context_for 给），回放直接调用它比较分类。
```

## 给 Agent B 的接口（管线）

1. `mail.track` 每一轮开始时 `index = mail_cases.CaseIndex.load()` 一次。
2. triage 之后：`facts = mail_cases.facts_from(t.get("facts"), f"{frm}\n{latest}\n{body}")`（若 Q2 定为单独调用，则 `mail_cases.extract_facts(mi)`）；`mi = mail_cases.MailInput.from_message(msg, t, recruitment=signal is not None)`。
3. `assoc = mail_cases.associate(mi, facts, index=index, model=None if history else mail_cases.small_model)`；`app_id = assoc.application_id`。读回历史邮件（`history=True`）不调用第二步模型，和现在不调用 `model_match_hint` 一致。
4. 有归属时：`ctx = mail_cases.context_for(index, app_id, mi, facts)`；`t = characterise(mi, t, ctx, model=...)`；之后的 `mail_recruitment.extract` / `apply` / `_store_recruitment_followup` / `_record` 用定性后的 `t`。
5. 写 `MailEvent(facts=facts.to_json(), placement=assoc.to_json(), ...)`；`linked_by` 规则不变（会话归属仍记 `"thread"`）；同一事务里 `mail_cases.record_placed(s, entry, app_id)`；提交后 `index.add_mail(app_id, mi, facts)`。
6. 删除 `model_match_hint` 及其调用；`asks["match_hint"]` 改为写 `assoc.suggested`（卡片沿用这个键），或直接读 `placement.suggested`。
7. `mail.link`：同一事务里，`by == "user"` 调 `mail_cases.learn_from_link(s, me, primary_id)`，其他调 `record_placed`；信从别的申请移过来时先 `forget_mail(s, me, old_id, by_user=(by == "user"))`。
8. `applications.unlink_mail`：同一事务里 `mail_cases.forget_mail(s, m, application_id)`。
9. `rematch_unplaced`：改为 `associate(MailInput.from_event(e), MailFacts.from_json(e.facts), model=None)`；行为对已有测试不变（旧匹配器先行）。
10. 删除 `_RECRUITING_PARENTS`、`recruiting_parent`、`candidates(include_related=...)` 的 related 分支、`_MailMatch.related` 及其在 `ranked`/`_match_mail` 里的分数和分支。卡片的 `candidates_near` 改为“有任何候选带案卷依据”。
11. 卡片（`api/main.py` 的 `mail_unmatched` 段）：先放 `placement.candidates`（带 `reasons`），再接 `mail.ranked` 的其余已投申请（保持“列出全部已投申请”）；每个候选加 `reasons: list[str]`（理由代码），卡片加 `why: str`（`placement.reason`）；`suggested` 取 `placement.suggested`（为 None 时沿用 `match_stored`）。前端按 i18n 键 `todos.mailReason.<code>` / `todos.mailWhy.<code>` 显示（措辞按 `docs/ux-writing-glossary.md`）。
12. change fragment：用户能看到的变化（第三方的信自动归属、卡片显示理由、手动挂一次后同一发件人自动归属）。
13. 新测试 `tests/test_mail_pipeline.py`（虚构数据，模型用替身）覆盖 AC-2、AC-3 的端到端部分。

## 给 Agent C 的接口（评估）

- `scripts/mail_replay.py --db <副本路径> [--mode oracle|self|both] [--model none|stand-in|small] [--facts none|summary|mailbox] [--limit N]`：
  - 先把给定的数据库**复制**到临时目录，`AUTOAPPLY_DATA` 指向那里，`importlib.reload(config)`、`db.reset_engine()`、`db.init_db()`（只作用于副本）。拒绝路径等于真实实例的数据库（`AutoApply-New`）或不是副本时退出。
  - 真值：每封 `MailEvent` 的最终 `application_id`（包括 `linked_by="user"`）；`linked_by="user"` 且 `application_id` 为空的单独计数（申请人说“都不是”）。
  - 按 `received_at` 升序逐封回放。oracle 口径：`index = CaseIndex.load(s, as_of=None, learned=False)`，每封之前把真值里更早的邮件用 `index.add_mail(...)` 加进去（等价于 `from_placements`，但增量）；self 口径：加进去的是新逻辑自己的归属（手动挂的仍以 `source="user"` 加，代表申请人的更正）。
  - 旧逻辑：`index.legacy(MailInput.from_event(e))`（这就是现在到达时的放法；`model_match_hint` 本来不生效）。新逻辑：`mail_cases.associate(MailInput.from_event(e), facts, index=index, model=...)`。
  - 分类比较：旧 = 存的 `category`；新 = B 的 `mail.characterise(...)`（无模型时等于旧）。
  - 输出：总数、旧/新各自的正确/挂错/未归属、回归数（旧正确→新挂到别的申请）、按 `how` 和 `reason` 分组；变动清单每行只有 message id 的短哈希、收到日期、旧/新/真值的 application id、how、reason——不输出主题、正文、姓名、雇主名。
- `tests/test_mail_replay.py`：在虚构数据库上跑脚本的核心函数（不调用真实 AI）。
- C 需要的东西都在上面的公开函数里；缺什么向 A/B 提，不自己改 `mail_cases.py`。

## 文件归属

| 谁 | 文件 |
|---|---|
| A（已完成） | `backend/autoapply/mail_cases.py`、`models.py`（`MailCaseEntry`、`MailEvent.facts/placement`）、`db.py`（`_NEW_COLUMNS`）、`api/main.py` 启动块里的 `backfill()`、`tests/test_mail_cases.py`、本目录文档 |
| B | `mail.py`、`mail_identity.py`、`mail_recruitment.py`、`prompts.py`、`reminders.py`、`applications.py`、`sitestatus.py`、`api/main.py`（卡片和 link 路由）、前端 `TodosView.vue` 和 i18n、change fragment、`tests/test_mail_pipeline.py` |
| C | `scripts/mail_replay.py`、`tests/test_mail_replay.py` |

B 可以给 `mail_cases.py` 加函数，但不改上面冻结的签名；改动要在 `state.md` 里记一笔。

## 显式假设（需要确认）

- 回填和归属时，自动挂的和手动挂的地址都进案卷（受 D-20261207-address-keys-guarded 的条件限制才是确定的键）。
- 旧邮件没有事实；回填只得到地址、域名、会话、机构名（company_guess、展示名）。
- 给第二步模型看最近 5 封邮件的摘要（已经是送给同一 AI 服务的内容的摘要）。

## 未决问题

见 `gap-scan.md` 第 4 节 Q1–Q9。执行到相关处时停下来问。

## 需负责人批准的断言变更（C 档，未改）

删除 `_RECRUITING_PARENTS` 后，`tests/test_mail_match.py::test_parent_and_provider_mail_lists_subsidiary_beyond_sixty_choices` 的以下断言必然失败（它们直接调用旧匹配器，而母子关系不再写在代码里）：

1. `[c["id"] for c in card["candidates"][:2]] == [parent, target]`（卡片里子公司申请排第二靠的是 related 分数）。
2. `mail.match_recruitment_application("<母公司>", "", when, "Pre-employment testing", thread_application=target) == target`。
3. `mail.match_recruitment_application("<母公司>", "Systems Developer Co-op", when, "Interview") == target`。
4. `mail.match_recruitment_application("<母公司>", "", when, "Requisition 701001") == target`。

建议的改写：同一场景，子公司的案卷里有母公司（测试中心）作为第三方；断言改为通过 `mail_cases.associate`（第 4 条由编号键在 `associate` 里直接成立；第 2 条由会话；第 3 条由模型替身 + 引文）以及卡片里子公司申请因案卷依据排在前面。并按 Q6 决定是否换成虚构名字。其余已有测试预计不受影响（A 阶段 82 个邮件/招聘测试全部通过；B 必须重新跑）。

## PR 计划

1. 一个 PR：A 的地基 + B 的管线 + C 的脚本，按 A → B → C 的提交顺序；断言变更等负责人批准 Q6 后放进同一个 PR。

## 验收标准

### AC-1 回放：正确归属明显增加，没有原本对的被挂错

- 验证方式：负责人在本机对真实数据库的副本运行 `scripts/mail_replay.py`（两种口径），看输出。
- 证明什么：新逻辑在真实邮件上比旧逻辑归属得更对，且“旧正确→新挂到别的申请”为 0。
- 不覆盖什么：阈值待 Q5；仓库里的 CI 无法跑真实数据（需要人工审查）；没有正文时只能用摘要（Q4）。

### AC-2 供应商场景端到端

- 验证方式：`tests/test_mail_cases.py::test_a_vendors_mail_goes_to_the_application_whose_file_names_it`（归属部分，A 已有）+ `tests/test_mail_pipeline.py`（B：经 `mail.track`，替身模型，断言供应商的 “Received!” 自动挂到该申请、`MailEvent.round_id` 是该申请的背景调查轮次、`category` 不是 `confirmation`、申请状态没有因“确认”而变化）。
- 证明什么：雇主邮件提到供应商 → 供应商来信自动归属并按那个申请定性。
- 不覆盖什么：真实模型是否会抽出第三方（只有回放能看到）。

### AC-3 手动更正教会案卷

- 验证方式：`tests/test_mail_cases.py::test_a_hand_link_teaches_the_file_and_an_unlink_takes_it_back`（A）+ B 在 `test_mail_pipeline.py` 里经 API（`/api/todos/{id}/link`、`/api/applications/{id}/mails/unlink`）走一遍。
- 证明什么：手动挂一次后，同一发件人的下一封信自动归属；取下后撤回。
- 不覆盖什么：同一发件人给同一雇主的两个申请写信时不会自动归属（这是有意的，测试 `test_an_address_says_which_employer_not_which_of_its_applications`）。

### AC-4 `_RECRUITING_PARENTS` 删除，作用由案卷保持

- 验证方式：`rg -n "_RECRUITING_PARENTS|recruiting_parent" backend` 无结果；`tests/test_mail_cases.py::test_a_parent_companys_testing_centre_is_placed_by_the_subsidiarys_file`；改写后的 `test_mail_match.py`（Q6）。
- 证明什么：母公司测试中心的信由子公司案卷里的第三方引到子公司申请。
- 不覆盖什么：子公司案卷里没有提到母公司的情况（那时去问申请人，不再靠手写表）。

### AC-5 已有测试

- 验证方式：下面的 wf-verify。
- 证明什么：邮件、招聘相关行为没有回归。
- 不覆盖什么：上面列出的 C 档断言变更需要负责人批准后才算。

```wf-verify
AC-2: D:/Vibe_coding/AutoApply-dev/.venv/Scripts/python.exe -m pytest tests/test_mail_cases.py tests/test_mail_pipeline.py -q -p no:cacheprovider -W ignore::DeprecationWarning
AC-3: D:/Vibe_coding/AutoApply-dev/.venv/Scripts/python.exe -m pytest tests/test_mail_cases.py -q -p no:cacheprovider -k hand_link -W ignore::DeprecationWarning
AC-4: D:/Vibe_coding/AutoApply-dev/.venv/Scripts/python.exe -m pytest tests/test_mail_cases.py tests/test_mail_match.py -q -p no:cacheprovider -W ignore::DeprecationWarning
AC-5: D:/Vibe_coding/AutoApply-dev/.venv/Scripts/python.exe -m pytest tests/test_mail_link.py tests/test_mail_match.py tests/test_mail_new.py tests/test_mail_rules.py tests/test_mail_to_calendar.py tests/test_recruitment.py tests/test_recruitment_integration.py tests/test_recruitment_mail.py tests/test_mail_cases.py -q -p no:cacheprovider -W ignore::DeprecationWarning
```
