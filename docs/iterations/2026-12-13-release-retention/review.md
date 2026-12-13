---
id: 2026-12-13-release-retention
depth: standard         # quick | standard | deep
round: 1
reviewer: claude-code / claude-fable-5-2（合约审查与代码审查各一个全新上下文的评审者）
---

# 审查结果：版本副本不再无限增长

分两层。合约审查只看 Contract、diff 和项目宪章。代码审查在 diff 里找缺陷。每一条发现都注明文件和行号。

被审查的是分支 `origin/fix/release-retention`（PR 197，四个提交，最新 95cb1d2），基于 `origin/master`（136a3b0）。下面的行号都是分支上文件的行号，不是工作区里同名文件的行号。

## 结论

范围第 1 至 8 条都已实现，四条验收命令在分支代码上实际跑过，全部通过；最终 diff 里的七个文件都在改动清单内，四个原有的受保护测试文件没有被改，非目标没有被碰，项目宪章没有被违反。没有阻断级发现。

但有三件事需要负责人在交付前表态，都属于“重要”：

1. 最后一个提交 95cb1d2 给冻结的范围第 3 条加了一个例外（一小时内写入过的副本不清理），Contract 没有改，也没有看到决定记录（C-1）。
2. 未决问题 Q1 要求“发现不改它就无法保证回退一步时停下来问”。执行者发现了这种情形，写进了 `state.md` 的备注，没有停下来问（C-2）。
3. 这个 PR 里没有任何决定记录：本轮没有 `decisions.md`，`state.md` 说六条 B 档决定记在另一轮的文件里，而那个文件被从 PR 里拿掉了（C-3）。

## 发现

每条发现都要有一个在本项目里真的会发生的失败场景。`C-n` 来自合约审查，`F-n` 来自代码审查。条数不超过配置的上限，按严重程度排序。

### C-1 “一小时内写入过的副本不清理”改了冻结的范围第 3 条，没有申报

- 级别：major（重要）
- 位置：`backend/autoapply/updates.py:454`（`FRESH = 3600`）、`:511-512`；`tests/test_release_retention.py:35`、`:183-196`；提交 95cb1d2
- 与范围第 3 条的关系：第 3 条写的是“在用的不足三份时，按从新到旧补足到三份；其余删除”，唯一的例外是第 2 条（在用的全留）。95cb1d2 加了第二个例外：不在用、也排不进三份的副本，只要目录的修改时间在一小时之内，就留下。所以“最多留三份”不再成立，成立的是“最多留三份，外加在用的，外加一小时内写入过的”。它保护的情形是真实的（在用的已占满三份时，服务在本地构建期间启动，会删掉正在构建的目录，因为脚本装完依赖才写 `next-release`），但这是对冻结范围的改动，按工作流属于 C 档，应当先问、改 Contract 或记决定。
- 失败场景（已用探测用例在分支代码上验证，见“验收证据”）：
  - 三份在用，一小时内又有四份本地构建：启动后剩七份。
  - 没有任何在用的，一小时内六份构建：启动后剩六份。
  - 清理只在启动时做（假设 A4）。如果最后一次启动落在这一小时之内，之后服务连续运行，多出来的副本会一直留到下一次启动，可能是几天或几周。
  - Contract“必须另行人工核验”第二项（构建并切换之后副本数回到三份以内，在用超过三份时除外）在一小时内连续构建过两次以上时会不成立，而负责人照着 Contract 核验时不知道有这个例外。
- 连带的一处：受保护的测试文件 `tests/test_release_retention.py` 在这个提交里改了已有夹具的数据，`_copy()` 里的时间基准从 `1_800_000_000` 改成 `1_700_000_000`（第 35 行）。原因是我推断的：`1_800_000_000` 是 2027 年 1 月，比今天晚，在新规则下所有合成副本都算“一小时内写入过”，原有用例会全部失败。改的是数据不是断言，改法本身说得通，但它是为了让已有的验收用例在新规则下继续通过而改的，Contract 说修改受保护测试要先问。有没有问过，从三样输入里看不出来。
- 建议修法：负责人决定这个例外要不要。要的话，把它写进 Contract 的范围第 3 条和人工核验第二项，并补一条决定记录；不要的话，改成别的办法保护构建中的目录（例如脚本在开始构建时就写一个标记），那需要重新定范围。

### C-2 未决问题 Q1 触发了，没有停下来问

