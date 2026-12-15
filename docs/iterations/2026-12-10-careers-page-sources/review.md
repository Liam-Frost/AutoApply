---
id: 2026-12-10-careers-page-sources
depth: deep
round: 3
reviewer: Codex / GPT-6, gpt-6.2-astra
---

# 审查结果 · 关注雇主的招聘页

## 结论

**仍由 C-4 阻断合并**。两轮审查与增量复查已关闭其余发现。负责人允许离线验证通过后先开阻断状态的草稿 PR，验收标准和原入口保持不变。

首轮以 `HEAD = origin/master = 647122e` 的未提交变更为准。内置读取仍有未检查的跨站请求路径，待确认岗位的展示和统计口径不一致，升级与迁移用例没有证明原有申请关联保持不变。M1 和 M2 分开验收。Microsoft、NVIDIA 保留原入口。

## 发现

### C-1 内置来源试读可能访问未确认的第三方

- **blocker**。见 `docs/governance/PROJECT_CONTRACT.md:34`、`contract.md:62,71`、`backend/autoapply/careers.py:404-409`、`backend/autoapply/employers.py:174-180,255-261`、`backend/autoapply/sources/bigtech.py:50-62,208-239`、`backend/autoapply/browser.py:138-153,501,544`。
- 已核对调用链。添加内置来源会自动试读。内置 HTTP 客户端自动跟随重定向。Meta 按链接路径包含的字样选取详情，直接导航。它和 Workday 的正式扫描回退均使用普通浏览器，允许加载已共享的登录状态。
- 推断场景是公开接口临时跳往其他域，或 Meta 列表嵌入同样路径的异站链接。请求会在核实目标前发出。未对真实网站发送请求，也未观察到实际会话外泄。
- 让这些调用也在请求前核实每跳目标，隔离登录态，保留原站点需要的公开读取操作。用合成重定向、异站框架和已保存的模拟登录态断言没有越界请求。无需切换 Microsoft、NVIDIA 的读取器。

### C-2 原申请入口未核实，列表仍可发起申请，统计会误计待确认岗位

- **blocker**。见 `contract.md:65,135-139`、`backend/autoapply/careers_review.py:66-76,260-264`、`backend/autoapply/api/main.py:509-514,543-546,583-586,744-747,3842-3849`、`backend/autoapply/analytics.py:266-275`、`frontend/src/views/JobsView.vue:219,412-415`。
- 已用内存对象单独执行 `careers.observe`，依次输入原入口 unknown 与同一时刻的备用入口 open，得到 `online=1`、`career_pending=None`。复核随后记 `inactive_target=True`。`tests/test_careers_closure.py:132-140` 也断言后台仍阻塞。列表只检查待确认标志、重复和在线值，详情与申请接口检查实际目标。
- 推断未申请的普通待办岗位会在列表出现可操作按钮，点击后收到 409。联系人统计把上次在线的待确认项算入开放数量，分析页也会把原来下线、重新出现待核实的高分岗位算作已错过。
- 保留备用入口的开放证据和原目标。统一列表与详情的阻塞值，标出原目标待核实的原因，按合同区分计数。在同一组合下对照列表、详情、申请、联系人及分析结果，核实入口恢复后仍遵守原审批。

### C-3 升级与迁移测试无法发现已有申请失联

- **blocker**。见 `contract.md:123-127,153-157`、`tests/test_careers_identity.py:15-36,101-135`、`tests/test_careers_migration.py:7-32`、`backend/autoapply/db.py:115-120`、`backend/autoapply/sources/careers_readers.py:134-137`。
- 已核对 AC-2 使用当前模型建记录，重复查询配置，另在 Workday 用例保存草稿。AC-7 比较内存元组，去掉新编号前缀，未保存岗位或申请。新旧 `source` 与 `source_id` 的实际差异没有经过入库和去重流程。
- 即使旧库缺列无法升级，或新版另建一条可重复申请的岗位，上述比较仍可能通过。没有证据表明真实历史数据已损坏。
- 用含旧配置、用户编辑、草稿与审批的合成旧库连续执行两次初始化，核对原 ID 和一次性任务。两家分别将同一响应交给正式写入和关联逻辑，检查旧申请入口、审批与原目标，验证不会新增第二份申请。

### C-4 真实官网覆盖与两家迁移尚未分别达到放行条件

