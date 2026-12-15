# samples/：RepoKeel 的 Golden Cases

RepoKeel 本身不调用模型，但它生成的**派活单、审查单**和 `SKILL.md` 的**意图路由表**就是交给各个 Agent 的"Prompt"。这里存放它们的固定回归样例，由 `tests/test_skill.py` 自动比对（Profile D 第 2 条）。

| 文件 | 内容 | 怎么比对 |
|---|---|---|
| `dispatch-briefs.json` | 派活单 / 审查单 / 设计审查单里必须出现的关键段落 | 测试在临时仓库里生成派活单和审查单（`--dry-run`），逐条检查 `must_contain` 都在 |
| `design-review-v241/` | 精简重放 v2.4.1 试用问题②：设计读取 `setup.py` 正文，违背规格「不做：不读取 `.py` 文件内容」与 AC-3 的线索来源；AC 编号全部覆盖，机械检查只报「设计未确认」 | 测试对它生成 `review --spec` 审查单（`--dry-run`），比对 `dispatch-briefs.json` 里 `review_spec` 的关键段落；真实 Agent 能否指出冲突为手工验收。文件里不写答案提示，避免给审查方泄底 |
| `intent-routing.json` | 典型说法 → 期望意图 | 测试检查该意图在 `SKILL.md` 意图表中存在，且该行包含 `keywords` |

只比对关键段落，不逐字比对整份内容：派活单里有临时路径和日期，措辞微调不应误报；但只读红线、写入边界、规格嵌入、逐条核对验收标准这类段落被删掉或改坏时，测试必须失败。

**什么时候更新**：修改 `scripts/dispatch.py` 的派活单 / 审查单、`templates/REVIEW.md`、`templates/DESIGN-REVIEW.md` 或 `SKILL.md` 意图表时，同步更新这里的样例并跑全量测试；改动后样例数量只增不减，删除样例需在提交说明里写明原因。