- 级别：major（重要）
- 位置：`docs/iterations/2026-12-13-release-retention/state.md:45`（“Q1、Q3 没有触发”）与 `:49`（备注）；`backend/autoapply/updates.py:500-512`
- 失败场景（已用探测用例验证）：运行的是最新的本地构建，`previous` 登记的是很旧的一份（Contract 背景里记录的正是这种状态），另有一份已准备的更新（`staged`）。这时在用的正好三份，没有空位，刚才还在运行的上一个本地构建不被任何来源指到，于是被删。之后“关于”页的回退只能回到那份很旧的副本，真正的上一个版本已经不在磁盘上。
- 为什么是合约问题：Q1 写明“执行时如果发现不改它就无法满足‘保证能回退一步’，停下来问”。`state.md` 第 49 行说明执行者发现了这种情形，第 45 行却记为没有触发。这等于把 Q1 在“在用的达到三份”这种情形下定成了“不做”，而这个决定应当由负责人做。
- 没有违反的部分：本轮另加的约束“`updates.rollback()` 要找的那个目录不能被清理删掉”是成立的，`previous` 指向的目录始终保留（`updates.py:467`，`tests/test_release_retention.py:101-108`）。
- 建议修法：把这种情形作为问题交给负责人：接受（回退可能回到很旧的一份），还是另开一轮让本地构建的切换也更新 `previous`。答复记成决定。

### C-3 这个 PR 里没有任何决定记录

- 级别：major（重要）
- 位置：`docs/iterations/2026-12-13-release-retention/`（没有 `decisions.md`）；`state.md:21-22`；提交 3778636
- 失败场景：`state.md` 说过程中的六条 B 档决定记在 `docs/iterations/2026-12-13-file-management/decisions.md`，编号以 `D-20261213-rr-` 开头，都还没有经负责人看过；这个文件在第二个提交里被从 PR 拿掉。PR 197 合并之后，代码进了主干，而它依赖的决定还在某个工作区里未提交，以后维护的人在仓库里找不到这些选择的记录。B 档决定按宪章第 5 节要在合并前由负责人过目。
- 我没有读那个文件（它是另一轮的文档，不在给我的输入里），所以不知道那六条是哪六条，也不能确认 95cb1d2 的决定是否在其中。`state.md` 第 20 行提到这次修复时没有提到新增决定记录。下面“未登记的决策”一节列的是 diff 里看得出来的全部选择，请拿它和那六条逐条对一遍。
- 建议修法：让本轮的决定记录随本轮交付（本轮目录下的 `decisions.md` 在改动清单内），并在合并前由负责人过目。

### C-4 没有 `index.html` 的目录一律立刻删除，不受三份和一小时的限制

- 级别：minor（建议）
- 位置：`backend/autoapply/updates.py:502-505`、`:512`；`scripts/stage_local_release.py:50-52`；`tests/test_release_retention.py:172-180`
- 失败场景（已用探测用例验证）：范围第 6 条只要求“删到一半的目录不能被当成可切换或可回退的版本”。实现多做了一步：`data/releases` 下任何不在用、且没有 `frontend/dist/index.html` 的目录，都不计数、立刻删除，而且不受 `FRESH` 保护。本地构建脚本为此调了复制顺序（先复制 `frontend/dist`），但 `copytree` 在复制 `index.html` 之前要先复制 `assets` 目录，这几秒里目录已存在而 `index.html` 还没有；服务恰好在这时启动，就会把正在构建的目录删掉，脚本随后报错或留下残缺的副本。窗口只有几秒，后果是重新构建一次。
- 这里有两个未申报的选择：扩大了删除范围；改了构建脚本的复制顺序（范围第 7 条只说硬链接）。
- 建议修法：记成决定；要消除窗口的话，脚本先在别处组装好再改名进 `data/releases`，或让 `FRESH` 也覆盖这一类目录。

### C-5 AC-1 的“不覆盖什么”与测试的实际行为不符

- 级别：minor（建议）
- 位置：`tests/test_release_retention.py:130-139`；Contract AC-1 的“不覆盖什么”一行
- 失败场景：Contract 写的是“目录联接的用例在没有权限创建联接的机器上会被跳过”。实际情况相反：目录联接在 Windows 上不需要特权，用例里无条件创建，不会跳过；需要特权的是符号链接，它被 `try/except OSError: pass` 吞掉，用例照样显示通过。我在本机验证过，创建符号链接报 `WinError 1314`，所以本机这次通过的 AC-1 没有检验“跳过符号链接”这一半。在非 Windows 的机器上则反过来，联接那一半不跑。如果 `updates.py:498` 的 `d.is_symlink()` 被删掉，本机的 AC-1 仍然通过。
- 建议修法：改测试属于受保护范围，要先问。最小的做法是在报告里如实写明这一点，并确认 CI 里至少有一个环境能创建符号链接。

