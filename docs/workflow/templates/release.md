---
version: 0.0.0
date: YYYY-MM-DD
range:                  # 上一个标签..这一个标签
outcome: pending        # pending | released | rolled-back
---

# 发版记录 <版本>

这是一份历史文档：发版完成之后只追加，不改写。

## 就绪检查

<`node scripts/workflow/release-check.mjs` 的输出。如果有阻断项被接受后照常发版，写明是谁接受的、理由是什么。>

## 变更

<`node scripts/workflow/changelog.mjs` 生成的变更说明。>

## 包含的迭代和决策

- 

## 回滚方案

在执行发版之前写好。

- 怎么回滚：
- 什么情况下回滚：
- Pre-authorized: no   <!-- 写 yes 表示验证失败时 agent 可以直接回滚 -->

## 执行

<实际运行的命令，以及由谁运行。>

## 验证

<发版或部署之后检查了什么，结果如何。>

## 结果

<已发布，或已回滚及原因。如有后续工作，写在这里。>
