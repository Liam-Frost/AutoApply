---
id: 2026-12-13-application-continuity
depth: standard
round: 2
reviewer: codex / gpt-6
---

# 申请恢复和浏览器弹窗审查

## 结论

首轮意见为暂缓切换和重试。以 `git diff --cached 1f86f4a` 的 16 个文件为准。检查发现弹窗脱敏、历史资料版本校验和单次重试限制存在缺口，且本轮验收待补证。下述故障由静态调用链推断，未对真实申请触发。

## 发现

### C-1 操作之间的弹窗可能把密码带入模型

- 级别为 blocker。见 `backend/autoapply/agent/upload_recovery.py:15-18,33-36`、`backend/autoapply/agent/run.py:370-372,416-424`、`backend/autoapply/llm.py:769-772`。
- 若网站在上一次工具返回后弹窗回显刚输入的密码，下一次工具在异常清洗之前抛出包含原文的错误，模型会收到它。违反 `docs/governance/PROJECT_CONTRACT.md:31`。
- 在截断前清洗消息，确保进入工具前后都覆盖。用合成密码和延迟弹窗验证错误内容。

### C-2 修复附件会重置旧审批对应的资料版本

- 级别为 blocker。见 `backend/autoapply/application_continuity.py:144-154`、`backend/autoapply/delivery_review.py:432-446,534-552,569-570`、`backend/autoapply/facts.py:81-88`。
- 旧答案缺少依据，资料变更未直接命中旧值时，保存资料不会暂停该草稿，原清单仍会在最终校验中触发 `profile_changed`。恢复流程为网页草稿写入当前资料摘要，仅验证新清单，因而能在同一条件下恢复批准。此举放松了发送要求，见 `docs/governance/PROJECT_CONTRACT.md:52`。
- 对原清单的资料版本执行影响检查。受影响或无法核实时保留待复核状态。

### C-3 一次性重试遇到服务不可用时还会重新排队

- 级别为 blocker。见本轮 `contract.md:33,37,44`、`backend/autoapply/agent/run.py:1816-1821`、`backend/autoapply/agent/work.py:607-625`、`backend/autoapply/verification_recovery.py:154-169,301-304,332-338,430-441`。
- 首次打开岗位返回 503 且离截止时间足够远时，恢复逻辑会在处理 `single_run` 前排入新的申请任务。新任务未带单次和后台限制，届时可再次打开申请。此处推断为额外运行，未观察到重复提交。
- 对一次性任务在排程前停止自动重试，保留结果核查和人工接管通知。用模拟 503 核对没有新增自动申请任务。

### C-4 本轮自动验收与现场结果尚未齐备

- 级别为 blocker。见本轮 `contract.md:40-49`、`state.md:13-19`、`scripts/workflow/verify.mjs:68-85`。
- 默认命令退出 2，基线回归早于本轮修复，隔离预演也不能证明活动版本及两次重试结果。待补上本轮隔离验收和 AC-4 现场记录。该项是证据缺口，未观测到测试断言失败。

### C-5 影响后续维护的选择尚未登记

- 级别为 major。本轮 `decisions.md:2-8` 只有恢复和弹窗原则。以下选择会改变哪些记录可用、哪些渠道收到提醒或哪些运行停止，需分别说明取舍。
- `backend/autoapply/application_continuity.py:36-58,99-142,158-172` 用唯一副本、唯一配方、时间戳和上传核验顺序补足无摘要合并件，整份草稿通过后逐申请提交，跳过有历史尝试、恢复记录或繁忙任务的申请。
- `backend/autoapply/material_inputs.py:64-71`、`backend/autoapply/agent/work.py:357-361,433-437,524-542,589-625` 对全恢复清单优先绑定原附件，未批准时只准备，过滤不可用附件，另设后台和单次任务选项。
- `backend/autoapply/agent/hands.py:318-324`、`backend/autoapply/agent/upload_recovery.py:15-26` 仅在上传失败后按按钮文字和必填标记拦截，人工接管期间让出弹窗控制。
- `backend/autoapply/material_selection.py:139`、`backend/autoapply/material_versions.py:143-145,159-161` 对空密码可打开的 PDF 重新检查，历史缓存只对单一不可读原因重查。批准说明见本轮 `state.md:19`。
- `backend/autoapply/notify.py:275-295,325-342` 失败待办沿用待办和任务结果两类频道的并集，已打开的同类待办抑制再次推送。

### C-6 专项检查未覆盖审批恢复成功及实际通知分发

