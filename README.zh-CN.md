<p align="center">
  <img src="assets/firstcoder-logo.png" alt="FirstCoder logo" width="156">
</p>

<h1 align="center">FirstCoder</h1>

<p align="center">
  <strong>一个把 coding agent 内部机制摊开给你看的本地 Python 项目。</strong>
</p>

<p align="center">
  <a href="#快速开始"><img alt="Python" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white"></a>
  <a href="#tui"><img alt="Textual TUI" src="https://img.shields.io/badge/Textual-TUI-5B5BD6?style=flat-square"></a>
  <a href="#配置"><img alt="OpenAI Compatible" src="https://img.shields.io/badge/OpenAI-Compatible-111827?style=flat-square"></a>
  <a href="#开发"><img alt="pytest" src="https://img.shields.io/badge/pytest-tested-0A9EDC?style=flat-square&logo=pytest&logoColor=white"></a>
  <a href="https://deepwiki.com/KomorGiaoGiao/FirstCoder"><img alt="Ask DeepWiki" src="https://img.shields.io/badge/Ask-DeepWiki-0F7BBF?style=flat-square&labelColor=2B2B2B"></a>
</p>

<p align="center">
  <a href="README.md">English</a>
  · 简体中文
</p>

---

FirstCoder 是一个能真实运行的本地 coding agent，带有 Textual TUI、工具调用、权限系统、会话持久化和上下文压缩。它既可以日常使用，也刻意保持了适合阅读和学习的 Python 代码结构。

如果你想真正理解 coding agent 是怎么工作的，FirstCoder 会尽量把关键环节展示出来，而不是把它们藏在黑盒后面。

- 学习 agent loop、工具调用、权限系统、session 和上下文处理。
- 基于一个模块边界清晰的小型 Python 代码库继续改造。
- 一边使用本地 coding agent，一边读懂它的内部机制。

![FirstCoder 规划、请求权限并完成本地任务](docs/images/firstcoder-demo.gif)

## 为什么做 FirstCoder

大多数 coding-agent 演示展示的是表面：一个 prompt 进去，代码改完出来。FirstCoder 关注的是中间的机械结构。

和 OpenCode 这类更大的项目相比，FirstCoder 刻意把范围收得更小。

| 维度 | FirstCoder | OpenCode 这类更大的项目 |
| --- | --- | --- |
| 主要目标 | 把 agent 内部机制做得可读、可学、可讲清楚 | 提供更完整、更偏产品化的 coding-agent 平台 |
| 代码形态 | 当前 `firstcoder/` 约 2.5 万行 Python（174 个文件） | TS/JS 代码规模约 57 万行，平台层和工程表面也更多 |
| 工程取舍 | 主动放弃一部分额外平台能力，换取更强可读性 | 接受更高复杂度，以支持更宽的产品能力面 |
| 更适合谁 | 学习、二次改造、面试讲解、作品集 / 简历项目、本地实验 | 更想直接使用一个大而完整的 coding-agent 环境的用户 |

目标不是在功能数量上和更大的 coding agent 正面对抗，而是把系统做得既足够真实可用，又足够小，让你还能从头到尾读懂它，并理解每个子系统为什么存在。

这也意味着 FirstCoder 很适合被深入学习、按自己的工作流继续改造，并在做出有代表性的扩展后，作为一个能写进简历或作品集的项目来展示。

和更偏教程型、轻量参考型的学习项目相比，FirstCoder 也尽量保持它更像一个“小而完整、可验证”的工程系统。

| 维度 | FirstCoder | 常见学习型 agent 项目 |
| --- | --- | --- |
| 学习价值 | 子系统边界清楚，文档明确，适合按模块阅读 | 往往更偏单一路径教程或 demo 流程 |
| 实用表面 | 有真实 TUI、tools、permissions、sessions、provider adapters | 往往更聚焦某个更窄的 loop 或概念验证 |
| 可验证性 | 有 pytest 测试体系，并接入 Harbor benchmark | 往往较少强调测试体系和 benchmark 集成 |
| 延展路径 | 更适合继续改造成作品集或简历项目 | 更适合跟做和入门，但未必适合长期扩展 |

也就是说，这个仓库在“适合学习”之外，还尽量保留了足够的运行时结构、测试和 benchmark 钩子，让它在你第一次读完之后依然有继续演化的价值。

