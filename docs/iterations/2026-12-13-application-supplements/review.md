---
id: 2026-12-13-application-supplements
depth: standard
round: 2
reviewer: Codex / GPT-6
---

# 审查结果 · 申请补材料

## 结论

第二轮复核完成。5 项阻断、5 项重要问题已修复，无拒绝或延期。初轮以 136a3b0 为基线，下面保留最初的失败场景和当时的行号。第二轮只看修复差异及其是否解决阻断。

## 修复与复核

- C-1 签发件优先识别，未分类要求只能合并已有 PDF。测试验证起草和选用生成物均被拒绝。
- C-2 实际执行准备任务，模型和远端页面用离线替身。逐字节检查官网上传，门户分两次任务核对资料区、申请包与选中状态，邮件读取草稿快照。界面测试从待办到最终已核对，观察不到提交或发信。
- C-3 新增 [接口与恢复约定](interface.md)，在 [决策](decisions.md) 登记整单版本、中断恢复和来源边界。
- F-1 每次发送、最终点击和交给本人前检查本轮回读。第二轮定位到文件名子元素可能漏看外层未选框，已改为读取完整行，并用未选中的嵌套文件名测试复验。
- F-2 核对具体标签、控件和摘要。回读拒绝错栏，同类有多项且无标签时不接受。
- F-3 界面把当前简历方案传给准备任务，沿用原有岗位与版本校验。
- F-4 仅凭稳定远端标识与本次版本的绑定恢复，无法匹配则继续待核对。
- F-5 退回保留历史，重开时清除选择并要求再次交接。
- F-6 本次选用优先，同名的旧库候选不进入可上传列表。
- F-7 岗位预检提前返回前保存首轮指示。另修复撤权事实仍可沿用原文的问题，缺少来源时清空编辑器，拒绝原文丢弃来源后重新生成。

## 发现

### C-1 未识别的第三方文件可自行生成

- 级别为 blocker。见 `contract.md:69,95`、`backend/autoapply/supplements.py:13-35,120-126`、`backend/autoapply/api/supplements.py:172-184`、`frontend/src/supplements.js:9-10`。
- 在本机直接调用 `classify`，`Transcript`、`成绩单`、`Letter of reference` 均返回 `other`。表单要求上传成绩单时，前端允许生成，后端接受本人输入的正文及确认，选件时又只对 `proof` 和 `official` 拒绝生成物。由代码可推知，自制 PDF 可被当作第三方文件选用。未向网站上传文件。
- 让无法确认签发方的要求先待核实，只有确定允许本人撰写才开放起草。保留原件合并能力，分别测试生成及选用时的限制。

### C-2 专项测试跳过网站和邮件交接的关键环节

- 级别为 blocker。见 `contract.md:105-106`、`tests/test_supplements.py:40-51,68-79,137-156,177-204`、`tests/test_supplement_journeys.py:24-46,66-77`。
- 已核实网站用例直接给模拟的运行结果填入 `site`，邮件用例跳过已排队的准备任务并直接调用 `outbox.compose`。独立门户用例手填岗位号和文件映射，把文件名复制到申请包。浏览器旅程在核对任务已排队或按钮已启用时结束。即便工作线程没有转交正确的目标或回读证据，以上断言依然可能通过。
- 用合成岗位运行交接后的实际任务，离线核对网站目标、附件内容、申请包选中状态和邮件草稿。验证没有提交或发信，并覆盖已有附件恢复和授权撤销。保留现有断言。

### C-3 清单状态和接口选择缺少配套记录

- 级别为 major。见 `decisions.md:4-10`、`docs/adr/ADR-0012-application-supplements.md:23-25`、`backend/autoapply/models.py:1070-1080`、`backend/autoapply/api/supplements.py:16-50,80-107`。
- 文档说明按申请选用、版本和权限。接口还会在存储状态仍为 `queued` 时根据任务状态向客户端返回 `check`。仅按已记录状态恢复的客户端会将已结束的任务显示为仍在排队。
- 在迭代决策中登记下面的选择及其复核状态，补充状态转换、请求和响应契约。涉及既有接口语义的变化应单独确认。

```wf-findings
# id | severity | location | disposition
C-1 | blocker | backend/autoapply/api/supplements.py:172-184 | fixed
C-2 | blocker | tests/test_supplements.py:137-156 | fixed
C-3 | major | backend/autoapply/api/supplements.py:43-50 | fixed
```

## 合约审查

### 1. 项目宪章

