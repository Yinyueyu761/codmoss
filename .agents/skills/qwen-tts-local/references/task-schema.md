# 任务请求格式

公共字段：`mode`、`text`（原文）、`language`（默认 `auto`，可用 `capabilities`）、`performance_request`（表演原话，仅记录）、`unsupported`（未能映射的效果说明数组）、`segments`（可选）。不要把原文和描述混在同一个字段。`segments` 未提供时用一段；需要分段时，逐段 `text` 按原顺序拼接必须与正文完全一致，包括标点、换行和空格。`design` 每段最多 240 字，其他朗读模式 350 字。`pause_after_ms` 是该段音频之后额外加的静音，取值 0–5000，默认不添加（模型本身还可能产生静音）。

```json
{
  "mode": "design",
  "text": "灯亮了。别回头。",
  "performance_request": "用沉稳、稍慢的语气，最后一句加重。",
  "voice_description": "同一个声音，沉稳，语速稍慢",
  "segments": [
    {"text": "灯亮了。", "role": "旁白", "pause_after_ms": 300},
    {"text": "别回头。", "role": "旁白", "emphasis": "整句比上一句更坚定、清晰"}
  ]
}
```

- `design`：`voice_description` 是全局角色/音色描述；可加分段 `voice_description`、`role`、`tone`、`pace`、`emphasis`。这些字段只转成自然语言提示词。单纯选新音色、没有原文时，`preview: true`。
- `preset`：`speaker`（例如 `vivian`）；不填 `voice_description`。可以在 `performance_request` 记录原要求，并在 `unsupported` 列出没法实现的效果。
- `clone`：`reference_audio` 是用户提供的音频绝对路径或公开 HTTPS 音频直链。网络参考只在用户提供、可使用且明确是无配乐的纯语音时设置 `reference_is_spoken_audio: true`；不是直链、媒体属性不明或有背景音乐时，请用户直接提供干净语音文件。`reference_transcript` 可选；仅提取音色无需 `text`，要听试听可加 `preview: true`，要念指定文本则填 `text`。
- `clone-say`：`voice` 是本技能克隆产物 `voice.pt` 的绝对路径，或本地 Qwen 已保存的音色名；另填 `text`。

产物路径由脚本生成，不接受输入自定义输出路径。`request.json` 是请求，`source.txt` 是未经修改的原文，`preview.txt` 是固定试听词（若有），`plan.json` 是参数映射及限制，`result.json` 是状态及音频解码检查。详细本机映射见 [local-api.md](local-api.md)。
