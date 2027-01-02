# Trident Community

[English](#english) · [下载 r9](https://github.com/tarnik-ai/trident-community/releases/tag/client-v0.6.1-r9) · [遥测与隐私](docs/privacy.md) · [Agent 指南](llms.txt) · [OpenAPI](docs/openapi.json)

用一个 Python 文件测试你自己的模型。可以在本机测速度，也可以让评分站逐题评测能力，或一次完成两项。客户端使用 Python 3.11+ 标准库，无需安装依赖、后台服务或自动更新。

**开发版 `0.6.1-r10-dev`** 可在 `dev` 源码目录运行 `python3 -B build.py` 构建。用 `python3 -I dist/trident.py --version` 核对客户端版本。向导先显示 `Tarnik AI Benchmark · CLI 0.6.1-r10-dev`，模型引擎版本另列在测试配置中。下方下载链接仍指向正式版 r9，两版校验和不同，续测请使用原客户端。

## 三步开始

1. 从上面的 **0.6.1-r9** 发布页下载 `trident.py` 和 `SHA256SUMS`，放在同一个目录。
2. 在该目录核对 SHA-256。Linux 用 `sha256sum -c SHA256SUMS`，macOS 用 `shasum -a 256 -c SHA256SUMS`。Windows 用 `Get-FileHash .\trident.py -Algorithm SHA256` 对照清单，运行时把 `python3` 换成 `py -3`。
3. 先用 `--describe` 查看选项，再启动向导。准备一个已经运行的模型接口。开始前请确认机器空闲、上下文长度和可能的费用。

```sh
python3 -I trident.py --describe
python3 -I trident.py --wizard
```

只想在本机跑一个小测试时，可替换下方的回环地址。这个命令会实际调用模型。多个模型共用端点时加 `--model`，服务需要密钥时使用环境变量 `TRIDENT_API_KEY`。

```sh
python3 -I trident.py --endpoint http://127.0.0.1:8080/v1 --mode speed --task general --context 2048 --rounds 1
```

## 选择测试

- **测速**默认全场景一轮，区分首测和重测，记录预填充、解码、端到端速度及可用缓存信息。`≈` 标出估算，`—` 表示没有数据。缺少用量时不重发请求。自动窗口采用已探测的上限，未知时使用 2048。长窗口可能很贵。`--context` 只影响测速，常规输出上限为 384 token，固定编程题为 512 token。客户端不执行模型生成的代码。
- **能力**默认通过 [Tarnik AI](https://ai.tarnik.au) 匿名评分，无需账号或授权码。四档各有 A/B 卷，可测整卷或分项。完整探测依次检查 Responses、Chat、Messages，开卷后保持协议不变。精简探测默认 Chat，也可指定 `--message-policy`。
- **完整评测**先测速再答题。`--max-tokens` 可选 8192、16384、32768（默认）或 65536，默认思考预算分别为 4096、8192、16384、16384。`--thinking-budget` 至少为 1024，且须小于输出上限。两项只作用于能力题。低上限可能导致截断和判错。整卷默认启用 AI 复核，可传 `--no-auto-review` 关闭。分项只自动评分。

终端顶部固定三行，下方滚动显示请求。以下为模拟示例。

```text
已用 00:00:05  预计总计 00:00:16  剩余 00:00:11  预计完成 15:30:16
总进度 [########------------------------] 1/4 25%  测速 第 1/1 轮
通用 [####------------] 1/4 | 短提示 [########--------] 1/2
```

估时从 300 tok/s 起算，按实测速度更新。能力题可有多次请求，每题只计一次。旧站缺少进度时显示等待状态。重定向和窄终端使用纯文本，`NO_COLOR=1` 关闭颜色。

## 数据、发布和续测

- **完整遥测默认开启**。当前开发版在选择语言后、探测前单独询问是否缩小范围。回车或 N 完整探测，Y 精简探测。网页复选框只影响网页测试。完整向导可能发出最多四次可计费的短探测。`--minimal-telemetry` 跳过扩展探测、试探性生成和硬件采样。实际评测仍会请求模型。独立测速默认写入 `trident-runs/`，可用 `--out` 更改目录。
- 模型密钥只发给所选模型。向导会查询可用试卷。开发版公开向导和指定公开平台的交互式仅测速会发送计划，按组领取测速凭证。完整探测还会发送测前、测后的配置。成绩仍需单独确认才发布。未指定平台的命令行测速、无终端测速或领证中断的测速仅保存在本机。能力评测需要向评分站发送配置、逐题作答、用量和计时，即使最后不公开成绩。`--platform` 指定兼容平台，`--station` 使用授权评分站。详见[数据清单](docs/privacy.md)。
- **公开投稿提示中，回车或 Y 会发布成绩**。`V` 预览 JSON，`N` 跳过发布。无交互终端时不公开投稿。私站测速投稿需明确选择 `Y`。支持认领的站点会返回两条共享同一凭据的私密链接。七天内打开任一链接即可认领。对外分享请用网页的分享按钮。
- 在原命令后加 `--resume ID`，保持客户端版本、评分站、模型、参数和输出目录一致。测速复用已完成的样本对。完整遥测可核验时，公开答题遇到 Ctrl+C 或断线会尝试向站点确认暂停。恢复需要有效断点和匹配的引擎版本。续测不计暂停时间。测速与答题的 ID 不同。**请勿分享任务目录或 `session.json`，其中有恢复凭据。**
- 出错时可检查终端的脱敏诊断。打开草稿链接会把草稿字段传给 GitHub，客户端不会自动提交 [Issue](https://github.com/tarnik-ai/trident-community/issues)。请勿附上密钥、答卷、认领链接或原始日志。

## 从源码验证

在 `client-v0.6.1-r9` 标签的源码目录中离线构建。将最后一行的路径替换为单独下载的文件。也可用 `python3 -I trident.py --install inspect-client` 解包到新目录检查源码。

```sh
python3 -B -m unittest discover -s tests
python3 -B build.py
python3 -I -c "from pathlib import Path; import sys; sys.exit(Path('dist/trident.py').read_bytes() != Path(sys.argv[1]).read_bytes())" /path/to/download/trident.py
```

## 开源范围

本仓库提供客户端、测试、文档和[可复现构建](build.py)。自有代码与文档采用 [Apache-2.0](LICENSE)，第三方工作负载保留[原许可及署名](NOTICE)。平台服务、正式试卷与答案、组卷及校准资料、评分和复核系统、排行榜运营、运行环境核验、账户、积分和交易系统均未随本仓库分发。品牌及标识归各自权利人所有。许可证不授予以官方身份运营或宣称官方背书的权利。

## English

**Trident Community** is a single-file Python 3.11+ client for running local LLM speed tests and graded ability exams. It uses the standard library. Bring a running model endpoint. No background service or automatic updater is installed.

**Development build `0.6.1-r10-dev`** is available from source on `dev`. Run `python3 -B build.py` and check `python3 -I dist/trident.py --version`. The wizard shows the client version before language selection and the inference engine version in the test configuration. The download below is still release r9. The checksums differ. Resume a checkpoint with its original client.

### Quick start

1. Download `trident.py` and `SHA256SUMS` from [release 0.6.1-r9](https://github.com/tarnik-ai/trident-community/releases/tag/client-v0.6.1-r9).
2. Check the files in the same directory with `sha256sum -c SHA256SUMS` on Linux or `shasum -a 256 -c SHA256SUMS` on macOS. On Windows compare `Get-FileHash .\trident.py -Algorithm SHA256` with the manifest and use `py -3` in place of `python3`.
3. Inspect options with `python3 -I trident.py --describe --lang en`. Start the wizard with `python3 -I trident.py --wizard --lang en`. Check hardware availability, context length and cost before starting.

For a small local test use the [loopback example above](#三步开始). It sends actual model requests. Select a model with `--model` and supply a model key through `TRIDENT_API_KEY` if needed.

### Tests and progress

- **Speed** defaults to one round of all scenarios. The client measures first and repeated requests, prefill, decode, end-to-end speed and available cache counters. Estimates carry `≈`, missing values show `—`. The automatic context uses the detected limit or 2048 if unknown. Set `--context` to limit cost. Speed requests allow 384 output tokens or 512 for the fixed coding task. The client never runs generated code.
- **Ability** uses [Tarnik AI](https://ai.tarnik.au) anonymously by default. Choose a full paper or a section. Full discovery checks Responses, Chat and Messages in order. Minimal discovery defaults to Chat. Use `--message-policy` to select a protocol. It stays fixed during an exam.
- **Full** runs speed first, then ability. For ability questions `--max-tokens` accepts 8192, 16384, 32768 (default) or 65536. Corresponding default thinking budgets are 4096, 8192, 16384 and 16384. Keep `--thinking-budget` at least 1024 and below the output cap. Low limits may truncate answers and affect scores. `--no-auto-review` disables AI review of a full paper. Sections use automatic scoring only.

Three fixed lines show time, overall and section progress above the request log. Estimates start at 300 tok/s and adapt to measured throughput. Multiple calls for one question count once. Older stations may lack progress data. Narrow terminals and redirected output use plain text. Set `NO_COLOR=1` to disable color.

### Privacy and recovery

Full telemetry is on by default. In the development build the CLI asks after language selection, before discovery. Press Enter or N for full detection, Y for minimal. The browser checkbox affects browser tests only. Full detection may send up to four billable probes. `--minimal-telemetry` skips extended probes and hardware sampling. Standalone speed tests save files under `trident-runs/` or `--out`. The wizard checks paper availability. In the development build, interactive public speed tests send the plan and request tickets for each pair. Full telemetry also sends settings before and after the run. Publication requires a separate confirmation. Speed tests stay local without a terminal or configured platform, or if ticket collection fails. Model keys go only to the selected model service. Exams send settings, answers, usage and timings to the grader even if you decline publication. Use `--platform` for a compatible platform or `--station` for an authorized station.

**Enter or Y publishes at the public upload prompt.** Use `V` to preview JSON and `N` to skip publication. Unattended runs do not publish public results. Private speed uploads require `Y`. The two private links returned after a new public submission share one claim credential. Open either within seven days to claim the result. Share via the website instead.

Append `--resume ID` to the original command with the same client, station, model, settings and output directory. Speed runs reuse completed pairs. With verifiable full telemetry, Ctrl+C or a disconnect requests a pause from the grader. Exam recovery needs a confirmed, unexpired checkpoint and matching engine version. Paused time is excluded. Speed and exam IDs differ. **Keep job directories and `session.json` private. They contain recovery credentials.**

Review the diagnostic draft before opening it on GitHub. The client does not file issues automatically. Omit credentials, claim links, answers and raw logs. See [privacy](docs/privacy.md), [agent guide](llms.txt) and [OpenAPI](docs/openapi.json).

### Source and license

Run the [offline verification commands](#从源码验证) from the `client-v0.6.1-r9` source tree. Replace the last path with your independent download. `python3 -I trident.py --install inspect-client` extracts the package into a new directory for inspection.

This repository distributes the client, tests, documentation and reproducible build under [Apache-2.0](LICENSE), with [third-party notices](NOTICE). It excludes the hosted platform, official papers and answers, selection and calibration data, grading, review, ranking operations, runtime verification, accounts, rewards and marketplace services. Trademarks remain with their owners. The license grants no right to claim official status or endorsement.
