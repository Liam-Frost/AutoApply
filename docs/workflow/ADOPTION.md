# 接入报告（ADOPTION）

`/wf-adopt` 于 2026-12-01 基于 `master` 的 `35157f1` 起草。宪章和配置当天获确认后写入，决策记录、打包排除、Git hooks 和 PR 检查也已接入。第 4 至第 6 节保留接入时的提案，第 7 节记录负责人确认的结果与剩余事项。

2026-12-02 的 PR 修复了 Codex 在 Windows 子目录启动时的 hook 路径，并将 PR 标题与 Git 自动生成的提交信息分别校验。设计冻结继续保持 `draft`。未确认的稳定性预期和历史决策理由继续留空。

**同一天的更新。** 报告写成之后，工作流自己升级了两次（现在装的是它的 `7259132`），本报告按新版本改过。和第一版不同的地方：

- 第 4.4 节：C 档路径的建议收窄了。照新版 skill 的要求量了改动频率，第一版建议的 14 个路径合起来会让最近 62% 的提交变成完整迭代。
- 第 4.6 节：多了一个该设的值 `release.versioning`；`ask` 不再需要先放开 AGENTS.md 的规则。
- 第 4.7 节：标题长度的数字按新的算法重算了；PR 标题现在有地方检查。
- 第 5 节：X-3、X-4 已由工作流的升级解决；X-1、X-5 原来的问题也解决了，各自还剩一个小决定。
- 第 6 节：编号不变，第 12 项基本不用定了，第 3、5、7、8、10、14 项的内容有变化。

## 1. 安装留下了什么

| 类别 | 内容 |
|---|---|
| 新增 | `scripts/workflow/`（26 个文件）、`.agents/skills/wf-*`（12 个 skill）、`docs/workflow/`（手册、15 个模板，以及记录模板版本的 `.templates.json`）、`docs/governance/`、`docs/spec/DESIGN_FREEZE.md`、`docs/decisions/log.md` |
| 新增（适配层，由脚本生成） | `CLAUDE.md`（只有一行 `@AGENTS.md`）、`.claude/`、`.codex/`、`.opencode/`、`.agents/hooks.json`、`.agents/agents/` |
| 追加 | `AGENTS.md`：原有 29 行不变，工作流段落在 `<!-- workflow:start -->` 和 `<!-- workflow:end -->` 之间，全文 103 行（预算 150）；`.gitignore`：加了 `.workflow/` |
| 保留 | `.github/PULL_REQUEST_TEMPLATE.md`（项目自己的 PR 模板，没有被替换） |
| git hook | 已装 `commit-msg` 和 `pre-commit`，见第 5 节的 X-1 |
| 升级 | 同一天重跑安装器两次，升到工作流的 `7259132`。只更新了脚本、skill、手册和 `AGENTS.md` 里带标记的段落；15 个模板都没被改过，其中落后的两个换成了新版。你写过和我写过的文档一份没动 |

## 2. 现有文档的去向

没有一份建议归档或合并：现有文档都是对外文档、现行规范，或者是别的文档和 CI 正在引用的记录。

| 现有文档 | 内容 | 建议 | 理由 |
|---|---|---|---|
| `README.md` | 产品介绍、安装、首次运行、服务器部署、数据去向、三个版本的教训、验证概况、开发命令 | keep | 对外文档。设计冻结引用它做来源，不复制它的内容 |
| `README.zh-CN.md` | README 的中文版 | keep | 同上 |
| `AGENTS.md` | 给 agent 的项目规则：发版说明、不提交个人数据、先跑测试、界面规范 | keep | 原文不动，工作流段落在自己的标记之间。其中的规则是第 4 节硬约束的来源 |
| `CONTRIBUTING.md` | 贡献指南、四条基本规则、各个清单怎么加条目、发版说明怎么写 | keep | 对外文档。四条基本规则是硬约束的来源，宪章里引用它，不把它搬走 |
| `SECURITY.md` | 支持的版本、怎样报告漏洞、什么算漏洞、程序怎样保护用户 | keep | 对外文档 |
| `CODE_OF_CONDUCT.md` | 行为准则 | keep | 对外文档 |
| `CHANGELOG.md` | 生成的发布说明 | keep | 生成文件，永不手改。工作流的 `changelog.mjs` 不写它，见 X-4 |
| `LICENSE` | PolyForm Noncommercial 1.0.0 | keep | — |
| `changes/README.md` | 发版数据目录的说明 | keep | — |
| `changes/legacy/CHANGELOG-2.0.2.md` | 改用 fragment 之前手写的 changelog，已冻结 | keep | 文档自己写明“evidence only; nothing reads it”，等于已经归档 |
| `.github/PULL_REQUEST_TEMPLATE.md` | 项目自己的 PR 模板，含“Release note”勾选项 | keep | CI 靠正文里的勾选项判断要不要提醒缺 fragment。`/wf-pr` 以它为底写 PR 正文，见 X-3 |
| `.github/ISSUE_TEMPLATE/*` | 问题模板 | keep | — |
| `docs/STATUS.md` | **不是项目进度**，是验证台账：每个功能是真实使用过、端到端跑过，还是只有单元测试 | keep | 工作流的会话快照替代的是“现在做到哪了”这类手写进度文档。这份记录的是产品被验证到什么程度，快照生成不了；README、CONTRIBUTING 和 PR 模板都引用它 |
| `docs/SOURCES.md` | 岗位来源、入库条件、去重规则（中文） | keep | 现行的领域规则。C-1 裁决为以代码为准，它写的“由 Agent 登录并读取”和代码一致，不用改 |
| `docs/DESIGN_SYSTEM.md` | 界面设计规范（中文）：原则、令牌、组件、文案、主题、图表 | keep | 现行规范 |
| `docs/component-guidelines.md` | 共享组件的契约（英文） | keep | 现行规范，AGENTS.md 指向它 |
| `docs/ux-writing-glossary.md` | 界面用词和各类文字的写法 | keep | 现行规范，AGENTS.md 指向它 |
| `docs/ui-quality-assurance.md` | 界面检查在哪里、怎么跑、哪些还要人看 | keep | 现行规范 |
| `docs/ui-ux-audit.md` | 2.0.2 那个基线上的界面审计，末尾有“Resolution”一节记录解决情况 | keep（是否归档由你定） | 一次性的历史记录，不是现行规范，绝大部分已结清；没解决的三项已记为设计冻结的 TBD-2。归档就是移到 `docs/archive/`。移动会带来三处要跟着改的地方：它自己有一个指向 `component-guidelines.md` 的相对链接；设计冻结 TBD-2 的来源标注写着它的路径；一条已发布的发布说明（fragment `2026-11-23-design-system-7cc0`）里提到 `docs/ui-ux-audit.md`，已发布的 fragment 只能用 `release.py correct` 改 |
| `docs/release-workflow.md` | 发版的操作步骤 | keep | 发版以它为准，工作流只通过配置调用它，见第 4.6 节 |
| `docs/release-architecture.md` | 发版数据的设计：fragment、manifest、生成物、校验 | keep | 其中四条决策已抄进决策日志，原文不动 |
| `docs/images/*` | README 用的截图 | keep | 不是文档 |

