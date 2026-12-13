# 决策记录：版本副本不再无限增长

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

### D-20261213-rr-fresh-copy-grace 版本副本清理：目录在最近一小时内被写入过的可用副本不删，不论名额是否已满
- tier: B
- decided_by: agent
- reviewed: true
- status: active
- why: PR 197 的评审指出：本地构建脚本直接在 `data/releases/<名字>` 里复制文件、装依赖，装完才写 `next-release`，构建中的目录不在“在用”之列。在用的副本占满三份时，服务恰好在构建期间启动，就会删掉它，构建随之失败。按目录修改时间留一小时，不需要脚本和服务之间另加约定，构建中途崩掉的目录一小时后照常清理。
  后果：刚构建完的副本在一小时内可能让总数暂时超过三份（与 Contract A4 同一类）。只对有 index.html 的目录生效，残骸仍然立即清理（见 D-20261213-rr-unusable-not-counted）。
- rejected: 脚本写一个“构建中”的标记文件（构建崩掉后标记残留，要另做过期处理）；在别处构建完再移入（.venv 里有绝对路径，移动后不可用）
- paths: backend/autoapply/updates.py, tests/test_release_retention.py

### D-20261213-rr-in-use-kept-without-ui 在用的副本即使没有 frontend/dist/index.html 也保留，并计入三份
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- found_by: review
- why: Contract 范围第 2 条写的是“在用的副本永不删除”，没有附带“而且能启动”这个条件，所以先判是否在用，再看有没有 index.html。计入三份，是因为它确实占着一个被指向的位置：不计入的话，一份在用的残缺副本会让磁盘上多出第四份。执行时把它当成范围第 2 条的直接结果，没有另记。
- rejected: 在用但不可用的也删（违反范围第 2 条；正在运行的副本不该由自己删）；保留但不计数（总数会多一份）
- paths: backend/autoapply/updates.py

### D-20261213-rr-sweep-errors-logged 清理中任何未预料的异常都吞掉，只记日志，不影响启动
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- found_by: review
- why: 范围第 6 条的意图是清理不能影响启动。逐个目录的 `except OSError` 管“删不掉”；外面这一层管没料到的错误（例如读状态时数据库出错），让 `after_start()` 前面已经做完的切换结算不因为清理而对调用方表现为失败。评审指出 `api/main.py` 已经把整个 `after_start()` 包了一层，所以这一层在现有调用方下不改变结果（F-6）；保留它的理由只剩下“`after_start()` 自己不依赖调用方的包裹”，是否删掉由负责人定。执行时没有记录。
- rejected: 不包这一层，交给调用方（现有调用方下结果相同）
- paths: backend/autoapply/updates.py

### D-20261213-rr-tie-break-by-name 两份副本修改时间相同时，按目录名倒序决定去留
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- found_by: review
- why: 排序用的是（修改时间，目录名）元组，时间相同时按名字比较是它自然的结果；目的只是让结果确定，同样的目录每次启动留下同样的三份。日期命名的目录名字大的也更新，方向一致。执行时判断为 A 档，没有记录。
- rejected: 时间相同时按文件系统给出的顺序（每次可能不同）
- paths: backend/autoapply/updates.py

### D-20261213-rr-q1-not-raised 在用的副本达到三份、上一个本地构建因此被删时，按“不改启动器”处理，没有就 Contract 的未决问题 Q1 停下来问
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- found_by: review
- why: 执行时的判断是：本轮另加的约束“`updates.rollback()` 要找的目录不能被删”始终成立（`previous` 一直在保留集里），Contract 的 A2 也已经写明 `previous` 可能很旧、上一个本地构建靠“从新到旧”保住，所以把“在用的占满三份时上一个本地构建被删”当成 A2 已知后果的一部分，只写进了 `state.md` 的备注和 PR 描述，没有当成 Q1 触发。这个判断不对：Q1 的原话是“发现不改它就无法满足‘保证能回退一步’时停下来问”，这种情形正是它说的，应当停下来问。负责人事后已定为本轮不处理（D-20261213-rr-q1-deferred）。
- rejected: 停下来问负责人（应当这样做）
- paths: backend/autoapply/updates.py, backend/autoapply/launcher.py

