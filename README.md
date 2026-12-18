# 口播流水线

本地跑的口播视频剪刀：**自动删气口 → 识别字幕 → 原画面直剪 → 烧字幕出片**。

不上传任何音视频，不联网也能用，没有时长限制、没有会员门禁。

## 它做什么

| 能力 | 说明 |
|---|---|
| 气口剪除 | 自动找出说话之间的停顿，按设定保留多少毫秒，其余剪掉 |
| 语音识别 | SenseVoice（本地 CPU 推理，中英日韩粤） |
| 字幕 | 按语义断句，输出 SRT + ASS，字幕时间轴自动跟剪后时间对齐 |
| 原画面直剪 | 视频按气口剪接，保留原分辨率/帧率，音画同一条表达式，天然同步 |
| 语段编辑 | 拆分（精确到字）、合并下句、微调时间、整段剪掉 |
| 口癖清理 | 一键删掉整句「嗯/呃/那个」，句首口头禅按 token 时间戳精确切掉，相邻重复句标「疑似重复」等你确认 |
| 发布前体检 | 扫极限词/站外导流/医疗金融承诺，查字幕显示时长与宽度、响度（EBU R128）、长片是否该拆条，给 0-100 分 |
| 剪后试听 | 改完语段直接听剪后效果，不用先导出。视频任务画面保留原视频、声音走剪后 |
| 拆条 | 打切片点，一次导出多条独立成片，每条字幕从 0 重新计时 |

## 快速开始

### 方式一：下载绿色包（Windows，最省事不用装任何东西）

