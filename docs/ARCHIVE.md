# 归档说明

2026-11-30 起，主分支只保留当前工作台（`core/`）及其运行依赖，历史版本材料移出主分支，完整保存在归档分支 `archive/v11.1-full`（对应提交 `e543160`）。

| 已移出 | 内容 | 原因 |
|---|---|---|
| `lite/` | V5–V7 轻量网页版及 174 个前端依赖文件 | 已被 `core/web` 取代 |
| `evidence/` | V3–V9 各轮验收记录、哈希清单 | 历史证据；当前验收由 CI 生成到 `evidence/core-v9/`、`evidence/v11/`（不入库） |
| `evaluation/` | 旧 500 项问答/工具评测集 | 对应旧版本，不能作为当前版本实测 |
| `static/` | 旧版首页 | 未被当前入口引用 |
| `docs/legacy-workflows/` | 17 个旧 CI 配置 | 已停用 |
| `tests/test_v4_units.py` 等 9 个旧测试 | V4–V8 测试 | 依赖已移除模块，无法收集；当前回归为 `tests/core` |
| `scripts/` 中 14 个一次性脚本 | V3–V7 验收、发布、压测采集 | 依赖已归档证据或旧版本 |

查看归档内容：

```bash
git fetch origin archive/v11.1-full
git checkout origin/archive/v11.1-full -- lite/   # 取回单个目录
```

部分历史文档（如 `docs/PRODUCT_MANUAL.md`、`docs/PDF_PIPELINE.md`、`docs/releases/`）中指向 `evidence/` 的链接，请到该分支下查看。

`engine/`（文枢参考工程原始实现）、`jinshu/`、`unified/` 仍在主分支：前者用于来源说明，后两者是 `core/` 当前运行依赖，将在后续整合中合并。