- **blocker**。见 `contract.md:197-210`、`state.md:20-26,50-52`、`backend/autoapply/employers.py:25-29,42-45,177-179`。以下进度来自本轮记录，未独立抽查本地样本。
- **M1**。名单与备用顺序已锁定。尚无符合 50 家、至少 5 家多入口、两种新平台各至少 5 家的逐站核对结果。不能把初筛或部分读取计为整站命中。须另报完整识别率、未剔除成绩、逐入口命中率、读取差异及试读隔离。
- **M2**。首个可计日期为 12 月 13 日。后两日计划尚无完成证据。分别核对两家连续三日同条件配对、两项 99% 阈值和每轮独立抽查。每家须同时通过 AC-7 和其 M2 才能切换，当前静态核对仍走旧入口。

### F-1 发送结果不明时，岗位恢复会让重试直接进入发送模式

- **blocker**。见 `backend/autoapply/agent/work.py:159-166,223-226,653-675` 和 `tests/test_careers_closure.py:202-224`。
- 已用合成日志复现。公开岗位有已批准草稿，日志包含 `sending` 和成功点击，没有确认或未发送证据。此时岗位转为待核实，`settle` 返回 `pressed_no_answer`，把申请改回 `approved` 并安排三分钟后重试。若岗位在此期间复核为开放，实测 `blocked=False`、`mode_for=send`。第一次提交若已被网站受理，就有二次发送风险。现有用例直接预设 `UNKNOWN`，跳过了产生该状态的分支。
- 对本轮覆盖的公开岗位，首次出现未解决的发送记录就走 `outcome_unknown`。重试只核实原提交，取得明确未发送证据后再按原权限处理。保留手工和校园来源现有策略。

### F-2 分开关注同一 Workday 租户的两个站点后，同一编号可以启动两份申请

- **blocker**。见 `backend/autoapply/discover.py:278-280,311-328`、`backend/autoapply/careers.py:330-333` 和 `backend/autoapply/scoring.py:316-329`。
- 已分别添加合成租户的 Students 和 General 站点。两站先读取再写入，招聘编号均为 `demo:JR-42`，同名、相同正文，正文长度在 200 至 399 个字符之间。两个关注 ID 不同，不能自动合并。同源同租户的提前跳过又排除了编号相同的候选，双方都没有疑似关联。评分达标后 `_start_best(2)` 实际创建两个申请任务。即使第一份已提交，第二份仍未被拦截。
- 同一 Workday 租户的相同稳定编号应绕过仅为同名同站岗位设置的跳过条件。雇主身份未能核实时保留两行并建立双向疑似关联，沿用排队和执行时的拦截。

### F-3 后台表单去重会撤回已由用户判为不同岗位的申请

- **blocker**。见 `backend/autoapply/careers_review.py:134-151`、`backend/autoapply/agent/work.py:354,816-859` 和 `backend/autoapply/chain.py:121`。
- 合成两条同公司同岗位名的公开记录，双方都有待审批草稿，表单地址分别以 `?role=0` 和 `?role=1` 定位。调用 `decide(..., "different")` 成功后，执行启动和任务收尾使用的 `same_forms()`，实测第二份变为 `withdrawn`、草稿变为 `closed`，岗位被标为第一条的副本。旧逻辑去掉有意义的参数，且未读取双边判定。
- 对受管公开岗位，旧表单去重应遵守人工判定。双边已有申请时保留两份及其审批，未判定的冲突交给现有疑似关联流程。保留纯手工来源的原有行为。

### F-4 隐藏的关闭文案可把仍在招聘的岗位判为已下线

- **blocker**。见 `backend/autoapply/careers_review.py:199-209,260-264`。
- 已用模拟 HTTP 200 走完 `execute`。详情含隐藏的 `<div hidden>This job is no longer available.</div>`、可见岗位标题及可点击的 `Apply to this position`。去标签后隐藏文案仍会命中，开放按钮不符合现有窄匹配。复核返回 `succeeded`，岗位从在线待核实变为 `online=0`，待核实原因被清空。
- 只用可判定为用户可见且属于本岗位的关闭提示。排除隐藏子树，无法确认可见性或存在相反申请入口时保留待核实。

### F-5 取消关注会重新放行升级前排队的岗位

