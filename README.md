# CodMoss · 用 Codex 控制本地生图与配音

在 Codex 里说「生图，雨夜咖啡馆，横版」或「配音，用沉稳的纪录片语气读这段」，由技能把需求整理成提示词或分段表演指令，再交给本机 **MOSS-Image / ComfyUI** 或 **Qwen3-TTS**。这个仓库提供的是工作流、技能和调用脚本，不是整合包，也不包含模型权重。

## 两个技能

| 技能 | 能做什么 | 从这里开始 |
| --- | --- | --- |
| `moss-image-local` | MOSS 8 步文生图、SnapRef 角色一致性、姿势控制、公开参考图检索 | `$moss-image-local 生图帮助` |
| `qwen-tts-local` | 音色设计、预设朗读、音色克隆与复用；区分原文与表演指令 | `$qwen-tts-local 配音帮助` |

在 Codex 里打开**仓库根目录**，使用 `.agents/skills/` 下的仓库级技能；不要覆盖自己已安装的同名技能。如果 Codex 同时显示自己的版本和仓库版本，请选当前仓库中的版本。

## 安装与配置（Windows / PowerShell）

1. 把仓库克隆到有足够空间的目录，例如 D 盘的项目目录。两个组件可分别使用，不必共用 Python 环境。
2. 第一次使用时，把 [`codmoss.example.json`](codmoss.example.json) **另存为**仓库根目录的 `codmoss.local.json`，填入自己机器上的路径；不要上传本机配置。`comfyui_root` 指含 `python_embeded/` 和 `ComfyUI/` 的整合包根目录；`qwen_root` 指含 `models/` 的 Qwen 安装目录，`qwen_python` 是对应的 Python，`ffmpeg` 是 FFmpeg 可执行文件。
3. 在仓库根目录执行下面的无推理检查。只用其中一个组件时，仅运行对应的配置和命令。

```powershell
$c = Get-Content -LiteralPath .\codmoss.local.json -Raw -Encoding UTF8 | ConvertFrom-Json

$env:CODMOSS_COMFYUI_ROOT = $c.comfyui_root
$mossPython = Join-Path $c.comfyui_root 'python_embeded/python.exe'
& $mossPython -s -B -X utf8 .\moss\skill-v2\moss.py status

$env:CODMOSS_QWEN_ROOT = $c.qwen_root
$env:CODMOSS_FFMPEG = $c.ffmpeg
& $c.qwen_python -B -X utf8 .\qwen-tts\scripts\run_qwen_tts.py validate --request .\qwen-tts\examples\design.json
```

`status` 不启动 ComfyUI；离线不是报错。`validate` 读取本地模型配置，不加载权重或生成音频。想检查现有 Qwen 服务的健康接口，可以用 `probe`；这也不会启动服务。

## 1. MOSS-Image 生图

| 发给 Codex | 工作流 |
| --- | --- |
| `生图 雨夜咖啡馆，电影感，横版` | MOSS 文生图，8 步加速 |
| `同人设 换风衣，海边日落` | SnapRef 8 步，附同一个人的 1–4 张参考图 |
| `控姿 侧坐，窗边，竖版` | SnapRef 8 步，附人物参考与动作图，或选可用的图库姿势 |
| `控姿28 侧坐，窗边，竖版` | SnapRef 28 步，开启姿势控制 |
| `同人设28 换风衣，海边日落` | SnapRef 28 步，关闭姿势控制，只用人物参考 |
| `找图生图 红熊猫，森林插画` | 用公开关键词查参考图，核对来源后本地生成；用户附件不上传至搜索服务 |

28 步只在明确指定时启用，可用「姿势开 / 姿势关」覆盖默认选择。开启时深度控制结束点是 **0.50**；关闭时不提取深度、不加载深度 LoRA。8 步为 CFG 1，28 步为 CFG 4；两者使用 `euler / simple`，28 步不加载 8 步 LoRA。角色一致性和姿势贴合度仍需看实际成图。

### 手动工作流与 Codex 工作流分开

