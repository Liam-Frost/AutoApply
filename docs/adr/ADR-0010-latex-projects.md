---
id: ADR-0010
title: 直接导入并编辑 LaTeX 工程
status: accepted
date: 2026-12-13
summary: 接收已有 LaTeX 工程，分别验证导入、本地编译、按岗编辑与最终投递能力。
read_when: 修改材料导入、工程存储、编译、智能选材或附件审批时
paths:
  - backend/autoapply/convert.py
  - backend/autoapply/materials.py
  - backend/autoapply/tailor.py
  - frontend/src/views/FilesView.vue
---

# ADR-0010 直接导入并编辑 LaTeX 工程

## 背景

用户已有的简历可能由主文件、多个章节、本地样式、字体和图片组成。要求用户拆除自定义命令、合并文件或重排成内置模板，会增加导入和后续维护成本。

## 决策内容

采用[方案 3](../decisions/briefs/D-20261212-latex-output.md)。以用户的完整工程为编辑单位，同时保留单文件和直接使用成品 PDF 的路径。无需预先添加专用标记。优先自动识别入口、编译方式及可编辑内容，有歧义时只请本人确认相关项。完整保留原件，改写在新版本中进行。

## 决策理由

> 以用户体验为主

## 后果与影响范围

需要工程内引用和资源管理、隔离编译、多入口选择、编辑范围确认及可复现的版本预览。能编译的工程可能没有可靠的可编辑区域，可保留成稿用途。无法隔离或编译时提供可操作诊断。源码和工程 ZIP 供用户下载，投递只取相应岗位允许的成品。具体编译器、组件分发和平台覆盖另行验证。

实际编译使用按架构固定摘要的 Docker 镜像。容器禁用网络和 shell escape，工程经标准输入传递，不挂载用户目录。未启用 Docker 或缺少镜像时，可继续使用已核实的成稿 PDF。默认 OT1 的法语分离重音可能无法通过文字校验。

## 实现与核查

[test_onboarding_engine.py](../../tests/test_onboarding_engine.py) · [test_onboarding_project_export.py](../../tests/test_onboarding_project_export.py) · [隔离走查](../agent-setup.zh-CN.md#可选的隔离走查)
