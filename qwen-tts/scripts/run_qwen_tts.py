"""Independent Qwen TTS skill entry point (standard library until synthesis)."""
from __future__ import annotations

import argparse
import hashlib
import http.client
import ipaddress
import json
import msvcrt
import os
import socket
import shutil
import subprocess
import sys
import wave
from contextlib import ExitStack, contextmanager, closing, redirect_stdout
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
INSTALL = Path(os.environ.get('CODMOSS_QWEN_ROOT', ROOT / 'local')).expanduser().resolve()
FFMPEG = Path(os.environ.get('CODMOSS_FFMPEG') or shutil.which('ffmpeg') or 'ffmpeg.exe')
STOP = 64 * 1024 * 1024
PREVIEW = '你好，这是一段音色试听。请听听我的声音。'
KINDS = {
    'design': ('vd', 'Qwen3-TTS-12Hz-1.7B-VoiceDesign', 'voice_design'),
    'preset': ('cv', 'Qwen3-TTS-12Hz-0.6B-CustomVoice', 'custom_voice'),
    'clone': ('base', 'Qwen3-TTS-12Hz-0.6B-Base', 'base'),
    'clone-say': ('base', 'Qwen3-TTS-12Hz-0.6B-Base', 'base'),
}
FIELDS = {'mode', 'text', 'voice_description', 'performance_request', 'segments',
          'speaker', 'voice', 'language', 'reference_audio', 'reference_transcript',
          'reference_is_spoken_audio', 'preview', 'unsupported'}
