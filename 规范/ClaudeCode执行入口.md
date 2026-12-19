# Claude Code执行入口（原生）

日期：2026-11-14。用于让科研数据agent实际调用本机Claude Code，而不是在agent外手调CLI后补签名。实现：`agent/integrations/claude_code_executor.py`。

## 命令

```bash
python agent.py execute-task --packet <内部运行/.../任务.json>
python agent.py review-run UKB015 --review-phase results
```

- `execute-task`：执行任意已冻结任务包，返回真实回包与凭据；不自动重试。
- `review-run`：先用既有`prepare_review`生成只读审阅包，再把快照文本做成显式任务，调用全新Claude Code，校验回包并写回`复核/集中审阅_<phase>.json`。
- 仅支持`PUBLIC:`、`AGGREGATE:`、`SYNTHETIC:`前缀输入；原始CSV/RDS、个体记录、密钥路径一律拒绝。
- 角色/阶段仍由`authorize_model_task`、topic-context、写作准入和输入白名单检查。

## 任务包

最小字段：

```json
{
  "task_id": "...",
  "role": "independent_review",
  "phase": "results",
  "instructions": "明确任务",
  "inputs": {"材料名": "AGGREGATE: 文本"},
  "input_text_sha256": {"材料名": "sha256"}
}
```

`input_text_sha256`用于冻结输入；执行前逐项核对，改动即拒绝。候选文件只能写到`内部运行/模型任务/<task_id>/候选/`下，路径越界拒绝；不能借回包直接写项目科学目录。

## 调用与凭据

- 子进程：`claude --bare --no-session-persistence --output-format json --disallowedTools ... -p`；清理`CLAUDECODE`/`CLAUDE_CODE_*`会话标志，保留本机认证；不传模型名，真实模型从回包`modelUsage`读取。
- 请求前写`任务_调用凭据.json`（status=REQUEST_STARTED，task/prompt/input指纹）；结束后追加exit、session_id、usage、modelUsage、total_cost_usd、原包位置。
- CLI未暴露`provider_response_id`时记`unknown`；失败/截断/非法JSON/路径越界均不采纳，不自动重试。
- `scientific_acceptance`恒为false；`reviewer`/`context_id`由适配器按真实CLI session写入，回包不能自签PASS。
- 审阅回包必须含verdict、summary、checks、blocking_findings、recommendation；有实质finding却标PASS会被拒绝。

## 边界

- 工具被禁用，审查者只读任务内显式材料，不访问文件、网络或私有数据。
- 适配器不替代R执行器、不替代Codex验收、不替代人工/独立科学判断。
- 离线单测只验证协议与拒绝路径，不是真实模型验证；真实调用以凭据和原始回包为准。