### C-6 分支历史里动过改动清单之外的文件

- 级别：minor（建议）
- 位置：提交 6221bae 新增、提交 3778636 删除 `docs/iterations/2026-12-13-file-management/decisions.md`（295 行）
- 失败场景：最终 diff 里没有这个文件，所以第 5 项检查通过。但 `delivery.merge` 是 `manual`，如果不用压缩合并，主干历史里会留下另一轮迭代的决定记录被加入又删除的两个提交，其中含五条缺负责人 `why` 的 C 档决定（`state.md:22` 自己说的）。
- 建议修法：合并时压缩成一个提交。

### C-7 随 PR 提交的 `state.md` 和 `brief.md` 与现状不一致

- 级别：minor（建议）
- 位置：`state.md:20`、`:29-32`、`:38`；`brief.md:71-75`
- 失败场景：`state.md` 是下一个会话唯一的依据。它记着 AC-1“21 passed”（现在是 22）、AC-3“未通过”和“全量没有重跑”。`brief.md` 的 TBD-2 至 TBD-5 仍写着 `open`，而 Contract 已经依赖对应的已生效决定。接手的人会照着过期的状态去重做已经做过的事。
- 建议修法：评审之后重写 `state.md`；`brief.md` 是否更新由负责人定。

以下 F-1 至 F-6 来自代码审查这一层（另一个全新上下文的评审者，深度 standard，只看 `backend/autoapply/updates.py`、`scripts/stage_local_release.py`、`tests/test_release_retention.py`）。

### F-1 `uv sync` 失败留下的目录被算作可用副本，挤掉上一个能用的构建

- 级别：major
- 位置：`backend/autoapply/updates.py:457-459`（`_usable`）、`:502-503`；`scripts/stage_local_release.py:52-61`
- 失败场景：脚本先把 `frontend/dist` 复制进 `data/releases/<名字>/`，再 `uv sync`（`check=True`）。`uv sync` 失败时脚本直接退出，留下一个有 `index.html`、没有 `.venv` 的目录。这次改动把缓存换成新的空目录 `data/uv-cache`（第 59 行），改动后的第一次构建要把全部依赖重新下载，断网或网络慢时失败的可能性比以前大。之后任何一次服务启动：在用的是“正在运行的”和过时的 `previous` 两份，只剩一个名额；失败目录的修改时间最新，占掉这个名额；上一个能启动的本地构建超过一小时，被删除。Contract A2 说“真正的上一个本地构建靠从新到旧保住”，这里正好失效。留下的失败目录托盘启动不了（`launcher._runtime` 要 `.venv/Scripts/python.exe`），同名重跑脚本又报 “release directory already exists”。
  在分支代码的临时目录里复现：四份（运行中、过时的 previous、上一个好的、失败的），`after_start()` 之后剩下 `stale-previous`、`failed-sync`、`running`，上一个好的被删。
- 建议修法：让脚本在失败时删掉自己建的目录（复制和 `uv sync` 包一层 `try`，出错时 `shutil.rmtree(release, ignore_errors=True)` 后原样抛出）。或者让 `_usable()` 同时要求解释器存在；但那样构建中的目录在 `.venv` 建好之前属于 `broken`，必须同时做 F-2 的修改。

### F-2 没有 `index.html` 的目录不受“一小时内不清理”保护

- 级别：minor
- 位置：`backend/autoapply/updates.py:512`（`for d in broken + [... if at < recent]`）
- 失败场景：`broken` 里的目录立即删除，不看修改时间。会落进这一类的正在写入的目录有三种：(a) `prepare()` 正在解包的 `data/releases/<版本>`（`_unpack` 按压缩包顺序写，`staged` 到最后才登记），此时另一个进程做启动清理，比如托盘滚动重启后新主进程的 `after_start()`；(b) 其他分支或 worktree 里旧版的 `stage_local_release.py`，它最后才复制 `frontend/dist`；(c) 新版脚本 `copytree` 建好目录到 `index.html` 落盘之间。窗口都只有几秒到几十秒，结果是那次构建或更新报错失败（不是静默损坏）。旧代码对 (a) 也会删，所以不是退步，但 FRESH 这条规则在这里有个洞。
  在分支代码上确认：一个刚刚写入、没有 `index.html` 的目录，`after_start()` 后被删。
- 建议修法：`broken` 也记录修改时间，套用同一个 `at < recent` 条件。上一次删到一半的目录晚一小时再清，没有害处。

### F-3 “最近一小时写入过”看的是顶层目录的修改时间，它在 `.venv` 建出后就不再变