- 级别为 major。见 `tests/test_application_continuity.py:95-126`。正例是待审批单件，批准用例只走拒绝分支，通知用例替换了整个 `send`。即使所有有效历史审批都不能恢复，或只订阅任务结果的渠道收不到通知，专项仍可通过。
- 补充真实审批证据的合成正例、资料变化反例，以及只替换外发通道的订阅组合检查。

### F-1 重新准备草稿会丢失恢复附件的来源与授权

- 级别为 blocker。见 `backend/autoapply/agent/work.py:409-412,909-939,1065`、`backend/autoapply/application_continuity.py:74-95`、`backend/autoapply/delivery_review.py:174-199,246-261`。
- 待审批的恢复记录重新填表并报告就绪后，保存新草稿只传递文件路径或版本号。旧合并件又被标记为来源不明，无法审批。遮盖副本仅成了普通快照，新清单缺少原件版本、权限和遮盖证明，原件授权撤回后仍能通过文件复核。
- 对同一申请、同一已绑定清单中名称和内容摘要都一致的附件，保存新草稿时保留已核实的来源、遮盖证明和权限版本，重新验证后再使用。

### F-2 单次任务未出报告时还会再次运行

- 级别为 blocker。见 `backend/autoapply/agent/work.py:589,622,1128,1395`、`backend/autoapply/tasks.py:311-337`。
- 与 C-3 的站点恢复路径独立。单次任务耗尽本次步数、尚有总预算且未达到重复停滞阈值时，`_without_report` 一分钟后会再次排入申请。模型不可用和任务异常也会在队列层安排重试。
- 让这两处自动重排都遵守单次限制，记录停止原因并向用户提供可操作的待办。保留对提交结果的核查。

### F-3 后台限制在浏览器启动后才生效

- 级别为 blocker。见 `backend/autoapply/agent/work.py:524-542`、`backend/autoapply/browser.py:488-499,537-548,568-571`。
- 在 Windows 交互桌面上，已有 `needs_window` 记录的站点会令 Playwright 改为有头启动。浏览器先以最大化参数启动，建页后才尝试最小化。此时还未写入后台标记，窗口可能已打断用户操作。
- 启动前将后台限制传给浏览器选择逻辑。需要有头运行时只允许在已确认隔离的桌面启动，无法隔离则停止并提示接管。

### F-4 无路径合并件修复后首次批准仍会被拒绝提交

- 级别为 major。见 `backend/autoapply/application_continuity.py:88-90,147-155`、`backend/autoapply/drafts.py:354`、`backend/autoapply/agent/approval.py:53-60,143-145`。
- 待审批的合并件有可重建的副本，但原草稿中路径为空。修复只更新清单。用户直接批准时，授权仍从空路径生成空摘要，最终检查拿实际上传摘要与空值比较，每次都会拒绝。
- 用户首次批准该版本时，用刚刚校验的恢复清单为无路径附件生成授权摘要，保留原草稿内容校验。

### F-5 后台任务请求本人最后点击时会发登录提示

- 级别为 major。见 `backend/autoapply/agent/run.py:534-535,1387-1388`、`backend/autoapply/agent/work.py:1039-1053,1082-1092`。
- 在本人最终点击模式下，已登录的站点停在提交页。后台交接工具只返回文字。模型照提示报告 `needs_you` 后，需求类型仍为空，有站点地址时会转入登录流程，缺少恢复窗口的待办。
- 在返回前沿用等待窗口分支的 `_stops_for("window", ...)`，记录本人操作原因，让结算生成接管待办。

```wf-findings
# id | severity | location | disposition
C-1 | blocker | backend/autoapply/agent/run.py:372 | fixed
C-2 | blocker | backend/autoapply/application_continuity.py:147 | fixed
C-3 | blocker | backend/autoapply/agent/work.py:609 | fixed
C-4 | blocker | docs/iterations/2026-12-13-application-continuity/contract.md:44 | fixed
C-5 | major | docs/iterations/2026-12-13-application-continuity/decisions.md:7 | fixed
C-6 | major | tests/test_application_continuity.py:95 | fixed
F-1 | blocker | backend/autoapply/agent/work.py:409 | fixed
F-2 | blocker | backend/autoapply/agent/work.py:622 | fixed
F-3 | blocker | backend/autoapply/agent/work.py:524 | fixed
F-4 | major | backend/autoapply/application_continuity.py:150 | fixed
F-5 | major | backend/autoapply/agent/run.py:535 | fixed
```

## 合约审查

### 1. 项目宪章

见 C-1、C-2。核查了发送限制、确认、凭据、测试数据、数据库和发布文件。暂存差异未修改表结构、邮箱权限和生成文件，已更新原发布片段。

### 2. 未登记的决策

见 C-5。仅登记审查意见，留给执行者补记。

