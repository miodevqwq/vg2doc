# vg2doc · 视频攻略转图文攻略

把一段游戏视频攻略，自动转成论坛时代那种**能扫、能存、能打印的一页图文**。

自动切章节 → 挑关键帧 → 看图写图注 → 合成单页 HTML。取帧和排版都在你的浏览器里完成，
只有「语音识别 / 看图 / 成文」这三步调用你自己填的模型接口。

![生成的图文攻略](docs/images/result-top.png)

---

## 为什么做这个

一个 RPG 攻略动辄 40 分钟视频，可你真正需要的大概就 30 条操作。
论坛时代的图文攻略一页纸扫完就能用，后来没人做了——不是需求消失，而是**做图文的成本太高**：
要在几十分钟素材里挑出那 20 张能说明问题的截图，一张张裁、一张张写说明、再排版。

这个工具把那部分成本干掉。

## 效果

| 视频原片 | 生成的图文 |
| --- | --- |
| 8 分钟、488 秒、95MB | 20 步、20 张图、单页 HTML |
| 需要拖进度条反复找 | 从上往下扫，三秒定位 |

实测：一条 8 分钟视频，端到端约 3 分钟，模型费用 **0.09 元**。

![图文攻略底部：图注带时间戳](docs/images/result-bottom.png)

## 它比"随便截图"好在哪里

- **切分不是按时间均分**：把解说稿按内容切成「章节 → 步骤」，一步只讲一个动作。
- **取帧不是固定间隔截**：先做场景检测找切换点，再用「清晰度 × 曝光 × 色彩丰富度」打分排序，
  糊的、过曝的、几乎纯色的标题卡会被淘汰，并用感知哈希去掉重复帧。
- **图注是看着图写的**：每张候选帧先交给视觉模型描述真实画面（场景、朝向、交互物、屏幕上的字），
  这些描述再喂给写攻略的模型。所以图注能写到"屏幕上显示着'指纹石盾'的道具提示"这种粒度，
  而不是照抄解说里的"往右走"。
- **成品是单文件 HTML**：图片 base64 内嵌，离线能看、能打印、能直接发人，不用图床。

## 快速开始

### 方式一：网页版（最简单，适合本地视频）

直接用浏览器打开 [`web/vg2doc.html`](web/vg2doc.html)，填一个 API Key，选视频文件，点生成。

- 单文件，零安装，取帧和排版全在本地跑。
- 默认接 **DeepSeek**（一个 key 通用成文 / 看图 / 语音识别），也可以在「高级」里换任何
  OpenAI 兼容接口，甚至给三个服务分别配地址和 key。

![界面](docs/images/ui.png)

### 方式二：命令行（适合批量、走 ffmpeg，HEVC 也能解）

```bash
python -m venv .venv && .venv/Scripts/activate      # Windows
pip install -r requirements.txt
python -m vg2doc "https://b23.tv/xxxx" -o out/my-guide
```

产物在 `out/my-guide/`：`guide.html` + `assets/` + 中间产物 `storyboard.json`。

常用参数：

```bash
python -m vg2doc <链接或本地文件> -o out/名字 \
  --api-key sk-xxx \
  --max-height 720 \
  --whisper-model small \
  --max-frames 90
```

不想调模型，只想要个时间轴草稿：`--no-llm`。

### 方式三：贴 B 站链接（需要一个解析服务）

浏览器没法直接下载 B 站视频（CDN 校验 Referer、且不允许跨域读到字节），
所以需要一个只做「取直链」这一步的小服务：

```bash
python3 server/resolve.py --port 18800 --static-dir ./web
```

然后打开 `http://localhost:18800/`，页面和接口同源，不需要配任何东西。

这个服务**只取直链、从不转发视频字节**——视频始终由浏览器直连 B 站 CDN。
详见 [部署与使用指南](docs/使用指南.md)。

## 部署到公网

`server/resolve.py` 是纯标准库（Python 3.8+），不需要装任何第三方包：

