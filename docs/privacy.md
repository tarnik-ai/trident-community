# 运行前的数据清单

本文对应本仓库的 Python 客户端。**默认完整探测，独立测速默认本地保存。** 下载不会触发评测。运行 `--help`、`--describe` 或 `--install` 不会探测模型。开发版 `0.6.1-r10-dev` 的 CLI 在语言选择后、查找服务前询问是否缩小探测范围。回车或 N 使用完整探测，Y 使用精简模式。网页复选框只影响网页测试。`--minimal-telemetry` 直接启用精简模式，不再询问。非交互运行不会新增提示。

| 操作 | 收件方和数据 | 用户控制 |
| --- | --- | --- |
| 查找服务 | 完整交互向导未指定地址时，仅向本机回环候选端口发不带密钥的 `GET /v1/models`。候选来自常用端口和可用的 `ss` 监听信息，最多 64 个 | 用 `--endpoint` 指定地址，或开启精简模式跳过发现 |
| 探测所选模型 | 模型服务收到下列请求及可选的模型密钥。完整向导可能触发最多 4 次计费的短生成 | 精简模式仅从已有列表读取所选模型的 ID 和上下文上限，指定模型的部分站点任务可省略这一步 |
| 独立测速 | 模型服务收到测试文本和生成参数。本机保存配置、昵称、标签、备注、筛选后的遥测、各轮计数和计时，不保存模型回复原文 | 默认写入 `trident-runs/`。可用 `--out` 指定目录 |
| 可选测速投稿 | 开发版公开向导或指定公开平台的交互终端发送计划和测速凭证请求。完整探测还发送前后两份配置。确认发布后发送样本、署名、标题和凭证，独立测速的备注留在本机 | 输入 `V` 预览。公开上传 `[Y/n]` 回车或 `Y` 发布，`N` 跳过。私站和带投稿密钥的上传仍需 `Y`。无交互终端不投稿 |
| 公开能力评测 | 向导从 https://ai.tarnik.au 或指定的 `--platform` 读取可用试卷。选择能力或完整评测后，以匿名会话向 `/api/v3/browser-start` 逐题提交最终答案、可用的用量和计时。完整遥测还提交模型及设备配置，完整评测会领取测速凭证 | 本地保存评分回执。按 `N` 跳过发布，已经提交的作答仍由评分站处理。按回车或 `Y` 向 `/api/v3/browser-submit` 提交成绩。模型地址和模型密钥不发给评分站 |
| 私有评分站任务 | 指定的评分站收到配置、可选的测速文档和逐次作答、用量与计时。能力评测只传最终答案，环境验收可能包含工具调用。本地写交卷回执，含评分站地址 | 需要 `--station` 和一次性授权码。向导提交前输入 `V` 可看除授权码外的初始数据，后续作答尚未生成。非交互使用需预先明确授权 |

能力和完整评测会向所选评分站查询当前试卷、分项和输出上限对应的题数与预计耗时。答题过程中可接收当前分组的进度。估时只用于显示。

## 认领链接

首次公开投稿后，支持认领的站点会在回执中返回一次性凭据。终端显示的榜单和详情链接都能在 7 天内认领同一条记录。拿到任一链接的人都可以先认领，请勿转发或将终端输出贴到公开问题中。对外分享请使用网页的分享功能。

浏览器读取并清除地址栏中的 `#claim` 片段，通过站内账户接口预览记录。打开页面不会消耗凭据。选择认领或完成「登录并认领」「注册并认领」后，记录归入当前账户。凭据不写入本机成绩文件，重复投稿不会补发。

## 模型端点

以下按服务地址以 `/v1` 结尾列示。若有额外路径前缀，保留该前缀。可选接口不可用时允许缺项。

- 选定服务后，基本请求为 `GET /v1/models`。完整模式还尝试 `/props`、`/health`、`/v1/telemetry`。非交互模式下，本机模型缺少量化信息时还会依次尝试 `GET /api/ps` 和 `GET /api/tags`，只取与所选模型或已核实的实例匹配的量化标签。缺少权重信息时可能再次读取模型列表。1CatRT 在模型和版本匹配时还可读取 `/v1/1cat/status` 核对设备和缓存槽。完整测速结束时重读配置，不再次发送试探性生成。
- 完整模式下，模型卡的所有者与模型 ID 相同时，客户端可从同一模型服务的 `/info` 确认 TGI 路由、版本和上下文上限。模型提交号不作为引擎指纹。MLC LLM 的 `usage.extra` 仅用于提取与本次用量匹配的首 token 延时和吞吐，不上传原始扩展。
- 完整模式可根据所选模型读取 vLLM 的 `/version`，以及 Ollama 的 `/api/ps`、`/api/tags` 和 `/api/version`。Strata Terminal 使用 `/v1/telemetry` 中与模型匹配的设备、上下文和实际并发。Strata Desktop 只在回环地址的 `/v1` 入口尝试读取 `/api/native`、`/api/control/status`、`/api/hardware` 和 `/api/monitor`，这些管理请求不带模型密钥。模型卡与实例、显卡匹配后才采用对应配置。管理响应、实例 ID 和请求历史不进入投稿。
- Tarnik Community 的两个模型 ID 仅大小写不同时，完整探测可能额外请求 `GET /api/v1/models`。例如 `qwen4-35b-a3b` 和 `Qwen4-35B-A3B` 只有在模型列表中各自唯一、且各自的 `loaded_instances` 都只指向同一个主 ID 时才共享实例遥测。缺少映射或实例冲突时，保留所选 ID，跳过另一名称的运行信息。
- 完整向导对回环服务还尝试 GET 下列状态接口。部分接口可能与基础请求重复。它们分别来自常见引擎、监控接口和社区扩展，并非每台引擎都支持。