没有读到的：`.gitignore` 里的 `docs/private/`（只留在本地的开发笔记）不在这个工作树里。如果那里有决策记录或待办，它们没有进入本报告。

## 3. 迁入决策日志的条目

项目原先没有单独的决策记录。下面四条是从正文里摘出来的，已写进 `docs/decisions/log.md`，`why` 和 `rejected` 沿用原文（英文）。负责人已确认这四条，见第 7 节。

| ID | 决策 | 来源 | 需要你做的 |
|---|---|---|---|
| `D-20261121-one-agent-per-application` | 2.0 起由一个 agent 做完整份申请，1.x 的驱动、回退链、闸门、自检全部移除 | `README.md` | 确认摘得对 |
| `D-20261123-change-fragments-one-source` | 发版说明以 change fragment 为唯一来源，生成文件不手改 | `docs/release-architecture.md` | 确认摘得对 |
| `D-20261123-published-derived-from-tag` | “已发布”由 tag 是否存在推出，不写进文件 | `docs/release-architecture.md` | 确认摘得对 |
| `D-20261123-patch-bump-by-default` | 每次发版默认只升修订号，新功能也一样 | `docs/release-architecture.md` | **原文没有给理由，`why` 留空，等你补** |

这四条怎么填的：

- **档位**：四条都是 C。第一条约束架构，后三条约束发版流程。第四条没有理由，文档检查为此给一条警告，不报错。
- **日期**：ID 里的日期是决策生效的日期，从 git 历史里对应的版本和 PR 查到的，不是迁移的日期。
- **`reviewed`**：四条现在写的是 `true`，是按第一版 skill 写的。新版 skill 的写法是先标 `false`，因为标题是我概括的，你还没看过，等你逐条确认后再改成 `true`。我没有改这四条；你确认它们的时候顺带就定了。另外要知道一点：快照里“未过目”的计数只算 agent 做的决策，这四条算作你做的决策，标成 `false` 也不会出现在提醒里。

没有迁入的：

- 基本规则（不编造、按用户规则发送、密码留在本机）是约束，不是一次性的决策，放在第 4.1 节的硬约束里。
- 学校门户“导入器不在程序浏览器里运行”：和别的文档、代码矛盾，见设计冻结第 9 节 C-1，裁决后再记。
- 许可证的选择、安装包不签名：文档只写了现状，没有写理由。

## 4. 治理内容的原提案

### 4.1 宪章的硬约束（`PROJECT_CONTRACT.md` 第 1、2 节）

两个 `wf:hard-constraints` 标记之间的内容会注入每一个 agent 会话，所以每条只写一句。来源都是现有文档已经在执行的规则；**第二稿逐条对照了代码**，〔〕里先写文档出处，再写代码里的依据。

**不变量：**

- 关于申请人的内容只来自申请人自己的材料（简历、个人资料、本人的回答），缺的去问。〔CONTRIBUTING.md「Ground rules」；核对：填表靠 `agent/apply.md` 的规则；定制简历有代码规则（`tailor.py`），求职信有第二次模型核对（`materials.py`），程序写的信带缺项标记就不发（`outbox.py`）。第一稿写的“检查写在代码里”只对其中一部分成立，已删去〕
- 申请只按用户选定的方式发送；拿到确认（确认页的文字、地址和它与岗位的对应）才记为已发送。〔CONTRIBUTING.md「Ground rules」；核对：`agent/work.py` 的 `policy()`、`mode_for()`，`agent/run.py` 的 `sending()` 在不能发的模式下拒绝，`agent/work.py` 第 621 行起要求确认〕
- 密码和会话只留在用户的机器上（系统 keyring、加密文件），不进提示词，不进日志。〔CONTRIBUTING.md「Ground rules」；核对：`secrets.py`、`agent/run.py` 的 `hidden`、`browser.py` 加密保存登录状态〕
- 读邮件时不改动邮箱（IMAP 只读打开、正文用 `BODY.PEEK[]` 取）；程序写的信，发出前先存进记录。〔CONTRIBUTING.md「Add a mailbox」只写了读；核对：`mailbox.py` 第 222、229 行，`outbox.py`。第一稿写的“邮箱只读”是错的：程序会用 Gmail 发信〕
- 数据库只加表、加列；改已有的列（改名、改类型、改含义）、删列、删表之前先问负责人。〔新规则，现有文档里没有；依据是设计冻结 I-3（`db.py` 只会补列）。负责人 2026-12-01 同意按建议加〕
- 没有遥测；程序只连用户自己配置的服务（AI 服务、招聘网站和登录服务、邮箱、Telegram 和 Discord 机器人、准备功能的搜索）和 GitHub 的发布列表。〔README.md「Your data」只列了 AI 服务和招聘网站；核对：代码里写死的外部地址逐个列过，没有统计或遥测地址〕
- 测试不调用真实的 AI 服务，不打开真实的网站。〔README.md；CONTRIBUTING.md；核对：`tests/conftest.py` 替换了模型、搜索和机器人；网站这一侧没有网络层面的拦截，靠写测试的人遵守〕
- `CHANGELOG.md` 和 `backend/autoapply/releases.json` 始终等于 `changes/` 生成的结果。〔docs/release-workflow.md；核对：CI 的 `release.py generate --check`〕