```bash
# 服务器上
git clone <本仓库> /opt/vg2doc && cd /opt/vg2doc
bash server/deploy-ubuntu.sh        # 装成 systemd 服务，监听 80，开机自启
```

服务只暴露 4 个接口：

| 接口 | 说明 |
| --- | --- |
| `GET /` | 网页版 |
| `GET /health` | 健康检查 |
| `GET /challenge` → `POST /token` | 图形验证码换 1 小时令牌 |
| `GET /bili?url=…` | 取直链（需带令牌） |

想给朋友用又不想让他们做题：服务端加 `--no-auth`，网页版「高级」里勾「后端不鉴权」。

**开 HTTPS**：服务用标准库 `ssl` 直接监听 443，不需要 nginx。

```bash
sudo bash server/setup-https.sh 你的域名 你的邮箱
```

自动签 Let's Encrypt 证书、写进 systemd 单元、装续期钩子。
前置：域名已解析、80 端口公网可达、**443 已在安全组放行**。

被 Let's Encrypt 的共享域名配额挡住时，可以换 ZeroSSL/Google GTS/SSL.com，
具体命令见[使用指南](docs/使用指南.md#换一家-ca绕开-lets-encrypt-配额)。

## 工作流程

```
视频 ──┬─ 平台字幕（有就用）─┐
       └─ 语音识别（没有才跑）┴─ 转写稿
                                  │
             场景检测 + 均匀采样 ──┴─ 候选帧（打分、去重）
                                  │
                  视觉模型逐帧看图 ─┤─ 每帧一句画面描述
                                  │
            大模型切成「章节 / 步骤」┤─ 带画面描述挑图、写图注
                                  │
                             排版 ──┴─ 单页 HTML（图片内嵌）
```

## 已知限制

- **视频编码**：浏览器只能解 H.264。B 站不少 720p/1080p 是 HEVC，网页版会明确报错并提示换版本；
  命令行版不受影响（走 ffmpeg）。
- **平台**：网页版目前只接了 B 站；YouTube 需要额外的解析逻辑，尚未支持。本地文件随时可用。
- **时间轴精度**：DeepSeek ASR 只返回整段文本、无时间戳，所以按切片边界 + 按字数均分还原，
  是「句级近似」，够攻略用但不是逐字对齐。
- **它不能替你看懂游戏**：只能把视频里说过的整理好、把画面上看得见的描述出来。

## 目录结构

```
vg2doc/
├── web/vg2doc.html        # 网页版（单文件）
├── server/
│   ├── resolve.py         # 解析服务：只取直链（纯标准库）
│   ├── worker.js          # 同一功能的 Cloudflare Worker 版
│   └── deploy-ubuntu.sh   # 一键部署
├── vg2doc/                # 命令行版
│   ├── acquire.py         # 下载 / 本地文件 / 抽音轨
│   ├── transcribe.py      # 字幕解析 + whisper
│   ├── frames.py          # 场景检测 / 抽帧 / 打分
│   ├── vision.py          # 视觉标注
│   ├── outline.py         # 结构化（带画面描述挑图）
│   ├── render.py          # HTML 排版
│   └── cli.py
├── tests/                 # 单测 + 浏览器端到端
└── docs/
    ├── 使用指南.md
    ├── 实现笔记.md        # 架构细节与踩坑记录
    └── 推广文案.md
```

## 测试

```bash
python tests/smoke.py          # 字幕→结构化→渲染，无外部依赖
python tests/test_llm.py       # mock LLM，验证脏输出容错
node   tests/web_core.test.js  # 网页版核心逻辑（28 项）
node   tests/worker_test.js    # Worker 逻辑（11 项）
node   tests/web_e2e.js        # 浏览器端到端（19 项，需 Edge + 本地视觉服务）
```

## 免责声明

本工具为免费开源软件，仅提供格式转换功能。
使用本工具所处理内容的版权责任，由使用者自行承担。
请遵守原视频作者与相关平台的授权条款。

## License

MIT
