---
id: ADR-0006
title: Windows 安装包携带独立 Python
status: accepted
date: 2026-12-12
summary: Windows 正式安装包随包提供独立、经过校验的 Python。
read_when: 改动 Windows 安装、启动和更新流程时
paths:
  - scripts/package/windows/**
  - scripts/prepare.py
  - backend/autoapply/updates.py
---

# ADR-0006 Windows 安装包携带独立 Python

## 背景

已有 Python 不保证安装流程能访问它。受保护的安装器进程使用某些目录链接时可复现 448。

## 决策内容

Windows 正式安装包随包提供独立、经过校验的 Python。

## 决策理由

> 选B，增加环境可控性，否则普通用户不一定知道怎么处理这种问题

## 后果与影响范围

当前 Windows x64 安装包采用 3.12.16 的 20261211 构建，同时核验运行时和上游完整分发物的摘要，缺少对应许可则停止打包。每次发版前复查补丁、许可证和支持架构。依赖和浏览器可能仍需联网。便携包、首轮升级及失败回滚单独验证。

## 实现与核查

[fetch_python.py](../../scripts/fetch_python.py) · [test_onboarding_setup.py](../../tests/test_onboarding_setup.py) · [隔离走查](../agent-setup.zh-CN.md#可选的隔离走查)