**禁止：**

- 禁止放松“这次运行能不能发送”的规则，或它要求的确认。〔CONTRIBUTING.md「Ground rules」〕
- 禁止把密钥或个人数据（姓名、邮箱地址、申请记录）提交进仓库，代码、测试、截图、日志都算。〔AGENTS.md〕
- 禁止手改 `CHANGELOG.md` 和 `backend/autoapply/releases.json`；已发布的 fragment 只经 `release.py correct` 修改；版本号只经 `release.py prepare` 修改。〔AGENTS.md〕
- 禁止 agent 创建或推送 tag、运行 `release.py publish --yes`、创建 GitHub release，除非负责人为那一次发版明确开口。〔AGENTS.md〕
- 禁止用户可感知的变更不带 change fragment 就合并。〔AGENTS.md；核对：CI 对此只提醒，不拦〕

第一稿的“禁止绕过网站的保护（CAPTCHA、伪装浏览器）”一条，负责人 2026-12-01 要求删掉，已删。

没有放进去的：界面规范（共享组件、令牌、i18n key）。它已经在 AGENTS.md 里，并且有测试在量；宪章里的每一条都要占每个会话的上下文，所以没有重复。要不要加由你定。

### 4.2 宪章的永久性非目标（第 3 节）

照设计冻结第 3 节：不是替他人或批量投递的工具；没有遥测，也没有要向项目方注册的账号（本地只有一个管理员登录）；不为各招聘系统写驱动；服务器自身不做 HTTPS；不给旧版本打补丁。

### 4.3 宪章的稳定性预期（第 4 节）

模板是四个勾选项，这要你来选。文档里能找到依据的只有两项：

- 向后兼容性：升级不动用户的数据，装不好新版本就把旧版本放回去。〔README.md「Install」；核对：`ci.yml` 的 Linux 和 Windows 作业每次都测“升级保留数据、失败的升级放回旧版本”；`updates.py` 的切换在新版本起不来时留在旧版本；`db.py` 只补列〕
- 显式优于隐式：发版数据的每一步都有校验，生成文件和数据不一致就报错。〔docs/release-architecture.md；核对：`scripts/release.py validate`、`generate --check`〕

“长期可维护性”“行为确定性”在现有文档里没有明确的说法，我不替你勾。

### 4.4 C 档路径（`workflow.config.json` 的 `tiers.C`，同时写进宪章第 5 节）

碰到 C 档路径意味着：改之前先问你，这次改动按 Structural 走完整迭代，审查用 `deep` 力度。所以清单越长，流程越重。

**先量代价。** 最近三个月 `master` 上有 103 次提交（`git rev-list --count --since="3 months ago" HEAD`）。下面每个数字是这 103 次里碰到该路径的次数。工作流给的参考线是：整组路径合起来超过约四分之一的提交，就太宽了，大部分工作都会变成完整迭代。

第一版报告建议纳入 14 个路径，合起来是 64 次，62%。所以这一版收窄了：只建议一组，其余的列出数字由你选。

**建议纳入（合计 14 次，14%）：**

| glob | 是什么 | 为什么 |
|---|---|---|
| `.github/workflows/**` | CI 和发版流程 | 工作流的默认项：检查失败时不能靠改检查过关 |
| `changes/schema/**` | fragment 和 manifest 的 schema，类型和范围的唯一清单 | release-workflow.md 写明新增范围要单独一个 PR |
| `changes/releases/**` | 各版本的 manifest | 只由 `release.py prepare`、`correct` 写 |
| `scripts/release.py`、`backend/autoapply/release/**` | 发版工具本身 | SECURITY.md 把“发版流程被利用去发布不该发的东西”列为漏洞 |
| `LICENSE` | 许可证 | 改它影响所有使用者 |

这一组里各自的次数：`.github/workflows/**` 11 次，`changes/releases/**` 4 次，`changes/schema/**`、`scripts/release.py`、`backend/autoapply/release/**` 各 1 次，`LICENSE` 0 次。

**由你决定要不要纳入。** “单独”是碰到这一行路径的提交数，“加上建议组”是和上面那一组合起来的提交数。各行之间有重叠，不能直接相加：建议组加数据模型再加依赖清单是 47 次，46%。