- **blocker**。见 `backend/autoapply/careers_review.py:35-50`、`backend/autoapply/careers.py:48-61,101-110` 和 `backend/autoapply/discover.py:108-111`。
- 已用缺少 `origin` 的旧版普通网页岗位复现。岗位原已入队，升级初始化后还没有完成首次正式扫描。停用雇主时 `blocked=True`，随后取消关注变为 `False`。旧记录只靠现存配置推断归属，删除最后一个匹配项后会被视为可申请。
- 在删除关注关系之前，把可确定归属的旧岗位绑定到对应关注轮次和站点。保留正式记录，使用现有失效轮次检查阻止排队和重试任务恢复。

### F-6 试读链接仍会保存路径内的会话标识

- **major**。见 `backend/autoapply/careers.py:122-131,415-418,560` 和 `backend/autoapply/sources/careers_access.py:133-144`。
- 已用合成岗位调用 `_preview`。输入地址的路径形如 `/jobs/123;jsessionid=示例值`，另含敏感查询参数。返回样例去掉了查询参数，完整保留路径中的会话标识，随后会写入试读历史并显示为可点击链接。
- 在样例进入存储前，拒绝携带会话路径参数的链接，或仅保留能确认为公开的岗位地址。无法清理的链接可留空，保留标题与地点。

### F-7 普通页的单一结构化岗位缺少地址时可能误用栏目网址

- **blocker**。增量复核用连续两次同名、不同编号的合成数据复现。若标题只做子串匹配，/jobs/internships 会成为两条岗位共同的来源标识，原来已批准的申请可能被错误复用。
- 现在只在单个 JobPosting 缺少显式链接时考虑回退。要求详情路径含明确编号或 UUID，页面标题整段匹配，若提供标识还要与地址编号一致。原复现两轮均未入库。另核 5 组反例及 4 个明确详情正例。规则测试 26 项通过。

```wf-findings
# id | severity | location | disposition
C-1 | blocker | backend/autoapply/careers.py:409 | fixed
C-2 | blocker | backend/autoapply/api/main.py:514 | fixed
C-3 | blocker | tests/test_careers_migration.py:29 | fixed
C-4 | blocker | docs/iterations/2026-12-10-careers-page-sources/contract.md:199 | open
F-1 | blocker | backend/autoapply/agent/work.py:657 | fixed
F-2 | blocker | backend/autoapply/discover.py:313 | fixed
F-3 | blocker | backend/autoapply/agent/work.py:853 | fixed
F-4 | blocker | backend/autoapply/careers_review.py:199 | fixed
F-5 | blocker | backend/autoapply/careers_review.py:50 | fixed
F-6 | major | backend/autoapply/careers.py:131 | fixed
F-7 | blocker | backend/autoapply/sources/watch.py:167 | fixed
```

## 修复与复核

- C-1 及 F-6。内置 HTTP 逐跳检查。Meta、Workday 回退使用无登录态的公开浏览器。路径中的会话参数不能进入试读样例。复跑访问边界、模拟登录态与浏览器回归。
- C-2。列表和详情共用申请拦截状态。原目标未核实但备用站开放时，保留在线证据并列入待核实。联系人、雇主、评分、分析和归档按相同原因过滤。增加同租户两个站点计数用例。
- C-3。合成旧库连续升级两次，对照历史岗位、编辑、草稿、审批和任务。两种来源均从新旧响应写入实际数据库，核对申请关联与目标。
- F-1。首次按下发送按钮后无结论就只核实原提交。第二轮补测更改目标，不能用其他页面把结果改为未发送。原地址恢复也只能核实。
- F-2、F-3。跨关注同编号保留疑似关联。已归档的原申请仍参与窗口内查重。不因表单相同而撤回任何已有申请，保留人工分列判定。
- F-4。忽略隐藏提示、对话框和其他岗位区域，核对提交控件及可见性冲突。无法证实主标题明确关闭则保持待核实。第二轮以模拟响应核实隐藏与冲突页面均未下线。
- F-5。取消关注前补齐旧岗位的关注轮次，过期任务不能借重新关注写回。复核快照只包含相关雇主。修正旧嵌入链接的站点归属。第二轮复核覆盖原目标恢复与无关站点编辑。
- C-4。M1 仍未达到官网整站覆盖和完整读取要求。M2 尚未获得连续三天的证据。无排除、降标或切换许可。真实结果只保存在本地。

## 合约审查

### 1. 项目宪章