- 级别：minor
- 位置：`backend/autoapply/updates.py:503`、`:511-512`；`tests/test_release_retention.py:707-720`
- 失败场景：在本机 NTFS 上实测：往子目录里写文件、在子目录里建目录，都不更新上层目录的 mtime；只有新增或删除直接子项才更新。脚本里最后一个顶层写入是 `uv sync` 创建 `.venv`，所以“一小时”实际是从 `.venv` 创建起算，不是从最后一次写入起算。`uv sync` 超过一小时（空缓存、约 1.3 GB、网络慢），同时在用的已有三份，这期间服务启动，就会删掉正在安装的目录。`prepare()` 同理：`uv sync` 上限 1800 秒，加 `playwright install` 上限 1800 秒，`staged` 最后才写。三个条件同时成立的概率低。
  测试用 `os.utime(building, None)` 模拟“正在构建”，与实现共用同一个假设，测不出这一点。
- 建议修法：要彻底就不靠时间：脚本开始时写一个“构建中”标记（例如 `data/run/staging`，内容是目录名），结束或失败时删掉，`_in_use()` 读它，FRESH 可以去掉。不想加标记就保留现状，把注释和 docstring 里的 “last written to” 改成实际含义（顶层目录最后一次增删子项）。

### F-4 清理在服务开始应答之前同步执行，计入托盘 180 秒的启动期限

- 级别：minor
- 位置：`backend/autoapply/updates.py:447-450`；调用链 `api/main.py:274`（`lifespan` 在 `yield` 之前）→ `_start_up()` → `after_start()`；`launcher.py:34`（`START_DEADLINE = 180`）、`:490-494`、`:679-682`
- 失败场景：冷启动和非滚动重启时，`_sweep` 的 `rmtree` 跑完之前 `/api/health` 不应答。每份副本的环境有上万个文件（开发检出的 `.venv` 是 15181 项，正式副本更大），Windows 上逐个删除每份要几秒到几十秒。一次启动要删的份数多时（积压很多副本后第一次带这段代码启动，或者几次没删干净的累积），加上新版本首次启动编译字节码的时间，可能超过 180 秒。托盘随即判定新版本“没有起来”，停掉它并回到旧版本，`after_start()` 记 `did-not-start`。稳定状态下每次启动只删一份，不会触发。删除耗时没有在真实副本上测过，这是估计。
- 建议修法：`after_start()` 里把 `_sweep(used)` 放进一个 daemon 线程（`used` 已在前面取好）。滚动重启那条路径本来就是后台跑启动工作的。

### F-5 与运行版本号同名的目录永远算在用

- 级别：minor
- 位置：`backend/autoapply/updates.py:467`（`version()` 进入保留集）
- 失败场景：正式版从 `data/releases/<版本号>` 运行时，`running()` 已经覆盖它。`version()` 额外起作用的情形只有：运行的是本地构建或安装目录本身，而 `data/releases/2.2.0` 这样的目录恰好存在（以前的更新留下的）。它没被任何东西指向，却占一个名额。加上过时的 `previous`，在用的就满三份，上一个本地构建每次启动都被删。旧代码也保留它，Contract 也写了要算，所以只是提醒；如果真实数据目录里没有版本号命名的目录，不会发生。
- 建议修法：从 `_in_use()` 里去掉 `version()`，只留 `running()`。这改的是 Contract 里写明的在用来源，需要负责人同意。

### F-6 不必要的防御

- 级别：minor
- 位置：`backend/autoapply/updates.py:498`、`:447-450`
- 失败场景：没有失败情形，是多余的代码。
  - `_name_ok(d.name)`：`iterdir()` 返回的名字不可能是空、`.`、`..` 或带分隔符，这个分支走不到。（Contract 范围第 5 条点名要它，删之前先确认。）
  - `d.resolve() != home / d.name`：前面已排除符号链接和目录联接，一个真实的直接子目录解析后必然等于 `home / d.name`。
  - `after_start()` 里包住 `_sweep` 的 `try/except Exception`：`api/main.py:217-222` 已经用同样的方式包住整个 `after_start()`，`_sweep` 又是最后一步，内层不改变任何结果。`_sweep` 里逐个目录的 `except OSError` 是需要的，保留。
- 建议修法：删掉上面三处。

下面这个代码块是给脚本读的。发现处理之后更新最后一列：`open`、`fixed`、`declined: <理由>`、`deferred: <在哪里跟踪>`，建议级且不打算处理的写 `listed`。阻断级还是 `open` 的话，不能进入交付。