| glob | 是什么 | 单独 | 加上建议组 | 要知道的 |
|---|---|---|---|---|
| `backend/autoapply/models.py`、`backend/autoapply/db.py` | 数据表定义和补列清单 | 23（22%） | 33（32%） | 持久化的数据模型。没有迁移框架，改错了用户的数据库回不去（设计冻结 I-3），按性质最该纳入。但差不多每五次改动就有一次碰到它，而且两个文件没法再拆细 |
| `pyproject.toml`、`frontend/package.json` | 依赖清单，也是版本号所在 | 26（25%） | 31（30%） | 数字偏高：26 次里 9 次是 Dependabot，4 次是发版时改版本号，其余 13 次。两个 lock 文件跟着它们变，加进来不增加次数。“新增依赖要先问”本来就是 C 档决策，不纳入路径这一条也成立 |
| `CHANGELOG.md`、`backend/autoapply/releases.json` | 生成文件 | 42（41%） | 43（42%） | 数字是旧做法留下的：11 月 24 日改成生成文件之前每个 PR 都手改它，之后的 14 次提交里只有发版那 1 次。手改已被 AGENTS.md 禁止，CI 的 `generate --check` 也会发现。纳入的实际效果是每个发版 PR 都算碰到 C 档 |
| `backend/autoapply/agent/apply.md` | agent 填表的手册 | 6（6%） | 20（19%） | CONTRIBUTING.md 要求改它之前先跑评估。纳入后每次改手册都走完整迭代 |
| `backend/autoapply/secrets.py`、`access.py`、`auth.py` | 密钥存取、登录、监听地址 | 17（17%） | 24（23%） | 安全敏感，但也是日常会改到的代码 |
| `scripts/make_*.py`、`scripts/make_macos.sh`、`scripts/package/**`、`Dockerfile`、`.dockerignore`、`docker-compose.yml` | 打包和安装器 | 8（8%） | 16（16%） | 打包出错会发到用户手里；但 CI 每次都真装真启动一遍 |
| `backend/autoapply/api/main.py` | 全部 HTTP 接口（一个文件，约 4,100 行、240 多个路由） | 59（57%） | — | **不建议纳入。** 一半以上的提交都要改它，纳入后大多数改动都会变成 Structural。它的使用方是随包发布的界面，不是外部调用者 |

按四分之一的参考线看：建议组之外，再加手册、安全三个文件或打包里的任何一组都还在线内；加数据模型或依赖清单就过线了。数据模型是这里真正要权衡的一项：它最不该出错，也最常被改。

### 4.5 冒烟命令（`smoke`）

项目已经在用的自查命令。发版就绪检查会逐条运行，每条最多 15 分钟。

| 命令 | 来源 | 这次有没有跑 |
|---|---|---|
| `uv run --no-project --python 3.12 --with pyyaml==6.0.3 python scripts/release.py validate` | `.github/workflows/ci.yml` 的 Release data 作业 | 跑了，通过：167 个 fragment（10 个待发布）、10 个版本，0 错误 |
| `uv run --no-project --python 3.12 --with pyyaml==6.0.3 python scripts/release.py generate --check` | 同上 | 跑了，通过 |
| `uv run pytest -q` | AGENTS.md、CONTRIBUTING.md、CI | 跑了，通过：748 passed、23 skipped，用时 5 分 22 秒。这次排除了 `tests/test_ui_layout.py` 和 `tests/test_ui_pages.py`（它们要已构建的界面和 Chromium） |
| `cd frontend && npm test` | AGENTS.md、CI | 没有跑（这个工作树没有装前端依赖；它需要先 `npm ci`） |

要你定的：`uv run pytest -q` 在没有构建界面、没有装 Chromium 的检出里会跳过界面布局测试（CI 用 `AUTOAPPLY_REQUIRE_UI_TESTS=1` 强制它们运行）。冒烟要不要也强制，由你定。

### 4.6 发版（`release`）

项目已有完整的发版流程，工作流不另起一套。从 `docs/release-workflow.md`、`AGENTS.md`、`.github/workflows/release.yml` 读出来的现状：

1. 平时：每条用户可感知的变更随 PR 带一个 fragment（`python scripts/release.py change …`）。
2. 准备：在从最新 `master` 拉出的分支上运行 `python scripts/release.py prepare --dry-run`，再运行 `prepare`（带标题和简介）。它写 manifest、改四处版本号、重新生成 `CHANGELOG.md` 和 `releases.json`，然后自己跑校验。**只在负责人要求时做。**
3. 开一个标题为“Release X”的 PR，CI 照常检查，合并。
4. 发布：`python scripts/release.py publish X`（不带 `--yes` 是演练，检查全部条件并打印两条 git 命令）。**`publish X --yes`、打 tag、推 tag 只由负责人做。**
5. 推 tag 触发 `release.yml`：再核对 tag 和发版数据，跑测试，四个安装包各自在本系统上真装真启动，全部通过才创建 GitHub release，然后推容器镜像。
6. 失败时没有任何东西被标成已发布：修好原因，删掉失败的 tag 重来，或准备下一个版本。

拟写的配置：

```json
"release": {
  "mode": "<等你定：manual 或 ask>",
  "versioning": "project",
  "tag_prefix": "v",
  "require_ci": true,
  "commands": [
    "uv run python scripts/release.py prepare --dry-run",
    "uv run python scripts/release.py prepare --title-en \"...\" --title-zh \"...\"",
    "开一个标题为 Release {version} 的 PR，CI 通过后由负责人合并",
    "uv run python scripts/release.py publish {version}",
    "由负责人执行：uv run python scripts/release.py publish {version} --yes"
  ],
  "verify": [
    "uv run python scripts/release.py status",
    "gh release view --repo Liam-Frost/AutoApply"
  ]
}
```

说明：

- `versioning` 设为 `project`：这个项目的版本号由 `release.py prepare` 按 fragment 决定，变更说明由 fragment 生成。设了之后，`/wf-release` 不再从提交记录推版本号，而是照下面的 `commands` 走项目自己的流程。这是事实，不是选择；写入时仍会问你。
- `commands` 是写给 agent 的步骤，按顺序执行，其中可以有人来做的步骤，agent 到那里就停下。`{version}` 代表这次发版的版本号。
- `release.mode`：
  - `manual`：agent 做就绪检查、写发版记录，把命令交给你，自己一条都不执行。
  - `ask`：每次发版问你一次，你同意后 agent 自己运行 `prepare` 并开发版 PR。到“负责人执行”那一步它仍然停下：`/wf-release` 规定项目规则比 `mode` 严的时候听项目规则，AGENTS.md 里“只有负责人推 tag”那一条不用改。
  - `auto`：就绪检查通过就自动执行。AGENTS.md 规定 `prepare` 只在负责人要求时做，项目规则更严，所以这个值在本项目里起不了作用。
