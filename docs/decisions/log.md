# 决策日志

记录迭代之外做出的决策。迭代过程中的决策记在该迭代目录的 `decisions.md` 里。

本文件只追加。要改变一条决策，把旧条目的 `status` 改为 `superseded`，再追加一条新的。`docs/governance/DECISION_INDEX.md` 由所有日志自动生成，不要手改。

登记门槛：换一种选法，会影响以后维护这个项目的人。达不到这个门槛的不用记。

条目格式（字段名保持英文，因为脚本要读）：

```markdown
### D-20261201-short-name 一句话说清这条决策
- tier: C                 # B | C | D
- decided_by: human       # human | agent
- reviewed: true          # agent 做的决策默认是 false，负责人看过之后改为 true
- status: active          # open | active | superseded
- why: 理由。C 档决策的理由由负责人用自己的话写
- rejected: 方案 X（为什么不选）；方案 Y（为什么不选）
- brief: docs/decisions/briefs/D-20261201-short-name.md
- paths: src/storage/**
```

`status: open` 表示这个问题还在等答案。open 的条目就是以前所说的 TBD。

---

<!-- 以下四条由 /wf-adopt 于 2026-12-01 从现有文档迁入。项目原先没有单独的决策记录，这些是从 README 和发版设计文档的正文里摘出来的；
     `why` 和 `rejected` 是原文照抄（英文），标题是迁移时概括的。ID 里的日期是决策落地的日期（对应版本或 PR 的日期），不是迁移的日期。 -->