### D-20261213-rr-grace-accepted 认可“最近一小时内写入过的副本不清理”作为对 Contract 范围第 3 条“最多留三份”的例外，并把它同样用到没有 frontend/dist/index.html 的目录上
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: “按建议处理”（负责人 2026-12-13 原话，针对评审的四条 major）
- rejected: 改用“构建中”标记来守住严格的三份（构建崩掉后标记会残留）；撤掉这条规则（构建到一半的目录会被清理删掉）
- paths: backend/autoapply/updates.py, tests/test_release_retention.py

### D-20261213-rr-q1-deferred Contract 的未决问题 Q1：本轮不改启动器，让本地构建的切换更新 previous 这件事推到 2026-12-13-file-management 那一轮；在此之前，本地构建场景下“回退一步”不作保证
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: “按建议处理”（负责人 2026-12-13 原话，针对评审的四条 major）
- rejected: 本轮就改 launcher.py（在改动清单之外）
- paths: backend/autoapply/launcher.py, backend/autoapply/updates.py

### D-20261213-rr-own-decision-log 本轮的决定记在本文件并随 PR 提交；执行期原先记在 2026-12-13-file-management/decisions.md 的十条已移到这里
- tier: C
- decided_by: human
- reviewed: true
- status: active
- why: “按建议处理”（负责人 2026-12-13 原话，针对评审的四条 major）
- rejected: 继续记在另一轮的文件里（那个文件不在 PR 里，评审看不到）
- paths: docs/iterations/2026-12-13-release-retention/decisions.md

### D-20261213-rr-empty-folder-not-graced “最近一小时内写入过的不清理”用到没有 index.html 的目录时，空目录除外：空目录仍然立即删除
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: D-20261213-rr-grace-accepted 要求把一小时的例外扩到没有 index.html 的目录。照字面做，受保护测试 tests/test_updates.py 的 `test_after_a_switch_the_new_version_says_so_and_keeps_the_one_before` 会失败：它刚建一个空目录 `1.0.0`，要求启动后立刻被清掉，而这个测试文件不许改。空目录里没有正在构建的东西可丢，把它排除在例外之外，两边都成立。
  后果：构建或解包刚建出目录、还没写进第一个文件的那一瞬间仍不受保护，窗口比原来的几秒更短。上一次删到一半的残骸，如果顶层有子项被删过，要等一小时后的某次启动才清掉。
  这一条收窄了负责人认可的规则，请负责人过目；不接受的话需要负责人同意改那个受保护测试。
- rejected: 修改受保护测试（不许动）；不把例外扩到这类目录（违背 D-20261213-rr-grace-accepted）
- paths: backend/autoapply/updates.py, tests/test_release_retention.py

### D-20261213-rr-failed-build-removed 本地构建脚本在复制或装依赖失败（含被中断）时删掉它自己建的版本目录，再原样抛出错误
- tier: B
- decided_by: agent
- reviewed: false
- status: active
- why: 评审 F-1，负责人已定要修。失败留下的目录有 index.html、没有 `.venv`，会被清理当成可用副本，占掉名额、挤掉上一个能启动的本地构建，同名也无法重新构建。捕获的是 `BaseException`：按 Ctrl-C 中断 `uv sync` 留下的目录是同一种状态。删除用“出错就忽略”，因为这时要报告的是原来的错误；删不干净的残留由服务端的清理处理。`data/tmp/release-ui-<名字>` 和 `data/uv-cache` 不删，与原来一致。
- rejected: 让 `_usable()` 同时要求解释器存在（改的是切换和回退共用的判断，范围更大）；只捕获 `Exception`（中断时仍留下坏目录）
- paths: scripts/stage_local_release.py, tests/test_release_retention.py