它适合这样的人：

- 想系统理解一个 coding agent 是如何组织起来的
- 想修改或扩展一个本地 Python 实现
- 想把 agent 架构真正看懂，并能在面试或学习中讲清楚

更细的子系统说明已经放进文档，这个 README 只保留项目首页需要的信息。

## 快速开始

推荐用 `pipx` 安装：

```sh
pipx install firstcoder
```

启动 TUI：

```sh
firstcoder
```

不打开 TUI，直接跑一轮消息：

```sh
firstcoder --message "用一段话介绍这个仓库"
```

使用行式交互模式：

```sh
firstcoder --interactive
```

使用 `/goal <目标>` 显式启动自动任务：独立 Planner 生成带依赖和验收条件的 DAG，
主代理逐个执行就绪节点，独立评估器检查每个节点的实际结果。评估通过后，程序保存证据、
完成节点，再触发现有 `switch`（`TASK_HASH_CHANGED`）上下文压缩；压缩成功才执行下一节点。
评估未通过则继续当前节点，不触发任务切换。评估与规划复用当前选择的模型。
Harbor 的 `--benchmark` 入口会自动将新任务交给同一套 Goal 流程。
评估器返回的 JSON 或字段不合法时，携带校验错误自动重试最多两次（共三次尝试），
沿用同一份执行证据；格式重试不重做节点，也不计入有效评估次数。连续三次失败则暂停，
调用预算、超时和取消限制仍然生效。

`/goal status` 查看任务图，`/goal pause` 暂停，`/goal resume` 继续，`/goal clear` 取消未完成节点。
会话恢复会保留进度；压缩失败时先补完压缩，不重做已通过的节点。相同缺口连续出现两次、
相同外部阻塞连续出现三次，或单节点评估十次仍未通过，会暂停等待处理。普通聊天保持原有流程。

## 你会得到什么

- 本地 Python coding agent
- 不隐藏 agent 活动状态的 Textual TUI
- 本地文件修改前展示高亮 diff 的权限确认流程
- 会话持久化、恢复和上下文压缩
- 适合学习和二次开发的 skills、provider 和清晰模块结构

## 配置

创建初始配置：

```sh
firstcoder config init
firstcoder config path
firstcoder config show
```

密钥建议放在环境变量里：

```sh
export FIRSTCODER_API_KEY="your-api-key"
```

Provider 主线同时覆盖 OpenAI Chat Completions 兼容路径与原生 Anthropic Messages API；二者在 complete/streaming、tools、forced `tool_choice`、usage 与错误归类上对齐同一内部契约。TUI 可以暂存粘贴进来的文件路径和剪贴板图片；图片及小型文本文件会经过 session/context 管道交给支持视觉的 provider。实际能否看图仍取决于模型与 provider 的视觉能力；OpenAI Responses API 目前尚未接入。

### 多模型与请求参数

可以在同一个全局或项目 TOML 中保存多个 provider/model 配置。项目配置会覆盖全局配置，因此只需要写项目差异：

```toml
default_model = "yuren/gpt-5.6-terra"
task_boundary_classifier_model = "yuren/gpt-5.6-luna"

[providers.yuren]
type = "openai-compatible"
base_url = "https://yurenapi.cn/v1"
api_key_env = "YURENAPI_API_KEY"

[models."yuren/gpt-5.6-terra"]
label = "Yuren Terra"

[models."yuren/gpt-5.6-terra".request]
temperature = 0.2
max_tokens = 8192
reasoning_effort = "high"
extra_body = { reasoning_summary = "auto" }

[models."yuren/gpt-5.6-luna"]
label = "Yuren Luna（任务边界分类）"
```

命令行可以用 `firstcoder --model provider/model` 指定本次运行的初始模型。TUI 中 `/models` 会打开已配置模型的选择器，`/model provider/model` 可以立即切换。`firstcoder config show` 只显示模型引用和标签，不会显示 API key、环境变量值、请求体或模型状态文件内容。

`temperature`、`max_tokens` 和 `extra_body` 会随主模型请求发送。`reasoning_effort` 作为请求扩展参数透传；是否支持取决于所选 provider，不支持的 provider 可能忽略或拒绝它。内部分类器和上下文压缩仍使用各自固定的 token 上限。

