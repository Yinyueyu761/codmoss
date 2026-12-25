---
name: qwen-tts-local
description: 在 Windows 上调用本地 Qwen3-TTS 配音，包括根据文字描述设计新音色、用预设音色朗读、用用户上传音频或语音直链克隆并复用音色。用于“配音｜…”、“配音帮助”或明确请求本地 Qwen 配音；不切换云端。
---

# Qwen 本地配音

**帮助**：用户只说 `配音帮助` 时，读取 仓库中的 `qwen-tts/使用帮助.md` 并回复。不要启动服务、下载参考音频、加载模型或推理。

**选模式**：

- `design`：用户用文字描述想要的声音，或对没有指定音色/模型的旁白提出表演要求。用 1.7B VoiceDesign；只有它接收自然语言 `instruct`。单纯设计新音色且未给台词时，`preview: true` 用固定试听句；若用户是要给某篇旁白配音但正文不明确，则询问原文，不用试听句替代。
- `preset`：用户指定现成的预设 `speaker`。用 0.6B CustomVoice，只选择音色和朗读原文；没有指定可用预设时使用 `capabilities` 列出选项。不要传提示词。
- `clone`：用户明确要求用上传/本地参考音频或语音直链克隆。用 0.6B Base，保存可复用 `voice.pt`；有目标朗读文本才合成，明确要试听但没有目标台词时用 `preview: true`。参考音频逐字稿与新台词是两个字段；没提供逐字稿就提取 x-vector，不编造逐字稿。
- `clone-say`：用户要求复用本技能的 `voice.pt` 或明确指定原 Qwen 已保存的音色。不自动提取新参考，不传提示词。

**分离与映射**：从此次请求、用户指明的上下文或文件提取一份确切原文。把表演原话放 `performance_request`，按需要分别整理各段的 `role`, `tone`, `pace`, `emphasis`, `pause_after_ms`。只拆分不改字，分段拼接须和原文完全相同；把原句重音留在参数中，别用符号或读白改原文。`design` 可将末句单独分段后描述重音，但不要把本来只是整句表演的要求伪装成逐词精确控制；分段音色也可能漂移。必要时保留同段，用自然语言指明末句即可。只有**段间新增静音**有毫秒级控制；在支持的模式把语气、语速和重音标为引导。若指定了基础模型，保留其选择，直说模型不支持的效果，不擅自切换路线。

**执行**：先从当前项目根目录（若全局安装则从 `$env:CODMOSS_REPO`）定位 `$repo`，确认有 `qwen-tts/scripts/run_qwen_tts.py` 和配置文件，再读 [任务请求格式](references/task-schema.md)。用文件工具将 UTF-8 请求保存到 仓库的 `qwen-tts/requests/` 下的唯一 JSON 文件（不要把原文或链接拼成 PowerShell 命令）。

```powershell
$config = Get-Content -LiteralPath (Join-Path $repo 'codmoss.local.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$env:CODMOSS_QWEN_ROOT = $config.qwen_root
$env:CODMOSS_FFMPEG = $config.ffmpeg
$py = $config.qwen_python
$cli = Join-Path $repo 'qwen-tts/scripts/run_qwen_tts.py'
& $py -B $cli validate --request $request
& $py -B $cli synth --request $request
```

先检查 `validate` 的实际映射和退出码；只有传入可执行的正式配音或克隆请求，才运行 `synth`。用户只要接口连通性和参数检查时运行 `probe` 或 `validate`，不运行 `synth`，不要访问原服务的 `/speakers` 或 `/tts`。独立入口不需要启动原 8199 服务，不改原启动脚本、模型目录或音色库，不下载权重，不切换生成服务。

**返回**：检查 `result.json`，对有声输出仅在 WAV 全文件解码通过后返回音频；同时给任务记录、可复用音色（若有），说明生效的实参和未实现的效果。仅保存克隆时说明没有合成试听。失败就报告失败原因和任务记录，不把未验证的音频当成完成。