```text
/health  /props  /version  /metrics  /metrics.json  /server_info
/get_server_info  /api/v0/models  /v1/status  /api/version  /api/health
/api/inference/status  /api/tags  /api/show  /api/ps  /v1/usage
/api/usage/token  /v1/telemetry
```

- 完整向导的短请求用 `ping` 探测非流式和流式 `POST /v1/chat/completions`、`POST /v1/responses`、`POST /v1/messages`，流式上限为 1 token，自动选择答题协议时非流式上限为 16 token。远程 HTTPS 服务也可能收到这几次请求。非交互测速跳过这些试探。非交互能力评测最多发送三次短探测。指定 `--message-policy` 可关闭自动选择，精简模式跳过全部试探。
- 探测请求不包含思考预算。能力开测和答题时会核对本次最大输出、思考预算和所选接口。公开开卷还会通知评分站是否启用复核，并请求题类与题库进度。只有实际返回的用量才会进入作答记录。
- 实际测速使用 `/v1/chat/completions`，会协商流式选项。已完成的流式响应缺少有效用量时停止，不重发请求。站点任务可使用 Chat、Responses 或 Messages。模型请求仅发往所选模型地址，禁止跟随重定向。
- 完整模式下，SGLang 测速会请求 `return_spec_tokens_details`、`return_cached_tokens_details`，明确不支持时撤掉这两个选项。精简模式跳过这些扩展请求参数。测速可记录单次响应里的草稿、思考、分层缓存和专家计数，以及读入耗时、速率和解码窗口计数。不会保存 `sglext` 的 token ID、专家路由或存储后端名。
- 模型密钥从交互输入或 `TRIDENT_API_KEY` 取得，仅发往所选模型服务。对 `/v1/messages` 也可能使用 `x-api-key`。请确保该服务及其代理下的相关路径均可信。

## 故障诊断

运行或投稿异常时，终端可打印诊断信息和 GitHub Issue 草稿链接。链接只包含客户端版本、运行阶段、异常类型、可用的 HTTP 状态、模式、场景、试卷、分项、接口类型和数值设置。不会带上模型名、服务地址、密钥、原始异常、题目、答案、日志或备注。脚本不会访问 GitHub。手动打开链接时，浏览器会把这些草稿字段发给 GitHub，发布前请自行核对。

## 本机读取和记录

完整模式对回环服务按系统支持读取 CPU、内存、主板和存储型号或容量。Linux 下可从 `/proc` 和 `/sys` 匹配监听进程、读取该进程启动参数、关联显卡设备。对已确认的 Tarnik Rust 实例，也从唯一的原生推理子进程读取白名单内的运行配置。仅提取配置项，不上传原始命令行或磁盘文件。可通过 NVML、DRM 或 `nvidia-smi` 读取显卡型号、显存、驱动、功率限制、PCIe、利用率、温度和频率等。整卡采样包含其他进程的影响。

公开能力评测在完整遥测可核验时支持暂停。客户端向评分站请求确认暂停，恢复时用原会话重新核验。答题断点写到输出目录的 `ability-jobs/<ID>/session.json`，包含匿名会话、恢复凭据、配置摘要、累计计时、已有测速结果和测速证明。该文件不保存模型密钥、考题或答卷，恢复获确认后删除。不要分享它。精简模式不创建答题断点。

