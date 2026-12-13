---
status: confirmed          # draft | confirmed。改为 confirmed 属于 D 档操作，agent 必须先问你。
---

# 设计冻结（DESIGN_FREEZE）

## 文档目的

本文档用于记录项目**已冻结的设计边界**。

它回答一个问题：

> “哪些设计决策在未明确重新讨论前，不应再发生变化？”

一旦确认，本文件将：
- 防止范围悄然扩张
- 防止 AI 自动引入新的架构假设
- 作为后续迭代的参考基准

> **本稿的来历。** 由 `/wf-adopt` 于 2026-12-01 起草，描述的是项目**现在的样子**（`master` 的 `35157f1`；已发布 2.1.2，另有 10 条待发布的变更片段，下一版是 2.2.0），不是重新设计。
>
> **这是第二稿。** 第一稿主要照着 README 等文档写，负责人指出它没有对照代码，写错了几处（例如把邮箱写成只读）。第二稿把每一行都对照代码核过一遍。每行末尾的标注：
> - `source`：哪份现有文档这么写；
> - `核对`：代码或配置里的出处，就是这一行成立的依据；
> - `只有文档`：政策或流程，代码里无从核对。
>
> 文档和代码说法不同时，本稿按代码写，并把不同之处记在第 9 节。第一稿到第二稿改了哪些，见 `docs/workflow/ADOPTION.md` 第 8 节。

---

## 1. 项目意图（已冻结）

- 项目解决的核心问题：求职要在许多雇主网站上重复做同样的事：找岗位、填申请表、写信、追踪回信。AutoApply 把这些事接过去：找岗位，按用户自己写的规则评分，由一个 AI agent 把每份申请从岗位页做到确认页（或者用邮件投递），只有用户本人能回答的事才问用户；之后读邮箱追踪结果，并替用户起草、发送给雇主的邮件。 `[source: README.md；核对: agent/work.py、agent/run.py、mail.py、outbox.py]`
- 主要用户：为自己求职的个人。首次运行的向导问职业阶段、领域和目标岗位，据此设好过滤条件、评分规则和界面；不限于软件岗位。职业阶段有五档：找实习或 co-op 的学生、应届、1–3 年经验、3–8 年经验、8 年以上或管理。 `[source: README.md「What it does」（写的是三档）；核对: persona.py 的 STAGES 和 FIELDS]`
- 利益相关方：一位维护者（单人项目），以及按清单添加条目的外部贡献者（雇主、招聘网站、登录方式、邮箱、地区包、翻译）。 `[source: SECURITY.md「What to expect」；CONTRIBUTING.md；只有文档]`
- 核心价值主张：一个运行在用户自己机器上（自己的电脑，或自己的服务器）的求职助手。agent 像一个细心的人那样完成申请；表单需要而用户的材料里没有的内容，它去问；材料里有的，它自己找、自己用。 `[source: README.md；核对: agent/apply.md 第 18 行起]`

---

## 2. 明确目标（已冻结）

- 发现岗位，五类来源：
  - 有公开接口的招聘系统：Greenhouse、Lever、Ashby、SmartRecruiters、Workday；
  - 八家大型科技公司的官网（各有一个小适配器）；
  - 带订阅源的行业招聘网站；
  - 任意招聘页：在程序的浏览器里打开，由模型挑出哪些链接是岗位；
  - 需要登录的学校门户（目前是 UBC 的 PD Portal）：由 agent 用保存的登录进去读；用户手动添加的岗位链接也算一类。

  随程序提供已核对的清单：46 家雇主（Workday 24、官网 8、Greenhouse 7、Ashby 4、Lever 2、SmartRecruiters 1）和 16 个招聘网站（都是订阅源）。 `[source: README.md；docs/SOURCES.md；核对: catalog.json；sources/public.py、sources/bigtech.py、sources/watch.py；agent/scan.py、sources/pdportal.py]`
