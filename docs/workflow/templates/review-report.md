---
scope:                  # 审查的范围：路径、提交区间、某个 PR、暂存区
depth: quick            # quick | standard | deep
date: YYYY-MM-DD
reviewer:               # 做审查的工具和模型
---

# 代码审查：<范围>

迭代之外按需做的审查。只看代码质量，没有 Contract 可对照。

## 概述

<两三句话：这个范围里代码的状况，以及最值得注意的一件事。>

## 发现

每条发现都要有一个在本项目里真的会发生的失败场景。按严重程度排序。

### F-1 <简短标题>

- 级别：blocker（阻断）| major（重要）| minor（建议）
- 位置：文件路径:行号
- 失败场景：
- 建议修法：

```wf-findings
# id | severity | location | disposition
```

## 没有检查的部分

- 

要不要改、怎么改，按平时的改动分级来：Trivial、Local 或 Structural。
