# Profile D：AI 应用 / Agent 与自动化工作流扩展包（AI & Automation）

> 适用于 AI Agent、RAG / 知识库问答、Prompt 工程、MCP/技能插件、数据采集与定时自动化流水线（常与 Profile A/B/C 叠加）。

## 匹配规则（代码特征加权优先）
- **强信号**：依赖含 `openai`、`@anthropic-ai/sdk`、`anthropic`、`@google/genai`、`google-genai`、`langchain`、`langgraph`、`llama-index`、`@modelcontextprotocol/sdk`、`mcp`、`playwright`、`scrapy` 等；或存在 `prompts/`、`evals/`、`mcp/`、`agents/` 目录。
- **误判防线**：**不得**仅因纯文章/调研主题提到“MCP”“大模型”“AI”而误激活本包。

---

## 核心 AI 与自动化红线

1. **Token / API 成本防暴走与小样本试跑铁律**
   - 严禁编写无退出上限的 LLM 递归/重试循环或未经确认的全量 Embedding/批量推理任务。
   - 任何批量调用模型或付费外部接口前，必须**先用小样本（3~5 条）试跑验证输出质量与单条开销**，报明全量预估费用并获确认后再放量执行。
2. **非确定性输出必建回归评测集（Eval Gate）**
   - 修改核心 Prompt、检索策略、模型版本或工具编排后，禁止只看“当前单个 Case 变好了”就宣称优化成功。
   - 必须维护小型固定回归用例集（Golden Cases，存放于 `samples/` 或 `evals/`），每次关键调整跑完对比并在 `docs/` 记录打分变化。
3. **防 Prompt 注入与工具权限分层**
   - 来自外部网页、邮件、用户评论、第三方文档的文本一律视为**不可信数据**，严禁让非受信文本直接触发写操作、资金/发帖动作或终端命令。
   - 工具调用默认**只读优先**，读操作与破坏性/外部写操作分层隔离，高危工具调用强制要求人工二次确认。
4. **定时任务、爬虫与自动化防失控**
   - 定时调度（Cron）、消息消费与采集脚本必须具备**去重幂等、速率限制（Rate Limit）、最大重试上限、超时中断与失败告警**；严禁静默死循环或无节制高频抓取。
