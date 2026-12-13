# 决策记录 · 申请补材料


### D-20261213-supplement-preparation 补件生成与交接如何保留版本？
- tier: B
- status: active
- decided_by: agent
- reviewed: false
- decision: 采用本地生成任务，按已确认的原文和所选 PDF 制作预览，选用后固定材料版本和授权；交接只排准备任务。
- why: 生成可重试，核对前无需把私人经历传给外部服务。将交接与发送分开，保留人工核对。
- paths: backend/autoapply/supplement_build.py, backend/autoapply/supplements.py, backend/autoapply/api/supplements.py


### D-20261213-supplement-state 如何判断交接中断和恢复？
- tier: B
- status: active
- decided_by: agent
- reviewed: false
- found_by: review
- decision: 每份申请一张清单，整单校验版本。任务已结束但清单仍排队时，界面显示待核对。复用门户文件需核对站点、远端条目标识、岗位、要求及内容版本。发送或交接前再次回读。
- why: 用户能发现中断后主动恢复。同名文件和仅在资料区出现的条目无法证明选入正确申请包。
- paths: backend/autoapply/supplements.py, backend/autoapply/api/supplements.py, backend/autoapply/agent/run.py

### D-20261213-supplement-sources 如何限定生成、选件和识别？
- tier: B
- status: active
- decided_by: agent
- reviewed: false
- found_by: review
- decision: 岗位先读材料字段，没有时只读明确要求行。纯可选项不提前打断。使用当前有效版本，清单内重名须先消歧。工作史使用本人核对的文字，作品集按所选顺序制作目录，未分类材料只合并原件。第三方证明不提供起草。
- why: 保留人工纠正路径，减少把一般说明误报成缺件，防止把自行撰写的文字当作签发证明。
- paths: backend/autoapply/agent/work.py, backend/autoapply/supplement_build.py, frontend/src/components/SupplementItem.vue
