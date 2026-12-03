# circuit-svg-trace

把"AI 识别电路图"从**每次花 token 问云端 VLM**变成**本地一次 trace、LLM 只读 2K token 的 SVG 文本**:基于 [Limn](https://github.com/NairoDorian/Limn_Image_to_SVG)(Apache-2.0)+ 百度 [Unlimited-SVG](https://github.com/baidu/Unlimited-SVG) 的 GGUF 权重,把印刷/拍照电路图在本地追踪成结构化 SVG,RTX 4060 Ti 8G 上每张 8–11 秒,图像理解 **0 token**。

Local pipeline that traces printed/photographed circuit diagrams into structured SVG on your own GPU — zero image tokens, reproducible output, auditable geometry. Watermark removal → Limn/Unlimited-SVG trace → source-level audit → targeted crop re-tracing. No cloud, no API key.

**输出是候选证据,不是拓扑真理**:导线/矩形电阻/标注可靠;T 型与十字交叉的电气语义必须人工或确定性管线复核。

## 为什么:省 token、快、可复现

| 维度 | 云端 VLM 直接识别(GPT-4o / Claude / Qwen-VL API) | 本流程 |
|---|---|---|
| 图像理解成本 | 按张计费:同类云端识别 skill 自述 ¥0.02–0.20/张,Claude Opus 档标价达 $15/张;每次对话重复上传重复计费 | 本地 GPU 一次 trace,**0 token**;之后 LLM 只读 SVG 文本(约 2K tokens) |
| 速度 | API 往返 + 排队,数十秒起 | 本地 8–11 秒/张(RTX 4060 Ti),批量传文件夹即可 |
| 可复现性 | 同一张图多次提问答案漂移 | `--preset exact` 贪心解码,同图逐字节一致 |
| 结果形态 | JSON/文字描述,几何丢失,无法渲染核对 | 结构化 SVG:可渲染、可审计、可转 TikZ、可进 IR 下游 |
| 可靠性 | 前沿 VLM 在结构化工程图纸任务上准确率不足 60%(Enginuity benchmark, 2026) | 几何确定性输出 + 源码级审计清单;T/十字语义仍须人工复核(见「能力边界」) |

## 效果(诚实实测)

![demo](docs/demo-compare.png)

复杂差分放大电路(拍照灰底、两处 ±u_id/2 分式标注):去水印清洗 → trace 9.3 s(Q8 / RTX 4060 Ti)→ 124 元素 + 32 标注,`ended: end`。

无视觉源码审计 + 原图像素核对发现的缺陷与处置(逐条披露):
- **漏画**:输入端子到电源竖线的水平导线 1 根 → 按原图补画
- **多画**:电源圆内一条水平直径(原图无此笔画)→ 删除
- **下标误读 6 处**:Rc→Re(尾电阻)、u_0d→u_od、u_l1/u_l2/u_ld→u_i1/u_i2/u_id、i_b3→i_b1 / i_b3→i_b2 → 按字形像素 + 电路惯例修正
- **未动**:两处 u_id/2 分式标注的笔画位置与原图有出入,证据不足,保留模型原样并在此声明;i_F1、i_k2 经像素核对与原图一致(原图即此字形)

(演示原图为用户提供的教材照片,仅作效果演示;介意版权可换自绘电路图重跑,流程相同。)

## 特性

- 去水印预处理:按"到最近墨迹的距离"分离浅灰印章水印与抗锯齿,不二值化、不伤符号
- 多尺度追踪:整图 1x 出骨架,运放框/接地支路等小符号定向裁剪 3–5x 补追
- 无视觉核验:直接审计 SVG 源码(端子接触、悬空线端、符号解剖、计数对照),明显缺陷按同图既有模式补画并逐条披露
- 可复现:`--preset exact` 贪心解码,同图逐字节一致

## 环境要求

- Windows(Linux/macOS 理论可用,未验证)
- NVIDIA GPU:≥8GB 显存用 Q8_0(推荐);6GB 档用 Q4_K_M;纯 CPU 未验证、预期极慢
- 磁盘:~4.5GB(引擎 0.45GB + Q8 模型 3.8GB;Q4 档 ~2.9GB)
- Python 3.10+(`numpy` + `opencv-python-headless`,仅去水印脚本需要)

## 安装

### 一键(Windows PowerShell)

```powershell
git clone https://github.com/Yoki-cmd/circuit-svg-trace.git
cd circuit-svg-trace
./install.ps1            # 默认 Q8_0;小显存:./install.ps1 -Quant q4_k_m
```

脚本做的事:下载 Limn CLI(官方 prerelease)→ `limn engine install` → `limn models download` → pip 装 numpy/opencv。

### 手动

```bat
:: 1. 从 https://github.com/NairoDorian/Limn_Image_to_SVG/releases 下载 *_win-x64.zip,解压,把 limn.exe 加入 PATH
:: 2. 引擎与模型
limn engine install
limn models download q8_0
:: 3. Python 依赖
pip install numpy opencv-python-headless
```

**国内网络**:HF 直连可能被重置。改用镜像下载后导入:

```bat
python scripts/download_model_cn.py q8_0 --out %LOCALAPPDATA%\limn-models-staging
limn models import %LOCALAPPDATA%\limn-models-staging
```

引擎走 GitHub Releases,一般可直连;不行就挂代理或用 `gh release download`。

## 使用

```bat
:: 0. 有水印/灰底先清洗(纯白底电子导出图可跳过)
python scripts/clean_watermark.py input.png clean.png --trim-border

:: 1. 追踪(批量就传文件夹)
limn trace clean.png --preset exact --quant q8_0 -o out\

:: 2. 渲染核对(Edge headless;--screenshot 必须给原生 Windows 路径)
msedge --headless --disable-gpu --hide-scrollbars --window-size=1100,760 ^
  --screenshot='C:\full\path\render.png' "file:///C:/full/path/out/clean.svg"
```

产物:`out\clean.svg` + `out\clean.limn.txt`(tokens/耗时/elements/warnings;`ended: end` 为正常结束)。

完整工作流(放大倍数表、审计清单、补画规则、TikZ 转换、能力边界)见 **[SKILL.md](SKILL.md)**;从 SVG 反推电路拓扑见 [references/svg-topology-reading.md](references/svg-topology-reading.md)。

## 能力边界(实测)

- 可靠:导线、国标矩形电阻、空心端子、实心节点、标注文字(含下标)
- 全图尺度易丢:运放框内小三角/∞、接地符号、电阻体偶发缺漏 → 按 SKILL.md §3 裁剪补追、§5 审计补画
- 永不自动信:T/十字交叉的电气语义;稀疏图均分切块会诱发幻觉符号,禁止均分
- 显存不足会被静默截断:保持 ≥5GB 空闲,或 `--kv q8_0 --max-tokens 8000`

## 与同类项目的关系(2026-12 调研)

- **通用图→SVG 模型/工具**:[baidu/Unlimited-SVG](https://github.com/baidu/Unlimited-SVG)(本流程底座)、[StarVector](https://github.com/joanrod/star-vector)、vtracer/potrace——无电路语义,不做水印预处理、小符号补追与源码审计
- **电路图→网表的学术管线**:SINA(YOLO+CCL+GPT-4o)、RoCktNet、Hand-Drawn-Circuit-Diagram-Recognition 等——需自行训练检测器、多面向手绘图、输出 SPICE 网表而非可渲染 SVG,且多数仍依赖云端 API 做元件裁决
- **云端 VLM 识别 skill**(如 OpenClaw 的 circuit-diagram-recognition):按张计费、输出 JSON、无几何、不可复现
- **本项目**:电路专用 + 全本地 + agent skill 形态(去水印 / 多尺度补追 / 无视觉源码审计的完整工作流);据我们所知,这是 Unlimited-SVG 生态中第一个电路专用的本地追踪管线

## 许可与致谢

- 本仓库(Markdown/脚本):MIT © Yoki-cmd
- [Limn](https://github.com/NairoDorian/Limn_Image_to_SVG):Apache-2.0 © the Limn authors
- 模型权重 [baidu/Unlimited-SVG](https://github.com/baidu/Unlimited-SVG):MIT © Baidu;GGUF 转换:[Nairod785/Unlimited-SVG-GGUF](https://huggingface.co/Nairod785/Unlimited-SVG-GGUF)
- 本仓库不含任何 Limn/模型文件,仅引用其官方发布渠道