- 评分分两步：
  - 入库前先用便宜的文字规则过滤，不花 AI：标题里的岗位类别词和领域词、排除词（如 senior）、国家、发布天数。学校门户和手动添加的链接不过滤。
  - 通过的才存下来，由模型按用户可编辑的自然语言规则（`knowledge/scoring.md`）对完整职位描述评分；没有描述的岗位不评分。

  `[source: README.md；docs/SOURCES.md「入库条件」；核对: intake.py、scoring.py]`
- 申请：一个 agent 打开雇主网站，读页面、登录或注册、按个人资料和简历填写每一节、上传文件，每一步之后复查。注册新账号时，密码由程序生成并保存。 `[source: README.md；核对: agent/run.py（type_password，new=true 时生成密码）、agent/apply.md]`
- 留痕：每个问题填了什么、依据是什么都有记录；用户可以改某一条，或用一句话说要改什么，agent 下一次运行照着改。 `[source: README.md；核对: drafts.py、agent/work.py 的 record_of、answers_of]`
- 发送方式由用户选，默认是自动：
  - 没有待答问题时自己发送（默认，`submit.policy=auto`）；
  - 用户批准记录后发送；
  - 停在最后一步，把窗口交给用户。
- 用户指定的公司仍由本人完成最后一步。定时查找、自动准备默认开启；邮件默认先给用户看过再发。
- 升级保留用户原有的每一项设置，不降低已有的自动化程度，不要求重新确认。
  （2026-12-13 依 ADR-0013 改回。#195 曾把默认改成批准后发送，并在升级时暂停无法证明同意过的自动项；负责人 2026-12-01 定的是默认自动。）
- 追踪结果：读邮箱，识别确认信、拒信、面试邀请，更新对应的申请。 `[source: README.md；核对: mail.py、mailbox.py]`
- 写信和发信：
  - 程序替用户写信：用邮件投递的申请，以及回复雇主问题的信。信从用户自己的邮箱发出。
  - 默认先给用户看过再发（`mail.send: review`），也可以设成没有缺项就自动发。每封信发出之前先存进记录（收件人、正文、附件）；正文里还有 `[[…]]` 缺项标记的不发。
  - 目前只有 Gmail 能发信。

  `[source: README.md 没有写，并且说邮箱是只读的，见第 9 节 C-3；核对: outbox.py、mail.py 的 send_message 和 can_send、config.py 的 mail.send]`
- 日历：截止日期、面试、测评和雇主的要求在同一个日历上；雇主时区的时间换算成用户的；有提醒，也有可订阅的日历源（订阅地址带一个只能读日历的令牌）。 `[source: README.md；核对: agenda.py、clock.py、reminders.py、ics.py]`
- 面试与测评的准备：带来源的调研、计划、材料与练习（AI 对用户自己的回答给反馈）、事后复盘。 `[source: README.md；docs/STATUS.md「Preparation for interviews and assessments (2.2.0)」；核对: prep/ 下的 research、materials、practice、sessions、experience]`
- 在手机上可达：Telegram 机器人、Discord 机器人或 Discord webhook。机器人的卡片带按钮，回复卡片或对机器人说几个字即可处理；webhook 的卡片没有按钮，只有链接。 `[source: README.md；核对: notify.py、bots.py、chat.py、discord.py]`
- 持续运行：
  - 桌面上常驻托盘；
  - 也能装在没有屏幕的 Linux 服务器或 NAS 上（Docker，或 systemd 用户服务），从别的设备的浏览器使用。

  `[source: README.md「On a server」；核对: tray_menu.py、launcher.py；scripts/package/linux/install.sh 的 --service；Dockerfile]`
- 多平台分发：Windows 安装器、macOS 磁盘映像、Linux 安装包、便携 zip、Docker 镜像（x86-64 和 ARM64）。程序内可以查找、下载、校验并切换到新版本；从源码检出或在容器里运行时不自动更新。 `[source: README.md「Install」；核对: .github/workflows/release.yml（docker buildx 构建 linux/amd64 和 linux/arm64）；updates.py]`
- 多种 AI 服务与故障切换：
  - 服务：Claude 订阅、ChatGPT 订阅、Anthropic、OpenAI、Gemini、DeepSeek、Qwen、OpenRouter 等 API，以及任意 OpenAI 兼容端点。
  - 切换：在用的服务额度用完、被限流或连不上时，同一步在下一个备份服务上重做；主模型和小模型都这样。

  `[source: README.md「AI services, backups and allowance」；核对: llm.py、llm_sdk.py、llm_codex.py、llm_openai.py、config.py 的 llm.provider]`
