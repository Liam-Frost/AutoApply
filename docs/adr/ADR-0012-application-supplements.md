---
id: ADR-0012
title: 以申请中的具体要求为单位补材料
status: accepted
date: 2026-12-13
summary: 申请内记录缺项和所选版本，草案与材料库均进入同一项。
read_when: 调整文件要求、申请附件和恢复逻辑时
paths:
  - backend/autoapply/supplements*.py
  - frontend/src/views/ApplicationDetail.vue
---

# ADR-0012 申请补材料

## 背景与理由

> 对普通用户来说没有明确的补充材料的路径，就算在材料库里上传了材料也不知道怎么通知Agent上传，而且也没有让Agent生成材料的功能

## 决定

> 那就选C，保留 A 和 B 作为通往同一项要求的入口，开始执行

## 影响

按申请和要求管理文件版本、生成与交接。草案问答和材料库均提供入口，不能各自维护进度。涉及草案恢复、外发前检查和历史记录，沿用既有权限与版本约束。参见[决策简报](../decisions/briefs/D-20261213-application-supplements.md)。
