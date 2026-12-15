# 第三方组件与许可声明

本项目自身代码以 MIT 许可发布（见 `LICENSE`）。运行时会使用下列第三方组件，
它们各自遵循自己的许可，与本项目的 MIT 许可相互独立。

## 语音识别模型

| 项 | 内容 |
|---|---|
| 名称 | SenseVoice Small（sherpa-onnx 导出格式） |
| 作者 | FunAudioLLM / 阿里巴巴（Alibaba Group） |
| 许可 | FunASR Model Open Source License Agreement v1.1 |
| 许可地址 | https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE |
| 权重来源 | https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17 |

按该协议第 2.2 条，使用、复制、修改、分发时**必须标注来源与作者，并保留模型名称**。
本项目在 `models/sensevoice/LICENSE.md` 中保留了对应声明，请勿删除。

## FFmpeg

| 项 | 内容 |
|---|---|
| 名称 | FFmpeg 9.1 essentials build |
| 构建来源 | https://www.gyan.dev/ffmpeg/builds/ |
| 许可 | **GPL v3**（该构建启用了 `--enable-gpl --enable-version3`，含 libx264） |
| 许可全文 | `third_party/ffmpeg/LICENSE.txt` |
| 源码地址 | https://ffmpeg.org/download.html · https://git.ffmpeg.org/ffmpeg.git |

绿色发行包内附带了 `ffmpeg.exe` / `ffprobe.exe`。它们是独立可执行文件，通过命令行调用，
与本项目代码构成聚合而非衍生作品。若你需要自行编译，请参考上面的源码地址。

## Python 运行时（绿色包内含）

| 项 | 内容 |
|---|---|
| 名称 | Python 3.10.11（Windows embeddable 包） |
| 许可 | PSF License Agreement |
| 许可全文 | 绿色包内 `python/LICENSE.txt` |

## Python 依赖

| 组件 | 版本 | 许可 |
|---|---|---|
| sherpa-onnx | 2.0.4 | Apache-2.0 |
| FastAPI | 0.162.5 | MIT |
| Starlette | 1.7.0 | BSD-3-Clause |
| Uvicorn | 0.54.0 | BSD-3-Clause |
| Pydantic | 2.14.4 | MIT |
| pydantic-core | 2.50.5 | MIT |
| NumPy | 2.2.6 | BSD-3-Clause |
| python-multipart | 0.0.32 | Apache-2.0 |

上述组件的许可文本随 wheel 一并分发，绿色包内位于
`pylibs/<包名>-<版本>.dist-info/licenses/`。

## 说明

本项目为独立实现，未包含任何商业剪辑软件的代码、素材或模型。
功能上的相似（自动剪气口、字幕、按句拆分）属于通用剪辑需求，不涉及代码复用。