发现 C-1。核对了 `backend/autoapply/models.py:55-81` 和 `backend/autoapply/db.py:115-120` 的增量表列、`agent/run.py:267-290,324-331,621-628` 及 `agent/work.py:215-243,313-320` 的申请拦截、通知字段与合成测试。未见放宽发送授权或确认标准、修改邮箱访问方式、提交个人记录、修改生成文件或发版操作。已有同功能发布片段。

### 2. 首轮发现的未登记决策

以下是首轮对照 `decisions.md:62-166` 时的发现。复核时已按修复后的行为补记 routing、retention、evidence 三项。涉及权限、范围或公开字段的取舍须按原合同处理，记录现状不能替代授权。

- `backend/autoapply/careers.py:117-119,280-295`。一旦有已核实或已确认子站，原网页退出读取。所有子站停用后也不回退。旧站在后续识别中消失时仍保留。
- `backend/autoapply/careers.py:122-131,285-288`、`backend/autoapply/employers.py:69,195`。试读样例的链接清理规则也用于实际接入地址。只读执行 `_target` 证实会去掉 Workday 的 `?q=intern` 和普通站的 `#/careers/listings`。应区分公开展示与读取所需的定位信息，保留有意义的筛选和路由。
- `backend/autoapply/careers_review.py:27-30,145-150,172-196`、`backend/autoapply/careers.py:385-386`。任一雇主版本改变会使所有岗位快照失效，每轮至多排 20 个自动复核，单次详情超时 12 秒。人工判为同岗但证据不足或双边已有申请时，两边持续阻塞，后续开放证据也不会清除此类冲突。
- `backend/autoapply/careers.py:217-240,258-277`。历史每页 20 批。完成时间缺失时按创建时间过期，删除批次也结束该请求号的去重期。D6 的请求重放说明未限定该期限。
- `backend/autoapply/careers.py:298-323`、`backend/autoapply/discover.py:479-491`。正式历史用显示名作键，重名时追加标识。部分读取也更新成功时间和下降基线。试读用上次完整结果，正式历史采用不同口径。

### 3. 过期的文档

核对了 `docs/adr/ADR-0001-careers-sources.md:25-45` 的数据生命周期、`docs/adr/ADR-0002-careers-api.md:19-29` 及 `docs/adr/ADR-0003-careers-review.md:19-29` 引用的 D6、D7。新增路由与数据职责有相应记录。需补充上一节的适用边界，未发现另一组缺少配套文档的公开接口。

### 4. 验收证据

独立审查尝试运行 `node scripts/workflow/verify.mjs` 时，自动审批因测试缓存与构建产物超出仅写本文件的范围而拒绝执行。没有退出码或独立通过记录。主审单独执行全套命令，见 [状态与证据](state.md)。未沿用旧工作树的通过数。M1 与 M2 见 C-4。

### 5. 改动清单之外的修改

写入本报告前，以 `git diff HEAD --name-only` 加 `git ls-files --others --exclude-standard` 得到 29 个已跟踪变更和 29 个新增文件。用工作流 `matchAny` 核对，40 个命中 touch，0 个命中跳过规则。其余 18 个如下，未发现未授权的清单外实现。

- `tests/test_intake.py:89-119` 是唯一受保护改动。D8 见 `decisions.md:131-139`、`docs/decisions/briefs/D-20261213-careers-amazon.md:34-36`。四条原始输入保留，新增分列、双向疑似、反例及已有申请时的阻塞断言。
- `scripts/workflow/lib/guard.mjs:71-78` 明确将文档排除在 touch 限制外。包括 `docs/governance/DECISION_INDEX.md`，`docs/adr/` 下的 `ADR-0001-careers-sources.md`、`ADR-0002-careers-api.md`、`ADR-0003-careers-review.md`。
- `docs/decisions/briefs/` 下的 `D-20261212-careers-acceptance.md`、`D-20261212-careers-access.md`、`D-20261212-careers-api.md`、`D-20261212-careers-closure.md`、`D-20261212-careers-identity.md`、`D-20261212-careers-job-review.md`、`D-20261212-careers-preview.md`、`D-20261213-careers-amazon.md`。
- 本迭代目录中的 `brief.md`、`contract.md`、`decisions.md`、`gap-scan.md`、`state.md`。

### 6. 检查漏掉了什么

