---
id: 2026-12-13-release-retention
status: confirmed       # draft | confirmed。改为 confirmed 属于 D 档操作，agent 必须先问你。
summary: 让 data/releases 里的版本副本最多留三份，本地构建的副本也在清理范围内，并让本地构建的依赖尽量用硬链接。
touch:                  # 执行阶段允许修改的文件范围（glob）；范围之外的修改会触发询问
  - backend/autoapply/updates.py
  - scripts/stage_local_release.py
  - tests/test_release_retention.py
  - changes/fragments/*.md
  - docs/iterations/2026-12-13-release-retention/*.md
preapproved:            # 本轮预先批准修改的 C 档路径，每一条都要有一条已生效的决策支持
protected_tests:        # 定义“完成”的测试；执行阶段修改它们会触发询问
  - tests/test_release_retention.py
  - tests/test_updates.py
  - tests/test_about_updates.py
  - tests/test_no_downgrade.py
  - tests/test_launcher.py
---

# Implementation Contract：版本副本不再无限增长

执行阶段只读这一份文件。确认之后即冻结。

## 背景（执行需要知道的事实）

- 2026-12-13 实测 `data/releases/` 有 68 份版本副本，共 83.8 GB。每份约 1.25 GB，其中 `.venv` 约 1.27 GB。
- 原因一：`updates.after_start()` 末尾的清理只删名字形如 `x.y.z` 的目录，并且只在 `kind() == "managed"` 时运行。`scripts/stage_local_release.py` 建的目录以日期命名（例 `2026-12-12-local-run-6398ff1`），永远不被清理。
- 原因二：uv 缓存在 C 盘，数据目录在 D 盘，跨盘不能硬链接，每份 `.venv` 是全量复制（实测硬链接数为 1）。
- 一个版本副本“在用”的来源有这些，都在 `updates.py` 里已有读取方式：
  - 正在运行的：`running()`，以及 `version()`（正式版的目录名就是版本号）。
  - 上一个：数据库设置 `update.state` 的 `previous`。
  - 已准备待切换的：`update.state` 的 `staged`、`switching_to`。
  - 托盘的标记文件：`data/run/active-release`、`data/run/next-release`、`data/run/restart-request`（后两个见 `_in_flight()`）。
- 2026-12-13 手工清理时发现：`previous` 登记的是 `2026-12-08-mail-review`，而当时运行的是 12 月 13 日的本地构建。也就是说，经 `stage_local_release.py` 切换时 `previous` 不会更新（它只在 `switch()` 里写）。
- `backend/autoapply/updates.py` 和 `backend/autoapply/launcher.py` 在工作区里有其他迭代留下的未提交改动。执行前先看 `git diff`，在它们之上改，不要覆盖。

## 范围（冻结）

按优先级排列。

1. **保留规则不再看目录名的形式。** `data/releases/` 下的每个目录，不论是 `x.y.z` 还是日期命名，都按同一条规则决定去留。
2. **在用的副本永不删除。** “在用”指背景一节列出的全部来源。即使在用的超过三份，也全部保留。
3. **最多留三份。** 在用的不足三份时，按从新到旧补足到三份；其余删除。“新旧”的依据见显式假设 A1。
4. **适用的安装形态**：托盘管理、手工启动、源码检出。容器里不运行。判断依据是 `updates.kind()`。
5. **删除的安全边界。** 只删 `data/releases/` 的直接子目录；跳过符号链接和目录联接；跳过不是目录的条目；目录名经 `_name_ok()` 检查。
6. **删不掉时不影响启动。** 某个目录因文件被占用而删不干净时，记一条日志，继续启动，留到下次启动再删。删到一半的目录不能被当成可切换或可回退的版本（现有判断依据是 `frontend/dist/index.html` 是否存在）。
7. **本地构建的依赖用硬链接。** `scripts/stage_local_release.py` 让 uv 的缓存与数据目录在同一个磁盘上，并要求硬链接方式安装。装完之后检查硬链接是否真的生效，把结果打印出来；没有生效时只提示，不让构建失败。缓存放在哪里见显式假设 A3。
8. **发布说明。** 加一条 change fragment（`python scripts/release.py change ...`），然后 `python scripts/release.py validate`。

## 非目标

- 不做界面、接口和空间不足提醒。那是 `2026-12-13-file-management` 的内容。
- 不动 `data/` 下其他目录：`profiles`、`upgrade-backups`、`tmp`、`runs`、`agent`、`launcher.log` 都不在本轮。
- 不改各版本各带一个 `.venv` 的结构，不做共用依赖环境（决定 `D-20261213-fm-env-per-release`）。
- 不改正式版更新（`updates.prepare()`）安装依赖的方式。硬链接只用于本地构建脚本。
- 不改 `launcher.py`。让本地构建的切换也更新 `previous`，需要动启动器，本轮不做；见未决问题 Q1。
- 不加数据库表或列，不加设置项。三份这个数字写在代码里。
- 不处理仓库根目录的开发产物和其他 worktree。
- 不删除任何真实数据目录里的东西来做验证。

## 硬约束

引用 `docs/governance/PROJECT_CONTRACT.md` 里相关的条目。

- 数据库只加表、加列；改已有的列（改名、改类型、改含义）、删列、删表之前先问负责人。
- 测试不调用真实的 AI 服务，不打开真实的网站。
- 没有遥测；程序只连用户自己配置的服务和 GitHub 的发布列表。
- 禁止用户可感知的变更不带 change fragment 就合并。
- 禁止手改 `CHANGELOG.md` 和 `backend/autoapply/releases.json`。
- 禁止把密钥或个人数据提交进仓库，代码、测试、截图、日志都算。

本轮另加的约束：

- 删除逻辑的测试只在 pytest 的临时目录里用合成文件做。测试和验证都不得指向真实的 `data/` 目录。
- 回退必须仍然可用：`updates.rollback()` 要找的那个目录不能被清理删掉。
- 新版本启动不了时旧版本继续运行，这个现有行为不能变。

## 依赖的决策

- D-20261213-fm-split-yes：拆成两轮，本轮先交付。
- D-20261213-fm-release-keep-three：版本副本留三份。
- D-20261213-fm-rollback-one-step：三份的组成，保证能回退一步。
- D-20261213-fm-install-kinds-all：适用的安装形态。
- D-20261213-fm-delete-graded：可重建的文件由程序自动删。版本副本属于这一类。
- D-20261213-fm-env-per-release：不共用依赖；本地构建加硬链接，先验证。
- D-20261213-fm-ordering-before：在另外两个执行中的迭代合并之前开始。

以上都记在 `docs/iterations/2026-12-13-file-management/decisions.md`。

## 显式假设（需要确认）

- **A1 “新旧”按什么排。** 决定里说第三个位置在没有待切换版本时留给“上上个”，但程序没有记录上上个是谁：`update.state` 的 `history` 记的是版本号，不是目录名，本地构建之间版本号相同。假设：补足三份时，按目录的修改时间从新到旧取。
- **A2 `previous` 过时的情形。** 经本地构建脚本切换时 `previous` 不更新，所以它可能指向很久以前的副本（12 月 13 日就是这样）。假设：仍把它当作在用的保留下来，因为界面上的“回退”按钮指向它。后果是三份里有一份可能是很旧的版本，而真正的上一个本地构建靠 A1 的“从新到旧”保住。
- **A3 uv 缓存的位置。** 假设放在 `data/uv-cache`，这是 `data/` 下的一个新目录，大小约等于一套依赖（约 1.3 GB）。它不在本轮的清理范围内。
- **A4 清理的时机。** 假设仍然只在服务启动时（`after_start()`）清理，本地构建脚本自己不删任何东西。后果：构建完到下次启动之间，副本数会暂时超过三份。
- **A5 本轮没有用户可见的界面变化。** brief 的 TBD-6 没有答复。假设本轮只改后台行为，界面上“关于”页不变。
- **A6 change fragment 的类型和范围。** 假设类型用 `fixed`，范围从 `changes/schema/fragment.schema.json` 的清单里选最接近“更新”的一项。
- **A7 本地构建的副本算“可重建”。** 决策简报指出，本地构建复制的是当时的工作区，可能含未提交的改动，严格说不能从 git 重建。假设负责人接受这一点：超出三份的本地构建会被自动删除，不另行询问。
- **A8 非目标由 agent 起草。** brief 的非目标是空的。上面的非目标一节是 agent 写的，需要负责人确认。

## 未决问题

有意保留未决。执行到这里时停下来问。

- **Q1** 是否让本地构建的切换也更新 `previous`。这需要改 `launcher.py` 或让脚本写数据库，都在改动清单之外。执行时如果发现不改它就无法满足“保证能回退一步”，停下来问。
- **Q2** 硬链接验证不通过时（例如磁盘不是 NTFS，或 uv 回退成复制），范围第 7 条是保留“只提示”的代码，还是整条撤掉。执行时先在本机验证一次，把结果报给负责人再定。
- **Q3** 在用的副本超过三份的情形是否需要让用户知道。本轮不做界面，所以只记日志。

## PR 计划

范围不大，开一个 PR。

1. `fix(updates): keep at most three release copies, local builds included`，包含范围第 1 至 8 条。

## 验收标准

“不覆盖什么”现在就写，在写任何代码之前。说不出一条检查漏掉什么，就把它标为“需要人工审查”。

### AC-1 保留规则

- 验证方式：`uv run pytest tests/test_release_retention.py`。这个文件是新写的，在 pytest 临时目录里造合成的 `data/releases`，至少包含这些用例：
  - 十份日期命名的副本，启动后剩三份，剩下的是最新的三份。
  - `x.y.z` 命名与日期命名混在一起，按同一条规则处理。
  - 正在运行的、`previous`、`staged`、`switching_to`、`active-release`、`next-release`、`restart-request` 各自指向的副本，在它们是最旧的情况下也不被删。
  - 在用的有四份时，四份都留下。
  - `kind()` 为容器时什么都不删；为托盘管理、手工启动、源码检出时都清理。
  - `data/releases` 下的普通文件、符号链接或目录联接不被删除，也不被跟进去删。
  - 某个目录删除时抛出 `OSError`，`after_start()` 正常返回，其余该删的照删。
- 证明什么：范围第 1 至 6 条在合成数据上成立。
- 不覆盖什么：Windows 上文件真被别的进程占用时的实际表现（测试里是模拟的异常）；真实数据目录；目录联接的用例在没有权限创建联接的机器上会被跳过。

### AC-2 现有的更新、回退、启动行为没有变

- 验证方式：`uv run pytest tests/test_updates.py tests/test_about_updates.py tests/test_no_downgrade.py tests/test_launcher.py`
- 证明什么：现有测试覆盖的更新、切换、回退、不降级和托盘行为没有被改坏。
- 不覆盖什么：这些测试没有覆盖的路径；真实的托盘重启。

### AC-3 全量后端测试

- 验证方式：`uv run pytest`
- 证明什么：其他模块没有被连带改坏。
- 不覆盖什么：界面；真实安装。`2026-12-09-pdf-redaction` 的记录里提到，本机曾有一次全量运行卡在 `TestClient` 初始化的 `socketpair` 上。如果再次出现，报告出来，不要跳过测试，也不要把这一条算作通过。

### AC-4 发布说明

- 验证方式：`uv run python scripts/release.py validate`
- 证明什么：change fragment 格式正确，生成的文件与 `changes/` 一致。
- 不覆盖什么：说明文字写得是否准确，需要人读。

### AC-5 本地构建脚本（需要人工审查）

- 验证方式：没有自动检查。`scripts/stage_local_release.py` 会运行 `npm ci`、`npm run build` 和 `uv sync`，测试里不跑。
- 证明什么：无。
- 不覆盖什么：全部。见下面的人工核验。

```wf-verify
AC-1: uv run pytest tests/test_release_retention.py
AC-2: uv run pytest tests/test_updates.py tests/test_about_updates.py tests/test_no_downgrade.py tests/test_launcher.py
AC-3: uv run pytest
AC-4: uv run python scripts/release.py validate
```

## 必须另行人工核验

这些事只能在负责人的机器上、对着真实安装做，执行阶段不得自行去做其中会改动真实数据目录的步骤，要先问。

- 用改过的脚本做一次本地构建，看它打印的硬链接检查结果，并比较构建前后 D 盘的可用空间。
- 构建并切换之后，`data/releases` 里的副本数在下次启动后回到三份以内（在用的超过三份时除外）。
- 切换后在“关于”页点一次回退，确认能回到上一个版本。
- 清理日志里没有反复出现同一个删不掉的目录。