核对了 `docs/governance/PROJECT_CONTRACT.md:26-37,51-58`。本轮新增一张表，未发现既有列变更、新服务、真实外发测试、真实个人记录、生成文件改动或缺失的发布片段。核对了 `agent/work.py:434-440` 的邮件仅准备分支和 `delivery_review.py:539-545` 的核验入口。未发现直接降低提交确认要求的改动。C-1 违反迭代对签发方的限制，现有证据不足以断言程序编造了申请人事实。

### 2. 未登记的决策

`decisions.md:4-10` 已说明本地生成、固定版本和仅准备。C-3 涵盖以下未明示选择。

- `backend/autoapply/models.py:1070-1080`、`supplements.py:72-81`、`api/supplements.py:32-50,189-225` 每份申请一行 JSON，修订号覆盖整份清单，事件记录操作、项目和版本号。草案和岗位也参与请求版本检查，任务结束且状态仍在排队时派生 `check`。岗位变化后修正一项会更新整份清单的岗位版本。
- `backend/autoapply/supplements.py:30-59,84-104,153-167`、`agent/work.py:342-344` 仅在没有岗位材料字段时读取部分正文。丢弃未识别类型和全可选清单，按同类唯一候选关联表单。待核实项选件后可继续，同名文件阻止交接。
- `backend/autoapply/api/supplements.py:16-29,52-66,86-107,158-180,237-249` 只选当前库版本，反向匹配同时列出合格的非匹配项。上传限 64 MiB PDF 或 DOCX，链接限 HTTPS，生成限 40 段事实、20 份原作和 24000 字符。
- `backend/autoapply/supplement_build.py:11-31,46-73,99-114`、`tasks.py:146-149` 上传及成稿按 other 登记，申请专用文件通过岗位和要求限定。后台使用 desk 队列、离线 Chromium、Letter 纸张和英文标准标题，目录按文件名及所选顺序生成。
- `backend/autoapply/agent/run.py:625-655,858-895`、`drafts.py:285-296,328-336,394-400` 旧选件工具改为引导重新定位控件，附件回读要求本轮上传记录。补件期间只保存意见，暂停批准及重新作答。接口兼容性及历史恢复需复核。

### 3. 过期的文档

见 C-3。新增的 ADR 与提案描述了方案。提案 `docs/design/2026-12-13-application-supplements.md:50-58` 明示未确定接口和数据库结构，合同第 91 行仅列接口方向。实际新增清单模型、反向匹配、上传与动作接口，以及原有工具行为变化均未见具体约定。

### 4. 验收证据

首轮独立验收因沙箱无法写入解释器缓存返回 1，授权复跑被中断，未计为通过。修复后的隔离专项测试覆盖下列原有盲区。最终五组验证结果见 [迭代状态](state.md)。

### 5. 改动清单之外的修改

按 `contract.md:5-49` 比较基线差异及未跟踪新增文件。以下六份文件位于 touch 之外。依据 `state.md:12-14`、`contract.md:65,85-87` 及主审确认，前置决策、冻结、设计与自动索引有单独授权。未发现越界实施文件或受保护测试改动。

- `docs/adr/ADR-0012-application-supplements.md:1-25`
- `docs/decisions/briefs/D-20261213-application-supplements.md:1-9`
- `docs/decisions/log.md:143-153`
- `docs/design/2026-12-13-application-supplements.md:1-5`
- `docs/governance/DECISION_INDEX.md:10-11,61`
- `docs/spec/DESIGN_FREEZE.md:2`

### 6. 首轮检查漏掉了什么

- AC-1 的边界过窄，见 C-2。停用文件和替换原件不能代表运行中撤权，测试也未验证中断后重启恢复。
- AC-2 的边界过窄，见 C-2。用例直接建库，未走入库后的主动指定、多申请隔离或最终目标校验。小屏测量仅覆盖一个已选项。
- AC-3 明示不含安装，符合脚本范围。三语键覆盖率和构建无法证明全部交互或译文语义。前端第 17 行测试只传入已分类的签发件，遗漏 C-1。
- AC-4 排除生产迁移合理。全套运行仍沿用上述模拟，跳过的环境相关测试不能算作通过。
- AC-5 排除发布合理。索引和结构检查不会发现实际接口行为与文档的语义差异，见 C-3。

## 负责人必读

- `backend/autoapply/supplements.py:23-120,152-278` 识别、版本及恢复。
- `backend/autoapply/api/supplements.py:113-239` 选件、生成与交接。
- `backend/autoapply/agent/hands.py:363-406`、`backend/autoapply/agent/run.py:441-469,867-953` 上传与发送前证据。
- `tests/test_supplements.py:343-476`、`tests/test_supplement_journeys.py:80-112` 离线目标与浏览器流程。

## 没有检查的部分