- 界面三种语言（中文、英文、法文）。 `[source: CONTRIBUTING.md「Add or fix a translation」；核对: frontend/src/locales/languages.json]`
- 如实报告验证程度：区分“真实使用过”“端到端跑过”“只有单元测试”。 `[source: docs/STATUS.md；只有文档]`

---

## 3. 明确非目标（已冻结）

- 不编造关于申请人的任何内容：答案、求职信、定制简历只来自简历、个人资料和用户的回答，缺的去问。落实在两处：
  - 写给 agent 的规则：填表时不编造，有待答问题时不发送（`agent/apply.md`、`agent/run.py` 给 agent 的说明）；
  - 程序里的检查：
    - 定制简历：本人材料是唯一事实依据，写作和取舍交给模型。不得引入本人材料里没有的数字或工具名；改写、重排、删减最不相关的条目以适应页数都由模型决定。用户保存的资料直接可用，不需要逐条授权；用户可以排除某一条。
      （2026-12-13 依 ADR-0013 改回。#198 曾要求按项目逐项核验角色、日期、数字、单位和工具的出处，并只允许使用逐条确认过的经历。）
    - 求职信：由模型用申请人的全部材料来写。写完后由另一次模型调用核对每个说法能否追到简历和个人资料，有疑问的退回重写；重写后仍有疑问的，标出来和信放在一起给用户看，信仍然可用。这是模型做的检查，不是代码规则，也不要求照抄原句（`materials.py` 的 `check_letter`）；
    - 程序写的信：带缺项标记的不发（`outbox.py`）；
    - 个人资料改了：只有答案依据的那几行变了的未发申请才受影响，由 agent 按新内容重做受影响的答案；用户选“保持原样”即恢复原批准（`facts.py`）。

  `[source: README.md「What it will not do」；CONTRIBUTING.md「Ground rules」；核对: 括号里的文件]`
- agent 不接触密码：
  - 保存的密码由程序输入到网站自己的登录页，agent 只知道“已输入”；
  - 这个网站的密码从工具的每个返回值和运行日志里去掉，截图时密码框被遮住。

  `[source: README.md「What it will not do」；SECURITY.md；核对: agent/run.py 的 type_password 和 hidden；auth.py；secrets.py]`
- 不是替他人投递或批量投递的工具：一个安装只有一个管理员账号、一份个人资料。 `[source: README.md「License」；核对: access.py（一个管理员）、config.py 的 PROFILE_MD]`
- 没有遥测，也没有要向项目方注册的账号（本地只有一个管理员登录）。程序只连这些地方：
  - 用户自己配置的服务：AI 服务、招聘网站及其登录服务、用户的邮箱（Gmail、Outlook、IMAP）、用户的 Telegram 和 Discord 机器人、准备功能用的搜索；
  - GitHub 的发布列表：每天一次，可以关掉，不带用户信息。

  `[source: README.md「Your data」只列了 AI 服务和招聘网站，见第 9 节 C-4；核对: 代码里写死的外部地址逐个列过，没有统计或遥测地址；api.github.com 只出现在 updates.py]`
- 不为各个招聘系统写驱动，也不要围绕 agent 的回退链、修复 agent、闸门、从运行中学出来的插件和自检：2.0 已全部移除，不保留为回退。闸门包括任何让申请停下来等人、而不对应硬限制的检查（宪章第 0 节）。 `[source: README.md「What earlier versions got wrong, and what changed」；核对: config.py 里 2.0 删除的设置清单；backend/autoapply 下没有驱动模块]`
- 服务器自身不做 HTTPS；从本机之外访问，要在前面放一个做 HTTPS 的反向代理。没有 HTTPS 时，远程窗口不给别的设备用。 `[source: README.md「Your data」「On a server」；核对: cli.py、launcher.py 没有证书参数；remote.py]`
- 不给旧版本打补丁：修复只以新版本发布。 `[source: SECURITY.md「Supported versions」；只有文档]`

