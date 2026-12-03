# 决策记录：<主题>

本轮迭代过程中做出的决策。只追加：要改变一条决策，把它的 `status` 改为 `superseded`，再追加一条新的。

格式如下，字段名保持英文：

```markdown
### D-20261201-short-name 一句话说清这条决策
- tier: B                 # B | C | D
- decided_by: agent       # human | agent
- reviewed: false         # 负责人看过之前是 false
- status: active          # open | active | superseded
- why: 理由（C 档决策的理由由负责人写）
- rejected: 方案 X（为什么不选）
- paths: src/example/**
```

内容长的话，可以在该字段下面用缩进的行接着写；段落之间可以空行，只要每一段都保持缩进。

---