- `verify` 两条是我的建议，不是项目文档里写的做法：文档里发布后的验证就是 `release.yml` 自己做的那些。这两条命令由 `verify.mjs --release` 原样运行，不能带版本号，所以写的是不带版本号的形式（`gh release view` 不给 tag 时看的是最新一个 release）。

### 4.7 提交信息约定（`commit`）

最近 50 条提交标题（`git log -50 --format=%s`）的情况：

| 写法 | 条数 | 例子 |
|---|---|---|
| 一句用户能读懂的英文陈述，末尾带 PR 号 | 39 | `A mail the applicant sent is not read as mail from an employer (#146)` |
| `Release X.Y.Z` | 4 | `Release 2.1.2 (#159)` |
| 小写的模块前缀 | 3 | `calendar: month to plan, week on a time grid, day as one agenda (#122)` |
| Conventional Commits | 4 | `chore(deps): bump vue-i18n from 11.4.18 to 11.4.23 in /frontend in the interface group (#129)`，四条都来自 dependabot |

50 条全部以 `(#PR号)` 结尾（GitHub 的 squash 合并自动加的；仓库设置是只允许 squash，提交标题取 PR 标题）。工作流量长度时不算这个后缀。去掉后缀之后：50 条里 32 条超过 72 个字符，中位数 86，最长 141。

用默认配置（`conventional`，标题上限 72）检查最近 200 条标题，172 条不通过。所以默认配置和项目现状不符。三个选项，由你选：

- **A. 以后改用 Conventional Commits。** 历史不改。PR 标题要写成 `type(scope): description`。本项目的版本号和发布说明来自 fragment，不来自提交记录，所以 Conventional Commits 在这里换不来自动的 changelog。长度上限要不要也放宽，另外定。
- **B. 保留现在的写法，用 `custom`。** 需要一条正则。现有风格很难用正则刻画（“一句用户能读懂的话”），能检查的只有形状，例如 `^(Release \\d+\\.\\d+\\.\\d+\\S*|[A-Za-z].{9,})$`。同时把 `commit.max_subject` 提到 150 左右。
- **C. 用 `none`。** 只检查标题长度和第二行为空，同样要把 `commit.max_subject` 提到 150 左右。

Dependabot 的长标题不用管：`chore(deps): …` 这类标题默认不受长度限制。

检查在哪里做：进入 `master` 的提交标题是 GitHub 在 squash 时用 PR 标题生成的，本地的 commit-msg hook 看不到它，只能管到分支上的中间提交。PR 标题有两处可以查：`/wf-pr` 开 PR 之前会查一次；CI 里可以加一个 `pr-title` 任务（见 X-7），手动开的 PR 只有它能管到。

### 4.8 合并策略（`delivery.merge`）

要你定：`manual`（agent 不合并，报告 PR 就绪后停下）、`ask`（每个 PR 问你一次）或 `auto`（启用 GitHub 自带的自动合并）。

和选择有关的仓库现状（2026-12-01 从 GitHub 读到）：

- 只允许 squash 合并；`master` 有一条规则集：必须经 PR、禁止强制推送和删除、要求解决审查对话、需要的批准数为 0。
- **没有设置必需的状态检查**，仓库的“允许自动合并”也是关着的。按工作流手册，这种情况下 `auto` 会立刻合并，所以实际按 `ask` 处理。要让 `auto` 真正由 CI 把关，得先在 GitHub 上打开自动合并，并把 CI 设为必需检查。

## 5. 工作流和项目现有做法冲突的地方

这些不是文档去向的问题，是装进来之后要先处理、否则会出事的地方。其中 X-3 和 X-4 在工作流升级后已经解决，留在这里是为了说明原来的担心是怎么了结的。

### X-1 git hook：什么时候装

这个仓库有多个工作树（`git worktree`），它们共用一个 hooks 目录。第一版报告担心的是：装进去的 hook 会让没有工作流脚本的检出每次提交都失败。工作流升级后这一点解决了：hook 先看当前检出里有没有脚本，没有就放行。

**已装（2026-12-01，你定了提交约定用 Conventional Commits 之后）。** `commit-msg` 检查提交标题，`pre-commit` 跑文档检查。它们在仓库的公共 hooks 目录里，三个工作树共用；没有工作流脚本的检出里它们什么都不做。

### X-2 工作流文件会被打进发给用户的安装包

`scripts/make_release.py` 打包的是“git 跟踪的所有文件，减去一张排除表”。工作流文件一旦提交，下面这些都会进入便携 zip，进而进入三个系统的安装包：`.agents/`、`.claude/`、`.codex/`、`.opencode/`、`CLAUDE.md`、`scripts/workflow/`、`docs/governance/`、`docs/spec/`、`docs/workflow/`、`docs/decisions/`，以及以后的 `docs/iterations/`、`docs/releases/`。Docker 镜像也会带上 `scripts/workflow/`（`.dockerignore` 放行了整个 `scripts`，`Dockerfile` 整个复制它）。用现有的排除表核对过：新增的 98 个文件没有一个被挡住。

**已改（2026-12-01，你同意后）。** `scripts/make_release.py` 的 `LEAVE_OUT` 加上了这些目录和 `CLAUDE.md`，`.dockerignore` 加上了 `scripts/workflow`。改完重新核对：新增的 98 个文件没有一个会进安装包，原来打包的 170 个文件一个不少。`tests/test_package.py` 里加了一条测试守住这一点。

### X-3 `/wf-pr` 的 PR 正文和项目的 PR 模板

**已由工作流的升级解决，不用你定。**

项目的 CI 在 PR 正文里找“No user-visible change”的勾选或 `no-changelog` 字样，找不到又没有 fragment 时发出提醒；项目的 PR 模板里还有“How it was checked”和“Not open to change”两节。第一版报告担心 `/wf-pr` 用自己的模板写正文，会把这些丢掉。