---

## 4. 架构方向（高层，已冻结）

- 架构风格：本机运行的单体程序。后端 `backend/autoapply`（FastAPI、SQLAlchemy 加 SQLite、Playwright），前端 `frontend`（Vue 3）。 `[source: README.md「Development」；核对: pyproject.toml、frontend/package.json]`
- 前端构建成静态文件后，由后端在同一个端口上提供，运行时不需要 Node.js。 `[核对: api/main.py 第 4136 行起挂载 frontend/dist；scripts/make_release.py 打进构建好的界面]`
- 申请的做法：一个 agent、一次运行、一套浏览器工具，从岗位做到确认。
  - 对某个招聘系统的了解，是 agent 读的文字笔记：`agent/playbooks/` 下 9 份（Amazon、Ashby、Google、Greenhouse、Lever、Orbis、SmartRecruiters、SuccessFactors、Workday），加上它对每个网站自己写的笔记；
  - 怎样填表，写在可以编辑的手册里（`agent/apply.md`）。

  `[source: README.md「How an application goes out」；CONTRIBUTING.md；核对: agent/playbooks/、agent/apply.md、sites.py]`
- 程序与模型的分工：agent 判断页面怎么做；下面几件事程序管，各自管到什么程度不一样：
  - 密码：代码强制，见第 3 节。
  - 预算：代码强制。每次运行在工具调用处计步数、计时，用完就结束。
  - 发送：
    - 程序告诉每次运行能不能发；不能发的模式下，agent 用来声明“要发了”的 `sending` 工具会拒绝；
    - 记为已发送，要有确认页的文字、地址，以及它和岗位的对应；
    - 程序不识别每个网站的提交按钮，所以这一条最终靠 agent 遵守，并按它汇报。
  - 不编造：见第 3 节。
  - 状态：见下一条。

  `[source: README.md「What it will not do」；核对: agent/run.py 的 sending()；agentbudget.py；agent/work.py 第 621 行起]`
- 状态管理：申请的状态、记录、日志和预算在数据库和磁盘上，不依赖模型的记忆；被打断的运行从那里接着做。用户的一切都在用户的机器上：一个 SQLite 数据库、用户的文件、几份可读可改的 Markdown（个人资料、评分规则、网站笔记）。 `[source: README.md「How an application goes out」「Your data」；核对: agent/run.py（journal.jsonl、record.json、questions.json）、runstate.py、knowledge.py]`
- 数据位置：`data/`（数据库 `app.db`、文件、会话）和 `knowledge/`（Markdown），都不进 git，可以用环境变量 `AUTOAPPLY_DATA`、`AUTOAPPLY_KNOWLEDGE`（或整体的 `AUTOAPPLY_ROOT`）改到别处。 `[核对: config.py 第 13–17 行；.gitignore]`
- 数据库结构的演进：启动时建表，再按 `db.py` 里的 `_NEW_COLUMNS` 清单补上后来新增的列。没有迁移框架，也没有删列、改列、删表的机制。 `[核对: db.py 的 init_db、_add_missing_columns；仓库里没有 alembic，没有 DROP]`
- 密钥：
  - 密码、API key、OAuth 令牌放在系统 keyring；没有 keyring 的服务器上，放在加密文件 `data/secrets.bin`，主密钥默认在它旁边，可以放到别处；
  - 保存的登录状态（cookie 和 local storage）加密存盘；
  - 密钥不写进数据库、日志、运行记录和模型上下文。

  `[source: README.md「Your data」；SECURITY.md；核对: secrets.py；browser.py 用 secrets.encrypt_json 保存登录状态]`
- 部署模式：
  - 桌面：托盘图标，加上 `http://127.0.0.1:8000` 的页面；
  - 服务器：Docker 镜像或 systemd 用户服务。需要人操作的浏览器窗口显示在程序自己的页面里：截图加点击，或者虚拟屏幕加 noVNC。

  `[source: README.md「First run」「On a server」；核对: access.py 的 DEFAULTS（host 127.0.0.1，port 8000）；remote.py、vscreen.py]`