### 3. 过期的文档

检查了任务载荷、清单内部字段、命令行入口和发布片段。未见数据库列或公开 HTTP 接口变化。修复脚本默认预演，`--apply` 在 `scripts/repair_application_continuity.py:9-14` 有说明。

### 4. 验收证据

实际执行 `node scripts/workflow/verify.mjs`，退出码 2。输出如下。

```
Expected exactly one iteration in the executing, reviewing or delivering phase, found 6. Pass --iteration <id>.
```

命令未启动测试。执行者另行隔离验证，本审查未重复运行。见 C-4。

### 5. 改动清单之外的修改

按当前 `contract.md:5-25` 核对暂存的 16 个路径，越界 0 个。相对基线新增的触及路径为第 15 行的 `material_selection.py`，`state.md:19` 记载了确认，未独立核对对话。

### 6. 检查漏掉了什么

- AC-1 明示不覆盖外站。另见 C-6。弹窗测试手工挂载监听器，未验证正式入口和延迟消息脱敏，见 `tests/test_application_continuity.py:29-54`。
- AC-2 对真实表单的限制准确。仅凭全量通过不能证明一次性任务在网络错误后不再排队，见 C-3。
- AC-3 对托盘的限制准确。前端测试也无法证明活动服务已加载本轮后端。
- AC-4 对外站与收件的限制准确。人工复核应核对端口所属进程、活动版本、逐项修复计数和两次任务终态，并检查后续队列。见 C-3、C-4。

## 负责人必读

- `backend/autoapply/agent/run.py:367-424` 核对工具前后弹窗的脱敏边界。
- `backend/autoapply/application_continuity.py:99-154` 核对合并件证据与历史审批延续条件。
- `backend/autoapply/verification_recovery.py:137-169,406-442` 核对失败后何时重新安排申请。
- `backend/autoapply/notify.py:275-307` 核对只订阅任务结果的渠道是否应收到可操作待办。

## 没有检查的部分

未读取正式申请记录，未调用外站、启动界面、切换托盘或重试申请。未审查暂存差异之外的并行修改。

代码审查按标准深度核对暂存改动与直接调用链，未运行测试、浏览器或真实操作。与合约审查重合的资料版本问题沿用 C-2。

## 第二轮处置

- C-1、C-2、C-3 复核通过。清洗在截断前完成，恢复前先验证旧资料版本，单次任务在冷却和网络故障时暂停。另以 C-5 追加的决策记录说明数据筛选、后台和通知范围。C-6 增加原批准正例与实际通知分发订阅组合。
- F-1、F-3 已通过复核。重新准备保留同一申请同名同摘要的来源证明，两种驱动均在启动前限制为无头。F-4 在用户批准时用已校验的清单补足摘要。F-5 使用本人接管类型。
- F-2 第二轮复核发现批准状态和等待求职信也会唤醒任务。已保留草稿批准并停为可复核状态。实跑任务结算与自动修复链覆盖 ready、needs_you、material_pending、异常和无报告。24 项专项在隔离桌面通过，包括站点强制显示窗口的两种驱动。
- C-4 按执行合同分离自动回归与切换后的人工验收。未取得现场证据前不宣称投递成功。

C-4 自动验收证据已补齐。uv run pytest -q --tb=short -rs 全量 1920 通过、3 项因平台环境跳过，耗时 1163.82 秒。最终补入的五项单次结算和后台回归另在 24 项专项与 85 项组合均通过。首轮文案断言在第二轮全量通过。npm --prefix frontend test 558 通过，构建成功。验收脚本未指定迭代时因多迭代退出 2，按合同分别执行，避免脚本 900 秒硬超时。无本轮未解决代码阻塞，切换后的 AC-4 由执行者继续在 release.md 逐项核实。

## 现场复验

原生弹窗区分成功提示和错误后，仍需实际回读上传结果。只读比对沿用正式的题目、答案、顺序和附件检查，差异只新增位置、类型及数量，不预约发送。用已保存的最终报告离线复算，8 项答案和附件匹配。旧日志截断导致无法定位更早的差异，不能据此断言外站会接受申请。

现场修正和并行修改合并后，专项 155 项通过。隔离桌面 uv run pytest -q --tb=short -rs 全量 1930 项通过，3 项环境跳过，耗时 1203.35 秒。npm --prefix frontend test 共 38 个文件、558 项通过。构建、发布片段校验和生成一致性检查通过。AC-4 的真实运行覆盖一次准备、一次按原批准尝试发送，核对两条任务各一条可操作通知，均未执行最后提交。托盘及回归证据见 release.md。无本轮待修的阻塞发现。