### D-20261121-one-agent-per-application 2.0 起由一个 agent 做完整份申请；驱动、回退链、修复 agent、闸门、学到的插件和自检全部移除，不保留为回退
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: a capable model with the whole context and ordinary browser tools works an application; software built around it to make it "safe" mostly keeps it from doing so.
- rejected: the 1.x pipeline (read the form into a structure, draft answers, fill by a coded driver per recruiting system, compare every value, let an AI "take over" a page that would not fill, gate what it could press, learn recipes and plugins from runs, replay saved pages as a self-check): every site that behaved a little differently became another rule, another gate and another test pinned to a fixture
- migrated_from: README.md
- paths: backend/autoapply/agent/**, eval/**

### D-20261123-change-fragments-one-source 发版说明以 change fragment 为唯一来源；CHANGELOG.md、程序内的发布历史和 GitHub release notes 都由它生成，不手改
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: The generated files hold released versions only, so a pull request that adds a fragment touches no shared file: parallel branches (people or agents) never conflict over the changelog.
- migrated_from: docs/release-architecture.md
- paths: changes/**, scripts/release.py, backend/autoapply/release/**, CHANGELOG.md, backend/autoapply/releases.json

### D-20261123-published-derived-from-tag “已发布”由 tag 是否存在推出，不写进任何文件
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: Published is derived from the tag, never written into a file, so a failed publish leaves nothing marked as published: fix it and push the tag again (or delete the failed tag first).
- migrated_from: docs/release-architecture.md
- paths: scripts/release.py, .github/workflows/release.yml

### D-20261123-patch-bump-by-default 每次发版默认只升修订号，新功能也一样；次版本和主版本只在某个 fragment 声明 bump 时才升
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why:
- migrated_from: docs/release-architecture.md
- paths: backend/autoapply/release/versions.py

<!-- 以下两条于 2026-12-06 补记：相应改动的一部分已随 #180 合并，当时没有留下记录。
     第一条的 `why` 是负责人在当天对话里的原话；负责人同时交代按这段话补写这条记录。 -->

### D-20261206-resend-unanswered-form 表单提交后网站没有回应时重新提交，不停下来等结果；核实需要申请人出面时不等申请人；邮件申请不在此列
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: 其实不用太过担心重复投递，绝大多数公司/ATS使用一个账号第二次投同递一个岗位基本都会提醒的，再说重复投递也不会有什么毁灭性的后果，现在对于这块太谨慎了，我觉得除了邮件申请的情况可能需要注意，其他的场景下不太需要这样
- rejected: 维持“结果未确认、只查看”（真实申请里预算用完也没有发出）；邮件申请也重发（第二封邮件收不回，也没有系统提示重复）
- brief: docs/decisions/briefs/D-20261206-resend-unanswered-form.md
- paths: backend/autoapply/agent/apply.md, backend/autoapply/agent/work.py

### D-20261206-learned-rule-assertion 程序自己写下的浏览器规则带 `learned` 标记，原有测试里对规则格式的断言随之改为新格式
- tier: C
- decided_by: agent
- reviewed: true
- status: active
- why: 改断言属于 C 档，这一条是 agent 在 #180 里自行改的，事后补记，等负责人过目。规则多出 `learned` 字段是为了区分“程序学到的规则”和“申请人自己定的规则”：前者跟随最新的发现，后者不被程序改写。原断言逐字比较整条规则，新字段加入后必然不等；断言检查的行为（换浏览器后写下一条规则）没有变。
- rejected: 不加标记、沿用原格式（无法区分两种规则，程序要么永远不更新自己学到的规则，要么会改写申请人的选择）
- paths: tests/test_agent_work.py, backend/autoapply/browser_policy.py

### D-20261206-agent-merges 合并方式改为 `agent`：PR 的检查、扫描告警和审查对话都干净后由 agent 合并；为此在工作流里新增这个取值
- tier: D
- decided_by: human
- reviewed: true
- status: active
- why: 以后有什么更改都由你来合并
- rejected: `manual`（每个 PR 都要等负责人动手）；`ask`（每个 PR 问一次）；`auto`（仓库没有设置必需检查，GitHub 的自动合并会不等 CI 立刻合并，负责人也说过不开自动合并）
- paths: docs/governance/workflow.config.json, docs/workflow/WORKFLOW.md, .agents/skills/wf-pr/SKILL.md, .agents/skills/wf-adopt/SKILL.md

### D-20261206-open-questions-assertion 未回答的问题跟着申请走，原有测试里“新的一轮开始时没有遗留问题”的断言随之改写
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: 断言就按你说的改
- rejected: 保留原断言（它假设问题只属于提问的那一轮；真实申请里因此出现“摘要说有题等你回答、页面上却没有可答的题”）
- paths: tests/test_agent_limits.py, backend/autoapply/agent/run.py

### D-20261212-search-fields 多领域求职意向如何参与筛选、评分和向导设置？
- tier: C
- decided_by: human
- reviewed: true
- status: active
- decision: 2。共用个人资料和全局条件，各方向独立筛选，任一组通过即可。保留命中方向，同岗只申请一次。
- why: 选2，肯定要保证两个领域都要能正常筛选到，同时减少维护成本
- rejected: 1 直接合并容易漏岗，3 多份资料与队列重复维护。
- adr: docs/adr/ADR-0007-search-fields.md
- brief: docs/decisions/briefs/D-20261212-search-fields.md
- paths: backend/autoapply/persona.py, backend/autoapply/intake.py, frontend/src/views/WelcomeView.vue

### D-20261212-application-materials 一份申请如何选取事实、版式和附件，并保留用户批准的版本？
- tier: C
- decided_by: human
- reviewed: true
- status: active
- decision: C。多份成稿按岗推荐，保留直接用成稿和仅调整原稿，按需开启跨项目选材与填模板。本次换件不修改默认。
- why: 选 C，解决之前提到的用户多份文件的需求，也保留按需启用编排
- rejected: A 依赖单份默认和手选，B 只选成稿无法按岗编排。
- adr: docs/adr/ADR-0008-application-materials.md
- brief: docs/decisions/briefs/D-20261212-application-materials.md
- paths: backend/autoapply/materials.py, backend/autoapply/tailor.py, backend/autoapply/drafts.py, backend/autoapply/agent/**

### D-20261212-latex-output 哪些申请材料应支持 LaTeX，导入与生成的边界在哪里？
- tier: C
- decided_by: human
- reviewed: true
- status: active
- decision: 3。支持直接导入用户已有的完整 LaTeX 工程，包含单文件及多文件工程，保留资源和源码结构，分别判断能否编译和按岗位修改。
- why: 以用户体验为主
- rejected: 1 只收 PDF 需要用户自行反复导出，2 要求先适配单文件约定，2.5 仅覆盖预先支持的常见工程结构。
- adr: docs/adr/ADR-0010-latex-projects.md
- brief: docs/decisions/briefs/D-20261212-latex-output.md
- paths: backend/autoapply/convert.py, backend/autoapply/materials.py, backend/autoapply/tailor.py, frontend/src/views/FilesView.vue

### D-20261213-rejection-scope 如何区分申请被拒、单轮未通过与其他招聘结果
- tier: C
- status: active
- decided_by: human
- reviewed: true
- why: 采用方案3，根本性修复
- rejected: 按轮次数量分流会误判，单改提示词保留了两条不一致的写入路径。
- brief: docs/decisions/briefs/D-20261213-rejection-scope.md
- adr: docs/adr/ADR-0001-mail-outcomes.md

### D-20261213-remind-interval 验证恢复的稍后提醒可配置
- tier: B
- status: active
- decided_by: human
- reviewed: true
- why: **全部通过**，11项提醒时间改成可配置

仅替代 D-20261213-recovery-evidence 中固定一小时的提醒间隔。投递依据、重试冷却和已安排的提醒保持原有规则。

### D-20261213-application-supplements 申请缺材料时，用户如何选用或生成文件并交给 Agent 继续准备？
- tier: C
- status: active
- decided_by: human
- reviewed: true
- decision: 那就选C，保留 A 和 B 作为通往同一项要求的入口，开始执行
- why: 对普通用户来说没有明确的补充材料的路径，就算在材料库里上传了材料也不知道怎么通知Agent上传，而且也没有让Agent生成材料的功能
- rejected: 仅靠草案选件无法处理无题的缺件，仅靠入库重试无法确定材料去向。
- brief: docs/decisions/briefs/D-20261213-application-supplements.md
- adr: docs/adr/ADR-0012-application-supplements.md
- paths: backend/autoapply/agent/**, backend/autoapply/supplements*.py, backend/autoapply/api/supplements.py, backend/autoapply/drafts.py, backend/autoapply/models.py, frontend/src/views/ApplicationDetail.vue, frontend/src/views/FilesView.vue, frontend/src/views/TodosView.vue

### D-20261215-careers-acceptance 官网来源的真实验收如何收口？
- tier: C
- status: active
- decided_by: human
- reviewed: true
- decision: 按你的建议来，M2 今天再测一次就够了，M1 记为已知限制
- why: 负责人裁定。M2 改为 12 月 13 日与 15 日两轮同参数对照，不再要求连续三天；M1 不再阻断合并，Workday 识别率作为已知限制记录。

仅替代合同中 M1 的合并门槛和 M2 的"连续三个不同日期"要求，其余验收条件不变。