SEG_FIELDS = {'text', 'role', 'tone', 'pace', 'pause_after_ms', 'emphasis', 'voice_description'}
STYLE = {'role': '角色', 'tone': '语气', 'pace': '语速', 'emphasis': '重音'}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def write_json(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    temp.replace(path)


def string(data, key, default='', max_len=2000):
    val = data.get(key, default)
    require(isinstance(val, str) and len(val) <= max_len and '\x00' not in val,
            f'{key} 必须是最多 {max_len} 字的文本')
    return val


def metadata():
    info = {}
    for mode, (_, name, expected) in KINDS.items():
        model = INSTALL / 'models' / name
        cfg = read_json(model / 'config.json')
        require(cfg['tts_model_type'] == expected, f'{name} 模型类型与配置不符')
        require(cfg['tts_model_size'] == ('1b7' if mode == 'design' else '0b6'),
                f'{name} 权重规格已变更，请先检查模型映射')
        talker = cfg['talker_config']
        for file in ('model.safetensors', 'speech_tokenizer/model.safetensors',
                     'speech_tokenizer/config.json', 'vocab.json', 'merges.txt'):
            require((model / file).is_file() and (model / file).stat().st_size > 0, f'缺少本地模型文件: {model / file}')
        info[mode] = {'model': str(model), 'type': expected, 'size': cfg['tts_model_size'],
                      'speakers': sorted(talker.get('spk_id', {})),
                      'languages': ['auto', *sorted(talker['codec_language_id'])]}
    return info


def local_voice(value):
    raw = Path(value)
    if not raw.is_absolute():
        require(raw.name == value and value not in ('.', '..'), '音色必须是名称或本技能的 voice.pt 绝对路径')
        raw = INSTALL / 'voices' / (value if raw.suffix.lower() == '.pt' else value + '.pt')
    path = raw.resolve()
    model_voices = (INSTALL / 'voices').resolve()
    tasks = (ROOT / 'tasks').resolve()
    require(path.suffix.lower() == '.pt' and path.is_file() and
            (path.parent == model_voices or (path.is_relative_to(tasks) and path.name == 'voice.pt')),
            '找不到保存的音色；可使用 Qwen 已保存的音色名，或本技能任务里的 voice.pt')
    return path


def link_parts(value):
    url = urlsplit(value)
    require(url.scheme == 'https' and url.hostname and not url.username and not url.password
            and url.port in (None, 443) and not url.fragment,
            '参考链接仅支持无需登录的 HTTPS 语音直链')
    return url


def plan(req, info):
    require(isinstance(req, dict), '请求必须为 JSON 对象')
    require(not (req.keys() - FIELDS), f'未知请求字段：{sorted(req.keys() - FIELDS)}')
    mode = string(req, 'mode', max_len=20)
    require(mode in KINDS, 'mode 只能为 design / preset / clone / clone-say')
    allowed = {'design': {'voice_description', 'preview'}, 'preset': {'speaker'},
               'clone': {'reference_audio','reference_transcript','reference_is_spoken_audio','preview'},
               'clone-say': {'voice'}}
    used = req.keys() & set.union(*allowed.values())
    require(not (used - allowed[mode]), f'{mode} 不支持字段：{sorted(used - allowed[mode])}')
    model = info[mode]
    language = string(req, 'language', 'auto', 24).strip().lower()
    require(language in model['languages'], f'不支持的语种：{language}')
    text = string(req, 'text', max_len=20000)
    require(not text or text.strip(), 'text 不能只有空白')
    preview = req.get('preview', False)
    require(type(preview) is bool and not (preview and text), 'preview 只能在未提供正文时使用，且必须为布尔值')
    actual = text or (PREVIEW if preview else '')
    require(actual or mode == 'clone', '需要原文；仅音色设计可用 preview=true 生成固定试听句')
    performance = string(req, 'performance_request')
    notes = req.get('unsupported', [])
    require(isinstance(notes, list) and all(isinstance(n, str) and n.strip() and len(n) <= 300 for n in notes),
            'unsupported 必须是限制说明的文本列表')
    notes = list(dict.fromkeys(notes))
    out = {'mode': mode, 'model': model['model'], 'language': language, 'unsupported': notes,
           'preview': preview, 'segments': []}
    style = string(req, 'voice_description')
    if mode == 'design':
        notes.append('自然语言音色和表演描述仅作引导，不保证固定语速、精确重音或跨段音色完全一致。')
    elif mode == 'preset':
        speaker = string(req, 'speaker', max_len=64).strip().lower()
        require(speaker in model['speakers'], f'请选择本地预设音色：{", ".join(model["speakers"])}')
        out['speaker'] = speaker
    elif mode == 'clone':
        ref = string(req, 'reference_audio', max_len=4096)
        transcript = string(req, 'reference_transcript', max_len=5000)
        attested = req.get('reference_is_spoken_audio', False)
        require(type(attested) is bool, 'reference_is_spoken_audio 必须为布尔值')
        if '://' in ref:
            require(attested, '仅接受用户允许使用的纯语音链接，不获取歌曲、配乐或混合媒体')
            link_parts(ref)
        else:
            p = Path(ref)
            require(p.is_absolute() and p.is_file(), '需要现有参考音频的绝对路径')
            ref = str(p.resolve())
        out.update(reference_audio=ref, reference_transcript=transcript if transcript.strip() else None,
                   x_vector_only_mode=not transcript.strip())
        if not transcript.strip():
            notes.append('未提供参考音频逐字稿：用 x-vector 提取说话人特征，相似度可能低于 ICL。')
    else:
        out['voice'] = str(local_voice(string(req, 'voice', max_len=1024)))
    segs = req.get('segments', [{'text': actual}] if actual else [])
    require(isinstance(segs, list) and len(segs) <= 150, 'segments 必须是最多 150 段的数组')
    styled = False
    for s in segs:
        require(isinstance(s, dict) and not (s.keys() - SEG_FIELDS), '分段字段不符合 schema')
        line = string(s, 'text', max_len=350)
        require(line.strip() and (mode != 'design' or len(line) <= 240),
                '分段不能为空；design 每段最多 240 字，其他模式最多 350 字，请在原文边界分段')
        gap = s.get('pause_after_ms', 0)
        require(type(gap) is int and 0 <= gap <= 5000, 'pause_after_ms 必须是 0–5000 的整数毫秒')
        segmented = {k: string(s, k, max_len=500) for k in STYLE if k in s}
        local = string(s, 'voice_description')
        styled = styled or bool(local.strip() or any(v.strip() for v in segmented.values()))
        args = {'text': line, 'language': language}
        if mode == 'design':
            chunks = [style, local, *(f'{STYLE[k]}：{v}' for k, v in segmented.items() if v.strip())]
            instruct = '；'.join(x.strip() for x in chunks if x.strip())
            require(instruct and len(instruct) <= 2000, '音色设计需要自然语言描述，单段 instruct 最多 2000 字')
            args['instruct'] = instruct
        elif mode == 'preset':
            args['speaker'] = out['speaker']
        out['segments'].append({'args': args, 'pause_after_ms': gap, 'performance': segmented})
    require(''.join(s['args']['text'] for s in out['segments']) == actual,
            '分段拼接与原文不完全一致；请保留所有标点、换行和空格')
    if mode != 'design' and (styled or performance.strip()):
        notes.append('本模式不接收表演提示：角色表演、语气、语速和重音不会传给模型；仅按指定音色朗读。')
    return out


def health(port):
    with closing(http.client.HTTPConnection('127.0.0.1', port, timeout=3)) as c:
        c.request('GET', '/health')
        r = c.getresponse()
        require(r.status == 200, f'/health 返回 HTTP {r.status}')
        data = json.loads(r.read(65536))
        require(data.get('service') == 'qwen3-tts' and data.get('ok') is True, '不是预期的 Qwen 服务')
        return data


def probe():
    info = metadata()
    try:
        live = {'status': 'connected', 'health': health(8199)}
    except (OSError, ValueError, http.client.HTTPException) as e:
        live = {'status': 'not_connected', 'detail': str(e)}
    return {'ok': True, 'checked_at': stamp(), 'normal_port_8199': live,
            'model_loaded_by_probe': False, 'synthesized': False, 'model_profiles': info}


def offline_env(task=None):
    sys.dont_write_bytecode = True
    cache = ROOT / 'cache'
    os.environ.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1',
                      HF_HOME=str(cache / 'hf'), TORCH_HOME=str(cache / 'torch'),
                      NUMBA_CACHE_DIR=str(cache / 'numba'), PYTHONDONTWRITEBYTECODE='1')
    if task:
        os.environ.update(TEMP=str(task), TMP=str(task), XDG_CACHE_HOME=str(cache))


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def stamp():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def fetch_reference(value, dest):
    url = link_parts(value)
    # Direct public HTTPS only. DNS is resolved once, and the connection is pinned to it;
    # normal TLS still authenticates the URL host. No proxy, redirects, cookies or credentials.
    family, kind, proto, _, addr = socket.getaddrinfo(url.hostname, 443, type=socket.SOCK_STREAM)[0]
    ip = ipaddress.ip_address(addr[0])
    require(ip.is_global and not ip.is_multicast, '参考链接必须指向公开语音文件')

    def connect(_address, timeout, _source_address):
        with closing(socket.socket(family, kind, proto)) as s:
            s.settimeout(timeout)
            s.connect(addr)
            return s.dup()

    with closing(http.client.HTTPSConnection(url.hostname, 443, timeout=20)) as connection:
        connection._create_connection = connect
        connection.request('GET', (url.path or '/') + ('?' + url.query if url.query else ''),
                           headers={'Accept': 'audio/*', 'Accept-Encoding': 'identity'})
        r = connection.getresponse()
        require(r.status == 200, f'语音直链返回 HTTP {r.status}；请提供可直接访问的音频或上传文件（不跟随跳转）')
        content = r.getheader('Content-Type', '').split(';', 1)[0].strip().lower()
        require(content.startswith('audio/') and 'mpegurl' not in content and 'playlist' not in content,
                '链接未返回单个音频；不从视频、网页或播放列表提取')
        require(r.getheader('Content-Encoding', 'identity').lower() == 'identity', '不接受压缩编码的媒体响应')
        length = r.getheader('Content-Length')
        require(length is None or 0 < int(length) <= STOP, '参考音频超出 64 MiB 或为空')
        copy_limited(r, dest)


