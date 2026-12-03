---
id: ADR-0001
title: 决策标题
status: proposed          # proposed | accepted | superseded | deprecated
date: YYYY-MM-DD
summary: 一句话结论
read_when: 以后的读者在什么情况下应该打开这份文件
paths: []                 # 这条决策管辖的代码范围，用 glob 表示
supersedes:
superseded_by:
---

# ADR-0001：决策标题

## 背景（Context）

描述促成该决策的背景：

- 要解决什么问题？
- 为什么这个决策重要？
- 有哪些相关约束？

本节应以事实为主，而非辩论。

---

## 决策内容（Decision）

清晰、简要地陈述决策本身：

> 我们决定 [做 X / 选择 Y / 采用 Z]。

本节应简短且无歧义。

---

## 决策理由（Rationale）

说明**为什么**做出该决策：

- 考虑过的主要取舍
- 被否决的备选方案（及原因）
- 对决策产生影响的约束

除非必要，避免展开实现细节。

---

## 后果（Consequences）

描述该决策带来的影响：

### 正面影响

- ...

### 负面影响 / 风险

- ...

---

## 影响范围（Scope of Impact）

该决策影响到：

- [ ] 架构
- [ ] 数据模型
- [ ] 公共 API
- [ ] 部署方式
- [ ] 开发流程
- [ ] 其他：...

---

## 备注

可选补充说明、链接或参考资料。

---

## 关联引用

- 相关迭代 Brief：
- 相关 Implementation Contract：
- 相关 PR / Commit：