`task_boundary_classifier_model` 是可选配置。设置后，隐藏的任务边界分类请求固定使用该 profile；主 Agent 与 L4 压缩仍使用当前选择的主模型。它可以指向同一 provider 下的另一模型，因此复用该 provider 的 API-key 环境变量和 Base URL。分类请求会继承该 profile 的 `temperature` 与扩展参数，但输出始终限制为 512 tokens；provider/格式连续失败时仍沿用保守的 `uncertain` 兜底。

默认配置路径：

```text
全局:  ~/.config/firstcoder/config.toml
项目:  ./firstcoder.toml
```

> 给细心用户的小提示：某些 provider 与模型组合，会让 TUI 顶栏多一点个性。

## TUI

FirstCoder 的 TUI 不是为了把 agent loop 藏起来，而是为了把它展示出来。你可以在一个界面里看到 session 状态、流式输出、工具调用、工具结果和权限请求。

`/audit cache` 汇总当前会话各 provider 请求实际报告的输入、缓存命中、未命中和缓存写入 token，并显示前缀变化位置。审计事件只保存用量、指纹和脱敏后的短差异片段，不保存完整请求内容。设置 `FIRSTCODER_CACHE_AUDIT=0` 可关闭；`FIRSTCODER_AUDIT=0` 会关闭审计，除非单独设置 `FIRSTCODER_CACHE_AUDIT=1`。

任务计划写入成功后，工具正文会返回完整清单和版本号。模型直接沿用追加到历史中的结果，每轮请求不再往对话前面注入一份新计划。上下文压缩时，程序将任务快照固定在当时已有历史之后；后续结果与通知继续追加在它后面。版本冲突检查与按任务 ID 增量更新保持生效。

`Write` 或 `Edit` 真正修改本地文件前，FirstCoder 会先生成可信的 unified diff：删除行标红、新增行标绿，并显示每个文件的增删统计和有界展开控制。standard 模式中它会随普通权限确认一同展示；已有长期授权或 aggressive 模式也仍需一次仅用于 review 的 Apply 确认。你可以批准本次已预览操作、直接拒绝，或回复 `reject: <反馈>` 让模型按意见重做。FirstCoder 会在调度实际写入前再次核对文件快照并阻止过期预览，这能降低外部并发修改造成的误覆盖风险，但不等同于文件系统级原子事务。bypass 模式不等待确认，但默认仍会发出非阻塞的写前 diff 事件并立即执行；非交互 benchmark adapter 会显式关闭该事件。`Bash` 无法安全预计算任意命令的文件影响，因此只遵循当前模式的权限策略。

会话恢复和 fork 只接受当前 `v3` 事件版本。旧会话文件会保留，但不能继续恢复或 fork；恢复时不再转换旧工具名。

空闲状态：

![FirstCoder 空闲状态](docs/images/firstcoder-ready.png)

基础对话流：

![FirstCoder 基础对话流](docs/images/tui-empty.png)

## 文档

- [技术文档入口](docs/README.zh-CN.md)
- [English Docs Index](docs/README.md)
- [架构说明](docs/ARCHITECTURE.zh-CN.md)
- [代码阅读指南](docs/CODEBASE_READING_GUIDE.zh-CN.md)
- [多模态输入设计](docs/MULTIMODAL_INPUT_DESIGN.zh-CN.md)
- [MCP 客户端配置](docs/MCP.zh-CN.md)
- [Harbor 测评说明](benchmark/harbor/README.md)

## 开发

安装开发依赖：

```sh
python -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
```

运行全部测试：

```sh
.venv/bin/python -m pytest
```

运行单个测试文件：

```sh
.venv/bin/python -m pytest tests/test_app_tui.py -q
```

## 设计理念

FirstCoder 想回答的是一个很多 coding agent 不会正面回答的问题：

> 当 agent 在流式输出、调用工具、申请权限、压缩上下文、恢复会话时，
> 内部到底发生了什么？

它是一个真实可运行的 agent，但它同样也是一个可以按子系统逐步读懂的 Python 项目。

## Star History

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/KomorGiaoGiao/FirstCoder/output/star-history-dark.svg">
  <img alt="FirstCoder Star 历史曲线" src="https://raw.githubusercontent.com/KomorGiaoGiao/FirstCoder/output/star-history-light.svg">
</picture>
