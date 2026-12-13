---
id: 2026-12-13-release-retention
title: 版本副本不再无限增长
phase: done             # brief | scanning | deciding | contracted | executing | reviewing | delivering | done
updated: 2026-12-13
executor: claude-code / fable-5.2
prs: [197]              # 本轮迭代开过的 PR 编号
---

<!-- 这是一份“现状”文档：直接重写，不要越积越长。之后的会话只靠这一份文件接着干。 -->

## 进度

- Contract 范围第 1 至 8 条已实现，在 PR 197（分支 `fix/release-retention`，基于 `origin/master` 136a3b0）。
- 现在的清理规则（`backend/autoapply/updates.py` 的 `_sweep()`，由 `after_start()` 调用）：
  - 在用的副本全留，即使没有 `index.html`，并计入三份。
  - 其余有 `frontend/dist/index.html` 的，按目录修改时间从新到旧补足三份。
  - 目录在最近一小时内有过子项增删的不清理，不论名额，也不论有没有 `index.html`；空目录除外，立即删。
  - 没有 `index.html` 的目录不占名额，过了一小时就删。删一份副本时先删 `index.html`。
  - 容器里不运行；标记文件读不出时这次不清理；只处理 `data/releases` 下真实的直接子目录。
- 本地构建脚本（`scripts/stage_local_release.py`）：uv 缓存在 `data/uv-cache`，硬链接方式安装并打印检查结果；先复制 `frontend/dist`；复制或装依赖失败（含被中断）时删掉自己建的目录。
- 第一轮评审（`review.md`）已做，负责人对四条 major 的答复是“按建议处理”。据此修了 F-1、C-4/F-2、C-3、C-7；C-2（Q1）推到 `2026-12-13-file-management`；C-1 认可为例外。
- 决定都记在本轮的 `decisions.md`。未经负责人过目的 B 档决定里，最需要看的是 `D-20261213-rr-empty-folder-not-graced`：它把负责人认可的“一小时”规则收窄了一点（空目录除外），原因是受保护测试 `tests/test_updates.py` 要求刚建的空目录 `1.0.0` 立即被清掉。

## 验证

- AC-1 `uv run pytest tests/test_release_retention.py`：通过，24 passed（本机工作区，评审修复之后）。两条新用例在撤掉对应修复时各自失败，已实际验证。
- AC-2 `uv run pytest tests/test_updates.py tests/test_about_updates.py tests/test_no_downgrade.py tests/test_launcher.py`：通过，34 passed（同上）。
- AC-3 `uv run pytest`：在最终提交 3f54b74 和合并后的 `master`（b5e9d27）上由 CI 的“Tests (Windows)”通过；此前在提交 95cb1d2 上通过，来源是 CI 的“Tests (Windows)”和评审者在干净 worktree 里的重跑（`1284 passed, 118 skipped`）。执行者本机早先那次是 `1 failed, 1300 passed` 加超时，失败项单独重跑通过。
- AC-4 `uv run python scripts/release.py validate`：通过，0 error，0 warning。
- Q2 的本机验证：用同盘缓存试装两个小包，45 个包文件里 43 个是硬链接。不是一次真实构建。

## 下一步

- 本轮已交付：PR 197 于 2026-12-13 压缩合并进 `master`（b5e9d27），合并后 `master` 上的检查全部通过。
- 负责人已过目 `decisions.md` 里全部 agent 决定，已标为 `reviewed: true`。
- 合并时未做、留给负责人的：Contract “必须另行人工核验”的四项（真实本地构建与硬链接结果、下次启动后副本数、回退、清理日志）。核验副本数时注意：一小时内构建过的副本不清理，副本数可能暂时超过三份。
- Q2（硬链接检查保留“只提示”还是撤掉）未定，现状是只提示。
- 推到 `2026-12-13-file-management` 的：Q1（本地构建的切换不更新 `previous`），以及评审里只列出的 F-3 至 F-6、C-5、C-6。

## 阻塞项

- 无。

## 备注

- PR 的提交是用临时索引做的，没有切换分支：本地 `master`（c502285，落后于远端）和工作区里看不到这些提交，本轮的文件在工作区里仍显示为未提交。
- 在用的副本达到三份、而上一个本地构建不在其中时，它会被删；回退仍指向 `previous`，可能是很旧的一份。已定为本轮不处理（`D-20261213-rr-q1-deferred`）。
- “一小时”看的是顶层目录的修改时间，它只在直接子项增删时变化；`uv sync` 超过一小时且在用的已满三份时，构建中的目录仍可能被删（评审 F-3，只列出）。
- `brief.md` 的 TBD-2 至 TBD-5 仍写着 open，没有改（评审 C-7，是否更新由负责人定）。
- `docs/governance/DECISION_INDEX.md` 在本机工作区里没有重新生成；PR 里的那一份由 CI 的文档检查把关。

<!-- 如果某一轮改了代码但这里没有需要更新的内容，加一行：no-update: <原因> -->
