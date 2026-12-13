---
id: 2026-12-10-careers-page-sources
status: confirmed
summary: 让用户从官网接入多个公开招聘来源，持续读取并核实岗位，安全试读、监控与迁移。
touch:
  - backend/autoapply/employers.py
  - backend/autoapply/discover.py
  - backend/autoapply/models.py
  - backend/autoapply/db.py
  - backend/autoapply/intake.py
  - backend/autoapply/fulltext.py
  - backend/autoapply/config.py
  - backend/autoapply/browser.py
  - backend/autoapply/browser_policy.py
  - backend/autoapply/nodriver_backend.py
  - backend/autoapply/tasks.py
  - backend/autoapply/handlers.py
  - backend/autoapply/notify.py
  - backend/autoapply/applications.py
  - backend/autoapply/scoring.py
  - backend/autoapply/analytics.py
  - backend/autoapply/agenda.py
  - backend/autoapply/reminders.py
  - backend/autoapply/chain.py
  - backend/autoapply/stages.py
  - backend/autoapply/api/main.py
  - backend/autoapply/agent/run.py
  - backend/autoapply/agent/work.py
  - backend/autoapply/agent/hands.py
  - backend/autoapply/sources/watch.py
  - backend/autoapply/sources/public.py
  - backend/autoapply/sources/bigtech.py
  - backend/autoapply/sources/careers*.py
  - backend/autoapply/careers*.py
  - frontend/src/components/EmployersPanel.vue
  - frontend/src/components/Careers*.vue
  - frontend/src/views/SourcesView.vue
  - frontend/src/views/JobsView.vue
  - frontend/src/views/CalendarView.vue
  - frontend/src/views/calendar/*.vue
  - frontend/src/views/ApplicationDetail.vue
  - frontend/src/locales/*.json
  - frontend/src/locales/server/*.json
  - tests/test_careers_*.py
  - frontend/tests/careers.test.js
  - changes/fragments/*.md
preapproved: []
protected_tests:
  - tests/test_controls.py
  - tests/test_lifecycle.py
  - tests/test_intake.py
  - tests/test_queue.py
  - tests/test_fulltext.py
---

# 执行合同 · 关注雇主的招聘页

基于 [Brief](brief.md)、[缺口分析](gap-scan.md)、[决策记录](decisions.md) 和 [ADR-0001](../../adr/ADR-0001-careers-sources.md)。D1 的 O2 仅替代 Brief 第 6 节中 Oracle 必须走接口这一条件。五项决策均已生效，合同尚待确认。

## 范围（按执行顺序）

1. **访问与识别**。输入提示仅解析地址。用户确认添加、手动重识别或已有配置升级后，检查官网招聘跳转、链接、iframe、接口线索。只有官网岗位列表、招聘跳转或嵌入区直接指定已知平台具体站点且无矛盾才可自动访问。框架、独立请求和每次跨站跳转均先检查；仅脚本、页脚、相似名称、未知或冲突目标先询问。访问后核对雇主，全部确定项接入，未确定项独立等待用户。修正 Greenhouse embed/job_board 的 for 参数。保留已有公开接口、内置来源和订阅读取能力。
2. **站点与岗位身份**。兼容已有配置和 API，提供站点状态、确认、独立启停、雇主总开关及手动重识别。已有 page 升级后后台重识别一次，失败保留旧配置，别名、重启、总开关恢复和重识别不得重启已停站点。区分同主机不同站点、租户、同名雇主。只有已核实的同一雇主、同一编号范围内的稳定招聘编号或同一官方岗位详情地址，且批次和编号无冲突，才合并展示。保留有意义的参数和片段。默认一条，详情可追溯所有来源，优先已有申请入口。双边有申请时均保留并提示，疑似重复分列并在界面提示，不因此阻止评分、起草或申请（2026-12-13 修订，见 D-20261213-careers-hints）。站点或雇主停用只停止读取，不阻止对已入库岗位的申请。换源不得转移审批、擅改目标、丢失编辑或重发。
3. **读取与规则复用**。新增 Eightfold 和 Oracle Cloud HCM 通用读取，支持直接添加、分页、详情、正常空列表和失败分类。Oracle 仅缺可用公开接口时可按 M1 验收公开网页。Microsoft、NVIDIA 分别满足 AC-7 和 M2 后才切换，保留必要特殊处理。普通网页覆盖 iframe、翻页、加载更多、展开、结构化 JobPosting 和 sitemap。可用已配置关键词、地区、类别、实习类型等公开筛选及 AI 扩词。首次学习岗位链接规则，后续复用并处理改版，区分扩词和挑选调用。限制循环、请求量和重学次数，部分结果明确标示。通用能力优先，重要雇主确实无法覆盖才考虑专用读取。
4. **下线保护**。所有关注雇主的公开来源均适用。过滤漏项、停用、单一 404、跳回列表、短暂整站失败均不足以判关闭，保留上次结论与时间并报告异常。可信开放详情优于旧快照和缺席。权威详情明确结束且无相反有效证据，或全部有效入口已核实关闭，才下线。最新同等可信证据冲突、到期核实受阻或额度耗尽、申请前入口无法确认时标为待确认。保留 online 原二值含义，另记原因、证据与时间，防乱序覆盖。单列计数，列表、详情、日程与提醒区分，保留截止日，可手动复核。待确认只是提示（2026-12-13 修订，见 D-20261213-careers-hints）：不阻止评分、起草、排队、执行或发送，不打断进行中的申请，岗位是否还能申请由执行申请的 agent 在页面上判断。无结论的核实（访问受阻、页面读不出结论）保持原结论，不新增待确认。待确认必须有出口：完整列表中再次出现即解除因缺席产生的待确认；持续缺席且多次核实无结论的按原有缺席规则下线；用户可手动解除。唯一保留的拦截：来源在草稿获批之后改了申请入口时，需重新批准才发送；用户自己改入口不触发。提交结果不明先核实原提交。
5. **试读和监控**。添加后后台试读，可手动再试。与正式扫描、申请任务隔离，尊重暂停，重启或并发不得重复通知、覆盖新配置或复活已删除来源。通知与来源卡片展示状态、读取数、匹配数、样例及总量、方式、最近成功、下降提示，区分无岗位、无匹配、未识别、受限、超时及读取异常。按站点区分正式统计和试读历史。试读不写正式岗位、申请或正式扫描状态。统计保留 90 天，每次最多 20 条匹配优先样例保留 30 天，只留标题、地点、公开编号及清理敏感参数后的公开链接。不存全文、原页、会话或原始异常。取消关注前明确告知，清除该轮试读记录及关联本地通知，取消未发推送，保留正式岗位和申请。仅按已配置渠道外发状态、读取数、匹配数、简短失败类别及本地查看提示，静默汇总同样受限。
6. **交付**。所有能力贯通实际界面和后台，遵循 [组件规范](../../component-guidelines.md) 和 [文案规范](../../ux-writing-glossary.md)，三语键齐全。按 AGENTS.md 用 release.py change 新增或更新同功能片段。记录离线、浏览器、真实核验和未覆盖项，分别报告。

## 非目标

不登录、注册、绕过站点限制或在读取流程提交申请、修改个人资料。不改校园门户与手工来源的下线规则，不开发申请驱动。本合同不授权发布、部署、推送或生产数据操作。

## 硬约束

摘自[项目宪章](../../governance/PROJECT_CONTRACT.md)，其余条款同样适用。

> 关于申请人的内容只来自申请人自己的材料（简历、个人资料、本人的回答）；缺的去问，不猜。
>
> 申请只按用户选定的方式发送；拿到确认（确认页的文字、地址和它与岗位的对应）才记为已发送。
>
> 密码和会话只留在用户的机器上（系统 keyring、加密文件），不进提示词，不进日志；agent 看不到密码。
>
> 数据库只加表、加列；改已有的列（改名、改类型、改含义）、删列、删表之前先问负责人。
>
> 没有遥测；程序只连用户自己配置的服务（AI 服务、招聘网站和登录服务、邮箱、Telegram 和 Discord 机器人、准备功能的搜索）和 GitHub 的发布列表。
>
> 测试不调用真实的 AI 服务，不打开真实的网站。
>
> 禁止把密钥或个人数据（姓名、邮箱地址、申请记录）提交进仓库，代码、测试、截图、日志都算。

## 依赖的决策

- [D-20261212-careers-access](../../decisions/briefs/D-20261212-careers-access.md) 采用 A2 + O2。
- [D-20261212-careers-identity](../../decisions/briefs/D-20261212-careers-identity.md) 采用 B + 2。
- [D-20261212-careers-closure](../../decisions/briefs/D-20261212-careers-closure.md) 采用 B。
- [D-20261212-careers-preview](../../decisions/briefs/D-20261212-careers-preview.md) 采用 H2 + U1 + N2。
- [D-20261212-careers-acceptance](../../decisions/briefs/D-20261212-careers-acceptance.md) 采用 A2 + B2 + C2。

## 显式假设（需要确认）

- 沿用现有依赖、任务设施和浏览器，按上述范围增量扩展现有接口和存储，不预批配置中的 C 档路径。拟保留普通来源 5 天、订阅 45 天作为缺席复核触发点。停用来源不主动访问，恢复后补做待执行的升级识别。
- 仅在 AutoApply-dev 开发，AutoApply-New 保持运行用途。起草时开发树有 PDF 未提交工作且落后 origin/master 13 个提交。执行前重新核对基线及重叠文件，只包含本轮改动，无法安全隔离时先问。
- 验收新增测试按下列文件名创建。protected_tests 列出已有回归，新增测试同样不得通过弱化断言、跳过或降低标准换取通过。

## 未决问题

D1–D5 无开放项。各站接口差异、限速与真实覆盖率待实测。遇到访问授权不明停止该站访问，无法满足标准记录未通过或未验证。新增依赖、清单外文件、未批准的公共接口或数据语义变更、验收变更均停下相关操作并询问负责人，其他独立工作继续。

## PR 计划

建议同一迭代按依赖顺序交付两份 PR。第一份覆盖 1、2、4 及对应界面、回归和片段，先保护旧入口和历史。第二份依赖第一份，完成 3、5、6 及端到端验收。第一份不得提前切换未核验的入口，两份都要可独立通过回归。合并由负责人操作。

## 验收标准

在仓库根目录执行。下列命令为实现后的检查，新增用例尚待编写。所有自动化使用合成数据，不得以命令成功替代人工检查。

### AC-1 归属与公开读取

- 验证方式为 `uv run pytest tests/test_careers_access.py`。
- 通过证明覆盖输入未确认、跨站跳转与 iframe 请求前拦截、第三方干扰、混合多站、按站确认、Greenhouse 嵌入、两类直达和 Oracle 页面例外。合成多页、重复、空结果、缺编号、限流、详情失败可区分。
- 不覆盖真实站点授权、可用性和覆盖率。

### AC-2 岗位身份与升级

- 验证方式为 `uv run pytest tests/test_careers_identity.py`。
- 通过证明对照历史库合成副本重复升级，自动识别仅一次，手动可重试。覆盖同编号不同租户、同名团队、别名、换源旧草稿、双边有申请、同名雇主、停用和重启。原 ID、审批、用户编辑、申请关联不变。
- 不覆盖真实旧站点内容变化。

### AC-3 规则学习与恢复

- 验证方式为 `uv run pytest tests/test_careers_rules.py`。
- 通过证明普通链接、iframe、翻页分别首次学习，连续三轮替换岗位后集合逐轮完全一致，挑链接调用为零，扩词另计。全部和部分格式变化后最迟下一轮扫描结束恢复，随后一轮零挑选调用。覆盖筛选、加载更多、循环、片段、结构化数据、sitemap、空列表、异常下降与访问失败。
- 不覆盖真实 AI 判断质量和未模拟的改版。

### AC-4 下线与申请保护

- 验证方式为 `uv run pytest tests/test_careers_closure.py`。
- 通过证明覆盖范围第 4 项的证据组合、并发乱序、提交结果不明、统计提醒和既有申请可查。待确认、疑似重复、来源停用的岗位仍可评分、起草和申请，已批准的申请不被跳过或重复排队。无结论的核实不改变原结论。待确认的每种原因都有可达的出口。来源在获批后改入口时需重新批准，用户改入口不触发。模拟发送次数符合授权且无重复。（2026-12-13 修订）
- 不覆盖真实申请和外部提交结果。

### AC-5 试读、通知与清理

- 验证方式为 `uv run pytest tests/test_careers_preview.py`。
- 通过证明核对正式岗位、申请、在线时间、扫描统计前后不变。重试、暂停、重启、并发删除、重新关注、静默汇总、渠道选择、样例上限及 30/90 天边界均符合 D4，迟到结果不复活。
- 不覆盖真实第三方送达和已送达消息撤回。

### AC-6 用户流程

- 验证方式为 `npm --prefix frontend test -- tests/careers.test.js`。
- 通过证明覆盖添加、多站确认、独立启停、重新识别、试读通知与历史、失败重试、取消提示、去重出处，以及待确认和疑似重复只作提示、不禁用申请（2026-12-13 修订）。
- 不覆盖真实浏览器布局。需另用合成数据人工走通这些路径，刷新后复核状态，检查三语和窄屏。

### AC-7 迁移离线对照

- 验证方式为 `uv run pytest tests/test_careers_migration.py`。
- 通过证明两家分别用相同合成响应对照新旧入口，多页、重复、缺展示编号、详情失败、空列表下有效岗位保留率 100%，编号、申请链接和既有申请关联无回退。
- 不覆盖跨日稳定性，必须另过 M2。

### AC-8 后端回归

- 验证方式为 `uv run pytest`。
- 通过证明后端全量含旧来源、队列和生命周期回归通过。
- 不覆盖真实网站、真实 AI 和生产数据库。

### AC-9 前端回归

- 验证方式为 `npm --prefix frontend test`。
- 通过证明前端全量通过。
- 不覆盖生产构建与人工交互。

### AC-10 构建与翻译

- 验证方式为 `npm --prefix frontend run i18n:status && npm --prefix frontend run build`。
- 通过证明查看报告确认新增键三语齐全，生产构建成功。
- 不覆盖翻译语义和实际视觉表现。

### AC-11 发布片段

- 验证方式为 `python scripts/release.py validate`。
- 通过证明核对同功能片段已新增或更新，发布数据校验通过。
- 不覆盖发版、部署和运行版本切换。

```wf-verify
AC-1: uv run pytest tests/test_careers_access.py
AC-2: uv run pytest tests/test_careers_identity.py
AC-3: uv run pytest tests/test_careers_rules.py
AC-4: uv run pytest tests/test_careers_closure.py
AC-5: uv run pytest tests/test_careers_preview.py
AC-6: npm --prefix frontend test -- tests/careers.test.js
AC-7: uv run pytest tests/test_careers_migration.py
AC-8: uv run pytest
AC-9: npm --prefix frontend test
AC-10: npm --prefix frontend run i18n:status && npm --prefix frontend run build
AC-11: python scripts/release.py validate
```

## 必须另行人工核验

以下核验不进入自动测试。真实站点只在本地用已配置公开来源只读验证，样本、结果、截图和差异仅存本地。记录日期、版本、匹配依据和未覆盖项。未完成不得宣称整轮通过。

### M1 官网与实际读取

- 运行前锁定人工标注、所属雇主和备用顺序。至少 50 个可独立核实的已支持官网，含至少 5 个多入口官网，Eightfold、Oracle 各至少 5 家不同雇主。直达 API、语言别名和普通网页不得重复充数。另核实普通网页实际读取、试读隔离和卡片通知。
- 仅排除同期独立人工访问也无法核实的官网，保留原始结果并按顺序补足。预期系统、租户和站点全部自动识别正确才算该官网成功。人工可达但程序未能识别、需人工选择或仅普通页读取均不计成功。原始比值 ≥ 90%（50 家至少 45 家），另报未剔除成绩与逐入口命中率。误接其他雇主和试读污染正式岗位均须为零。
- 识别和读取分别核验。按相同筛选逐站核对编号、标题、地点、链接、翻页、详情及重复扫描。Oracle 公开页面例外只算功能通过，标明方式和接口缺口。分别记录不可访问、空列表、识别失败、读取失败。不能据此推断未来改版表现。

### M2 两家入口分别迁移

- Microsoft 与 NVIDIA 各连续三个不同日期每天至少一轮配对。固定关键词、地区、过滤、分页上限和时间窗口，按雇主及稳定岗位编号配对。每轮新旧读取均完成，新版覆盖旧版有效岗位 ≥ 99%，共同岗位中旧版有正文者新版正文可用率 ≥ 99%。每家每轮独立抽查 5 条公开详情和编号，不足全查，错接或错误关联为零。
- 任一分母为零、旧版失败或整体中断均未验证，新版单独失败为未通过。新增不能抵消漏读，独立确认的上下架单列并补测，无法解释的差异保留。未满足条件的雇主保留原入口，禁止用单日结果代替。三天证据不证明长期可用率。
