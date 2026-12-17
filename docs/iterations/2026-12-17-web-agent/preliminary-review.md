---
id: 2026-12-17-web-agent
depth: deep
round: 1
reviewer: Codex / GPT-6
---

# 网页申请恢复合约审查

## 结论
暂未通过。尚需核实治理文件范围、异模型复核和验收结果。

## 固定检查
1. 网页重试交给 Agent，保留发送方式和凭证。
2. 原有模型负责判断，未见新增模拟智能。
3. 取消首次登记后人工重启，新增 0 个触点。
4. state.md 第 24 行附近记录十笔恢复、七笔凭证、三笔等待。未独立看到回执或负责人过目记录。

## 发现
- C-1 blocker 已观察。contract.md 第 5 行未列出 docs/governance/PROJECT_CONTRACT.md 第 26、36、83 行、docs/governance/DECISION_INDEX.md 第 10–12 行及 docs/decisions/briefs/D-20261217-login.md 和 D-20261217-web-agent.md 第 1 行起的新增文件。state.md 第 12 行记录宪章已获确认。请分清治理变更和执行范围。
- C-2 major 推断。backend/autoapply/agent/signin.py 第 125–133、141 行与 run.py 第 839–842 行对来源账号的手动选择处理不一致。已关联的自定义登录域有独立账号时，来源为 needs_human 仍可能经工具填密。统一检查来源与目标状态，补跨域测试。
- C-3 major 已观察。backend/autoapply/agent/work.py 第 296–300 行将无响应重试设为每次增加三分钟，上限六十分钟，站点要求更久时延长。decisions.md 第 1–25 行未记录，影响调度及模型成本。补记 B 档。
- C-4 blocker 已观察。docs/governance/PROJECT_CONTRACT.md 第 146、157 行要求异模型审查和宪章修订 ADR。state.md 第 6 行执行器同为 Codex，未见不同模型家族的记录，亦未找到本次修订的 ADR。补齐独立审查和 ADR。

```wf-findings
# id | severity | location | disposition
C-1 | blocker | docs/iterations/2026-12-17-web-agent/contract.md:5 | fixed
C-2 | major | backend/autoapply/agent/signin.py:125 | open
C-3 | major | backend/autoapply/agent/work.py:296 | fixed
C-4 | blocker | docs/governance/PROJECT_CONTRACT.md:146 | open
```

## 合约审查
### 1. 项目宪章
见 C-2、C-4。未见邮件发送路径放宽。
### 2. 未登记的决策
见 C-3。上传记录已登记。
### 3. 过期的文档
未见数据库或公开接口变化。宪章第 163 行仍指向旧版 ADR。
### 4. 验收证据
node scripts/workflow/verify.mjs 找到九个活动迭代。指定 --iteration 2026-12-17-web-agent 后 AC-1、AC-2 均因 uv 缓存拒绝访问退出 2。沙箱外重试尚未取得结果。
### 5. 改动清单之外的修改
见 C-1。
### 6. 检查漏掉了什么
AC-1 对真实送达的限制准确，tests/test_agent_saved_signin.py 第 114–132 行未覆盖 C-2。AC-2 仅查片段，描述准确。

## 负责人必读
- backend/autoapply/agent/signin.py 第 91–145 行决定密码归属。
- backend/autoapply/agent/work.py 第 288–325 行控制持续重试。
- backend/autoapply/verification_recovery.py 第 446–464 行区分超时和拒绝。

## 没有检查的部分
未访问私人申请、外部站点和运行时数据库。

## 代码初审补充

本文件是两次独立 Codex 初审的合并记录。尚未经过异模型正式审查，不作为合并依据。

- F-1 major：准备模式或附件缺失时，登记拒绝之后仍可点击。需核实拒绝后的发送权限与修正材料所需的正常交互。
- F-2 major：批量步骤中的点击可能遗漏用户新指示和附件状态检查。应与单独点击使用一致的复核。
- F-3 major：在明确选择重新注册时，已关联招聘站点可能拒绝新密码工具。需与手动登录选择一起核实。

```wf-findings
F-1 | major | backend/autoapply/agent/run.py:363 | open
F-2 | major | backend/autoapply/agent/run.py:367 | open
F-3 | major | backend/autoapply/agent/signin.py:108 | open
```

## 初审后的证据

- 已补记退避决策并核对合同范围。新增架构记录说明宪章修订。异模型审查仍待完成。
- 工作流包装命令有十五分钟时限。直接在本机隔离桌面执行相同测试命令，结果为 2049 passed, 3 skipped, 554 warnings in 1085.58s。未将该结果当作远端基线的 CI 结果。