下载 [koubo-pipeline-win64.zip](https://github.com/jiangbian365/koubo-pipeline/releases/latest/download/koubo-pipeline-win64.zip)（约 280MB），解压到任意目录，双击 `run.bat`。

不需要 Python、不需要 ffmpeg、不需要联网（模型和解释器都在包里）。

### 方式二：从源码跑（Windows）

1. 装 Python 3.10+（勾选 Add Python to PATH）
2. 装 ffmpeg：`winget install Gyan.FFmpeg`
3. 双击 `run.bat`

脚本会自动建虚拟环境、装依赖（自动尝试阿里云/清华镜像，失败回落官方源）、下模型（约 230MB，只需一次），然后打开 http://127.0.0.1:8765

也可以手动跑：

```bash
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m koubo.setup      # 下载 SenseVoice 模型
.venv\Scripts\python -m uvicorn app:app --host 127.0.0.1 --port 8765
```

### 方式三：Linux

下载 [koubo-pipeline-src.tar.gz](https://github.com/jiangbian365/koubo-pipeline/releases/latest/download/koubo-pipeline-src.tar.gz)，或直接 `git clone` 本仓库，效果一样。

```bash
sudo apt install python3 python3-venv ffmpeg fonts-noto-cjk   # Debian/Ubuntu
tar -xzf koubo-pipeline-src.tar.gz && cd koubo-pipeline
./run.sh
```

`run.sh` 会自动建 venv、装依赖、下模型，然后起服务。装完中文字体后，字幕默认字体是 `Noto Sans CJK SC`（前端会按平台自动切换，Windows 用微软雅黑）。

硬件编码在 Linux 上走**两路探测**，都实跑一帧验证过才用：

| 硬件 | 编码器 | 前提 |
|---|---|---|
| NVIDIA | `h264_nvenc` | 装好驱动，`nvidia-smi` 能跑 |
| AMD / Intel 核显 | `h264_vaapi` | 有 `/dev/dri/renderD*`，当前用户在该设备上有读写权限 |

都不满足就回落 `libx264`，结果一样，只是慢一些。VAAPI 需要把字幕在 CPU 上烧完再上传显卡，这条链路已经在滤镜里按 `format=nv12,hwupload` 接好了。

## 使用流程

1. 拖入音频或视频（wav / mp3 / m4a / mp4 / mov）
2. 等识别完，时间轴上蓝块是语音、灰块是要剪掉的气口
3. 调「气口保留」（0 = 全删，250ms = 默认，越大越松弛）
4. 语段表里逐条改错字、删口误、拆分合并
5. 选「视频输出」为原画面直剪，勾导出

## 导出文件在哪里

产物固定在**程序目录下的 `work` 文件夹**，不会写到系统目录或临时目录。每个任务一个 ID 子目录：

```
<程序所在目录>\work\<任务ID>\out\
```

程序在哪，`work` 就在哪：

| 程序放在哪里 | 导出文件在 |
|---|---|
| `D:\软件\` 解压 | `D:\软件\口播流水线\work\<任务ID>\out\` |
| 解压到桌面 | `C:\Users\<用户名>\Desktop\口播流水线\work\<任务ID>\out\` |
| 源码运行在 `D:\koubo\` | `D:\koubo\work\<任务ID>\out\` |

一次导出包含这些文件：

```
xxx_成片.wav / .mp3        剪好的音频
xxx_字幕.srt / .ass        字幕（时间轴已对齐剪后）
xxx_成片.mp4               烧字幕成片
xxx_剪辑决策.json           剪了哪些段、保留了哪些区间，可复查
```

`xxx` 是你上传的素材名（不带扩展名）。语段上打了切片点时会拆成 `xxx_第1条`、`xxx_第2条`。

### 三点注意

- **别解压到 `C:\Program Files`**：那里没有写入权限，上传素材和导出都会失败。放 `D:\` 下或桌面都行
- **上传的素材也会存一份**在 `work\<任务ID>\src\`，是复制不是引用，所以任务目录里既有原素材也有成品
- **删掉程序目录，产物也一起没了**，因为 `work` 就在程序目录里面。想长期保存就用网页「导出结果」里的链接另存一份，文件会落到浏览器默认下载目录

## 参数说明

| 参数 | 默认 | 说明 |
|---|---|---|
| 气口保留 | 250ms | 每处停顿最多留多久，0 会让节奏非常紧 |
| 最短气口 | 280ms | 短于这个的停顿不算气口，避免把字切开 |
| 静音阈值 | 自动 | 按整条音频的能量分布自动算，也可手动拖 |
| 每行字数 | 18 | 字幕断行长度 |
| 画质 | 硬编 | Windows 走 nvenc/amf/qsv，Linux 走 nvenc/vaapi，都没有回落 libx264 |

## 关于视频编码

视频剪切无法用 `-c copy`，因为切点不落在关键帧上会出现黑帧和音画错位。本项目对画面和声音用同一条 `select` / `aselect` 表达式重编码，一次成片，不做中间文件拼接。

## 常见问题

**模型下载失败 / 很慢**
模型默认从 HuggingFace 官方地址下载，国内网络可能连不上，`hf-mirror.com` 也时有不稳定。可以自己指定镜像：

```bash
set KOUBO_MODEL_URL=https://你的镜像根地址
python -m koubo.setup
```

下载后把 `model.int8.onnx` 和 `tokens.txt` 放到 `models/sensevoice/` 即可，两个文件齐了就不会再下载。

**没有独立显卡能不能用**
能。硬编探测不到会自动回落 `libx264`（CPU 编码），只是慢一些，结果一样。

**导出很慢**
视频剪切必须重编码，无法 `-c copy`。有 NVIDIA/AMD/Intel 独显时会自动走硬件编码，快很多。

## 依赖与许可

本仓库代码为 MIT。用到的第三方组件各自遵循其许可，完整清单（版本、许可、源码地址）见
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。要点：

- [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) — Apache-2.0
- [SenseVoice](https://github.com/FunAudioLLM/SenseVoice) 模型 — FunASR Model License v1.1，**再分发需标注来源与作者、保留模型名称**
- FastAPI / Uvicorn / NumPy — MIT / BSD
- FFmpeg — 不随源码仓库分发（绿色包内含 GPLv3 构建，许可见 `third_party/ffmpeg/LICENSE.txt`）

模型不提交到仓库，由 `python -m koubo.setup` 从 HuggingFace 官方地址下载，
下载时会在模型目录写入许可声明。

## 支持这个项目

如果它帮你省下了剪辑时间，可以请我喝杯咖啡：

**https://ko-fi.com/ityunweilaogu**

不打赏也完全不影响使用——项目是 MIT，所有功能都完整开放，没有付费墙、没有时长限制。

## 声明

本项目是独立实现，与任何商业剪辑软件无关，未包含任何第三方软件的代码或素材。
"自动剪气口 + 字幕 + 按句编辑" 属于通用剪辑需求；实现方式（同表达式剪音视频、token 级拆字）
为本项目自行设计。