- 访问控制：
  - 页面要登录，在本机也要：一个管理员账号，只存加盐的 scrypt 哈希；
  - 本机的托盘和命令行用 `data/local.token` 代替登录；
  - 默认只监听 `127.0.0.1`；
  - 带 Origin 的请求必须来自程序自己的地址，别的网站发来的请求被拒绝（唯一的例外：PD Portal 可以调用导入岗位的接口）。

  `[source: README.md「Your data」；SECURITY.md；核对: access.py；api/main.py 第 378–403 行]`
- 集成边界：
  - AI 服务：经同一个接口调用并做故障切换。 `[核对: llm.py]`
  - 招聘网站：
    - 公开接口读岗位（`sources/`），浏览器工具做申请（`agent/hands.py`）；
    - 两个浏览器后端：Playwright 为默认，nodriver（驱动一个普通的 Chrome）为可选安装；
    - 用哪个浏览器按网站定：一个网站的登录在哪个浏览器里做的，这个网站的所有工作都在那个浏览器里做。

    `[核对: sources/、agent/hands.py、browser_policy.py；pyproject.toml 的 nodriver 可选依赖]`
  - 邮箱：
    - 读：Gmail（Google 的 API）、Outlook（OAuth 加 IMAP）、通用 IMAP。读信不改动邮箱：IMAP 文件夹只读打开，正文用 `BODY.PEEK[]` 取，不会标成已读；Gmail 这一侧代码里没有改标签、移动、删除的调用。
    - 写：只有 Gmail 能发信，并且要用户授予发送权限。授权时还一并申请了 compose 和 modify 权限，代码里目前没有用到。
    - Outlook 这条路还没用真实邮箱跑过。

    `[核对: mailbox.py 第 222、229 行；mail.py 第 30–32 行（SCOPES）、第 90–94 行（can_send）、第 261 行起（send_message）；outlook.py 开头的 STATUS]`
  - 通知：Telegram 机器人、Discord 机器人或 webhook。 `[核对: notify.py]`
  - GitHub：只用来查询新版本和下载发布包。 `[核对: api.github.com 只出现在 updates.py]`
  - 准备功能的网页搜索：AI 自带的搜索、程序浏览器上的 Bing 或 Google、Brave Search，或用户的 SearXNG。查询词不含用户的姓名、邮箱、简历和邀请信原文。 `[source: README.md「Your data」；核对: prep/search.py（clean_query）]`
  - 日历订阅：别的日历程序按订阅地址来读，地址里的令牌只能读日历。 `[核对: ics.py]`
- 界面：由共享组件和 `frontend/src/style.css` 里的令牌搭成，内容不决定布局；规则写在 `docs/component-guidelines.md`，并由测试去量。 `[source: CONTRIBUTING.md「Change the interface」；docs/ui-quality-assurance.md；核对: frontend/src/style.css、tests/test_ui_layout.py]`
- 评估方式：用带“雇主一侧”的评估表单评判一次运行，以雇主收到了什么为准，而不是钉在真实网站保存页面上的测试。 `[source: README.md 1.x 与 2.0 的对照表；CONTRIBUTING.md；核对: eval/（forms/、run.py、server.py）]`
- 发版数据：每条用户可感知的变更是一个 change fragment；`CHANGELOG.md`、程序内的发布历史和 GitHub release notes 都由它生成；“已发布”由 tag 是否存在推出，不写进文件。 `[source: docs/release-architecture.md；核对: scripts/release.py validate 和 generate --check 通过（167 个 fragment、10 个版本）；backend/autoapply/release/]`
- 技术基线：Python 3.12 及以上，依赖由 uv 管理。构建界面要 Node.js：CONTRIBUTING.md 写的是 20 及以上，`frontend/package.json` 没有写版本要求，CI 用的是 22。 `[source: CONTRIBUTING.md「Getting set up」；核对: pyproject.toml 的 requires-python；frontend/package.json；.github/workflows/ci.yml]`

---