def copy_limited(src, dest):
    n = 0
    with dest.open('xb') as f:
        while data := src.read(65536):
            n += len(data)
            require(n <= STOP, '参考音频超出 64 MiB')
            f.write(data)
    require(n > 0, '参考音频为空')


def run_ffmpeg(extra):
    r = subprocess.run([str(FFMPEG), '-hide_banner', '-nostdin', '-v', 'error', '-xerror', *extra],
                       capture_output=True, timeout=90)
    require(r.returncode == 0, 'FFmpeg 检查失败：' + r.stderr.decode('utf-8', 'replace')[-600:])


def wav_info(path):
    with wave.open(str(path), 'rb') as f:
        n, sr, ch = f.getnframes(), f.getframerate(), f.getnchannels()
        require(n > 0 and sr > 0 and ch == 1 and f.getsampwidth() == 2, '输出不是有效的单声道 PCM16 WAV')
        count = payload = 0
        while data := f.readframes(65536):
            count += len(data)
            payload |= any(data)
        require(count == n * 2 and payload, 'WAV 为空、截断或全静音')
    return {'sample_rate': sr, 'channels': ch, 'frames': n, 'duration_seconds': n / sr}


def reference_audio(resolved, task):
    src = resolved['reference_audio']
    raw, normalized = task / 'reference.media', task / 'reference.wav'
    try:
        if '://' in src:
            fetch_reference(src, raw)
        else:
            with Path(src).open('rb') as f:
                copy_limited(f, raw)
    except Exception:
        raw.unlink(missing_ok=True)
        raise
    # Bound decoded input and reject long audio rather than silently trimming it.
    run_ffmpeg(['-protocol_whitelist', 'file', '-format_whitelist', 'wav,mp3,mov,ogg,flac,aac,matroska,webm,aiff',
                '-i', str(raw), '-map', '0:a:0', '-vn', '-sn', '-dn', '-ac', '1', '-ar', '24000',
                '-c:a', 'pcm_s16le', '-t', '60.1', str(normalized)])
    meta = wav_info(normalized)
    require(3 <= meta['duration_seconds'] <= 60, '请提供 3–60 秒清晰、单人、无背景音乐的参考语音')
    return normalized, dict(meta, input_sha256=sha(raw), normalized_sha256=sha(normalized), path=str(normalized))


