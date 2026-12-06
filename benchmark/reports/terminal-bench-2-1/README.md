# FirstCoder x Harbor: terminal-bench-2-1 测评报告

本报告对应已经结束的 DeepSeek Flash 本地测评，以同目录的 `result.json` 和 89 份单题 `result.json` 为依据。这里只离线整理历史结果，没有重新运行测评。

## 结果

| 项目 | 结果 |
| --- | ---: |
| 运行标识 | `terminal-bench-2-1` |
| Harbor 模型配置标识 | `deepseek/deepseek-flash` |
| 总任务数 / 已完成 trial | 89 / 89 |
| 明确得到 verifier reward | 85 |
| `reward=1` | 64 |
| `reward=0` | 21 |
| 没有 reward | 4 |
| 端到端通过率 / Harbor Mean | **64 / 89 = 71.91%** |
| 仅统计明确 reward 的通过率 | **64 / 85 = 75.29%** |
| 带异常标签的 trial | 5 |
| 正在运行 / 等待运行 | 0 / 0 |

“已完成 trial”表示 Harbor 已结束该 trial，不表示解题通过。端到端分母包含全部 89 题；reward-only 分母只包含明确判分的 85 题。

异常标签与 reward 不是互斥分类：`extract-moves-from-video` 同时有 `reward=0` 和非零退出异常。因此不能把 64 个通过、21 个零分和 5 个异常直接相加。

## 运行对象与版本

- 执行框架：Harbor `0.18.0`，FirstCoder installed-agent adapter。
- 数据来源：本地缓存 `terminal-bench-2-69671fbaac6d67a7ef0dfec016cc38a64ef7a77c`，89 个任务。
- `terminal-bench-2-1` 是本次统一后的运行名称和结果路径；名称调整没有切换任务集或重新测评，不能仅据名称声称测过新的官方 2.1 数据集。
- Job lock 创建记录：`2026-11-29T07:49:56.223669Z`。
- 最终结束记录：`2026-12-05T11:44:57.834324`，原记录未标明时区。
- 并发：2；单题工具轮数上限：100000；单回合时限配置：86400000 秒。
- 各阶段 timeout multiplier 配置为 1000000。这里报告实际保存的配置，不将它表述为标准时间预算下的结果。

Agent 源码快照保留在各 trial 的 `agent/firstcoder-source/`。本次运行发生在 Goal 接入之前：现存 85 份会话中，四个 `task_*` 规划工具调用、`task_plan_updated`、Goal 节点评估及切换完成事件均为 0。该成绩不能用于说明新 Goal Planner、DAG 或独立评估器的效果。

## 恢复与重试口径

本结果包经过多轮异常恢复，包含网络或依赖问题的定向重试，并保留未重试的已完成 trial。相关本地记录包括：

- `error-retry-once.json`：异常选择、保留 trial 和恢复尝试记录。
- `dependency-retry-manifest.json`：12 个网络或缺失依赖相关 trial 的隔离重试选择。
- `exception-followup-baseline.json`：后续恢复前保留 75 个已完成 trial、另处理 14 个任务的基线。
- `error-retry-once-report.json`：最终计数及校验审计。

因此，71.91% 和 75.29% 都是这份**恢复后结果包**的统计，不能标成未经重试的严格单次 pass@1，也不能直接作为官方排行榜成绩。

已有离线审计记录显示，当前 89 个 trial 的任务摘要均与对应 job lock 一致；后续恢复前保留的 75 个 trial 共 225 个结果、配置和锁文件的哈希校验无差异。这是审计记录的结果，不代表本次重新执行了 verifier。

## 剩余异常

| 任务 | reward | 异常标签 | 已确认的直接现象 |
| --- | --- | --- | --- |
| `extract-moves-from-video` | 0 | `NonZeroAgentExitCodeError` | Agent 非零退出；该会话遥测记录网络错误 |
| `hf-model-inference` | 无 | `RuntimeError` | Docker Compose 环境阶段失败 |
| `install-windows-3.11` | 无 | `NonZeroAgentExitCodeError` | Agent 命令退出码 137 |
| `mcmc-sampling-stan` | 无 | `NonZeroAgentExitCodeError` | Agent 安装命令退出码 1 |
| `train-fasttext` | 无 | `NonZeroAgentExitCodeError` | Agent 命令退出码 137 |

退出码 137 本身不足以确定是内存不足；这里不据此补充未经验证的原因。21 个零分任务也没有统一归因为模型实现错误，逐题结果见 CSV。

## 遥测与成本

以下均基于保存了遥测的 85 份会话，不含缺少会话的 4 个 trial。

| 指标 | 结果 |
| --- | ---: |
| 平均 provider 调用 / 重试 | 49.62 / 0.12 |
| 平均工具调用 / 失败 | 52.85 / 4.68 |
| 平均重复工具调用 | 0.45 |
| 平均验证次数 | 6.33 |
| 使用完成门禁的回合 | 50 |

Job 级输入、输出、缓存 token 和费用均未完整记录。已有 token 审计只有 1 份会话记录了可加总的 usage，不能外推整批成本或总 token。

## 报告文件

| 文件 | 内容 |
| --- | --- |
| [result.json](result.json) | Harbor 保存的原始 job 汇总 |
| [summary.json](summary.json) | 离线汇总、指标口径、运行配置摘录与来源哈希 |
| [trial-results.csv](trial-results.csv) | 89 个任务的 reward、异常标签及任务摘要 |

原始配置、任务锁、恢复清单、会话 JSONL、任务源码与 provider 日志保留在本地结果目录。报告文件不包含 API key、模型会话正文或任务工作区。

重新计算现有结果的汇总，无需运行 benchmark：

```sh
.venv/bin/python -m benchmark.harbor.shared.summarize \
  benchmark/runs/harbor/terminal-bench-2-1/terminal-bench-2-1
```