## 5. 关键约束（已冻结）

- 不开放修改的基本规则（理由：程序代表一个人行事）。CONTRIBUTING.md 和 PR 模板里是四条，其中“不绕过网站的保护”一条，负责人 2026-12-01 要求不写进本文件。 `[source: CONTRIBUTING.md「Ground rules」；.github/PULL_REQUEST_TEMPLATE.md「Not open to change」]`
  1. 不写任何不在申请人自己材料里的、关于申请人的内容。程序里的检查覆盖定制简历（仅调整原稿按原稿核验，按岗位选材逐项目核验本人确认的依据）、求职信（另一次模型调用核对）和程序写的信（缺项标记）；填表时靠写给 agent 的手册，见第 3 节。
  2. 申请只按用户选定的方式发送，拿到确认才记为已发送；任何修改都不得放松这条规则，或它要求的确认。程序怎样落实，见第 4 节“程序与模型的分工”。
  3. 密码和会话留在用户的机器上，永不进入提示词或日志。 `[核对: secrets.py；agent/run.py 的 hidden；remote.py（输入不记日志，画面不落盘、不给模型看）]`
- 读邮件时不改动邮箱：IMAP 文件夹只读打开，正文用 `BODY.PEEK[]` 取。发信只经 Gmail，每封信先存进记录再发。 `[source: CONTRIBUTING.md「Add a mailbox」只写了读的部分；核对: mailbox.py、outbox.py]`
- 每份申请有预算（默认 400 步、45 分钟），用完就停下，问用户要不要再给。 `[source: README.md「What it will not do」；核对: config.py 的 agent.budgets.apply；agentbudget.py]`
- 不提交密钥和个人数据（姓名、邮箱地址、申请记录），代码、测试、截图、日志里都不行。 `[source: AGENTS.md；CONTRIBUTING.md「Sending a change」；只有文档]`
- 测试不调用真实的 AI 服务：`tests/conftest.py` 把模型调用、联网搜索和机器人都替换掉了。真实网站这一侧，conftest 没有在网络层面拦截，靠测试只打开本地页面。 `[source: README.md「Development」；CONTRIBUTING.md；核对: tests/conftest.py 第 80–106 行]`
- 发版数据的规矩：
  - 用户可感知的变更，在同一个 PR 里带 change fragment；
  - `CHANGELOG.md` 和 `backend/autoapply/releases.json` 是生成的文件，永不手改；
  - 已发布的 fragment 只能经 `release.py correct` 修改；
  - 版本号只由 `release.py prepare` 改。

  CI 检查生成文件和数据是否一致；PR 缺 fragment 时 CI 只提醒，不拦。 `[source: AGENTS.md；docs/release-workflow.md；核对: .github/workflows/ci.yml 的 Release data 作业]`
- agent 不创建或推送 tag，不运行 `release.py publish --yes`，不创建 GitHub release，除非负责人为那一次发版明确开口。 `[source: AGENTS.md；docs/release-workflow.md §7；只有文档]`
- 修改经 PR 进入 `master`，只允许 squash 合并，PR 标题就是提交信息。“CI 必须通过”是 CONTRIBUTING.md 的规定，仓库没有设必需的状态检查，GitHub 不会拦。 `[source: CONTRIBUTING.md「Sending a change」；核对: GitHub 的仓库设置和 master 的规则集，2026-12-01 读取]`
- 界面只用共享组件和 `frontend/src/style.css` 里的令牌；每段文字是 i18n key，用词按术语表，中、英、法三语。 `[source: AGENTS.md；CONTRIBUTING.md「Change the interface」；docs/component-guidelines.md「Rules for a new page」；核对: frontend/src/locales/]`
- 说一个改动有效之前，先跑 `uv run pytest`（改了界面再跑 `cd frontend && npm test`），并说明是对着什么跑的。 `[source: AGENTS.md；只有文档]`
- 许可：PolyForm Noncommercial 1.0.0；界面内含未经修改的 noVNC（MPL 2.0）。 `[source: README.md「License」；核对: LICENSE；frontend/package.json 的 @novnc/novnc]`