```wf-findings
# id | severity | location | disposition
C-1 | major | backend/autoapply/updates.py:454 | declined: 负责人认可这条例外（D-20261213-rr-grace-accepted）
C-2 | major | docs/iterations/2026-12-13-release-retention/state.md:45 | deferred: 2026-12-13-file-management（D-20261213-rr-q1-deferred）
C-3 | major | docs/iterations/2026-12-13-release-retention/state.md:21 | fixed
C-4 | minor | backend/autoapply/updates.py:502 | fixed
C-5 | minor | tests/test_release_retention.py:130 | listed
C-6 | minor | docs/iterations/2026-12-13-file-management/decisions.md | listed
C-7 | minor | docs/iterations/2026-12-13-release-retention/state.md:29 | listed
F-1 | major | backend/autoapply/updates.py:457 ; scripts/stage_local_release.py:52 | fixed
F-2 | minor | backend/autoapply/updates.py:512 | fixed
F-3 | minor | backend/autoapply/updates.py:503 ; tests/test_release_retention.py:707 | listed
F-4 | minor | backend/autoapply/updates.py:447 | listed
F-5 | minor | backend/autoapply/updates.py:467 | listed
F-6 | minor | backend/autoapply/updates.py:498 | listed
```

## 合约审查

### 1. 项目宪章

没有发现违反。逐条看过的内容：

- 数据库只加表加列：diff 没有碰 `models.py`、`db.py`，没有新的设置项；`_in_use()` 只读已有的 `update.state`（`updates.py:466-467`）。
- 测试不调用真实 AI、不打开真实网站：新测试只用 pytest 临时目录；导入构建脚本的那条用例只调用 `hardlinked()`，不触发 `npm` 或 `uv`（`tests/test_release_retention.py:209-224`）。
- 没有遥测：服务端没有新增网络访问。构建脚本的 `uv sync` 原来就有。
- change fragment：有，`changes/fragments/2026-12-13-release-copies-keep-three-5cdf.md`，类型 `fixed`、范围 `updates`，与假设 A6 一致。
- `CHANGELOG.md`、`backend/autoapply/releases.json`：不在 diff 里。
- 密钥和个人数据：diff 里没有。测试里的目录名都是合成的。
- 没有 tag、发版动作，没有动 C 档路径。

Contract 自己的条款：

- 范围 1：已实现，不再匹配目录名的形式（`updates.py:495-505`）。
- 范围 2：已实现，八个来源都在（`updates.py:467-475`），在用的不删（`:500-501`）。
- 范围 3：已实现，但被 95cb1d2 加了例外，见 C-1。
- 范围 4：已实现（`updates.py:486`）。
- 范围 5：已实现（`updates.py:498`）。实现比 Contract 多一项检查：解析后的路径必须仍是 `data/releases` 的直接子目录。
- 范围 6：已实现（`updates.py:447-450`、`:513-519`），做法是先删 `index.html` 再删目录。多做的部分见 C-4。
- 范围 7：已实现（`scripts/stage_local_release.py:59-67`），没有生效时只打印警告。
- 范围 8：已实现，`validate` 通过。
- 非目标：`launcher.py`、`updates.prepare()`、界面、接口、数据库、`data/` 下其他目录都没有碰。新增的 `data/uv-cache` 是假设 A3 允许的。我核对过 `backup.py` 按固定清单取目录，不会把 `uv-cache` 带进备份。
- 假设 A1 至 A7：都照做了。A1 用目录的修改时间（`updates.py:503`），同时间时按名字排；A4 只在 `after_start()` 清理，脚本自己不删东西。A8 是给负责人确认的，不涉及代码。
- 未决问题：Q1 见 C-2。Q2 没有被擅自定，代码按“只提示”保留，`state.md` 写明待负责人定；但它的本机验证是用两个小包试装的，不是一次真实构建。Q3 按 Contract 只记日志（`updates.py:508-509`，级别是 info，服务端日志配置为 INFO）。
- 受保护的测试：`tests/test_updates.py`、`tests/test_about_updates.py`、`tests/test_no_downgrade.py`、`tests/test_launcher.py` 相对 `origin/master` 没有差异（已验证）。`tests/test_release_retention.py` 是本轮新写的，后来在 95cb1d2 里又改过，见 C-1。

### 2. 未登记的决策

diff 里能看出来、但在给我的三样输入里找不到记录的选择。本轮没有 `decisions.md`，所以下面每一条在这个 PR 里都没有记录（C-3）。

