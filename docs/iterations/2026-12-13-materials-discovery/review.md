---
id: 2026-12-13-materials-discovery
depth: standard
round: 1
reviewer: "Codex / GPT-6 (wf-reviewer)"
---

# 审查结果：首次使用与学校专属功能

## 首轮结论

首轮暂缓交付。对照 `88cdcd6` 的工作树和新增文件，确认向导、材料库、岗位选材和独立扫描开关均有接入。验收证据尚未齐全，关闭学校功能后的历史可查性和渠道限制也需要单独验证。以下场景由代码和测试断言推导，没有在真实账号或真实材料上操作。

## 发现

### C-1 缺少十项流程的逐项核验和工作树差异证据

- 级别：blocker
- 位置：本迭代 `contract.md:45–48,79–88`、`state.md:12–16`、`tests/test_discovery_journeys.py:55–72,112–143`。
- 失败场景：即使选完工程后预览失败，浏览器用例看到主文件名即可通过。当前记录无法逐项核对空白模板、多份推荐、资料变更、求职信预填等流程的保存结果和失败恢复，也未列出与 `local/run` 的差异。全量结果仍待回填。
- 建议修法：在本迭代补齐十项入口、选择、保存后结果、下一步和失败恢复的证据，区分实测和静态核对，记录两条基线差异与指定迭代的四组验证结果。

### C-2 关闭学校功能会一并隐藏旧账号详情和材料版本

- 级别：major
- 位置：`frontend/src/views/AccountsView.vue:76–77,253,362–363,409–415`、`frontend/src/views/FilesView.vue:388–394`、`frontend/src/components/MaterialPermissions.vue:117–131`、`docs/decisions/briefs/D-20261213-school-surfaces.md:19,33–35,41–43`。
- 失败场景：已有门户账号和两版门户简历的用户关闭学校功能后，账号行在打开详情前就被过滤，无法查看上次登录时间。材料仍显示在库中，但版本列表随权限编辑器消失，只能下载当前版本。数据仍在库中，界面历史访问范围缩小。新增用例只检查页面没有校名和普通 TeX 文件仍在。
- 建议修法：保留通用名称的只读账号历史和旧文件版本访问，单独隐藏专属登录、扫描及配置入口。用合成旧账号、旧版本和分渠道统计值比较切换前后结果。

### C-3 普通文件仍有渠道限制时，页面可能显示所有选项均未选

- 级别：major
- 位置：`frontend/src/components/MaterialPermissions.vue:14,64–66,95–98`、`frontend/src/ui.js:121–124`、`frontend/src/locales/zh.json:5700`。
- 失败场景：普通简历的允许渠道原来仅含 `portal`。关闭学校功能后，界面隐藏唯一勾选项并提示“不选渠道时不额外限制”。修改语言再保存，仍提交原来的渠道限制。由此用户无法从当前选项判断材料能否用于普通网站。没有证据表明底层授权已被放宽。
- 建议修法：保留原值，用通用提示明确存在未显示的限制，允许用户明确调整，覆盖仅有隐藏渠道、混合渠道和未限制三种回读结果。

### C-4 设置写入与历史岗位的例外规则缺少记录

- 级别：major
- 位置：`backend/autoapply/api/main.py:3622–3626,3673–3677`、`backend/autoapply/onboarding_fields.py:151–159,213–225,249–255`、`backend/autoapply/material_plans.py:75–80`、`backend/autoapply/agent/brief.py:216–219`、本迭代 `decisions.md:3–30`。
- 失败场景：旧页面经通用设置回写改动过的 `persona` 会收到 409。另一个场景中，关闭学校功能后打开旧门户岗位，仍能列出学校简历作为候选。现有记录只承诺保留档案和关闭扫描，没有说明历史岗位继续参与选材的边界，后续维护者无法据此区分只读历史和继续使用。
- 建议修法：补登记保存入口、冲突恢复、学校单独保存对筛选的影响和旧门户岗位的材料规则。明确既有授权是否仍适用，按确认的边界补回归。

```wf-findings
# id | severity | location | disposition
C-1 | blocker | docs/iterations/2026-12-13-materials-discovery/contract.md:45-48 | fixed
C-2 | major | frontend/src/views/AccountsView.vue:77 | fixed
C-3 | major | frontend/src/components/MaterialPermissions.vue:95-98 | fixed
C-4 | major | backend/autoapply/api/main.py:3622-3626 | fixed
```

## 合约审查

### 1. 项目宪章

未发现违反项。核对申请人资料提取、可发送版本判断、发送确认边界、测试数据、依赖、数据库结构与发布文件。未改发送确认、数据库列或生成的发布文件。新增片段为 `changes/fragments/2026-12-13-materials-and-school-preferences-87bd.md:1–11`。新增测试使用合成材料和本地路径。

### 2. 未登记的决策

已登记学校偏好、三处服务端展示和 TeX 工程用途。C-4 涵盖以下未写明的选择。