现在的 `/wf-pr` 以项目自己的 PR 模板为底：模板里的每一节、每个勾选项都保留，工作流的内容补在后面。不需要在 AGENTS.md 里另加说明。

### X-4 `/wf-release` 的版本号和变更说明

**已由工作流的升级解决，剩下的归到第 7 项。**

本项目的版本号由 `release.py prepare` 按 fragment 声明的 bump 决定，变更说明由 fragment 生成，都不是从提交记录推出来的。第一版报告担心 `/wf-release` 固定用 `changelog.mjs` 从提交推版本号。

现在配置里有 `release.versioning`：设为 `project` 之后，`/wf-release` 走项目自己的流程，不再从提交推版本号。这个值已经写进第 4.6 节的拟写稿。在它写入之前，`changelog.mjs` 也不会再给出误导的结论，它会明说“推不出版本号”。不需要在 AGENTS.md 里另加说明。

### X-5 文档语言和对外文字的语言

**基本由工作流的升级解决，只剩一句可加可不加。**

配置里 `language` 是 `zh`，工作流据此用中文写文档和回复。这个仓库是公开的，提交标题、PR 标题和正文、change fragment 的摘要和详情一直是英文（fragment 另有中、法文摘要）。

现在 AGENTS.md 的工作流段落写明了：`language` 只管工作流的文档和回复；提交信息、PR 文字和项目对外发布的文档保持项目原来用的语言。

规则没有点名的只有两样：代码注释，和 fragment 的详情。两者现在都是英文。**已加（2026-12-01，你同意后）：** AGENTS.md 的项目部分多了一句 `Code comments and the details of a change fragment are written in English.`

### X-6 工作流文档进不进公开仓库

仓库是公开的，`.gitignore` 里已经有一条 `docs/private/`（只留在本地的开发笔记）。工作流的决策日志、迭代目录、决策简报按设计是要提交的，提交了就是公开的。AGENTS.md 已经规定不提交个人数据，迭代文档同样受这条约束。

负责人确认工作流文档随项目公开提交，继续按 `AGENTS.md` 的规则排除个人数据。

### X-7 文档和 PR 标题的自动检查

安装器提供示例 `docs/workflow/templates/ci-example.yml`。项目已启用 X-1 的 Git hook，并在独立的 PR 工作流里运行两项检查。

PR 工作流运行两项检查：

- `lint-docs`：跑 `node scripts/workflow/lint-docs.mjs`。
- `pr-title`：用提交约定检查 PR 标题。这个仓库只允许 squash 合并，进入 `master` 的标题就是 PR 标题，手动开的 PR 只有这里能查到。它查什么取决于第 8 项选了哪种约定。

**两个都已加（2026-12-01，你同意后）：** `.github/workflows/workflow-checks.yml`，只在 PR 上运行。它是单独一个文件，没有动 `ci.yml`，所以不参与发版前的那一轮 CI。仓库没有设置必需的状态检查，所以这两个任务失败时 PR 上会显示红叉，但不会拦住合并；要它们拦，得在 GitHub 的规则集里把它们设为必需。

## 6. 接入时提请确认的事项

集中列在这里，编号和上文对应。

1. 设计冻结第 8 节的六条推断（I-1 到 I-6），逐条确认或更正。
2. 设计冻结第 9 节的两处不一致（C-1 学校门户，C-2 项目描述），各选一边或说明实情。
3. 第 3 节迁入的四条决策是否摘得对（确认了就算你过目了）；第四条的理由由你补。
4. 第 4.1 到 4.3 节：宪章的硬约束、非目标、稳定性预期，是否按拟写稿写入 `docs/governance/PROJECT_CONTRACT.md`。
5. 第 4.4 节：C 档路径选哪些，写入 `docs/governance/workflow.config.json` 和宪章第 5 节。建议组（14%）要不要；数据模型、依赖清单、生成文件、手册、安全三个文件、打包这六组各自加不加。
6. 第 4.5 节：冒烟命令写哪几条。
7. 第 4.6 节：`release.mode` 用 `manual` 还是 `ask`；`versioning: project`、`commands` 和 `verify` 是否按拟写稿。
8. 第 4.7 节：提交信息约定选 A、B 还是 C；标题长度上限定多少。
9. 第 4.8 节：合并策略选 `manual`、`ask` 还是 `auto`。
10. X-1：第 8 项定了之后，要不要装 git hook。
11. X-2：是否修改 `scripts/make_release.py` 和 `.dockerignore`，把工作流文件排除在安装包之外。
12. X-5：要不要在 AGENTS.md 的项目部分加一句“代码注释和 fragment 详情用英文”。可加可不加。（第一版这一项是三句说明，其中 X-3、X-4 两句已经不需要了。）
13. X-6：工作流文档是否提交到公开仓库。
14. X-7：CI 里要不要加 `lint-docs` 和 `pr-title` 两个任务，各自定。
15. 以上都定了之后：是否把 `docs/spec/DESIGN_FREEZE.md` 标为 `confirmed`。
16. 是否在 README 末尾加一行致谢：`This project is developed with [Vibe Coding Workflow](https://github.com/Liam-Frost/Vibe_Coding_Workflow).`（README 有中英两份，中文版用中文写。）

## 7. 你的回答，和据此做了什么（2026-12-01）

编号沿用第 6 节。最初的实施记录如下，后续更新见本节末尾。