| 标准 | 对“不覆盖”的核对 |
|---|---|
| AC-1 | 真实授权和覆盖率确实另验。另有离线缺口。`tests/test_careers_access.py:27-49,106-165,170-188` 用静态探测与模拟路由，Oracle 的 keep 恒为假，未验证详情。输入提示不联网、内置来源和两种直达读取的全程也不能仅凭这一文件证明。见 C-1。 |
| AC-2 | 除真实站点变化，还缺历史数据库升级及重启回放。见 C-3。 |
| AC-3 | 边界合理。`tests/test_careers_rules.py:128-154,176-204,238-263` 检查三类布局、改版、调用次数和下降。使用同步页面与模拟模型。 |
| AC-4 | 除真实发送外，`tests/test_careers_closure.py:58-76,132-140,160-224` 验证日程与拒绝发送，未对照列表和统计，也未覆盖恢复后授权一次、重试不重发的完整计数。见 C-2。 |
| AC-5 | 边界合理。`tests/test_careers_preview.py:180-217,234-256,278-360` 核对写入隔离、保留期与模拟渠道。不能证明真实送达。 |
| AC-6 | `frontend/tests/careers.test.js:38-64,95-124,161-180` 调用组件方法并模拟响应。预置的阻塞值掩盖 C-2，未产生或展示真实的本地完成通知。除布局外还需人工核对这些交互。 |
| AC-7 | 除跨日稳定性外，缺少存储层关联检查。见 C-3。 |
| AC-8 | 声明范围合理。全量回归不会自动补足 AC-2、AC-4、AC-7 缺失的情景。应分报跳过项。 |
| AC-9 | 声明范围合理。前端全量仍需另验真实交互和构建。 |
| AC-10 | 声明范围合理。独立比较 `frontend/src/locales/` 与其 `server/` 中英、中、法及 notes，新增 55 个界面键和 16 个服务端键在四份文件中均齐全，未评译意。 |
| AC-11 | 声明范围合理。已核对 `changes/fragments/2026-12-12-careers-page-sources-ea76.md:1-9` 与本功能相符。验证命令不负责判断内容是否覆盖本轮功能。 |

## 负责人必读

- `backend/autoapply/careers.py:117-131,280-295` 决定哪些站点继续读取，以及哪些筛选和路由会被丢弃。
- `backend/autoapply/sources/bigtech.py:50-62,208-239` 核实保留旧读取器时的联网边界。
- `backend/autoapply/careers_review.py:134-151,238-264` 核对双边已有申请及原目标不可确认时的处理。
- `tests/test_careers_identity.py:101-135` 和 `tests/test_careers_migration.py:12-32` 核对旧审批、关联及目标有哪些实际断言。
- `contract.md:197-210` 决定何时可宣称真实覆盖达标、何时可逐家切换。

## 增量复查

重新核对了未确认站点的旧岗位归属、关闭时请求回调、模拟对照和既有审批、共享下拉框与停用后的提示。F-7 修复后无新增未解决阻断。合成数据和静态检查无法证明真实官网达到 M1 或 M2。

## 没有检查的部分

代码层由 Codex / GPT-6 按 deep 深度独立审查第 1 轮。检查了工作树源码与测试差异、新增源码及测试、相关调用链。6 项均使用项目虚拟环境的 `python -B` 和合成输入复现，涉及数据库的部分使用内存 SQLite。只验证代码路径、状态与队列，未向网站发送申请，未使用个人数据，未独立复跑完整测试、浏览器或跨日验收。另有 2 项较低影响问题因本层上限未列出。

本层未访问真实网站、真实 AI、生产数据库或外部通知渠道，未发起申请，未切换来源。未独立操作浏览器。静态调用链和纯函数复现的结果分开陈述，完整代码审查另列。

## PR #194 增量复核

- 已修复内置来源复核漏掉已配置 Workday 站点的问题。平台、主机、租户、站点和原入口范围均须一致，请求遵守服务共享冷却。
- 已修复活动页只恢复任务、未恢复中断批次的虚假成功。使用同一事务恢复，复查已过期、已有结果、配置修改及后续批次覆盖的情况。
- 已修复原入口仍不可用而备用入口开放时漏掉自动复核的问题。使用岗位列表相同的待核实条件，人工冲突、目标变更与疑似重复仍单独处理。
- C-4 继续阻断。无脚本备用链接仍需指定具体招聘站点。页面可访问、已识别、已读全岗位分别记录，冷却不能计为通过。实际站点明细和比对结果留在本地。