@contextmanager
def job_lock():
    with (ROOT / '.inference.lock').open('a+b') as f:
        f.seek(0, 2)
        if not f.tell():
            f.write(b'0')
            f.flush()
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as e:
            raise ValueError('另一个本技能任务正在推理，请等它结束') from e
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def generate(model, mode, args, items=None):
    if mode == 'design':
        return model.generate_voice_design(**args)
    if mode == 'preset':
        return model.generate_custom_voice(**args)
    return model.generate_voice_clone(**args, voice_clone_prompt=items)


def work(resolved, task, result):
    mode = resolved['mode']
    ref = None
    if mode == 'clone':
        ref, result['reference'] = reference_audio(resolved, task)
    import torch
    from qwen_tts import Qwen3TTSModel

    require(torch.cuda.is_available(), '正式配音需要可用的 CUDA 环境')
    model = Qwen3TTSModel.from_pretrained(
        resolved['model'], device_map='cuda:0',
        dtype=torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16,
        attn_implementation='sdpa', local_files_only=True)
    items = None
    if mode == 'clone':
        items = model.create_voice_clone_prompt(ref_audio=str(ref), ref_text=resolved['reference_transcript'],
                                                x_vector_only_mode=resolved['x_vector_only_mode'])
        voice = task / 'voice.pt'
        temp_voice = task / 'voice.tmp'
        try:
            torch.save({'items': [asdict(x) for x in items]}, str(temp_voice))
            temp_voice.replace(voice)
        finally:
            temp_voice.unlink(missing_ok=True)
        result['voice'] = str(voice)
        write_json(task / 'voice.json', dict(path=str(voice), sha256=sha(voice),
                   mode='x-vector' if resolved['x_vector_only_mode'] else 'ICL',
                   reference=result['reference'], created_at=stamp()))
    elif mode == 'clone-say':
        from qwen_tts import VoiceClonePromptItem

        saved = torch.load(resolved['voice'], map_location='cpu', weights_only=True)
        require(isinstance(saved, dict) and isinstance(saved.get('items'), list) and saved['items'],
                '音色文件必须包含非空的 items 列表')
        items = [VoiceClonePromptItem(**item) for item in saved['items']]
    if not resolved['segments']:
        return
    import numpy as np
    import soundfile as sf

    sr = None
    output = task / 'audio.wav'
    partial = task / 'audio.partial.wav'
    try:
        with ExitStack() as stack:
            for seg in resolved['segments']:
                wavs, rate = generate(model, mode, seg['args'], items)
                pcm = np.asarray(wavs[0], dtype=np.float32)
                rate = int(rate)
                require(pcm.ndim == 1 and pcm.size and np.isfinite(pcm).all() and rate > 0,
                        '模型返回了无效音频')
                require(sr is None or rate == sr, '同一音频的各段采样率不同')
                if sr is None:
                    sr = rate
                    audio = stack.enter_context(sf.SoundFile(str(partial), 'w', samplerate=sr,
                                                             channels=1, subtype='PCM_16'))
                gap = round(sr * seg['pause_after_ms'] / 1000)
                audio.write(pcm)
                if gap:
                    audio.write(np.zeros(gap, dtype=np.float32))
        checked = wav_info(partial)
        run_ffmpeg(['-protocol_whitelist', 'file', '-i', str(partial), '-map', '0:a:0', '-f', 'null', '-'])
        digest = sha(partial)
        partial.replace(output)
        result.update(audio=str(output), playback_check=dict(checked, ffmpeg_full_decode=True, sha256=digest))
    finally:
        partial.unlink(missing_ok=True)