| # | 你的回答 | 状态 |
|---|---|---|
| 1 | 六条推断都对 | 已记进设计冻结第 8 节 |
| 2 | C-1 以代码为准：学校门户的导入器早就在程序浏览器里运行，也存学校密码。C-2：描述是旧话 | 已记进设计冻结第 9 节。三处旧话本身还没改，见下面的“还没定” |
| 3 | 四条决策没问题 | 四条保持 `reviewed: true`。第四条的 `why` 还空着，文档检查为此一直给一条警告 |
| 4 | 先要求逐条对照代码核查，随后确认写入 | 宪章已写入，核查过程见第 8 节，写入结果见本节末尾 |
| 5 | 按我的建议 | 见下。等写配置时落下；数据模型那条进宪章 |
| 6 | 按我的建议 | 见下。等写配置时落下 |
| 7 | 你同意后 agent 跑 `prepare` 并开发版 PR | 即 `release.mode: ask`。等写配置时落下 |
| 8 | 以后改用 Conventional Commits；发版 PR 的标题保留 `Release X.Y.Z`；标题长度上限放宽 | 配置要写成“Conventional Commits，或者 `Release X.Y.Z`”，写法见下。上限我建议 160：最近 50 条里最长的 141 个字符，改用 Conventional 格式还要加上十几个字符的前缀 |
| 9 | 没问题 | 我理解为保持配置里现在的 `manual`（agent 从不合并），写配置时再跟你确认 |
| 10 | 装 | 已装：`commit-msg` 和 `pre-commit`。没有工作流脚本的检出不受影响 |
| 11 | 改 | 已改 `scripts/make_release.py` 的排除表和 `.dockerignore`，并在 `tests/test_package.py` 加了一条测试。新增的 98 个文件现在没有一个会进安装包 |
| 12 | 加 | 已在 AGENTS.md 的项目部分加了一句 |
| 13 | 提交到公开仓库 | 照常提交。`.gitignore` 不用改 |
| 14 | 两个任务都加 | 已加：`.github/workflows/workflow-checks.yml`，单独一个文件，没有动 `ci.yml` |
| 15 | 先不标 | 设计冻结保持 `draft` |
| 16 | 加 | 已在两份 README 末尾各加一行 |

### 我对第 5 项的建议（C 档路径）

- **纳入**：建议组（CI、fragment schema、版本 manifest、发版工具、LICENSE），再加 `backend/autoapply/agent/apply.md`。合起来是最近三个月提交的 19%。手册决定 agent 怎样填申请，改动不多（6 次），每次改之前问你一句是值得的。
- **数据模型不按路径纳入，改成宪章里的一条硬约束**：数据库只加表、加列；改已有的列（改名、改类型、改含义）、删列、删表之前先问你。按路径纳入会让每五次改动里有一次变成完整迭代，而其中绝大多数只是加一列，现有的补列机制本来就能安全处理。真正回不去的是改和删，这条约束正好只管它们。这是一条新规则，现有文档里没有，依据是你确认过的 I-3。
- **不纳入**：依赖清单（“新增依赖先问”本来就是 C 档决策）、生成文件（已被 AGENTS.md 禁止手改，CI 也会查）、安全三个文件、打包、`api/main.py`。

### 我对第 6 项的建议（冒烟命令）

写三条，和 CI 用的一样：

1. `uv run --no-project --python 3.12 --with pyyaml==6.0.3 python scripts/release.py validate`
2. `uv run --no-project --python 3.12 --with pyyaml==6.0.3 python scripts/release.py generate --check`
3. `uv run pytest -q`

前两条几秒钟，第三条约五分半钟。`cd frontend && npm test` 不建议写进去：它要先装前端依赖，新建的检出里会直接失败；发版就绪检查本来就要求 `master` 上的 CI 是绿的，而 CI 里有它。pytest 也不建议在这里强制界面测试，理由相同。

### 第 8 项的初始配置写法

工作流的提交检查只有三种模式：`conventional`、`custom`（一条正则）、`none`。“Conventional Commits 再加 `Release X.Y.Z`”要用 `custom` 表达：

```json
"commit": {
  "convention": "custom",
  "pattern": "^((feat|fix|docs|refactor|perf|test|build|ci|chore|revert)(\\([^()\\s][^()]*\\))?!?: \\S|Release \\d+\\.\\d+\\.\\d+)"
}
```

用装好的检查脚本试过：`Release 2.2.0`、`Release 2.1.2 (#159)`、`Release 2.2.0-rc.1`、`feat(prepare): …`、`fix: …`、`refactor(api)!: …`、Dependabot 的长标题都通过；`Preparation: …`、`calendar: …`、`Release notes for …`、`feature: …` 都被拒；超过 72 字符的照样报长度。

换成 `custom` 不丢东西：版本号本来就由项目自己定（第 7 项的 `versioning: project`），没有别的脚本依赖 `conventional` 这个值。这段要写进 `docs/governance/workflow.config.json`，那是 D 档文件，写的时候会再问你。

### 两个治理文件已写入（2026-12-01，你看过第二稿后说“写”）

- `docs/governance/workflow.config.json`：
  - `tiers.C`：建议组加 `agent/apply.md`，共 7 个路径；
  - `commit`：`custom` 加上面的正则，`max_subject: 160`；
  - `delivery.merge: manual`（2026-12-06 起改为 `agent`，见决策日志 D-20261206-agent-merges）；
  - `release`：`mode: ask`、`versioning: project`，`commands` 和 `verify` 照第 4.6 节；
  - `smoke`：照上面的三条。
- `docs/governance/PROJECT_CONTRACT.md`：8 条不变量、5 条禁止、5 条非目标照第 4.1、4.2 节；C 档范围写进第 5 节；稳定性预期四项都没勾，留给你。

写完之后核对过：`workflow.config.json` 是合法的 JSON；文档检查 0 错误，剩 1 条警告（第四条决策没写理由）；会话快照里出现了 13 条硬约束。用装好的检查脚本试了 6 个标题：`Release 2.2.0`、Conventional 格式的标题、Dependabot 的长标题都通过，旧写法的标题和超过 160 字符的被拒。用 `guard-path.mjs` 查了 9 个路径：7 个 C 档路径里抽查的 4 个都要求先问，`models.py` 和 `api/main.py` 放行，两个治理文件是 D 档。

### 还没定的

