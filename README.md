# circuit-svg-trace

Turn a photo of a circuit diagram into a structured SVG draft on your own GPU, in about 10 seconds. Review it before use.

这是一个可以给agent使用的电路识图skill，把印刷或拍下来的电路图,在本机追成可渲染、可审计的 SVG。RTX 4060 Ti 上大约 8–11 秒。底座是 [Limn](https://github.com/NairoDorian/Limn_Image_to_SVG) 与百度 [Unlimited-SVG](https://github.com/baidu/Unlimited-SVG),本仓库是去水印、多尺度补追和源码审计。产物是差不多能用的矢量初稿,可以接着改;使用前必须人工复核。效果如下:

![差分放大电路演示:左侧教材照片,右侧为人工改过的追踪 SVG](docs/demo-compare.png)

图内右侧字幕只写了耗时和元素数(Limn + Unlimited-SVG Q8,9.3 s,124 元素 / 32 标注)。画面是对照原图改过的:补上输入端子到电源竖线的一根水平导线,删掉电源圆内多出来的水平直径,并改正 6 处下标。导线和矩形电阻大体能当底稿。标注、下标,以及 T 型和十字交叉的电气含义,使用前必须人工复核;要据此列方程或判断拓扑时,连接关系也要逐段核对。改完仍在的错误见下方「效果」。

## 试跑

NVIDIA GPU(≥8GB 显存用 Q8_0,6GB 档用 Q4_K_M),磁盘大约 4.5GB。先按下方「安装」装好 Limn 与模型。

```bat
:: 有水印或灰底先清洗;纯白底电子导出图可跳过
python scripts/clean_watermark.py input.png clean.png --trim-border

limn trace clean.png --preset exact --quant q8_0 -o out\

start out\clean.svg
```

产物是 `out\clean.svg`,差不多能用的初稿。使用前必须人工复核,尤其是标注、下标、T/十字的电气语义,以及要拿来列方程或判断拓扑的连接关系。渲染截图、国内镜像和完整参数见下方「安装」「使用」。trace 之后 LLM 只读 SVG 文本,图像理解 0 token。

## 为什么:省 token、快、可复现

把电路图识别从每次上传给云端 VLM,变成本地一次 trace:同一张图 `--preset exact` 逐字节一致,之后对话只读约 2K token 的 SVG 文本。无云端、无 API key。

| 维度 | 云端 VLM 直接识别(GPT-4o / Claude / Qwen-VL API) | 本流程 |
|---|---|---|
| 图像理解成本 | 按张计费:同类云端识别 skill 自述 ¥0.02–0.20/张,Claude Opus 档标价达 $15/张;每次对话重复上传重复计费 | 本地 GPU 一次 trace,**0 token**;之后 LLM 只读 SVG 文本(约 2K tokens) |
| 速度 | API 往返 + 排队,数十秒起 | 本地 8–11 秒/张(RTX 4060 Ti),批量传文件夹即可 |
| 可复现性 | 同一张图多次提问答案漂移 | `--preset exact` 贪心解码,同图逐字节一致 |
| 结果形态 | JSON/文字描述,几何丢失,无法渲染核对 | 结构化 SVG 初稿:可渲染、可审计;复核后可转 TikZ、可作 IR 下游的几何底稿 |
| 可靠性 | 文字回答难以对着原图逐笔核对,同一张图多次提问还会漂移 | 可渲染、可逐笔核对的矢量初稿,差不多能用。使用前必须人工复核:T/十字电气语义、标注与下标,以及要拿来列方程的连接关系(见「能力边界」) |

## 效果(如上图)

复杂差分放大电路(拍照灰底、两处 ±u_id/2 分式标注)。去水印清洗后 trace 9.3 s(Q8 / RTX 4060 Ti),124 元素 + 32 标注,`ended: end`。上图右侧是这份输出经人工改动后的演示;图内字幕里的 9.3 s 只计 trace,不含下面这些改动。

无视觉审计 + 原图像素核对后做过的改动:
- **漏画**:输入端子到电源竖线的水平导线 1 根 → 按原图补画
- **多画**:电源圆内一条水平直径(原图无此笔画)→ 删除
- **下标误读 6 处**:Rc→Re(尾电阻)、u_0d→u_od、u_l1/u_l2/u_ld→u_i1/u_i2/u_id、i_b3→i_b1 / i_b3→i_b2 → 按字形像素 + 电路惯例修正

这些改动之后,右侧仍能看出的问题:
- 原图负电源 `-V_EE` 写成了 `-V_LL`
- 两处 `u_id/2` 分式字形错乱,下方分母和邻近笔画叠在一起
- 原图电源下端单独的 `u_i2` 在右侧没有独立标出

`i_F1`、`i_k2` 经像素核对与原图一致(原图即此字形)。其余标注和下标仍要逐个对照原图。

(演示原图为用户提供的教材照片,仅作效果演示;介意版权可换自绘电路图重跑,流程相同。)

## 特性

- 去水印预处理:按"到最近墨迹的距离"分离浅灰印章水印与抗锯齿,不二值化、不伤符号
- 多尺度追踪:整图 1x 出骨架,运放框/接地支路等小符号定向裁剪 3–5x 补追
- 无视觉核验:直接审计 SVG 源码(端子接触、悬空线端、符号解剖、计数对照),明显缺陷按同图既有模式补画并逐条披露
- 可复现:`--preset exact` 贪心解码,同图逐字节一致
- 拉直后处理:估计整幅拍摄倾角并转正;斜导线保持斜角,只把接近水平/竖直的线吸到轴上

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

:: 1b. 放平倾斜拍摄。正的图不会改坐标;斜导线保持斜角
python scripts\straighten_svg.py out\clean.svg out\clean.straight.svg

:: 2. 渲染核对(Edge headless;--screenshot 必须给原生 Windows 路径)
msedge --headless --disable-gpu --hide-scrollbars --window-size=1100,760 ^
  --screenshot='C:\full\path\render.png' "file:///C:/full/path/out/clean.svg"
```

产物:`out\clean.svg` + `out\clean.limn.txt`(tokens/耗时/elements/warnings;`ended: end` 为正常结束)。

完整工作流(放大倍数表、审计清单、补画规则、TikZ 转换、能力边界)见 **[SKILL.md](SKILL.md)**;从 SVG 反推电路拓扑见 [references/svg-topology-reading.md](references/svg-topology-reading.md)。

## 能力边界(实测)

- 差不多能用、仍须对照原图:导线、国标矩形电阻、空心端子、实心节点
- 标注和下标必须人工复核:演示图改正 6 处下标后,仍有 `-V_EE`→`-V_LL`、`u_id/2` 分式错乱、电源下端单独的 `u_i2` 缺失
- 使用前必须人工复核:T/十字交叉的电气语义;若要列方程或判断拓扑,连接关系逐段核对
- 全图尺度易丢:运放框内小三角/∞、接地符号、电阻体偶发缺漏 → 按 SKILL.md §3 裁剪补追、§5 审计补画
- 稀疏图均分切块会诱发幻觉符号,禁止均分
- 显存不足会被静默截断:保持 ≥5GB 空闲,或 `--kv q8_0 --max-tokens 8000`

## 电路教育

印刷教材、课件和试卷上的电路图,拍下来或扫下来可以追成 SVG 初稿。复核之后放进讲义、笔记和作业讲评,不用按原图重画。

- **讲义与课件**:灰底照片、浅灰印章先清洗再 trace,得到可缩放的矢量图。同一张图 `--preset exact` 结果稳定,改版时可以重跑核对。
- **题目留在本地**:习题照片不必上传云端。trace 之后,讲解和批改只读 SVG 文本。
- **对照着学**:导线和矩形电阻可以当底稿,把 SVG 渲染图和原图并排看,标注和下标逐个核对。运放框里的小符号和接地,按 SKILL.md 裁剪补追。
- **接着做题**:SVG 是几何初稿。串并联、Y/△ 可以按 [references/svg-topology-reading.md](references/svg-topology-reading.md) 从坐标读回来。列方程或判断拓扑之前,先复核连接关系(尤其 T 型和十字交叉)以及标注、下标。

## 许可与致谢

- 本仓库(Markdown/脚本):MIT © Yoki-cmd
- [Limn](https://github.com/NairoDorian/Limn_Image_to_SVG):Apache-2.0 © the Limn authors
- 模型权重 [baidu/Unlimited-SVG](https://github.com/baidu/Unlimited-SVG):MIT © Baidu;GGUF 转换:[Nairod785/Unlimited-SVG-GGUF](https://huggingface.co/Nairod785/Unlimited-SVG-GGUF)
- 本仓库不含任何 Limn/模型文件,仅引用其官方发布渠道