- 一小时内写入过的副本不清理，数值 3600 秒写在代码里（`updates.py:454`、`:511-512`）。改了冻结范围，见 C-1。
- 没有 `index.html` 的目录不计数、立刻删除，不受 `FRESH` 保护（`updates.py:502-505`、`:512`）。见 C-4。
- 构建脚本改了复制顺序，先放 `frontend/dist`（`stage_local_release.py:50-52`）。见 C-4。
- 任何一个标记文件读不出来时，这次启动什么都不删（`updates.py:473-474`、`:488-490`）。
- “在用”的集合在 `after_start()` 开头、切换结果落定之前取（`updates.py:424`）。后果是一次失败的切换所指的副本在这次启动里不会被删。
- 在用的副本即使没有 `index.html` 也保留并计数（`updates.py:500-501`，测试第 172-180 行）。
- 清理过程中任何未预料的异常都被吞掉，只记日志（`updates.py:447-450`）。与范围第 6 条的方向一致，但范围比“文件被占用”宽。
- 硬链接检查的口径：只看前 2000 个文件，不算 `.dist-info` 里的文件，九成以上是链接才算生效（`stage_local_release.py:11-24`、`:63`）。
- 构建脚本无条件覆盖 `UV_CACHE_DIR`，即使用户原有的缓存已经和数据目录在同一个盘上（`stage_local_release.py:59`）。后果是第一次构建要重新下载全部依赖。
- Q1 在“在用的达到三份”时按“不做”处理。见 C-2。
- 修改时间相同时按目录名倒序决定去留（`updates.py:503`、`:510`）。

### 3. 过期的文档

- 没有接口或数据模型的变化。`docs/component-guidelines.md:705` 提到 `data/releases`，说的是“关于”页的字段，这些字段没有变。
- 我搜过 `README.md`、`CONTRIBUTING.md` 和 `docs/*.md`，没有描述“保留几份旧版本”或构建脚本用法的段落，所以没有需要跟着改的项目文档。
- `data/uv-cache` 是 `data/` 下的新目录，只在 fragment 里提到。
- 本轮自己的 `state.md` 和 `brief.md` 过期，见 C-7。

### 4. 验收证据

实际运行：`node scripts/workflow/verify.mjs --iteration 2026-12-13-release-retention`，在提交 95cb1d2 的一个干净的临时 worktree 里跑，环境由 `uv sync --locked` 新建（Python 3.14.2，Windows 11）。结束后核对过 worktree 仍在 95cb1d2、没有改动，环境完整。

| 检查 | 结果 | 秒 | 末行 |
|---|---|---|---|
| AC-1 | 通过 | 21.6 | `22 passed in 16.25s` |
| AC-2 | 通过 | 26.8 | `34 passed in 21.76s` |
| AC-3 | 通过 | 775.1 | `1284 passed, 118 skipped, 471 warnings in 761.49s (0:12:41)` |
| AC-4 | 通过 | 1.6 | `ok: 191 fragments (4 pending), 11 releases; 0 error(s), 0 warning(s)` |

需要知道的几点：

- 这是第二次运行。第一次运行作废，没有采用：运行期间这个临时 worktree 的环境被另一个评审进程误删，那次的 AC-3、AC-4 失败是环境被删造成的，不说明代码有问题。我停掉了那次运行，重建环境后整套重跑。
- AC-3 用了 775 秒，`verify.mjs` 每条的上限是 900 秒。执行者那次超时了。这条检查在本机离上限很近，机器忙的时候会再次超时。
- AC-3 跳过了 118 项，执行者的记录是 3 项。我没有查跳过的原因，推断与新建的环境没有装全部可选依赖有关（`uv run pytest` 默认不带 `--all-extras`）。AC-1 和 AC-2 的 56 项里没有跳过的。所以这次 AC-3 证明的范围比执行者那次窄。
- 执行者记录的那一条失败用例（`tests/test_browser_contract.py` 的 nodriver 参数）这次没有失败；它这次是通过还是在跳过的 118 项里，我没有核对。
- 本机不能创建符号链接，AC-1 里符号链接那一半没有被检验，见 C-5。

另外跑了四条我自己写的探测用例（临时放进 worktree，用完删除，不在 PR 里），都在分支代码上得到了预期的结果：三份在用时上一个本地构建被删（C-2）；三份在用加四份一小时内的构建，剩七份（C-1）；没有在用的、六份一小时内的构建，剩六份（C-1）；正在构建、还没有 `index.html` 的目录被删（C-4）。

AC-5 没有自动检查，Contract 自己写明了。我没有运行构建脚本。

### 5. 改动清单之外的修改

- 最终 diff 的七个文件全部在 `touch` 之内：`backend/autoapply/updates.py`、`scripts/stage_local_release.py`、`tests/test_release_retention.py`、一个 fragment、本轮目录下的 `brief.md`、`contract.md`、`state.md`。
- 分支历史里有一个清单之外的文件被加入又删除，见 C-6。