- 通用设置接受原样回显，拒绝不同的画像和非布尔扫描值。学校单独保存复用版本校验，不转换旧筛选、不产生方向版本。保存冲突要求刷新，见 `frontend/src/components/OnboardingFieldsEditor.vue:16–29`。
- 除档案保留外，旧门户岗位在关闭后仍保留门户渠道和候选材料，普通岗位则过滤，见 `frontend/src/components/MaterialPlan.vue:26–32,55–61,129–132`。C-2、C-3 另列历史与权限显示的实质影响。
- 共用下拉框从任意外部滚动关闭改成锚点位移才关闭，见 `frontend/src/components/Select.vue:55–71`。窄屏问题见本迭代 `state.md:16`，建议一并记录这项跨页面选择。

### 3. 过期的文档

没有模型、表列或响应字段变动。双语 README 第 111、136–138 行已补安装故障、学校开关和工程说明。通用设置的 400、409 与单独保存行为缺少对应说明，归入 C-4。追加授权以本迭代 `decisions.md:12–21` 为准。

### 4. 验收证据

在指定工作树运行 `node scripts/workflow/verify.mjs`，输出 `Expected exactly one iteration in the executing, reviewing or delivering phase, found 4. Pass --iteration <id>.`。未执行任何 AC。主执行人正在运行全量验证，未并发启动另一轮。本轮没有据此认定任何 AC 通过或失败，待主执行人回填结果。

### 5. 改动清单之外的修改

逐项对照已跟踪差异和未跟踪文件。下列五项超出原始 glob，均可追溯到获准的追加决策或工作流产物，未发现未获准的产品文件。

- `backend/autoapply/rules.py`、`backend/autoapply/humanize.py`、`backend/autoapply/analytics.py` 按本迭代 `decisions.md:12–21` 追加授权。
- `docs/decisions/briefs/D-20261213-school-surfaces.md` 是上述决策简报，`docs/governance/DECISION_INDEX.md:26,44–45` 是生成索引。三组受保护测试均未修改。

### 6. 检查漏掉了什么

- AC-1 的合成环境声明准确。测试在 `tests/test_discovery_journeys.py:43–51,90–98` 直接访问页面，不能发现根路径未进入向导。第 135–143 行只做校名排除和普通文件存在性检查，整行历史消失也会通过。第 62–72 行止于选择工程。见 C-1 至 C-3。
- AC-2 的屏幕组合限制准确。翻译覆盖和构建成功不能证明三语的文字与权限一致。新增旅程第 44–51 行在三语下仅查看上传说明和用途下拉。
- AC-3 的外部服务限制准确。第 125–141 行核对数据库开关及过期请求，未观察扫描入口是否调用门户读取，也没有模拟一次扫描在读取门户前被关闭。若删除 `backend/autoapply/discover.py:360` 的运行时判断，该旅程依旧可能通过。
- AC-4 的设备限制准确。第 88 行的发布及文档命令也无法证明双语指南链接落在正确章节、按指引定位 Windows 失败阶段或完成工作树差异对照。

## 负责人必读

- `backend/autoapply/onboarding_fields.py:151–159,209–224,247–255` 决定开关保存、并发冲突和重启扫描的条件。
- `backend/autoapply/material_plans.py:72–88` 和 `backend/autoapply/agent/brief.py:213–230` 决定旧岗位何时仍能使用学校材料。
- `frontend/src/views/AccountsView.vue:75–81,253–255` 和 `frontend/src/views/FilesView.vue:387–395` 决定隐藏入口后仍有哪些历史可查。
- `frontend/src/components/MaterialPermissions.vue:61–70,95–101,117–131` 决定页面所示限制与实际保存值、旧版本可见性是否一致。
- `tests/test_discovery_journeys.py:41–72,88–149` 展示本轮合成旅程观察到的最后一步。

## 没有检查的部分

未访问真实门户、用户资料、实际运行实例或外部服务。未独立试装 Windows、编译 Docker 镜像或重跑主执行人的全量测试。本报告仅覆盖上述工作树首轮合约审查，代码质量由另一层审查负责。

## 代码审查

- reviewer: Codex / GPT-6 (wf-code-reviewer)
- depth: standard
- round: 1

检查了相对 `88cdcd6` 的首轮差异、新增文件及相关调用链。用隔离的 Python 内存样例执行原函数，复现 F-1 的空岗位异常及 F-3 中有效工程的编辑能力丢失。其余场景由代码路径核对。未访问真实用户数据、学校门户或外部服务，未启动前台、重跑全量测试或复核并行修复。

### F-1 没有指定岗位时，读取评分简历会抛出异常

- 级别：blocker
- 位置：`backend/autoapply/material_plans.py:77,87–88`、`backend/autoapply/profile_init.py:114–115`。
- 失败场景：空白资料已有一份可用简历时，`scoring_material()` 调用 `candidates(s, None, "direct")`。新增的学校判断调用 `_channel(None)`，访问 `job.channel` 抛出 `AttributeError`。现有 `tests/test_onboarding_selection.py:116,124` 已覆盖该入口。
- 建议修法：沿用无岗位评分的 web 语义，在调用 `_channel` 前处理 `job is None`，保留原有单份选择和多份并列的断言。

