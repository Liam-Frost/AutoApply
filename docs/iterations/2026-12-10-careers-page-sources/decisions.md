# 决策记录：关注雇主的招聘页

### D-20261212-careers-access 官网跳到第三方时，哪些证据足以确认雇主归属并允许自动访问？Oracle 缺少公开接口时，公开页面读取能否计为达标？
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: 我的考虑是优先保证岗位读取的完整性和稳定性，避免误接、误下线和重复申请，同时保护历史数据和隐私。
- rejected: A1 逐站授权增加已明确入口的人工步骤，O1 仅接受接口会排除可完整读取的公开页面。
- paths: backend/autoapply/employers.py, backend/autoapply/sources/**
- decision: A2 + O2。确认添加后只自动探测官网明确指定的已知平台具体站点，逐跳判断并核实雇主，不确定先询问。Oracle 缺少可用公开接口时允许可复验的完整公开页面读取通过功能验收，单列接口缺口。
- brief: docs/decisions/briefs/D-20261212-careers-access.md
- adr: docs/adr/ADR-0001-careers-sources.md

### D-20261212-careers-identity 同一雇主下是否要求各系统可单独停用、同一岗位只展示一次？重新识别换源后，旧岗位与申请按什么条件认作同一条？
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: 我的考虑是优先保证岗位读取的完整性和稳定性，避免误接、误下线和重复申请，同时保护历史数据和隐私。
- rejected: A 无法单独停用，1 弱匹配可能隐藏不同岗位，3 全人工判断增加复核积压。
- paths: backend/autoapply/models.py, backend/autoapply/discover.py, backend/autoapply/api/main.py
- decision: B + 2。按站点独立启停，保留总开关及各站选择。仅在已核实雇主和可靠岗位证据下合并展示，保留出处、原申请和审批。疑似重复涉及已有申请时暂停第二份自动申请。
- brief: docs/decisions/briefs/D-20261212-careers-identity.md
- adr: docs/adr/ADR-0001-careers-sources.md

### D-20261212-careers-closure 下线前核实覆盖哪些来源？多来源结果冲突、访问受限或无法确认时，岗位应显示什么状态？
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: 我的考虑是优先保证岗位读取的完整性和稳定性，避免误接、误下线和重复申请，同时保护历史数据和隐私。
- rejected: A 换源后保护中断，C 扩展到校园门户和手工岗位超出本轮公开来源范围。
- paths: backend/autoapply/discover.py, backend/autoapply/sources/watch.py
- decision: B。全部关注雇主公开来源按证据核实下线。保留 online 最后确定值，另记待确认，单列展示并暂停自动申请，执行和发送前复核。
- brief: docs/decisions/briefs/D-20261212-careers-closure.md
- adr: docs/adr/ADR-0001-careers-sources.md

### D-20261212-careers-preview 试读历史保留哪些岗位信息、保留多久、取消关注后如何处理？哪些内容可通过已配置的外部通知发送？
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: 我的考虑是优先保证岗位读取的完整性和稳定性，避免误接、误下线和重复申请，同时保护历史数据和隐私。
- rejected: H1 缺少样例，H3 多留岗位数据，U2 取消后仍保留统计，N1 缺少外部提醒，N3 披露雇主和岗位。
- paths: backend/autoapply/api/main.py, backend/autoapply/notify.py, frontend/src/components/EmployersPanel.vue
- decision: H2 + U1 + N2。试读统计保留 90 天，每次最多 20 条样例保留 30 天。取消关注时告知并清除该次关注的试读历史与关联本地通知，取消待发推送。外发限状态、计数、简短失败类别及本地查看提示。
- brief: docs/decisions/briefs/D-20261212-careers-preview.md
- adr: docs/adr/ADR-0001-careers-sources.md

### D-20261212-careers-acceptance 90% 识别率的分母和多系统成功条件是什么？如何判定规则复用、改版恢复和两家旧来源迁移达到验收要求？
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: 我的考虑是优先保证岗位读取的完整性和稳定性，避免误接、误下线和重复申请，同时保护历史数据和隐私。
- rejected: A1 混入站点中断，A3 掩盖遗漏入口，B1 无法证明规则复用，C1 只验证单日。
- paths: tests/**, frontend/tests/**, docs/iterations/2026-12-10-careers-page-sources/contract.md
- decision: A2 + B2 + C2。按可独立核验官网完整识别计分，核验规则复用和改版恢复。Microsoft 和 NVIDIA 分别通过离线对照及连续三天配对核验后迁移。
- brief: docs/decisions/briefs/D-20261212-careers-acceptance.md

### D-20261212-careers-probe 静态探测先于动态页面读取
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 先以无登录状态的 HTTP 请求逐跳检查，避免页面渲染时提前访问第三方。单次静态探测最多请求 24 个地址，每次超时参数为 15 秒，超出预算标记不完整。仅在目标站点明确标注相同雇主时自动核实，不能凭名称相似猜测。
- rejected: 无条件跟随跳转会越过目标检查。
- paths: backend/autoapply/sources/careers_access.py

### D-20261212-careers-api 站点确认、启停、重新识别与试读历史如何扩展现有雇主公共接口？
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: 我的考虑是保证旧客户端兼容性，明确区分配置修改和后台任务，避免并发冲突、过期任务覆盖和误报成功。
- rejected: A 旧版 PATCH 可忽略未知命令却返回成功。
- decision: B。保留旧接口，新增版本化站点修改、重新识别、试读和历史查询，按请求号去重并隔离过期结果。
- adr: docs/adr/ADR-0002-careers-api.md
- paths: backend/autoapply/api/main.py, frontend/src/components/EmployersPanel.vue
- brief: docs/decisions/briefs/D-20261212-careers-api.md

### D-20261212-careers-batches 关注批次和任务同事务登记
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 旧雇主 ID 由名字和地址生成，重新关注会复用。独立关注批次与不复用的试读批次 ID 防止迟到写回。使用已有后台队列和 SQLite 写事务保证请求去重与入队一致，读取网站时释放写锁。
- rejected: 只按雇主 ID 查询无法区分重新关注。
- paths: backend/autoapply/careers.py, backend/autoapply/models.py, backend/autoapply/tasks.py

### D-20261212-careers-job-review 岗位状态复核与疑似重复判定的公共接口
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: 推荐B就选B
- decision: B，独立的后台复核和人工判定接口，保留原岗位编辑接口
- rejected: A 在旧服务可能被当作普通编辑成功返回。
- adr: docs/adr/ADR-0003-careers-review.md
- brief: docs/decisions/briefs/D-20261212-careers-job-review.md
- paths: backend/autoapply/api/main.py, frontend/src/views/JobsView.vue

### D-20261212-careers-read-budget 公开页面访问与试读预算
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 跨站资源和页面循环会触发未经确认的访问及重复请求。动态页面仅允许同源只读请求，普通页每个框架最多 20 页，每次最多 350 条链接、25 个新详情和 6 个筛选词，达到上限报告部分结果。所有站点共享每次 20 条样例，先分配匹配项，公开链接保留已知岗位定位参数。
- rejected: 按站点分别保留 20 条会突破单次试读上限。
- paths: backend/autoapply/careers.py, backend/autoapply/sources/watch.py, backend/autoapply/sources/careers_readers.py

### D-20261213-careers-oracle-assets Oracle 公开页面静态资源
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 负责人授权“允许仅加载这些 Oracle 静态资源”。Honeywell 招聘页必须加载 Oracle 前端才能呈现列表。仅在 Oracle 读取器中允许来自 static.oracle.com 的 /cdn/fa/ 静态文件，独立 GET，不转发凭据，不跟随重定向，不接受查询参数。只从渲染后的页面提取岗位。Oracle 页面自身会向同源服务读取数据，程序不直接调用其内部招聘接口。
- rejected: 禁止全部外站资源会留下空白页，允许任意 Oracle 子域则超出授权。
- paths: backend/autoapply/sources/careers_readers.py

### D-20261213-careers-owner 平台归属与列表补充证据
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 有些官网只有明确的查看岗位按钮，部分招聘系统仅在固定格式标题中列明雇主。仅匹配已知格式并要求雇主全名一致，其他归属证据矛盾时仍需确认。Oracle 页面首屏仅显示部分岗位，有总数时继续滚动，最多 80 轮，无法加载后续条目报告部分结果。
- rejected: 模糊名称、登录与人才库链接均不能证明岗位归属。
- paths: backend/autoapply/sources/careers_access.py, backend/autoapply/sources/careers_readers.py

### D-20261213-careers-amazon 相同正文与不同招聘编号
- tier: C
- status: active
- decided_by: human
- reviewed: true
- why: B，授权仅更新该用例的名称、说明和断言，保留四条输入，验证分列、疑似关联和防止重复申请
- rejected: A 与 D2 的编号冲突规则不符，C 暂停后无法同时验证去重和防重复申请。
- brief: docs/decisions/briefs/D-20261213-careers-amazon.md
- paths: tests/test_intake.py, backend/autoapply/discover.py

### D-20261213-careers-snapshot 扫描、复核和申请时的身份检查
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 来源证据保存关注轮次、站点和原编号，写入前复查版本和时间。自动复核按上次任务顺序轮换，避免某些站点耗尽额度。备用入口开放时保留在线状态，原申请目标未经验证则阻止发送。先在同一事务认领申请和标记疑似项，再在批量操作每步与发送前核对目标。结果不明的原提交仍允许核验。
- rejected: 只在任务排队时检查无法发现之后的目标变化。
- paths: backend/autoapply/careers_review.py, backend/autoapply/discover.py, backend/autoapply/agent/work.py, backend/autoapply/agent/run.py

### D-20261213-careers-notify 试读资格和通知认领
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 以关注轮次、版本、任务尝试和站点范围检查冲突，写入前重核筛选快照，静默发送前比对摘要。发送前认领并逐渠道再核对，崩溃可能漏发，结果仍可本地查看。保留期从完成起算。上次完整读取作为基线，少于一半时提示下降。
- rejected: 投递后才认领可能重发。部分结果不能刷新完整读取基线。
- paths: backend/autoapply/careers.py, backend/autoapply/notify.py

### D-20261213-careers-learn 普通网页规则及自有域名
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 试读只读缓存，只缓存链接结构摘要且正反例不重叠，单独统计扩词和链接选择。普通页每轮最多 40 页、20 次展开和 6 组筛选，防止循环。自有域名的 Eightfold 模板需确认唯一租户及雇主名称，读取限制在该域。每次跳转逐跳检查同源。
- rejected: 仅依据页面脚本或域名相似容易认错租户。
- paths: backend/autoapply/sources/watch.py, backend/autoapply/sources/careers_access.py, backend/autoapply/sources/careers_readers.py

### D-20261213-careers-routing 读取入口与最后一次完整结果
- tier: B
- decided_by: agent
- reviewed: false
- found_by: review
- status: active
- why: 原网页仅在尚无核实或确认的子站时兜底。后续探测缺少旧站时保留原站和启停选择，全部停用时不自行回退。读取地址保留安全的筛选参数和前端路由，展示的样例另行缩减。子站历史附平台和站点短号，同名时加关注编号，仅完整结果刷新成功时间和下降基线。内置读取保持原入口，匿名访问受限于相应公开站点及必要资源，逐跳校验。
- rejected: 短暂改版、限流和部分读取均不足以推翻原有授权，丢失查询条件会改变读取范围。
- paths: backend/autoapply/careers.py, backend/autoapply/discover.py, backend/autoapply/sources/bigtech.py, backend/autoapply/sources/careers_access.py

### D-20261213-careers-retention 试读翻页与请求重放
- tier: B
- decided_by: agent
- reviewed: false
- found_by: review
- status: active
- why: 历史按批次倒序每页 20 批。任务完成起 30 天删除样例，90 天删除批次与相关通知，缺完成时间的已结束任务以创建时间为准。请求号只在对应批次留存期间防重，重新关注以新轮次处理。
- rejected: 长期保留标识超出隐私保留期，使用排队时间又可能提前删除延期完成的结果。
- paths: backend/autoapply/careers.py

### D-20261213-careers-evidence 复核边界与重复申请保护
- tier: B
- decided_by: agent
- reviewed: false
- found_by: review
- status: active
- why: 只比较相关站点配置，每轮最多安排 20 条复核，详情请求限时 12 秒。网页可见性不确定时保留待核实，明确关闭需无相反证据。疑似重复涵盖窗口内已归档的公开申请。双边已有申请或同岗证据不足时保留两边并阻止发送，单次开放结果不能解除冲突。公开岗位首次发送结果不明即转入核实，目标改变时不允许据新页面判定旧申请未送达。
- rejected: 无关雇主的编辑不应使结果过期。误判关闭和未发送可能分别导致岗位丢失与重复申请。
- paths: backend/autoapply/careers_review.py, backend/autoapply/discover.py, backend/autoapply/agent/work.py


### D-20261213-careers-board-proof 招聘站归属复查与共享冷却
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 同一服务多个站点共用请求额度。重启后即使剩余冷却不足 90 秒也应等待，入口探测至少间隔 20 秒。具体招聘动作只允许核实候选站点，自动接入还需要独立的目标归属证据。只含租户名的 Oracle 门户须从同站搜索结果核对真实岗位链接、雇主声明和版权署名。
- rejected: 冷却期跳过的站点无法推断识别结果。仅看标题缩写、品牌相似或错误页面的署名都可能误接。
- paths: backend/autoapply/sources/careers_access.py, backend/autoapply/sources/careers_readers.py, backend/autoapply/sources/public.py

### D-20261213-careers-resume 中断批次的活动页重试
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 活动页重试要让同一任务和未写入结果的失败批次在一个事务中重新入队。原关注和版本需有效，已有较新的重叠批次、已写入结果或已到保留期限时应拒绝。自动复核与岗位列表使用同一待核实条件。
- rejected: 只更新队列状态会导致没有执行读取就报完成。重试旧批次覆盖最新结果会使用户看到过期的站点状态。
- paths: backend/autoapply/careers.py, backend/autoapply/tasks.py, backend/autoapply/careers_review.py

### D-20261213-careers-cooldown 站点限流后的识别任务与公开页面读取
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 站点入口本身受限时继续在同一轮请求会占用其他雇主共用的额度。记录页面拒绝与服务给出的等待时间，阻止在冷却期再次导航，保留只有接口受限时原有的页面读取。没有核实成功站点的识别批次可以在原任务上延后两次，保留版本、取消、暂停和新请求取代旧请求的语义。已核实的站点及时交付，不让另一站的限流拖住整批。
- rejected: 切换浏览器无法保证站点接受请求。延时期间占用后台工作线程会挡住其他平台。安全检查和普通拒绝不得触发同样的自动重试。
- paths: backend/autoapply/sources/public.py, backend/autoapply/sources/careers_access.py, backend/autoapply/careers.py

### D-20261213-careers-scroll Oracle 列表加载与读取预算
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 大型公开招聘页的总数可能超过 80 轮能显示的数量。取代 D-20261213-careers-owner 中的滚动上限，保留归属条件。按首屏总数停止，最多 320 轮，只提取新增链接的卡片。跳过字体、图像和音视频，仅在已授权静态资源传输中断时补试一次。可见空结果和列表总数矛盾时不得当作空列表。
- rejected: 不限制循环会在滚动异常时持续占用浏览器。对拒绝响应反复加载或直接访问内部接口会超出访问约定。
- paths: backend/autoapply/sources/careers_readers.py

### D-20261213-careers-hints 待确认、疑似重复和来源停用是拦截申请，还是只作提示？
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: 负责人 2026-12-13 的话：“按你的建议改合同，前三道闸改成提示”。此前的长期规定：申请整个交给 agent，没有硬性理由不加闸；重复提交没关系，只有邮件申请要小心。
- rejected: 保留三道拦截。独立审查发现它们没有非拦不可的理由，却带来出不去的待确认状态、空转的申请队列和升级后卡死的已批准申请。
- paths: backend/autoapply/careers_review.py, backend/autoapply/careers.py, backend/autoapply/agent/work.py, backend/autoapply/agent/run.py, backend/autoapply/scoring.py, backend/autoapply/discover.py
- decision: 岗位待确认、疑似重复且对方已有申请、来源或站点停用，这三种情况只在界面提示，不阻止评分、起草、排队、执行或发送，也不打断进行中的申请。无结论的核实保持原结论。待确认必须有出口。来源在草稿获批后改了申请入口时仍需重新批准，用户自己改入口不触发。提交结果不明只核实原提交，保持不变。本决定取代 D-20261212-careers-identity 中“暂停第二份自动申请”和 D-20261212-careers-closure 中“暂停自动申请，执行和发送前复核”两处。

### D-20261213-careers-intake-assertion 受保护测试里检查旧拦截规则的断言怎么处理？
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: 负责人 2026-12-13 的话：“同意改那条断言并删掉函数”。
- rejected: 保留断言。它检查的是 D-20261213-careers-hints 已取代的规则，并迫使代码留着一个没有任何地方调用的函数。
- paths: tests/test_intake.py, tests/test_careers_identity.py, backend/autoapply/careers.py, backend/autoapply/careers_review.py
- decision: tests/test_intake.py 中“对方已有申请时第二条被拦”的断言改为“疑似重复仍记录在案，第二条既不合并也不待确认”，其余断言和四条原输入不变。删除 careers.blocked 和 careers_review.applied_peer。