- **手动使用**：把 [`moss/workflows/comfyui/`](moss/workflows/comfyui/) 中的 JSON 作为**新工作流**导入 ComfyUI，重新选择模型、人物图和动作图，不覆盖自己的工作流。界面版 `snapref-28steps-pose.json` 是控姿接线版，不含一键开关；上表的开关指 Codex API 路线。
- **Codex 使用**：API 模板在 [`moss/workflows/`](moss/workflows/)。独立服务使用 `127.0.0.1:8189` 与仓库内的输入、输出和用户目录；个人 `8188` 只读检查队列，不提交任务、不释放显存、不关停。两个服务仍共享同一块 GPU，不建议同时跑。`生图帮助` 也会列出状态、缓存、记录和清理口令。
- **依赖**：需与模板匹配的 MOSS 模型、文本编码器、VAE、加速 LoRA，以及提供 `SnapRefMoss` 的 SnapRef 节点及适配器。桥接端使用 ComfyUI 内置 Python（Python 3.12+，需要 `psutil`、`requests`、`Pillow`）；把兼容的 SnapRef 节点**副本**放到 `moss/runtime/base/custom_nodes/ComfyUI-SnapRef-Moss/`，不要覆盖原安装或用链接代替。节点所需的适配器放在 ComfyUI 的 `models/snapref_moss/`。
- **控姿额外依赖**：原 ComfyUI 安装中的 `comfyui_controlnet_aux`、Depth Anything V2 Large 本地权重 `depth_anything_v2_vitl.pth`、MOSS 深度 LoRA `moss_image_color_depth_control.safetensors`。SnapRef 版本还必须兼容深度 LoRA 扩展后的参考输入通道。`comfyui-pose-gallery` 是可选项，有动作图时不用图库。实际模型名称以运行实例的节点菜单为准，不要为了对齐模板而移动或改名个人模型。
- **产物**：正式成图和回执在 `moss/jobs/`，独立 ComfyUI 的临时目录在 `moss/runtime/`。需要清理时先查看范围；不会自动清理。

## 2. Qwen3-TTS 配音

| 发给 Codex | 模式 | 支持范围 |
| --- | --- | --- |
| `配音 用沉稳的纪录片语气读这段：「……」` | 1.7B VoiceDesign | 语气、语速、重音可作自然语言引导，不保证精确控制 |
| `预设配音 用 Vivian 读：「……」` | 0.6B CustomVoice | 从已有预设音色中选择，只朗读原文 |
| `克隆音色 用附件里的干净人声` | 0.6B Base | 提取音色，保存可复用的 `voice.pt`；无台词时默认不生成试听 |
| `克隆配音 用已保存的音色读：「……」` | 0.6B Base | 复用本机可信音色，不附加 VoiceDesign 的风格指令 |

使用官方 `qwen-tts` Python SDK、匹配显卡的 CUDA 版 PyTorch、`numpy`、`soundfile` 和 FFmpeg。严格按 `qwen_root/models/` 下的目录名读取三套本地模型：`Qwen3-TTS-12Hz-1.7B-VoiceDesign`、`Qwen3-TTS-12Hz-0.6B-CustomVoice`、`Qwen3-TTS-12Hz-0.6B-Base`；不自动下载权重，不依赖启动原 8199 服务。语音克隆请使用自己有权限使用的参考音频；不要导入陌生来源的 `.pt` 文件。

段落拼起来必须与原文相同，`pause_after_ms` 控制段后的新增静音。查看[请求示例](qwen-tts/examples/design.json)和[任务格式](.agents/skills/qwen-tts-local/references/task-schema.md)。任务记录与通过解码校验的 WAV 写入 `qwen-tts/tasks/`，不覆盖个人音色库。

## 验证与许可

发布验证包括工作流结构、8/28 步姿势分支、配音参数测试和本地配置检查。**没有重新出图或合成音频**；28 步控姿和发布版 Qwen SDK 推理仍需在具备对应模型的环境实测，不能用结构或连通性代替成品验证。

仓库自有内容见 [MIT LICENSE](LICENSE)。基于 SnapRef 示例调整的工作流保留对应的 [Apache-2.0 许可证](licenses/SnapRef-Apache-2.0.txt)；第三方节点、模型和工具单独安装并按各自许可使用。上游文档：[ComfyUI](https://github.com/Comfy-Org/ComfyUI) · [Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS) · [ComfyUI ControlNet Aux](https://github.com/Fannovel16/comfyui_controlnet_aux)。