### 6. 检查漏掉了什么

- AC-1 的“不覆盖什么”有一处写反了，见 C-5。
- AC-1 的全部原有用例把目录时间设在 2023 年，所以都不经过 `FRESH` 这条分支。新规则只有一条用例，而且它造的“正在构建”的目录带着 `index.html`。构建刚开始、还没有 `index.html` 的阶段没有用例，而这个阶段恰好不受保护（C-4）。
- 假设 A1 用目录的修改时间。测试用 `os.utime` 直接设定时间，没有检验真实的更新和构建过程留下的目录时间是否反映“新旧”。在 NTFS 上，目录的修改时间只在它的直接子项增删时变化，所以大体等于构建时间；但任何往旧副本顶层写东西的操作都会让它变“新”。这是推断，没有验证。
- 安装形态的用例直接替换了 `kind()`，没有检验 `kind()` 本身的判断。`kind()` 没有改，这一点可以接受。
- “删不掉”的用例让 `rmtree` 在删任何东西之前就抛异常。真实情形是删掉一部分之后才失败，这时目录的修改时间会变成当前时间。我读代码认为不受影响（残缺的目录走不受 `FRESH` 限制的那条路），但没有用例。Contract 的“不覆盖什么”提到了这是模拟的异常，这一行是诚实的。
- 副本内部的符号链接和联接（例如环境里的链接）没有用例。我推断是安全的，因为 `shutil.rmtree` 不跟进链接，但没有验证。
- AC-2 的“不覆盖什么”诚实。它不覆盖“新版本启动不了时旧版本继续运行”与清理之间的关系；这一条约束我是读 `launcher.py` 判断的：托盘要回退到的副本由 `active-release` 指着，而 `active-release` 在在用集合里。没有测试，也没有真实重启过。
- AC-3 的“不覆盖什么”诚实，另见上一节关于 118 项跳过的说明。
- AC-4 的“不覆盖什么”诚实。fragment 的摘要仍写“最多保留三份”，正文提到了一小时的例外；文字是否准确要人读。
- 范围第 7 条除了 `hardlinked()` 的计数之外没有任何自动检查，Contract 的 AC-5 已写明。

## 负责人必读

值得亲自读的文件和行号范围，每条用一句话说明原因。

- `backend/autoapply/updates.py:478-519`：`_sweep()` 的全部内容，决定哪些目录被删，是本轮唯一会删用户磁盘上东西的代码。
- `backend/autoapply/updates.py:453-454`、`:511-512`：一小时的例外，它改了你定的“留三份”（C-1）。
- `backend/autoapply/updates.py:462-475`：“在用”的来源清单，漏一项就会删掉正在用的副本。
- `docs/iterations/2026-12-13-release-retention/state.md:45-49`：执行者对 Q1 的处理，以及它自己承认的后果（C-2）。
- `scripts/stage_local_release.py:50-67`：复制顺序的改动和硬链接检查的口径，这部分没有任何自动检查。
- `tests/test_release_retention.py:35`、`:183-196`：受保护的测试文件在最后一个提交里被改的两处。
- `changes/fragments/2026-12-13-release-copies-keep-three-5cdf.md`：用户会读到的说明，核对它与你认可的规则是否一致。
- `state.md` 提到的六条 `D-20261213-rr-` 决定（在 `docs/iterations/2026-12-13-file-management/decisions.md`，不在这个 PR 里）：合并前要过目，并与上面“未登记的决策”一节对一遍。

## 没有检查的部分

这次审查没有看的内容。

- 代码审查这一层没有做，留给另一位评审者。
- 没有读 `docs/iterations/2026-12-13-file-management/` 下的任何文件，包括那六条决定和 Contract 依赖的七条决策。所以不能确认哪些选择已经有记录，也不能确认实现是否符合那些决策的原文。
- 没有运行 `scripts/stage_local_release.py`，没有做真实的本地构建，没有验证硬链接在真实环境里是否生效。
- 没有碰真实的数据目录，没有做真实的托盘重启、切换和回退。Contract“必须另行人工核验”的四项都没有做。
- 没有查 AC-3 里 118 项跳过的原因。
- 没有看 PR 197 上的 CI 结果和评审意见，包括 `state.md` 提到的那条 Codex 意见的原文。
- 没有核实 Contract 的 `status: confirmed` 是不是负责人本人确认的，也没有核实修改受保护测试之前有没有问过负责人。
- 没有核实执行者做 Q2 验证时用的 `data/tmp` 是否属于“真实的 `data/` 目录”。
- 没有在非 Windows 的系统上跑任何检查。

## 代码审查的补充

