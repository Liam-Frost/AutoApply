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

