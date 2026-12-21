---
id: 2026-12-17-web-agent
status: confirmed
summary: 网页投递由 Agent 判断继续、核实或重投
touch: ["backend/autoapply/*.py", "backend/autoapply/agent/*.py", "backend/autoapply/api/*.py", "backend/autoapply/sources/*.py", "tests/*.py", "changes/fragments/*.md", "docs/iterations/2026-12-17-web-agent/*.md", "docs/iterations/2026-12-10-careers-page-sources/decisions.md", "docs/adr/ADR-0014-web-agent.md", "docs/governance/DECISION_INDEX.md", "docs/governance/PROJECT_CONTRACT.md", "docs/decisions/briefs/D-20261217-login.md", "docs/decisions/briefs/D-20261217-web-agent.md", "frontend/src/supplements.js", "frontend/src/components/SupplementItem.vue", "frontend/src/components/VerificationRecovery.vue", "frontend/src/locales/*.json", "frontend/src/locales/server/*.json", "frontend/tests/*.js"]
preapproved: ["backend/autoapply/agent/*.py", "tests/*.py"]
protected_tests: []
---
## 范围
落实 D-20261217-web-agent。排查从提交登记、页面操作、观察到恢复的限制。取消网页固定动作顺序和次数限制，支持填码后的继续和重投。更新本机运行版本。
## 非目标与硬约束
重投没关系。只有邮件申请需要防重复。保留用户发送方式、凭据隔离、事实、真人验证与确认凭证。不得改变其他申请或发送邮件。
## 假设和未决问题
页面由 Agent 判断。无未决项。仅本地交付。
## 用户触点
```wf-touchpoints
- | 网页确认被阻后要求人工重新发起
```
净增：-1
## 真实产出验收
R-1 以本机已配置模型重投授权的八笔网页申请。
- 产物：本机申请记录和网站回执
- 谁来看：负责人
## 验收标准
AC-1 自动测试覆盖重复登记、点击、验证码、恢复、邮件防重和凭证，不证明真实送达。
AC-2 片段校验不覆盖真实行为。
```wf-verify
AC-1: uv run pytest -q
AC-2: uv run python scripts/release.py validate
```

## 负责人批准追加的账号范围与验收
同一申请链路仅在匹配的 HTTPS 登录页使用对应账号。统一查询、注册、填密和交接的账号选择，优先已有平台租户账号，支持对应的共享登录入口，不改已有密码。验证错误域、其他租户和手动登录选择不会误用。按原方式继续两笔已授权申请。沿用本轮文件范围。

## 负责人批准追加的维护恢复范围和验收
维护及临时故障自动退避续跑，保留主动暂停、站点等待时间、实际人机验证及投递授权。更新限制次数、浏览器切换和联系招聘方的旧断言。更新本机，恢复授权的维护中申请，推送同一草稿 PR。

## 负责人批准追加的简历及评审验收
识别简历要求，定位教育日期并保留工作日期，按原件权限恢复补件和提交前审批。覆盖拒绝发送、同一轮重试监听、验证完成时点、跨站重新注册、本机隔离评估 HTTP 回环及历史消息兼容。生产登录仅允许匹配的 HTTPS 页面。更新本机并推送原 PR。


## 负责人批准追加的合并前修复及验收
纳入官网招聘源，覆盖旧卡、升级恢复、邮件防重、转发期限、重试和审批、附件验证、Amazon 公开岗位编号、招聘页完整性及本轮剩余评审项。允许替换与这些行为冲突的旧测试断言。保留凭据隔离、站点指定的等待、人工验证、发送方式和确认要求，扫描不扩大跨域访问。在隔离环境复测，合并 PR #219。
