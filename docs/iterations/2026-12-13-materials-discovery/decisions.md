# 决策

### D-20261213-school-visibility 校园功能可见性
- tier: B
- status: active
- decided_by: agent
- reviewed: true
- decision: 复用 persona.portal，不写新的学校身份字段。旧版已选门户可更改，未选默认隐藏。关闭保留用户文件与记录，不自动恢复扫描。
- why: 学校功能偏好可以改变，用户的历史材料不能因此丢失。已有扫描授权与界面选择需要分开。
- paths: backend/autoapply/persona.py, frontend/src/views/WelcomeView.vue, frontend/src/views/SettingsView.vue

### D-20261213-school-surfaces 规则摘要与学校历史展示
- tier: C
- status: active
- decided_by: human
- reviewed: true
- why: 同意 A，统一展示并保留历史
- rejected: B 的译文过滤会漏项，C 会隐藏历史。
- decision: A，仅增加规则摘要、账号与统计标签三个已有服务端展示文件，不改历史。
- brief: docs/decisions/briefs/D-20261213-school-surfaces.md
- paths: backend/autoapply/rules.py, backend/autoapply/humanize.py, backend/autoapply/analytics.py

### D-20261213-project-layout 工程入口与资料提取
- tier: B
- status: active
- decided_by: agent
- reviewed: true
- decision: 默认简历上传识别 TeX 和 ZIP 为排版原稿，用户指定求职信等用途时保留选择。个人资料提取排除工程，保留独立的可读资料入口。
- why: 工程结构检查通过后错误列表可能为空，既不能据此提取经历，也不能把源码交给雇主。
- paths: backend/autoapply/profile_init.py, frontend/src/materialForms.js, frontend/src/views/FilesView.vue

### D-20261213-school-history 偏好写入和学校历史
- tier: B
- status: active
- decided_by: agent
- reviewed: true
- found_by: review
- decision: 学校选择用偏好版本单独保存，不改变其他方向。通用设置拒绝旧偏好覆盖，冲突重读后再选。关闭隐藏配置、登录和学校待办，历史账号只显示通用登录时间，旧材料仍可下载和撤权。旧门户岗位保留原投递渠道和已获授权的候选材料，其他岗位不再推荐门户专属简历。重新启用需另开扫描。
- why: 旧页可能回写失效的扫描值。历史岗位若强行转成官网会改变用户授权过的渠道和附件，隐藏已用文件又会阻止用户撤权。
- paths: backend/autoapply/onboarding_fields.py, backend/autoapply/api/main.py, backend/autoapply/material_plans.py, backend/autoapply/agent/brief.py

### D-20261213-discovery-select 下拉框与滚动
- tier: B
- status: active
- decided_by: agent
- reviewed: true
- found_by: review
- decision: 按控件是否移位判断是否因滚动收起下拉框。在菜单中按 Escape 只关闭菜单，保留所在抽屉。
- why: 在窄面板中，滚动到替换区域的事件可能晚于第一次点击送达。连续选择材料时关闭岗位抽屉还会丢失未保存的方案。
- paths: frontend/src/components/Select.vue

### D-20261213-school-rescan 重新启用学校功能后要不要另外手动开扫描？
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: 负责人 2026-12-13 逐条看过清单后的话：“全部按建议来”。依据是 ADR-0013 的产品原则。
- rejected: 重新启用后还要另开扫描。这让申请人多点一次才能回到原来的状态。
- paths: backend/autoapply/persona.py
- decision: 修订 D-20261213-school-history 的最后一句：重新启用学校功能即恢复它的扫描，不需要另外手动开启。其余保留。D-20261213-school-visibility、project-layout、discovery-select 保留不变；已经选了学校门户的用户升级后门户保持开启。
