---
id: YYYY-MM-DD-topic
status: draft           # draft | confirmed。改为 confirmed 属于 D 档操作，agent 必须先问你。
summary: 用一句话说明本轮迭代交付什么
touch:                  # 执行阶段允许修改的文件范围（glob）；范围之外的修改会触发询问
  - src/example/**
preapproved:            # 本轮预先批准修改的 C 档路径，每一条都要有一条已生效的决策支持
protected_tests:        # 定义“完成”的测试；执行阶段修改它们会触发询问
---

# Implementation Contract：<主题>

执行阶段只读这一份文件。确认之后即冻结。

## 范围（冻结）

按优先级排列。

1. 

## 非目标

- 

## 硬约束

引用 `docs/governance/PROJECT_CONTRACT.md` 里相关的条目。

- 

## 依赖的决策

- D-

## 显式假设（需要确认）

- 

## 未决问题

有意保留未决。执行到这里时停下来问。

- 

## PR 计划

范围不大、风险不高时只开一个 PR。要拆成多个时，按合并顺序列出，写明每个 PR 对应哪些范围条目、依赖哪一个。

1. 

## 验收标准

“不覆盖什么”现在就写，在写任何代码之前。说不出一条检查漏掉什么，就把它标为“需要人工审查”。

### AC-1 <简短标题>

- 验证方式：
- 证明什么：
- 不覆盖什么：

```wf-verify
# 每条标准一行：AC-1: <命令>
```