### F-2 关闭学校功能后，仍被旧申请使用的历史版本无法单独撤权

- 级别：major
- 位置：`frontend/src/views/FilesView.vue:388`、`frontend/src/components/MaterialPermissions.vue:32–42,117–131`。
- 失败场景：旧申请固定了门户简历第一版，用户上传第二版后关闭学校功能。权限组件消失，旧版本的撤权按钮随之消失。文件菜单停用只更新当前版，`material_versions.update` 与 `material_plans.verify_input` 按版本处理，旧授权仍可有效。即使按 C-2 恢复只读历史，还需恢复撤权操作。
- 建议修法：保留通用历史列表、下载和旧版撤权，仅隐藏学校用途配置和替换入口。验证撤权后旧方案不可用、当前版本不受影响。

### F-3 有效的 LaTeX 工程改成模板后不能在岗位中选择

- 级别：major
- 位置：`frontend/src/components/MaterialPlan.vue:60`、`backend/autoapply/material_versions.py:158–160`。
- 失败场景：用户上传有主文件的 TeX 或 ZIP 简历原稿，保存可编辑区域，在权限中将角色从 source 改成 template。重新加载时 `describe` 按普通文件重检，返回 `can_edit=False`。生成选项因此过滤掉它，尽管后端 `_candidate` 仍保留工程结构检查的可编辑结果并允许模板。
- 建议修法：让 `describe` 和 `_candidate` 一样沿用工程的结构检查结果，结合允许的角色判断可用性，保持工程不可直接发送。

### F-4 多个标签页刷新设置后，学校开关仍可能显示旧值

- 级别：major
- 位置：`frontend/src/components/OnboardingFieldsEditor.vue:21–24,32–37,61–63`。
- 失败场景：标签页 B 初始处于关闭状态，A 随后启用学校功能并开启扫描。B 进入设置或在冲突后点重新加载，`load()` 取到最新版本并解除禁用，但复选框读取全局缓存的 `schoolEnabled()`，仍显示未勾选。此时后台可以继续扫描，B 又看不到管理扫描的链接。
- 建议修法：用同一次读取的 `features` 和 `revision` 同步开关、全局展示和编辑器。单独保存学校偏好成功时直接使用响应中的两项，避免第二次读取失败后提示成功却保留旧值。

### F-5 关闭学校功能后，首页和侧栏仍显示无法处理的待办数

- 级别：major
- 位置：`backend/autoapply/api/main.py:1473–1474,2258–2259`。
- 失败场景：唯一未处理、未延期的卡片是门户登录或门户拦截提醒。关闭学校功能后 `/api/todos` 过滤这张卡片，`/api/overview` 仍计入，首页与侧栏显示 1，点进去列表为空。
- 建议修法：列表与概览计数使用同一学校可见条件，在 SQL 查询限制条数之前过滤。保留原卡片以供重新启用时查看。

```wf-findings
# id | severity | location | disposition
F-1 | blocker | backend/autoapply/material_plans.py:77 | fixed
F-2 | major | frontend/src/views/FilesView.vue:388 | fixed
F-3 | major | frontend/src/components/MaterialPlan.vue:60 | fixed
F-4 | major | frontend/src/components/OnboardingFieldsEditor.vue:61 | fixed
F-5 | major | backend/autoapply/api/main.py:1474 | fixed
```

## 第二轮阻塞项复核

- C-1 逐项证据见 [audit.md](audit.md)。新增页面用例实际提交选材预览、显示可用项目并比较所选工程版本。根路径、手机宽度上传、模板角色、求职信采纳与重开、扫描中撤销均有独立检查。固定构建全量 1663 通过、3 跳过。最后补的会话、评分、统计及同内容模板路径另用新构建验证，32 项专项通过。
- C-2、F-2 在账号中只读展示停用来源的历史登录时间，材料库保留旧版本下载和撤权。已核对两次下载入口和历史按钮。
- C-3 已提示隐藏渠道限制，验证保存后原限制仍在。C-4 补记 D-20261213-school-history 与 D-20261213-discovery-select。
- F-1 修复无岗位时的候选处理，保留旧门户岗位渠道。F-3 变更角色保留工程检查结果，已验证模板角色下能按岗位选中并预览。F-4 同一响应更新偏好与编辑版本，实测跨窗口冲突后重读。F-5 概览与页面计数一致，保留旧接口回传登录窗口能力的兼容性，关闭时隐藏首页和待办中的操作入口。

复核范围限于首轮阻塞项的修正。C-1 已补齐基线差异和十项核验，覆盖了岗位方案返回可用、项目列表非空、选中版本与上传版本一致的检查。F-1 已通过原有单份简历与多份并列测试，并核对仅有隐藏来源简历的路径。两项阻塞均已处理，七项主要问题均已修复，没有拒绝或延期项。工作流总体验收结果见 [核验记录](audit.md)。
