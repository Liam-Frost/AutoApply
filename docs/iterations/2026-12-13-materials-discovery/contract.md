---
id: 2026-12-13-materials-discovery
status: confirmed
summary: 从空状态走通十项求职流程，按向导中的选择展示学校专属功能。
touch:
  - README.md
  - README.zh-CN.md
  - docs/agent-setup*.md
  - docs/STATUS.md
  - docs/iterations/2026-12-13-materials-discovery/*.md
  - backend/autoapply/persona.py
  - backend/autoapply/onboarding*.py
  - backend/autoapply/api/main.py
  - backend/autoapply/discover.py
  - backend/autoapply/config.py
  - backend/autoapply/consents.py
  - backend/autoapply/material*.py
  - backend/autoapply/profile_init.py
  - backend/autoapply/tailor.py
  - backend/autoapply/directions.py
  - backend/autoapply/agent/brief.py
  - backend/autoapply/handlers.py
  - frontend/src/views/*.vue
  - frontend/src/components/*.vue
  - frontend/src/views/lab/sections/*.vue
  - frontend/src/App.vue
  - frontend/src/*.js
  - frontend/src/locales/*.json
  - frontend/src/locales/server/*.json
  - frontend/src/styles/*.css
  - frontend/tests/discovery*.test.js
  - tests/test_discovery_*.py
  - changes/fragments/*.md
preapproved: []
protected_tests:
  - tests/test_onboarding_*.py
  - tests/test_intake.py
  - frontend/tests/material-plan.test.js
---

# 首次使用与学校专属功能

## 范围

1. 审查原十项入口、用户选择、保存、下一步及失败恢复。双语安装指引和 Windows 错误指引、多领域、建议等待、LaTeX、选材、空白模板、多份推荐、资料变化、预填分别留证。
2. 修复首用指引、上传应用和后续入口。覆盖中英法、向导、资料、材料、岗位、申请和设置，区分可编辑和可直接发送。不能把试排、建议、预览或上传当成授权。
3. 向导明确询问是否需要 UBC 专属功能。默认关闭，设置可更改，关闭停止门户扫描。学校材料、来源、账号、规则和提示同受选择控制。保留通用功能和已有档案。
4. 隔离主干验证，另对照 local/run 的差异，不纳入其他会话工作。

## 非目标

不切换实际实例、不修改用户数据、不合并发布、不新增学校平台。不得把学校隐藏扩展成删除或重写历史。

## 硬约束

- 关于申请人的内容只来自申请人自己的材料（简历、个人资料、本人的回答）；缺的去问，不猜。
- 申请只按用户选定的方式发送；拿到确认（确认页的文字、地址和它与岗位的对应）才记为已发送。
- 测试不调用真实的 AI 服务，不打开真实的网站。
- 禁止放松“这次运行能不能发送”的规则，或它要求的确认。

## 依赖的决策

D-20261213-school-visibility。沿用 #195 的授权、审阅、独立安装和 Docker 隔离边界。

## 显式假设

沿用现有 persona.portal，不从邮箱和求职身份猜学校。可改变旧选择，关闭保留档案和用户输入，不自动重启扫描。学校选择本身在向导和设置中可找到，非学校用户不见具体学校配置。

## 未决问题

无阻塞的技术决策。新增依赖、数据结构、开放外发能力、改动受保护断言时停止另议。

## PR 计划

单独分支，不混入其他会话。是否提交到远端依负责人指令。

## 验收标准

- AC-1 用隔离浏览器验证首次入口、上传、保存、学校选择与关闭。覆盖合成样例，不代表真实门户。
- AC-2 前端回归、三语和构建。不能证明所有屏幕组合。
- AC-3 后端含现有审批和上传测试。不能证明真实雇主、邮件、AI 服务行为。
- AC-4 发布数据和文档。不能证明安装器在另一台设备的行为。

```wf-verify
AC-1: uv run pytest -q tests/test_discovery_journeys.py
AC-2: npm --prefix frontend test && npm --prefix frontend run i18n:status && npm --prefix frontend run build
AC-3: uv run pytest -q
AC-4: uv run python scripts/release.py validate && uv run python scripts/release.py generate --check && node scripts/workflow/lint-docs.mjs
```