测速断点保存配置摘要、累计计时和完整的测速样本对。在线仅测速与完整评测还在任务目录单独保存匿名会话和测速凭证以便续测，请勿分享任务目录。旧的本地断点继续在本机完成。测速记录可包含模型 ID、量化、引擎及版本、模型匹配的构建版本与二进制和后端 SHA-256、上下文、权重大小、缓存设置、协议支持、CPU、内存、GPU 与采样数据。完整投稿可包含采样、视觉、推测解码、显存与设备温度等信息。温度、占用率、瞬时功耗、PCIe 链路、驻留量和接口探测结果不参与固定配置核验。主板和存储信息供本机向导显示。不会把原始端点响应、进程 ID、认证状态或模型地址打包到测速投稿。同一模型的设备名可来自 `gpu` 或 `gpu_name`。同一条目两个名称冲突时跳过该条目的设备名。请检查自填字段和模型别名，硬件组合也可能有辨识度。

Tarnik Rust Host 的版本、完整构建提交和二进制摘要分开记录。长版本串需与 `/props` 构建标记一致，完整提交的前缀也须匹配。原始响应中的 `gpu_driver_version`、`kv_type`、`kv_resident_tokens` 和 `sampling_enabled` 分别保存为 `gpu_driver`、`kv`、`kv_resident` 和 `sampling`。视觉设备可用时，`vision` 会保留设备类型。公开评测上传字段见 [public.py](../trident/public.py)，使用 `V` 可在向导投稿前核对实际内容。

- 精简模式只使用 `/v1/models` 中唯一匹配所选 ID 的模型条目。上下文上限缺失或无法确认时，自动窗口回退到 2048。已知上限很大时，可用 `--context` 缩小测速窗口。不为此追加请求。
- `--no-gpu` 仅关闭本机显卡探测与运行采样，仍可接收模型接口报告的设备信息。精简模式同时跳过本机硬件、进程、扩展接口和日志读取。明确填写的模型、设备和标签等仍可进入记录。
- 只有显式设置 `TRIDENT_SERVER_LOG` 时才在本机测速读取指定引擎日志的新内容以核对缓存计数，不上传日志。可用 `TRIDENT_NVIDIA_INDEX` 指定采样卡。
- `--platform` 或 `TRIDENT_PLATFORM_URL` 指定测速平台，公开向导默认使用 https://ai.tarnik.au。开发版在线仅测速与完整评测均通过 `GET /new` 获取匿名会话，通过 `POST /api/v3/browser-start` 领取测速凭证并锁定预览摘要。确认后向同一站点的 `POST /api/v3/browser-submit` 提交预览中的 JSON。跳过发布不会撤销此前的请求。不会读取浏览器 Cookie。独立测速在未配置平台、没有交互终端或无法领取凭证时仅保存在本机。私有评分站和使用 `TRIDENT_SUBMIT_KEY` 的专用投稿仍走 `POST /api/v3/submit`。评分站使用 `/api/v3/runner`，非交互授权码使用 `TRIDENT_STATION_CODE`。外部网络请使用 HTTPS。受信内网的 HTTP 评分站通信为明文。
- 客户端不查询地理位置，也不把用户 IP 作为测速字段。网络连接对端和代理仍可看到连接来源。模型服务、评分站与平台有各自的保存策略。请勿在终端共享画面中暴露凭据或私人备注。

可核对 [探测](../trident/probe.py)、[测速文件](../trident/quick.py)、[上传与向导](../trident/vps.py)、[站点收发](../trident/client.py) 和 [隔离测试](../tests/test_client.py)。客户端只把站点下发的题目、函数说明与受限生成参数发给选定模型，不运行站点下发的程序或模型返回的命令。

## English summary

Use `--endpoint` to bypass loopback discovery. Full telemetry may inspect the local model process, hardware and the listed status endpoints. The interactive wizard may send up to four billable probes with limits of 1 or 16 tokens. In `0.6.1-r10-dev` the CLI asks independently before discovery. The browser checkbox applies only to browser tests. Press Enter or N for full detection, Y for minimal, or pass `--minimal-telemetry` to skip the question and these checks. Minimal mode reuses the context limit of the unique matching model in an existing `/v1/models` response. The automatic window otherwise defaults to 2048. No extra requests are made. The benchmark itself still sends model requests and records timing and usage. No client geolocation lookup. Network peers can see your source address.

Enter or Y at the public upload prompt publishes results. N skips publication. The grader has already received the answers. Private speed submissions require Y. Type `V` to inspect the JSON. The wizard checks paper availability. In the development build, public interactive speed tests request tickets per pair and send the plan and preview digest before the upload prompt. Full telemetry includes pre-test and post-test settings. Skipping publication leaves these requests in place. Speed-only runs save locally if the station cannot issue tickets. Public exams default to https://ai.tarnik.au and send settings, final answers and usage for grading. Unattended runs do not publish public results. Private station smoke checks may include tool calls. The client requests a forecast for the selected paper, section and output limit. A pause contacts the grader. Keep job directories and session.json private. They can contain session cookies, resume credentials, timing, a configuration digest and speed receipts. Use only a trusted station. HTTP on a private network is unencrypted. Model, account, submission and station credentials serve separate purposes.
