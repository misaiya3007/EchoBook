# 回声簿 · 本地练歌机

一个只保留核心流程的 Windows 本地 K 歌工具：选择本地完整版音乐，在本机分离伴奏，然后用歌曲信息联网匹配同步歌词，最后进入带滚动歌词的播放器。

## 默认流程

1. 选择本地 MP3、WAV、FLAC、M4A、AAC 或 OGG 文件。
2. 确认歌曲名称、歌手和专辑。文件名形如 `歌手 - 歌名.mp3` 时会自动拆分。
3. Demucs 在本机生成 `伴奏.wav` 和 `人声.wav`，不会加载 Whisper，也不会做语音识别。
4. 应用仅向 LRCLIB 发送曲名、歌手、专辑和时长，匹配带时间轴的 LRC。
5. 播放伴奏并按同一时间轴滚动歌词；可切换人声参考、校准歌词时间和打开成品文件夹。

若第一次没有匹配到歌词，可以修改歌曲信息后重新联网匹配，不会再次执行伴奏分离。

## 运行

最简单的方式是双击：

```text
Start-EchoBook.cmd
```

首次运行会自动安装本地环境，之后会直接打开浏览器。也可以手动安装本地引擎：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install-engine.ps1
```

启动应用：

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

访问 `http://127.0.0.1:4173`。

## 迁移到其他电脑

运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build-release.ps1
```

会在 `release/` 中生成 `EchoBook-Windows-Portable.zip`。压缩包只包含最终程序和一键安装启动脚本，不包含当前电脑的歌曲、任务缓存、成品、虚拟环境或模型。复制到另一台 64 位 Windows 10/11 电脑并完整解压，双击 `Start-EchoBook.cmd` 即可。首次运行需要联网下载运行环境。

## 成品位置

每首歌曲保存在项目根目录：

```text
outputs/歌曲名-时间-任务号/
├── 伴奏.wav
├── 人声.wav
├── 歌词.lrc          # 匹配成功时生成
├── 歌词.txt          # 匹配成功时生成
└── 制作结果.json
```

未匹配成功时会生成 `歌词未匹配.txt`，匹配成功后自动替换为 LRC 和纯文本歌词。

## 隐私与歌词来源

- 音频文件、分离后音轨和播放过程只在本机处理。
- 联网匹配会向 LRCLIB 发送歌曲名称、歌手、专辑和时长，不发送音频。
- LRCLIB 不需要 API Key；客户端请求会按其文档要求携带应用标识。
- 本地音频的使用权与联网歌词的许可是两件事。歌词仍可能受版权及服务条款约束，公开发布前需自行确认授权。

## 开发验证

```powershell
.\.venv\Scripts\python.exe -m py_compile engine\server.py engine\pipeline.py
node --check app.js
```
