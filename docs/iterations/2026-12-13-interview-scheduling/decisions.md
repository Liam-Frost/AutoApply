# 决策记录

### D-20261213-interview-scheduling 面试确认自动关联、摘要与待复核信息的验收边界
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: 选 3，根本性的解决问题
- rejected: 全部交给人工会重复漏看，单凭唯一待排会误配。
- paths: backend/autoapply/applications.py, backend/autoapply/mail_recruitment.py, backend/autoapply/mail.py, frontend/src/views/*.vue
- brief: docs/decisions/briefs/D-20261213-interview-scheduling.md

### D-20261213-interview-contract 确认执行合同
- tier: D
- decided_by: human
- reviewed: true
- status: active
- why: 确认合同，验证通过后滚动更新本机并复查
- paths: docs/iterations/2026-12-13-interview-scheduling/contract.md

### D-20261213-interview-review 复核状态从现有邮件读取
- tier: B
- decided_by: agent
- reviewed: true
- status: active
- why: 复核可由邮件唯一确定，独立待办会增加历史补写和复核后清理的风险。按申请批量计数，按邮件定位原有操作。
- paths: backend/autoapply/applications.py, frontend/src/views/RecruitmentPipeline.vue

### D-20261213-interview-evidence 首次排期要求来信中可核对的时区和最近邀请
- tier: B
- decided_by: agent
- reviewed: true
- status: active
- found_by: review
- why: 多次邀请可能来自不同联系人，旧发件人不足以确认最新的预约。时区缩写可能对应多个地区。只补充匹配与最近邀请身份一致、原文有明确偏移或时区名的确认。保留岗位中的技术符号和学期。
- paths: backend/autoapply/mail_recruitment.py

### D-20261213-interview-order 归入历史与更新当前时间分开
- tier: B
- decided_by: agent
- reviewed: true
- status: active
- found_by: review
- why: 确认归属不能撤销较新的预约，其他轮次的新进展和普通录用信也要保留。补录的旧排期不替换申请中较新的已生效摘要。复核从列表定位首封、从详情邮件定位对应项，处理后显示余项。
- paths: backend/autoapply/mail.py, frontend/src/views/RecruitmentPipeline.vue

## 只读字段

申请行 pending_recruitment_count 默认 0。详情 mails[].review 无需复核时为 null，否则包含数字 id 和可空 reason。定位与提交复核用内部邮件行 id，邮箱字符串 message_id 仍供原有邮件操作使用。

### D-20261213-interview-cards 已排期的面试直接显示日程入口
- tier: B
- decided_by: agent
- reviewed: true
- status: active
- why: 日历需要原待办一直开放以承载提醒。详情按活动轮次事件的数字编号区分预约和普通待办，前者展示时间范围与日历入口，保留不相关的待办。
- paths: frontend/src/recruitment.js, frontend/src/views/ApplicationDetail.vue
