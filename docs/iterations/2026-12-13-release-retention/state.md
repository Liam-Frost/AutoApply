---
id: 2026-12-13-release-retention
title: 版本副本不再无限增长
phase: executing        # brief | scanning | deciding | contracted | executing | reviewing | delivering | done
updated: 2026-12-13
executor: claude-code / fable-5.2
prs: [197]                # 本轮迭代开过的 PR 编号
---

<!-- 这是一份“现状”文档：直接重写，不要越积越长。之后的会话只靠这一份文件接着干。 -->

## 进度

- Contract 范围第 1 至 8 条都已实现，改动都在改动清单之内：
  - `backend/autoapply/updates.py`：`after_start()` 末尾改为调用 `_sweep()`。规则是在用的全留，其余按目录修改时间从新到旧补足三份；容器里不运行；只处理 `data/releases` 下真实的直接子目录。
  - `scripts/stage_local_release.py`：uv 缓存放在 `data/uv-cache`，要求硬链接，装完打印检查结果；先复制 `frontend/dist`。
  - `tests/test_release_retention.py`：22 项，全部在 pytest 临时目录里用合成目录做。
  - 发布片段 `changes/fragments/2026-12-13-release-copies-keep-three-5cdf.md`。
- 执行时发现，工作区里 `updates.py` 和 `launcher.py` 的“其他迭代的未提交改动”已经随 #195 合进 `origin/master`（136a3b0）。本地 `master` 停在 c502285，落后于远端。本轮的提交以 `origin/master` 为基。
- PR 197 上 Codex 的评审意见（P2）属实并已修复：在用的副本占满三份时，服务在本地构建期间启动会删掉正在构建的目录，因为脚本装完依赖才写 `next-release`。现在目录在最近一小时内被写入过的副本不清理（`updates.FRESH`），加了一条测试。改完后 AC-1、AC-2 加 `tests/test_clock.py` 共 66 项通过；全量没有重跑。
- 过程中的六条 B 档决定记在 `docs/iterations/2026-12-13-file-management/decisions.md`，编号以 `D-20261213-rr-` 开头，都还没有经负责人看过。
  这份文件不在 PR 197 里：第一次提交带上了它，CI 的“Workflow documents”检查因此失败（那一轮有五条已生效的 C 档决定还缺负责人写的 `why`，决策简报和 `state.md` 也没有提交）。第二个提交把它从 PR 里拿掉，文件仍在工作区，随 `2026-12-13-file-management` 那一轮交付。五条决定的内容抄在 PR 描述里。
- Q2 的本机验证：在开发检出的 `data/tmp` 下用同盘缓存和硬链接方式试装两个小包，45 个包文件里 43 个链接数大于 1，另外 2 个是环境自带的文件。说明 D 盘上硬链接生效。真实的本地构建没有做。

## 验证

`node scripts/workflow/verify.mjs --iteration 2026-12-13-release-retention`，在工作区上跑（当时工作区等于 `origin/master` 加本轮改动，另有别的迭代的未提交文件）：

- AC-1：通过，21 passed。
- AC-2：通过，34 passed。
- AC-3：**未通过**。`1 failed, 1300 passed, 3 skipped in 895.21s`，随后撞上 `verify.mjs` 每条 15 分钟的上限（`ETIMEDOUT`）。失败的是 `tests/test_browser_contract.py::test_a_file_is_given_to_a_field_and_through_the_window_that_asks_for_one[nodriver]`，它不涉及 `updates.py`；单独重跑这一条两个参数都通过（2 passed）。全量运行期间本机同时在跑另一组测试。这次没有卡在 `socketpair`。没有完整通过的全量运行之前，这一条不算通过。
- AC-4：通过，0 error，0 warning。

另在导出的提交快照（6221bae）上跑过 AC-1 加 AC-2 共 55 项，通过；`lint-docs.mjs` 在 3778636 上 0 error。

## 下一步

- AC-3 需要一次完整通过的全量运行：看 PR 197 上 CI 的“Tests (Windows)”，或在本机空闲时重跑 `uv run pytest`。
- 负责人 2026-12-13 指示先提交、推送并开 PR，没有等验证结束，也还没有做 `/wf-review`。PR 197（分支 `fix/release-retention`，基于 `origin/master`）已开，仍需 `/wf-review`。
- 提交是用临时索引做的，没有切换分支：本地 `master` 和工作区里看不到这两个提交，本轮的文件在工作区里仍显示为未提交。
- Contract “必须另行人工核验”一节的四项由负责人在真实安装上做。

## 阻塞项

- 无。Q1、Q3 没有触发：回退目标 `previous` 始终保留，上一个本地构建靠“从新到旧”保住；在用超过三份时只记日志。Q2 待负责人看过本机验证结果后定，代码目前按“只提示”保留。

## 备注

- 在用的副本达到三份或更多、而上一个本地构建不在其中时，它会被删。这时界面上的回退仍指向 `previous`，可用，但那可能是很旧的一份（Contract A2）。
- `docs/governance/DECISION_INDEX.md` 没有重新生成：它不在改动清单内。

<!-- 如果某一轮改了代码但这里没有需要更新的内容，加一行：no-update: <原因> -->
