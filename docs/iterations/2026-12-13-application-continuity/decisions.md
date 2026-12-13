# 决策
## D-20261213-application-continuity 旧草稿恢复和弹窗
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 恢复材料要有文件内容依据，旧申请留存的批准仅对原稿有效。浏览器弹窗可能由任意操作触发。失败通知优先保留可操作待办。
- rejected: 按名称匹配后静默发送，或者自动接受确认框

## D-20261213-continuity-evidence 历史证据与运行边界
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 旧合并文件有时没有路径。只允许从申请内唯一副本、上传及核对时间、可按原配方逐字节重建的来源和原批准还原。逐申请原子提交，跳过在途或提交结果不明的记录。复用文件时保留权限版本，旧资料变动仍阻止发送。完整恢复的清单优先于默认材料计划，待审只能准备。可空密码打开的 PDF 重做只读检查，旧缓存只重查单一不可读原因。
- rejected: 用材料库同名文件替换、用当前资料覆盖旧版本，或对一批申请同时授予批准

## D-20261213-continuity-once 后台单次运行
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 后台必须在启动时生效。一次性运行遇到服务故障、验证冷却、无报告或程序中断均停止在可复核状态，保留已有结果核查。站点提示在自动操作期间由浏览器驱动处理，人工接管时让出控制。只在上传失败且仍有必填文件未就绪时阻止前进。失败待办按任务结果和待办订阅的并集分发，每个渠道只发一次。
- rejected: 启动后再隐藏窗口，或者仅在模型提示中要求不要重试

## D-20261213-form-name 署名取值
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 历史求职信缺少署名。身份段落中用加粗明确标示的表单姓名可以取用。字段冲突保留空值，不用法定姓名或偏好名猜测。只提取电子邮件本身，不带使用说明。
- rejected: 复制整行到署名或自动替申请人填写另一种姓名