### 看过、没有问题的地方

- 保留集与 `launcher.py` 对照：托盘只会启动 `next-release` 指向的目录或 `self.release`（来自 `active-release`，否则是安装目录）。切换失败回退时用的也是 `self.release`。这些都在保留集里。`switch()` 写的 `previous` 是当时运行的目录，回退目标受保护。滚动重启时 bridge 是 joining 进程，不跑 `after_start()`。
- 快照时机：`used` 在结算之前取，失败切换的目标这次启动不删（`switching_to` 用例覆盖）。
- 符号链接与目录联接：跳过，不跟进。测试里如果去掉这些检查，会先删掉外部目录的 `index.html`，断言能抓到。`data/releases` 自身是联接时两边都解析过，行为一致。`Path.is_junction` 需要 Python 3.12，`pyproject.toml` 要求 `>=3.12`。
- 硬链接与文件占用：在本机实测，一个 DLL 被进程加载时，删除指向同一文件的另一个硬链接成功。所以运行中的副本不会因为共享缓存文件而让旧副本删不掉。
- 删到一半的目录：先删 `index.html`，之后归入 `broken`，不再算可用，`switch()` 拒绝它（测试覆盖）。
- 排序：`(mtime, name)` 元组，时间相同时结果确定。mtime 在未来的目录（时钟回拨）会一直排最前且不被删，属极端情形，没有列为发现。
- `stage_local_release.py`：`UV_CACHE_DIR`、`UV_LINK_MODE` 经 `env=` 传给 `uv sync`。抽样排除了 `.dist-info`，剩下不是链接的只有环境自带的少数文件，90% 的门槛不会误报（除非用户自己设了 `UV_COMPILE_BYTECODE`）。检查结果只打印，不影响退出码。
- 测试：22 项在分支代码上通过（临时 worktree，`95cb1d2`）。断言落在真实目录的去留上，不是断言 mock；`rmtree` 的替身只用来制造一次 `PermissionError`。

### 代码审查没有检查的部分

- 真实的托盘重启、真实安装、真实数据目录；`uv sync` 的实际硬链接效果；真实副本的删除耗时（F-4 是估计）。
- Linux 和 macOS 上的行为。
- `docs/`、`changes/` 下的文件（按要求跳过）；全量测试；`tests/test_updates.py` 等受保护的旧测试没有重跑。
- `material_migration.can_activate`、`onboarding_runtime` 只读到判断保留集所需的程度。
- `data/uv-cache` 长期增长（Contract A3 划在本轮之外）。

## 汇总时补记（主会话，2026-12-13）

- **CI**：PR 197 在提交 95cb1d2 上的检查全部成功，包括 `Tests (Windows)`。合约审查的评审者另在该提交的临时 worktree 里跑过 `verify.mjs`，AC-1 至 AC-4 通过（AC-3 为 `1284 passed, 118 skipped`，跳过项比执行者那次多，原因未查）。
- **C-3 的补充事实**：合约审查没有读另一轮的文件。执行期的六条 B 档决定确实记在 `docs/iterations/2026-12-13-file-management/decisions.md`（`D-20261213-rr-*`），对应它清单里的第 1、2、3、4、5、8、9 项；该文件只在工作区，不在 PR 里。清单里的第 6、7、10、11 项此前没有记录，已在同一文件追加四条，标 `found_by: review`。
- **C-4 与 F-2 是同一个问题**，C-1 与 F-3 相关（都关于“一小时”这条规则）。
- **评审过程中的事故**：两个评审者把临时 worktree 建在了同一路径，后到的一个误删了先到者的依赖环境。先到者作废了那次运行，重建环境后整套重跑；上面引用的验收结果来自重跑。仓库、工作区和真实数据目录没有受影响。
- 三条 major（C-1、C-2、F-1）和 C-3 仍是 `open`，等负责人表态和执行者修复；没有 blocker。

## 负责人的处置（2026-12-13）

负责人对四条 major 的答复是“按建议处理”。据此：

- C-1：认可“一小时内写入过的不清理”这条例外，并要求把它同样用到没有 `index.html` 的目录上。C-4 和 F-2 因此从“只列出”改为要修。
- C-2：本轮不改启动器，推到 `2026-12-13-file-management`。
- C-3：本轮建自己的 `decisions.md` 并随 PR 提交。文件已建好，等执行者提交后改为 `fixed`。
- F-1：要修，构建脚本失败时删掉自己建的目录。

决定记在本轮的 `decisions.md`：`D-20261213-rr-grace-accepted`、`D-20261213-rr-q1-deferred`、`D-20261213-rr-own-decision-log`。