def synth(req):
    require(FFMPEG.is_file(), f'找不到本地 FFmpeg：{FFMPEG}')
    resolved = plan(req, metadata())
    task = ROOT / 'tasks' / (datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + resolved['mode'] + '-' + uuid4().hex[:8])
    task.mkdir(parents=True)
    result_path = task / 'result.json'
    result = {'status': 'running', 'started_at': stamp(), 'mode': resolved['mode'],
              'task': str(task), 'unsupported': resolved['unsupported'], 'record': str(result_path), 'audio': None}
    write_json(task / 'request.json', req)
    (task / 'source.txt').write_bytes(req.get('text', '').encode('utf-8'))
    if resolved['preview']:
        (task / 'preview.txt').write_text(PREVIEW, encoding='utf-8')
    write_json(task / 'plan.json', resolved)
    write_json(result_path, result)
    offline_env(task)
    try:
        with job_lock(), redirect_stdout(sys.stderr):
            work(resolved, task, result)
        result['status'] = 'complete'
    except (Exception, SystemExit, KeyboardInterrupt) as e:
        result.update(status='failed', error=f'{type(e).__name__}: {e}')
    finally:
        result['finished_at'] = stamp()
        write_json(result_path, result)
    return result


def main():
    p = argparse.ArgumentParser(description='Qwen 本地配音独立入口')
    sub = p.add_subparsers(dest='cmd', required=True)
    sub.add_parser('help', help='显示用户用法，不启动任何模型')
    sub.add_parser('capabilities', help='读取本地参数，不启动模型')
    sub.add_parser('probe', help='无模型检查并连接本机回环健康接口')
    for cmd in ('validate', 'synth'):
        sub.add_parser(cmd, help='只校验' if cmd == 'validate' else '正式执行（调用 GPU）').add_argument('--request', type=Path, required=True)
    a = p.parse_args()
    try:
        if a.cmd == 'help':
            print((ROOT / '使用帮助.md').read_text(encoding='utf-8-sig'))
            return 0
        if a.cmd == 'probe':
            result = probe()
        elif a.cmd == 'capabilities':
            result = metadata()
        elif a.cmd == 'validate':
            result = plan(read_json(a.request), metadata())
        else:
            result = synth(read_json(a.request))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(result.get('status') == 'failed')
    except (Exception, SystemExit) as e:
        print(json.dumps({'status': 'failed', 'error': f'{type(e).__name__}: {e}'}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