未操作真实申请、招聘网站、邮箱、外部模型、生产数据库或发布。未审查锁文件、构建产物、压缩文件与快照。

## 代码审查

本轮使用 Codex / GPT-6，标准深度，第 1 轮。审查了相对 136a3b0 的改动、新文件与直接调用链。发现 3 项阻断、4 项重要问题。按两层合计 10 项的上限，另有 1 项未列入。以下场景依据代码路径推断。代码层未单独运行端到端测试，也未检查生成物、依赖锁文件或真实外部服务。

### F-1 批准后再次上传的拒收结果没有阻止发送

- 级别为 blocker。见 `backend/autoapply/agent/run.py:442`。
- 用户在准备窗口关闭后批准，第二次运行重新上传文件。网站异步拒收，或门户只收到了资料区。`verify_attachment` 没有得到当前申请包的证据，但 `sending` 仅检查本轮新发现的缺项。`delivery_review.start_web` 核对本地文件，`approval.check_page` 跳过文件控件，仍可放行提交。
- 发送和交给本人操作前逐项核验本次对应槽的有效回读。回读失败时撤销该项之前的成功证据。

### F-2 同类材料能传入错误的上传框

- 级别为 blocker。见 `backend/autoapply/agent/hands.py:380`。
- 推荐信与证书都被分类为 `official`。当页面同时要求两项时，把推荐信传至证书栏仍满足类别和摘要检查。`run.py:890` 回读也只核对类别，两个文件对调后仍可进入待批准。
- 使用具体的字段标签或已绑定的目标核对上传框和回读行。同类有多个目标且不能区分时停止上传，交由用户核对。

### F-3 补件交接忽略刚选用的简历方案

- 级别为 blocker。见 `frontend/src/views/ApplicationDetail.vue:371`。
- 旧草案用了 A。用户在同一页的材料方案选择 B，页面显示已选定，但 `SupplementPanel` 未收到 `inputId`，`api/supplements.py:212` 也没有传入这个值。`drafts._again` 复用原方案，准备任务仍可将 A 上传。
- 在继续准备请求中传入用户本次选定的 `input_id`，按既有 `require_input` 核对岗位和版本后绑定到任务。

### F-4 第二次准备不能核对门户上次已收的附件

- 级别为 major。见 `backend/autoapply/agent/run.py:873`。
- 首次仅上传至资料区，之后重新准备并在申请包选中该附件。`uploaded` 在新准备任务中为空，回读直接失败。已占用的槽又不能重传，申请反复退回待补。
- 保留可验证的上传凭据，将文件版本、目标和远端条目标识绑定。恢复时匹配后只复核未完成的步骤，无法核实时提供人工核对路径。

### F-5 退回草案后无法重新发起申请

- 级别为 major。见 `backend/autoapply/supplements.py:187`。
- 用户退回有缺件的草案，`drafts.reject` 令旧草案只读，清单仍在等待。重新从岗位发起时新任务没有旧清单的交接编号，`runtime` 返回 `revision_requested`，旧草案又不能再编辑。
- 退回时停用旧交接并保留历史。再次发起时创建可编辑的准备草案并要求重新交接。

### F-6 本次文件与材料库同名导致准备任务失败

- 级别为 major。见 `backend/autoapply/supplements.py:223`。
- 库中已有启用的证书 `Proof.pdf`，用户从本机为本次申请选择新版同名文件。`ready` 未发现清单之外的重名，交接成功后 `brief.applicant_on_file` 先分配旧文件名，`supply` 再抛出 `ambiguous_attachment`。
- 先保留选定版本的文件名，再沿用现有规则为同名的其他候选分配独立名称。

### F-7 岗位预检提前结束丢失申请人的首轮指示

- 级别为 major。见 `backend/autoapply/agent/work.py:371`。
- 带有 `instructions` 的初始任务从岗位发现缺件后直接返回，未执行 `_instructions` 持久化。用户补齐后 `drafts._again` 创建的新任务不带原指示，Agent 不会看到申请人对本岗位的要求。
- 在缺件分支提前返回之前保存初始指示，继续时照常读取。

```wf-findings
# id | severity | location | disposition
F-1 | blocker | backend/autoapply/agent/run.py:442 | fixed
F-2 | blocker | backend/autoapply/agent/hands.py:380 | fixed
F-3 | blocker | frontend/src/views/ApplicationDetail.vue:371 | fixed
F-4 | major | backend/autoapply/agent/run.py:873 | fixed
F-5 | major | backend/autoapply/supplements.py:187 | fixed
F-6 | major | backend/autoapply/supplements.py:223 | fixed
F-7 | major | backend/autoapply/agent/work.py:371 | fixed
```
