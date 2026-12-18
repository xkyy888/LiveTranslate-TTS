# LiveTranslate-TTS（语音播报定制版）

> 本仓库是 [TheDeathDragon/LiveTranslate](https://github.com/TheDeathDragon/LiveTranslate) 的二次开发分支。原项目采用 MIT 协议，版权归原作者所有（详见 [LICENSE](LICENSE)）。本分支在原项目基础上新增了**实时语音播报**功能，原项目功能与用法见 [README_original.md](README_original.md)。

## 新增功能

| 功能 | 说明 |
|---|---|
| 实时播报译文 | 翻译结果生成后自动用在线语音合成读出（自然男声/女声） |
| 自动识别男女声 | 分析原始音频基频判断说话人性别，自动切换对应性别的播报音色；也可在设置中固定男声/女声/关闭 |
| 简洁模式 | 快捷键一键隐藏所有面板，只保留字幕窗口，再按恢复 |
| 防回环处理 | 播报期间暂停收音，避免把自身的播报声音再次翻译 |

新增/改动的主要文件：

- `tts_engine.py`（新增）：语音合成、基频性别判断、内存播放、播报线程
- `main.py`：接入播报引擎、音频性别分析、译文回调播报、简洁模式快捷键
- `control_panel.py`：设置面板新增「语音播报」选项
- `config.yaml`：新增 `tts` 配置段
- `packaging/livetranslate_custom.spec`：打包配置

## 直接使用（免编译）

`app/` 目录是已打包好的 Windows 程序：进入 `app/`，双击 `LiveTranslate-TTS.exe` 即可运行（需与 `_internal` 目录放在一起）。整个 `app` 文件夹可拷贝到任意 Windows 电脑使用。

> 首次运行需联网下载语音识别模型（约 230MB，程序向导弹窗自动处理）；播报使用微软免费在线语音服务，断网时字幕照常显示但不发声。

## 从源码运行 / 重新打包

沿用原项目的依赖与构建方式，另需额外安装：

```bash
pip install edge-tts pygame
```

打包配置见 `packaging/livetranslate_custom.spec`。

## 说明

- 语音识别、翻译沿用原项目逻辑；本分支只增加了「译文播报」这一环。
- 播报音色默认自动判断，不准时可在 设置 → 常规 → 语音播报 中改为固定男声或女声。
- 本项目仅供个人学习与研究使用，请遵守原项目及相关服务条款。

## License

原项目 [MIT License](LICENSE)。本分支的新增代码同样遵循 MIT 协议。