硬约束的拟写内容见 `docs/workflow/ADOPTION.md` 第 4 节；写入 `docs/governance/PROJECT_CONTRACT.md` 之前要先经你同意。

---

## 6. 已知未知（TBD）

仓库里没有路线图，也没有集中的未决问题清单。 `[inferred from: docs/ 下的全部文档]`
下面是现有文档自己写明“未完成”或“未解决”的事项。这里只指向原文，不替你补全：

- TBD-1：界面的已知未完成项（小屏只逐页查过三页、PDF 预览没有文字层、标签关联没有逐个核对、没有浏览器端到端测试等）。 `[source: docs/DESIGN_SYSTEM.md §9]`
- TBD-2：界面审计里没有解决的三项（服务端文字停留在写入时的语言、分析页一处显示原始值、日历副标题和拼接的句子）。 `[source: docs/ui-ux-audit.md「Not resolved, and what would do it」]`
- TBD-3：术语表列出的已知缺口。 `[source: docs/ux-writing-glossary.md §5]`
- TBD-4：许多部分“只有单元测试，还没有真实使用过”，逐行列在 STATUS.md 里（例如 Outlook 和通用 IMAP 的邮件追踪）。它们是验证上的缺口，不是设计上的未决；列在这里，是为了不让后来的会话把它们当成已验证。 `[source: docs/STATUS.md]`
- TBD-5：安装包没有代码签名，macOS 包没有公证。文档写明这是已知现状，没有写是否打算改变。 `[source: README.md「Install」；SECURITY.md「What does not」]`
- TBD-6：第 9 节记下的文档与代码的不一致，都已按代码写进本文件；那些文档本身改不改、怎么改，还没定。

这些 TBD 在当前阶段是允许存在的，不得在后续悄然补全。

---

## 7. 冻结确认

把文件顶部的 `status` 字段改为 `confirmed` 并提交，即视为确认。这次提交记录了确认人和确认时间。

- 备注（如有）：

确认之后本文档属于 D 档。如需变更，必须：
- 显式讨论
- 形成新的决策记录（ADR 或迭代级 Contract）

---

## 8. 推断条目，请确认

这些行不是现有文档说的，是从代码和配置里读出来的，最可能有错。

**负责人 2026-12-01 确认：六条都对。** 第二稿又对照代码核了一遍，依据写在表里。

| 编号 | 推断 | 依据 | 位置 |
|---|---|---|---|
| I-1 | 前端构建成静态文件后由后端在同一端口提供，运行时不需要 Node.js | `api/main.py` 第 4136 行起把 `frontend/dist` 挂为静态文件；`make_release.py` 的说明写着“the built interface (so Node.js is not needed)” | 第 4 节 |
| I-2 | 数据都在 `data/` 和 `knowledge/`，不进 git，可用 `AUTOAPPLY_DATA`、`AUTOAPPLY_KNOWLEDGE` 改位置 | `config.py` 第 13–17 行的路径定义；`.gitignore` | 第 4 节 |
| I-3 | 数据库结构靠“启动时建表 + `_NEW_COLUMNS` 补列”演进，没有迁移框架，也没有删列、改列的机制。由此推出：改已有的列、删表属于难以反悔的操作 | `db.py` 的 `init_db()` 和 `_add_missing_columns()`；全仓库没有 alembic，也没有 `DROP` | 第 4 节 |
| I-4 | 仓库里没有路线图或集中的未决问题清单 | 读完 `docs/` 下全部文档和根目录的文档后没有找到。`.gitignore` 里的 `docs/private/` 是只留在本地的开发笔记，这个工作树里没有，我没有读到 | 第 6 节 |
| I-5 | 面试与测评的准备功能算在“目标”之内，虽然它还没有发布 | 代码已在 `master`（`backend/autoapply/prep/`）；`pyproject.toml` 仍是 2.1.2；`release.py status` 显示下一版 2.2.0，有 10 条待发布的片段 | 第 2 节 |
| I-6 | AGENTS.md 里的“the owner”和文档里的“the maintainer”指同一个人，即仓库所有者 | SECURITY.md 说是单人项目；AGENTS.md 把发版动作留给 owner；release-workflow.md §7 的标题是“Publish (the owner only)” | 第 1、5 节 |