1. **稳定性预期**（第 4.3 节）四个勾选项勾哪些。
2. **第四条决策的理由**（每次发版默认只升修订号）。不写也行，文档检查会一直给一条警告。
3. **`CONTRIBUTING.md`「Sending a change」** 里要不要加一句说明标题格式。
4. **和代码对不上的旧文字**改不改，本报告第 8 节逐处列了：学校门户（C-1）、项目描述（C-2）、邮箱只读（C-3）、数据发到哪里（C-4）、职业阶段的档数（C-5）。
5. **设计冻结的确认时间**。负责人 2026-12-02 决定继续保持 `draft`。

### 2026-12-02 的 PR 修复

- Windows 上的 Codex hook 通过 Git 查找仓库根目录，从子目录启动时也能加载快照和校验。
- PR 标题须符合 Conventional Commits 或 `Release <version>`，其中版本格式与发布工具一致。Git 生成的 merge、fixup 等提交信息仍可通过本地 Git hook。

## 8. 第二稿：逐条对照代码核查（2026-12-01）

负责人指出第一稿没有核对代码。第二稿把设计冻结的每一行、宪章拟写稿的每一条都对照代码核了一遍，每行末尾写了代码里的出处。核对用到的命令都是只读的（读文件、搜索、数 `catalog.json` 的条目、列出代码里写死的外部地址）。

### 改了的

| 位置 | 第一稿 | 代码里实际是 | 依据 |
|---|---|---|---|
| 设计冻结 §1、§2、§4、§5；宪章不变量 | 邮箱只读 | 读信不改动邮箱，但程序会写信并从用户的 Gmail 发出（用邮件投递的申请、回复雇主）；默认先给用户看过再发 | `outbox.py`、`mail.py` 第 30–32 行和第 261 行起、`config.py` 的 `mail.send` |
| 设计冻结 §1 | 职业阶段三档 | 五档：学生（实习、co-op）、应届、1–3 年、3–8 年、8 年以上或管理 | `persona.py` 的 `STAGES` |
| 设计冻结 §2 | 发送方式“可按公司设置” | 按公司只能设成一种：列出的公司一律交给用户按最后一下 | `agent/work.py` 的 `policy()`、`config.py` 的 `policy.manual_companies` |
| 设计冻结 §2 | 岗位来源没提学校门户 | 学校门户由 agent 登录去读；手动添加的链接也是来源；这两类入库时不过滤 | `agent/scan.py`、`sources/pdportal.py`、`intake.py` |
| 设计冻结 §3；宪章不变量 | “数据只发给 AI 服务和招聘网站” | 还会连用户的邮箱、Telegram 和 Discord 机器人、准备功能的搜索；没有遥测 | 代码里写死的外部地址逐个列过 |
| 设计冻结 §3；宪章非目标 | “没有账号体系” | 没有要向项目方注册的账号，但本地有一个管理员登录 | `access.py` |
| 设计冻结 §3、§5；宪章不变量 | 不编造的“检查写在代码里” | 只有一部分：定制简历是代码规则，求职信是另一次模型核对，程序写的信看缺项标记；填表靠写给 agent 的手册 | `tailor.py`、`materials.py` 的 `check_letter`、`outbox.py`、`agent/apply.md` |
| 设计冻结 §4、§5 | 发送规则由程序守住 | 程序告诉每次运行能不能发，`sending` 工具在不能发的模式下拒绝，记为已发送要有确认；但程序不识别每个提交按钮，最终靠 agent 遵守 | `agent/run.py` 的 `sending()`、`agent/work.py` |
| 设计冻结 §5 | “CI 必须通过” | 是 CONTRIBUTING.md 的规定，仓库没有设必需的状态检查 | GitHub 仓库设置 |
| 设计冻结 §5；宪章不变量 | 测试不触达真实的 AI 和网站 | 模型、搜索、机器人在 `conftest.py` 里替换掉了；网站这一侧没有网络层面的拦截 | `tests/conftest.py` 第 80–106 行 |
| 设计冻结 §4 | Node.js 20 及以上 | 只有 CONTRIBUTING.md 这么写；`package.json` 没有版本要求，CI 用 22 | `frontend/package.json`、`ci.yml` |

### 删了的（负责人要求）

- 设计冻结 §3 的“不绕过网站的保护：不解、不绕 CAPTCHA，不伪装浏览器……”；
- 设计冻结 §5 基本规则里的“不绕过网站的保护”；
- 宪章拟写稿“禁止”里对应的一条。

### 核对后没有改的

其余各行都对上了代码，例如：46 家雇主和 16 个招聘网站（`catalog.json`）；预算 400 步、45 分钟（`config.py`）；默认监听 `127.0.0.1:8000`、本机也要登录、加盐 scrypt 哈希（`access.py`）；密钥放 keyring 或加密文件（`secrets.py`）；登录状态加密存盘（`browser.py`）；Docker 镜像有 x86-64 和 ARM64（`release.yml`）；GitHub 只用来查更新（`updates.py`）；数据库只补列（`db.py`）；迁入的四条决策（`release/versions.py`、`release/cli.py`、`agent/`）。

只有文档、代码里无从核对的（政策和流程，例如“不给旧版本打补丁”“agent 不推 tag”），在设计冻结里标为“只有文档”。

### 新记下的文档与代码不一致

设计冻结第 9 节加了三处。设计冻结已按代码写；这些文档本身还没改，等你定：

- **C-3 邮箱只读**：`README.md`、`README.zh-CN.md`「What it does」，`CONTRIBUTING.md`「Add a mailbox」，以及 `mail.py`、`mailbox.py`、`outlook.py` 开头的说明。
- **C-4 数据发到哪里**：`README.md`「Your data」只列了 AI 服务和招聘网站。
- **C-5 职业阶段**：两份 README 写的是三档。

加上原来的 C-1（`CONTRIBUTING.md`「Add a school portal」、`portals.json` 的 `_about`）和 C-2（`pyproject.toml` 的 `description`）。
