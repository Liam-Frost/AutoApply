---
id: ADR-0007
title: 多领域共用资料和岗位身份
status: accepted
date: 2026-12-12
summary: 共用个人资料和全局条件，各方向独立筛选，任一组通过即可。保留命中方向，同岗只申请一次。
read_when: 修改向导、来源预筛、评分、选材或岗位去重时
paths:
  - backend/autoapply/persona.py
  - backend/autoapply/intake.py
  - backend/autoapply/scoring.py
  - frontend/src/views/WelcomeView.vue
---

# ADR-0007 多领域共用资料和岗位身份

## 背景

不同领域的默认排除词会误排彼此的目标岗位。

## 决策内容

共用个人资料和全局条件，各方向独立筛选，任一组通过即可。保留命中方向，同岗只申请一次。

## 决策理由

> 选2，肯定要保证两个领域都要能正常筛选到，同时减少维护成本

## 后果与影响范围

试筛与实际入库需要统一规则，旧自定义规则不能随意拆分。方向不产生新的个人资料或申请。

## 实现与核查

[onboarding_fields.py](../../backend/autoapply/onboarding_fields.py) · [test_onboarding_fields.py](../../tests/test_onboarding_fields.py) · [隔离走查](../agent-setup.zh-CN.md#可选的隔离走查)