---

## 9. 文档与代码不一致

按 `/wf-adopt` 的规则，两边的说法都记下来。C-1、C-2、C-3 已由负责人裁决；C-4、C-5 是第二稿核对时新发现的，本文件已按代码写，文档改不改由负责人定。

### C-1 学校门户：程序的浏览器读不读

- 一边：`CONTRIBUTING.md`「Add a school portal」写着，门户在学校登录之后，通常禁止自动访问，所以导入器**从不在程序的浏览器里运行**，它是学生在自己浏览器里点的书签脚本；并且“Never ask for, store or transmit a school password”。`backend/autoapply/portals.json` 的 `_about` 是同样的说法。
- 另一边：`docs/SOURCES.md` 的 UBC PD Portal 一行写着“由 Agent 登录并读取（用保存的登录名和密码……）；也可用书签脚本导入”。`docs/STATUS.md` 写着定时扫描已经真实运行（自 2026-11-19 存入 186 条新岗位），并经它发出 8 份申请。代码里有 `backend/autoapply/agent/scan.py`，开头说明就是“读取需要浏览器和申请人登录的来源（学校门户）”。
- **裁决（负责人，2026-12-01）：以代码为准。** 原话：“学校门户的导入器早就在程序浏览器里运行、也存学校密码，以代码为准。”所以 `CONTRIBUTING.md` 那一节和 `portals.json` 的 `_about` 是没跟上的旧说法。

### C-2 pyproject.toml 的项目描述

- 一边：`pyproject.toml` 的 `description` 写着“drafts each application and fills in the form **after you approve it**”。
- 另一边：`README.md` 写着发送方式有三种，默认是“By itself when nothing is open (the default)”；`backend/autoapply/config.py` 里 `submit.policy` 的默认值是 `"auto"`。
- **裁决（负责人，2026-12-01）：描述是旧话。** 以 README 和默认配置为准：默认是自动发送。
- **本轮后续决定（2026-12-13）**　原裁决记录当时的默认配置。本轮权限迁移生效后，新装网页提交改为逐份批准。既有安装按第 2 节的分项确认规则迁移，见 [ADR-0004](../adr/ADR-0004-application-consent.md)。

### C-3 邮箱是不是只读

- 一边：`README.md`「What it does」写着“Reads your mailbox (read-only)”；`CONTRIBUTING.md`「Add a mailbox」写着“Mail must stay read-only”；`mail.py` 开头的说明写着“Gmail (read-only) … Nothing is sent”；`mailbox.py`、`outlook.py` 开头也写着只读。
- 另一边：`outbox.py` 替用户写信并从用户的邮箱发出；`mail.py` 第 32 行向 Google 申请发送、撰写和修改权限，第 261 行起的 `send_message` 真的发信。`docs/STATUS.md` 记着有一份申请是用邮件发出的。
- **裁决（负责人，2026-12-01）：邮箱不是只读的。** 原话：“现在有很多邮箱相关的功能，包括写邮件发送，所以不是只读。”本文件按代码写：读信不改动邮箱，发信只经 Gmail。

### C-4 数据发到哪里

- 一边：`README.md`「Your data」写着“Nothing is sent anywhere except to the AI service you chose and to the job sites themselves”，外加 GitHub 的版本查询；下一条另说了准备功能的搜索。
- 另一边：代码还会连用户配置的邮箱（Gmail、Outlook、IMAP 服务器），以及用户的 Telegram 和 Discord 机器人（`notify.py`、`bots.py`）。
- 本文件按代码写（第 3 节）。README 改不改，由负责人定。

### C-5 职业阶段有几档

- 一边：`README.md` 和 `README.zh-CN.md` 写着向导问的职业阶段是三档：实习、应届、有经验。
- 另一边：`persona.py` 的 `STAGES` 是五档：找实习或 co-op 的学生、应届、1–3 年、3–8 年、8 年以上或管理。
- 本文件按代码写（第 1 节）。README 改不改，由负责人定。
