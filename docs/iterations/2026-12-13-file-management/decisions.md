# 决策记录：文件管理系统

本轮迭代过程中做出的决策。只追加：要改变一条决策，把它的 `status` 改为 `superseded`，再追加一条新的。

格式如下，字段名保持英文：

```markdown
### D-20261201-short-name 一句话说清这条决策
- tier: B                 # B | C | D
- decided_by: agent       # human | agent
- reviewed: false         # 负责人看过之前是 false
- status: active          # open | active | superseded
- why: 理由（C 档决策的理由由负责人写）
- rejected: 方案 X（为什么不选）
- paths: src/example/**
```

内容长的话，可以在该字段下面用缩进的行接着写；段落之间可以空行，只要每一段都保持缩进。

---

### D-20261213-fm-scope 文件管理系统管到哪里：只管 data/，还是也管仓库根目录的开发产物和其他 worktree
- tier: C
- decided_by: human
- reviewed: false
- status: superseded
- why:
- rejected:
- paths: backend/autoapply/**

### D-20261213-fm-delete-authority 哪几类文件允许程序不问就删，哪几类先问用户，哪几类永不删除
- tier: C
- decided_by: human
- reviewed: false
- status: superseded
- why:
- rejected:
- paths: backend/autoapply/**

### D-20261213-fm-release-retention 版本副本保留几份，回退需要退到多远
- tier: C
- decided_by: human
- reviewed: false
- status: superseded
- why:
- rejected:
- paths: backend/autoapply/updates.py, backend/autoapply/launcher.py, scripts/stage_local_release.py

### D-20261213-fm-shared-env 各版本是否共用一套依赖
- tier: C
- decided_by: human
- reviewed: false
- status: superseded
- why:
- rejected:
- paths: backend/autoapply/updates.py, backend/autoapply/launcher.py, backend/autoapply/onboarding_runtime.py, scripts/stage_local_release.py

### D-20261213-fm-run-records 运行记录的过程文件保留多久，哪些文件算确认材料、必须随申请保留
- tier: C
- decided_by: human
- reviewed: false
- status: superseded
- why:
- rejected:
- paths: backend/autoapply/agent/**, backend/autoapply/config.py

### D-20261213-fm-browser-profiles 浏览器配置里哪些内容可以清，没有对应站点记录的配置怎么处理
- tier: C
- decided_by: human
- reviewed: false
- status: superseded
- why:
- rejected:
- paths: backend/autoapply/browser.py, backend/autoapply/nodriver_backend.py

### D-20261213-fm-user-surface 是否要界面和接口：查看占用、手动清理、保留设置、空间不足提醒
- tier: C
- decided_by: human
- reviewed: false
- status: superseded
- why:
- rejected:
- paths: backend/autoapply/api/main.py, frontend/src/**

### D-20261213-fm-install-kinds 托盘管理、手工启动、源码检出、容器四种安装形态里哪几种适用
- tier: C
- decided_by: human
- reviewed: false
- status: superseded
- why:
- rejected:
- paths: backend/autoapply/updates.py

### D-20261213-fm-split 是否先单独交付“版本副本不再无限增长”，其余另开一轮
- tier: C
- decided_by: human
- reviewed: false
- status: superseded
- why:
- rejected:
- paths: docs/iterations/2026-12-13-file-management/**

### D-20261213-fm-ordering 本轮在两个执行中的迭代合并之前开始，还是之后
- tier: C
- decided_by: human
- reviewed: false
- status: superseded
- why:
- rejected:
- paths: backend/autoapply/api/main.py, backend/autoapply/browser.py, backend/autoapply/config.py, frontend/src/locales/**

### D-20261213-fm-unknown-entries data/ 下来源不明的 8 个目录和文件各自留、删，还是先查清
- tier: C
- decided_by: human
- reviewed: false
- status: open
- why:
- rejected:
- paths: backend/autoapply/**

### D-20261213-fm-split-yes 拆成两轮：先单独交付“版本副本不再无限增长”，其余另开一轮
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why:
- rejected: 不拆，一轮做完
- paths: docs/iterations/2026-12-13-file-management/**, docs/iterations/2026-12-13-release-retention/**

### D-20261213-fm-scope-wide 文件管理系统的范围包括 data/，也包括仓库根目录的开发产物和其他 worktree
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why:
- rejected: 只管程序数据目录 data/
- paths: backend/autoapply/**

### D-20261213-fm-release-keep-three 版本副本留三份
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why:
- rejected:
- paths: backend/autoapply/updates.py, backend/autoapply/launcher.py, scripts/stage_local_release.py

### D-20261213-fm-rollback-depth 留三份时，这三份由哪些版本组成，回退能退到多远
- tier: C
- decided_by: human
- reviewed: false
- status: superseded
- why:
- rejected:
- paths: backend/autoapply/updates.py, backend/autoapply/launcher.py

### D-20261213-fm-user-surface-yes 做界面、接口和空间不足提醒
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why:
- rejected: 只在后台运行，不做界面
- paths: backend/autoapply/api/main.py, frontend/src/**

### D-20261213-fm-ordering-before 本轮在另外两个执行中的迭代合并之前开始
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why:
- rejected: 等两个执行中的迭代合并之后再开始
- paths: backend/autoapply/api/main.py, backend/autoapply/browser.py, backend/autoapply/config.py, frontend/src/locales/**

### D-20261213-fm-delete-graded 删除权限按类别分级：可重建的程序自动删，安全网按份数轮换，被数据库引用的证据和用户资料永不删，仓库根开发产物先问，其他 worktree 只显示不删；程序按已合并的规则清理不算 agent 的破坏性操作，agent 动手删除仍每次问
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: “决策简报和Q3Q8我都看过了，都按你的推荐来做吧”（负责人 2026-12-13 原话）
- rejected: 全部先问（每天要人点掉几个 GB）；只有可重建的自动删（安全网继续只增不减）；按空间压力自动删（无人看着时承担最重的后果）；按“删的是什么”划 agent 与程序的边界；最严的划法
- paths: backend/autoapply/**
- brief: docs/decisions/briefs/D-20261213-fm-delete-authority.md

### D-20261213-fm-env-per-release 各版本不共用依赖环境：每份一个 .venv 加留三份；本地构建另加“uv 缓存与数据同盘、硬链接”，先验证硬链接确实生效，不生效就只按留三份交付
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: “决策简报和Q3Q8我都看过了，都按你的推荐来做吧”（负责人 2026-12-13 原话）
- rejected: 按 uv.lock 寻址的共用环境（已发布的托盘只认副本内的 .venv，旧版本不打补丁；清理出错会同时弄坏运行中的版本和回退目标）；连正式版一起改成硬链接；符号链接
- paths: scripts/stage_local_release.py, backend/autoapply/updates.py
- brief: docs/decisions/briefs/D-20261213-fm-shared-env.md

### D-20261213-fm-run-records-tiered 运行记录分层保留：确认材料永久（数据库 applications.evidence 加 confirmation.png、uploads/、record.json、journal.jsonl），过程文件在申请结束后过期；data/runs 只留被申请记录引用的截图
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: “决策简报和Q3Q8我都看过了，都按你的推荐来做吧”（负责人 2026-12-13 原话）
- rejected: 全部永久保留；结束后压缩归档；只清没人用的
- paths: backend/autoapply/agent/**, backend/autoapply/config.py
- brief: docs/decisions/briefs/D-20261213-fm-run-records.md

### D-20261213-fm-profiles-cache-only 浏览器配置只按白名单清缓存子目录；整目录去留的界面推后；test_plain 和 pdportal_ubc 两个旧目录一次性处理
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: “决策简报和Q3Q8我都看过了，都按你的推荐来做吧”（负责人 2026-12-13 原话）
- rejected: 只报告占用；按闲置天数自动回收无主目录（对不上不等于无主，误删要重新登录）；现在就做逐个决定整目录去留的界面（补测后 23 个目录全部对得上，缓存约占 77%）
- paths: backend/autoapply/browser.py, backend/autoapply/nodriver_backend.py
- brief: docs/decisions/briefs/D-20261213-fm-browser-profiles.md

### D-20261213-fm-rollback-one-step 三份的组成：正在运行的、上一个（供回退）、已准备待切换的；没有待切换的版本时第三个位置留给上上个。保证能回退一步
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: “决策简报和Q3Q8我都看过了，都按你的推荐来做吧”（负责人 2026-12-13 原话）
- rejected: 
- paths: backend/autoapply/updates.py, backend/autoapply/launcher.py

### D-20261213-fm-install-kinds-all 安装形态：版本副本清理适用于托盘管理、手工启动、源码检出，不适用于容器；data/ 其余清理四种都适用；开发产物与 worktree 只在源码检出上处理
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: “决策简报和Q3Q8我都看过了，都按你的推荐来做吧”（负责人 2026-12-13 原话）
- rejected: 只在托盘管理的安装上清理（现状，漏掉了源码检出）
- paths: backend/autoapply/updates.py

### D-20261213-fm-run-records-days 过程文件在申请结束后保留多少天
- tier: C
- decided_by: human
- reviewed: false
- status: open
- why:
- rejected:
- paths: backend/autoapply/agent/**

### D-20261213-fm-agents-wording 是否把“程序按已合并的规则清理不属 D 档，agent 动手删除仍每次问”写进 AGENTS.md 或宪章
- tier: D
- decided_by: human
- reviewed: false
- status: open
- why:
- rejected:
- paths: AGENTS.md, docs/governance/PROJECT_CONTRACT.md

### D-20261213-rr-unusable-not-counted 版本副本清理：没有 frontend/dist/index.html 的目录不占三份的名额，不在用就删；删一份副本时先删这个文件再删目录
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 受保护测试 tests/test_updates.py 的 `test_after_a_switch_the_new_version_says_so_and_keeps_the_one_before` 要求只有三个目录时空目录 `1.0.0` 仍被清掉，而 Contract 范围第 3 条字面上会把它补进三份。把“托盘启动不了的目录”排除在三份之外，两者同时成立，也落实了范围第 6 条：Windows 上删到一半时 index.html 已经先没了，剩下的残骸不会被当成可切换或可回退的版本，下次启动无条件再删。index.html 本身删不掉时整个目录不动。
  后果：删除不再用“出错就忽略”，改为失败记一条 warning 日志。
- rejected: 修改受保护测试（需要负责人同意）；让残骸占名额（会挤掉一份可用的副本，且永远删不掉）；给不可用目录加“刚建的先不删”的宽限期（与上述受保护测试冲突）
- paths: backend/autoapply/updates.py, tests/test_release_retention.py

### D-20261213-rr-in-use-snapshot “在用”的集合在 after_start 开头取，早于结清切换状态
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: after_start 在清理之前会把 `switching_to` 清空，切换失败时还会删掉 `next-release`。清理时再读，这两个来源永远是空的，Contract 范围第 2 条对它们就不成立。先取快照只会多留，不会多删：一次没成功的切换的目标在这次启动不被删，下次启动起按普通副本排队。
- rejected: 清理时再读状态（`switching_to` 形同虚设）
- paths: backend/autoapply/updates.py

### D-20261213-rr-unreadable-marker 托盘标记文件存在但读不出来时，这次启动不清理任何版本副本
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 读不出就不知道它指向哪一份，无法保证“在用的永不删”。记一条 warning，留到下次启动。原来的代码在这种情况下会抛异常，由调用方吞掉，效果相同但不明确。
- rejected: 当作没有这个标记继续清理（可能删掉托盘正要启动的那一份）
- paths: backend/autoapply/updates.py

### D-20261213-rr-stage-dist-first 本地构建脚本先复制 frontend/dist，再复制其余目录
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 按 D-20261213-rr-unusable-not-counted，没有 index.html 的目录会在服务下次启动时被清掉。原来的顺序里，新目录在复制 backend 等几个目录的几秒内没有 index.html，这时服务恰好启动就会删掉正在构建的副本。先放 dist 把这个窗口缩到目录刚建出来的一瞬间。
- rejected: 不调顺序（留着几秒的窗口）；在清理里加宽限期（见上一条）
- paths: scripts/stage_local_release.py

### D-20261213-rr-hardlink-check 硬链接检查的口径：看 site-packages 里前 2000 个文件（不含 .dist-info），九成以上链接数大于 1 算生效；脚本无条件设置 UV_CACHE_DIR 和 UV_LINK_MODE
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 环境自带的少数文件（`_virtualenv.py`、`.dist-info` 里的记录）由 uv 现写，从来不是链接，要求全部都是链接会误报。本机试装两个包时 45 个文件里 43 个是链接。无条件覆盖环境变量，是因为用户原有的 UV_CACHE_DIR 多半在 C 盘，沿用它就回到跨盘全量复制。
- rejected: 要求全部文件都是链接（必然误报）；比较磁盘可用空间（慢，且受其他写入干扰）；尊重已有的 UV_CACHE_DIR
- paths: scripts/stage_local_release.py
