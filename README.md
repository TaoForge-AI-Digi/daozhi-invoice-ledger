# 道至 · 票据台账

**面向财务与报销场景的智能票据台账系统 — 本地 MiniCPM 模型驱动识别与交付判断**

<p>
<img alt="version" src="https://img.shields.io/badge/version-v1.0.0-6368F2" />
<img alt="license" src="https://img.shields.io/badge/license-MIT-16A34A" />
<img alt="python" src="https://img.shields.io/badge/python-3.13-3776AB" />
<img alt="react" src="https://img.shields.io/badge/react-18-61DAFB" />
</p>

一套跑在本地的前后端应用：上传票据 → 本地模型识别 → 判卷质检 → 人工校验 → 台账导出。
不依赖 Docker，不依赖云数据库，识别与判卷全程可离线。

![台账工作台](docs/assets/ledger.png)

---

## 界面一览

**上传与解析** —— 拖入即传，队列实时显示每张票当前处在哪个阶段；支持 PDF / JPG / PNG，单文件 ≤ 10MB。

![上传与解析](docs/assets/upload.png)

**原件空间对照** —— 左侧字段与右侧票面原件双向联动，点任一字段即高亮原件对应区域；OCR 与 AI 结果不一致处标黄，逐项裁决后留痕。

![原件空间对照](docs/assets/detail.png)

**报销集** —— 跨票校验（跨年、超期票据预警），一键导出 3-Sheet 报销单 Excel、合并打印 PDF 与规范命名原件 ZIP。

![报销集](docs/assets/sets.png)

---

## 核心能力

| 模块 | 说明 |
|---|---|
| **台账工作台** | 20 位全电票号完整展示、按状态筛选、金额与税额汇总、批量操作、重复票拦截 |
| **上传与解析** | PDF / JPG / PNG 批量上传，实时队列显示每张票当前阶段（上传 → 识别 → 比对 → 查重 → 入库） |
| **原件空间对照** | 左侧字段与右侧票面双向联动，OCR 与 AI 结果不一致处标黄，逐项裁决后留痕 |
| **报销集与导出** | 3-Sheet 财务报销单 Excel、合并打印 PDF、规范命名原件 ZIP |
| **引擎与设置** | 云端模型两通道 + 本地三引擎独立开关，支持连通性测试 |

---

## 技术架构

```text
frontend/   React 18 + TypeScript + Vite + Ant Design（道至设计语言）
backend/    FastAPI + SQLAlchemy(async) + SQLite
packages/   invoice-core 纯 Python 内核（PDF 文字层、字段解析、对账、查重、Excel/PDF 导出）
scripts/    启动、批量评测、PaddleOCR worker
```

- **无容器**：后端 `uvicorn` 进程 + 前端 Vite dev server，数据库为本地 SQLite 文件。
- **双环境**：主后端 `.venv`（Python 3.13）与 OCR 专用 `.venv-ocr`（Python 3.12，PaddleOCR 3.x）隔离，避免 numpy / opencv 版本冲突。

### 识别链路

```text
         ┌─ 本地 OCR    PDF 文字层 → MiniCPM-OCR 1.0 → PaddleOCR 3.x
票据 ────┤                                                        ├─→ 逐字段比对 → Jev 仲裁
         └─ 在线模型    ModelBest 视觉（可关闭，见下）
                                  ↓
                   字段自洽校验（金额 = 不含税 + 税额）
                                  ↓
                          待确认 / 已确认 → 台账
```

两路是**并行**的：本地 OCR 成功时在线模型照样会跑，它的作用是第二意见，不是失败兜底。
实际生效的引擎会写入 `ocr_engine` 字段，在详情页与导出核验表中可追溯。

### 双引擎开关（在线模型）

设置页「双引擎校验」有一个开关，控制在线模型是否参与识别。它只改写 `LLM_PROVIDER`，
**不删除已保存的 API 密钥**，来回切都不需要重新填 key。

| | 开启（默认） | 关闭 |
|---|---|---|
| 识别 | 本地 OCR 与在线视觉并行读同一张票 | 只跑本地 OCR |
| 字段 | 11 个字段逐项比对：一致放行、冲突留空待裁、OCR 漏检的字段由在线模型补上 | 直接采用 OCR 结果，没有第二意见 |
| Jev | 只对「双方都有值且冲突」的字段仲裁 | 无冲突可比，只剩整页质量分 |
| 成本 | 每张票一次 API 调用（PDF 先把首页转 300 DPI 图），整体耗时为两路中较慢那路 | 零 API 调用、零外网传输 |
| 勾稽 / 大写 / 热区 | 照常 | 照常（都走本地计算） |

关闭等价于 `LLM_PROVIDER=ocr_only`；重新开启会挑第一个仍有密钥的通道（ModelBest 优先）。

PaddleOCR 状态标签按实际可用性显示：主环境装了显示「已安装」，只备了独立
`.venv-ocr` 时显示「可用 · 独立环境」（后端通过子进程调用 PaddleOCR 3.x，每页首次
加载约 30–45 秒），两者都没有才是「未安装」。

### 票面空间定位（高亮联动）

详情页右侧的紫色热区来自 `field_bboxes`（归一化 `[x0, y0, x1, y1]`），来源分两种：

- **PDF 带文字层**：直接由 pdfplumber 取词坐标，零额外耗时；
- **照片 / 扫描件**：视觉模型只给字段、不给坐标，此时追加一次 PaddleOCR 字符框定位，
  再把字段值匹配回具体文本框。CPU 上单张约 20–35 秒，每张票只跑一次，结果落库复用。

```
PaddleOCR 字符框  →  字段值匹配到行  →  归一化坐标  →  field_bboxes
```

没匹配上的字段不会画热区（宁可不显示，也不用固定模板去"猜"位置）；此处逻辑
见 `_match_fields_to_lines`。可以设 `SPATIAL_BBOX_ENABLED=false` 关掉这次定位
（照片类票据随之失去精确热区）。

---

## 快速开始

### 环境要求

- Python **3.13**（3.10+ 可用，需 SQLAlchemy ≥ 2.0.36）
- Node.js **18+**
- 可选：本地模型需要 llama.cpp **b13044+** 与 GGUF 权重

### 1. 安装依赖

```bash
# 后端
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS / Linux: source .venv/bin/activate
pip install -r backend/requirements.txt
pip install -e ./packages/invoice-core

# 前端
cd frontend && npm install && cd -
```

> 国内镜像偶发缺 Python 3.13 的 wheel，装不上时加上 `--index-url https://pypi.org/simple`。

### 2. 一键启动

**Windows**：双击项目根目录的 **`start.bat`** ——一次性拉起全部四个服务（本地 OCR、Jev 判卷、后端 API、前端界面），每个服务各占一个窗口，关闭窗口即停止该服务。

- 已在运行的服务会自动跳过，重复双击不会产生冲突；
- 缺少本地模型权重或 `llama-server` 时，对应服务会跳过并说明原因，后端与前端照常启动；
- 启动完成后自动打开浏览器（设 `NO_BROWSER=1` 可关闭该行为）；
- 端口可用环境变量覆盖：`BACKEND_PORT` / `FRONTEND_PORT` / `OCR1_PORT` / `JEV_LLAMA_PORT`。

**macOS / Linux**：

```bash
bash scripts/dev.sh
```

脚本会分别拉起后端（`127.0.0.1:18080`，SQLite 自动建表）与前端（`127.0.0.1:15173`）。

> 只需要后端与前端、不需要本地模型时，可用 `scripts/dev.bat`（等价于 `start.bat` 的精简入口）。

### 3. 打开

| 入口 | 地址 |
|---|---|
| 台账工作台 | http://127.0.0.1:15173 |
| API 文档 | http://127.0.0.1:18080/docs |
| 健康检查 | http://127.0.0.1:18080/api/health |

### 手动启动（等价于脚本）

```bash
# 后端
cd backend
DATABASE_URL="sqlite+aiosqlite:///./invoice_dev.db" DEBUG=false \
PYTHONPATH="../packages/invoice-core/src" \
python -m uvicorn app.main:app --host 127.0.0.1 --port 18080

# 前端
cd frontend
VITE_API_URL=http://127.0.0.1:18080 npm run dev
```

Windows PowerShell 需先分行设置 `$env:DATABASE_URL` / `$env:PYTHONPATH`，再执行同样的 uvicorn 命令。

---

## 测试票据

仓库根目录的 `examples/` 里放了 12 张增值税发票图片（JPG，约 7 MB），文件名沿用数据集
原始编号（`vat_00xx.jpg`），取自公开票据数据集 **03_InvoiceDatasets_FuxiJia** 的节选。

- **上传试用**：在「上传解析」页整批拖进去，即可完整走一遍识别 → 判卷 → 冲突裁决 → 入账；
- **跑评测**：`python scripts/eval_ablation.py --images examples --limit 3`（见下文「消融评测」）；
- 均为 2017 年前后的增值税普通发票扫描件，票面保留买方/卖方名称与纳税人识别号等原始信息，
  仅作功能验证与效果演示，请勿挪作他用。

---

## 让 Agent 把环境配好（复制即用）

手工装环境要处理 venv、Node、llama.cpp 版本、两份 GGUF 权重、可选的 PaddleOCR 环境。
如果你的电脑上有能执行命令的 coding agent（WorkBuddy、Claude Code、Cursor、Codex 等），
把下面整段提示词连同**本仓库路径**一起发给它，它可以自己装完所有依赖、下完模型并自检，
你最后只需要双击 `start.bat`。

它会依次完成：建 Python 3.13 环境并装后端依赖 → 装前端依赖 → 下载并解压 llama.cpp b13044 →
下载两个 GGUF 模型到 `<workspace>/models` → 可选安装 PaddleOCR 独立环境 →
起一次后端做健康检查与单测 → 报告结果。

```text
你是一名负责把本地项目跑起来的环境工程师。目标：把当前仓库（道至票据台账，
FastAPI + React + SQLite，零容器依赖）在本机配置到「双击 start.bat 即可正常使用」的状态。
请你自己执行命令、下载文件、重试失败的步骤，不要只输出步骤让用户手动操作。
确实无法自动完成时（需要装显卡驱动、需要 HuggingFace 登录、需要重启终端等），
停下来明确告诉用户还差什么，不要静默跳过。

== 路径约定（后续全部依赖它，先确认再动手）==
- REPO = 本仓库根目录（含 start.bat、backend/、frontend/）
- WORKSPACE = REPO 的上一级目录
- 启动脚本固定从 WORKSPACE 找 models/ 与 llama-b*-bin-win-*；.venv 在 REPO 或 WORKSPACE 均可。
  不要把权重放进 REPO 内部，脚本只认 WORKSPACE 下的 models/。

== 第 1 步：Python 3.13 + 后端依赖 ==
- 检查 python 版本；没有 3.13 就装：winget install -e --id Python.Python.3.13
- 在 REPO 下建虚拟环境：python -m venv REPO\.venv
- REPO\.venv\Scripts\python.exe -m pip install -U pip
- REPO\.venv\Scripts\python.exe -m pip install -r REPO\backend\requirements.txt
- REPO\.venv\Scripts\python.exe -m pip install -e REPO\packages\invoice-core
- 某个包在 3.13 找不到 wheel 时，加 --index-url https://pypi.org/simple 重试

== 第 2 步：前端依赖 ==
- 确认 node -v >= 18
- cd REPO\frontend && npm install
- 自检：npx tsc --noEmit 无报错

== 第 3 步：llama.cpp 推理引擎（b13044 或更新）==
- 必须 >= b13044：更早版本的判卷端点会返回 501
- 从 https://github.com/ggml-org/llama.cpp/releases/tag/b13044 下载 Windows 预编译包：
  NVIDIA 显卡取 cuda 版，AMD/Intel 或不确定取 vulkan 版，无独立显卡取 cpu 版
- 解压到 WORKSPACE，目录名保持 llama-b13044-bin-win-xxx-x64 的形式，里面要有 llama-server.exe
- 自检：WORKSPACE\llama-b13044-bin-win-*\llama-server.exe --list-devices 有设备输出

== 第 4 步：模型权重（两份，合计约 3 GB）==
- 装下载工具：REPO\.venv\Scripts\python.exe -m pip install -U huggingface_hub
- 识别模型（1.3B）：hf download openbmb/MiniCPM-OCR-1.0-gguf --include "MiniCPM-OCR-1_0-Q8_0.gguf" --include "mmproj-model-f16-4x.gguf" --local-dir WORKSPACE\models\minicpm-ocr-1.0-gguf
- 判卷模型（2B）：hf download openbmb/MiniCPM-OCR-Jev-gguf --include "MiniCPM-OCR-Jev-Q4_K_M.gguf" --include "mmproj-model-f16.gguf" --local-dir WORKSPACE\models\jev
- 新版 huggingface_hub 用 hf 命令，旧版是 huggingface-cli，两者都没有就用
  curl -L https://huggingface.co/<repo>/resolve/main/<file> -o <本地路径>
- 校验：上面四个文件都必须存在且体积正常，不是几 KB 的 LFS 指针或 HTML 报错页

== 第 5 步：可选，PaddleOCR 独立环境 ==
- 照片/扫描件的票面热区靠它做字符框定位；PDF 文字层不依赖，跳过也能正常用
- 需要 Python 3.12，在 Git Bash 里执行 REPO/scripts/setup_minicpm_ocr_sdk.sh，
  脚本会在 WORKSPACE 建 .venv-ocr 并安装 paddlepaddle 3.3.x + PaddleOCR 3.x
- 没有 3.12 或安装失败就跳过，并在最终报告里明确写「PaddleOCR 未就绪」

== 第 6 步：自检（必须实际跑过再汇报）==
  cd REPO\backend
  set DATABASE_URL=sqlite+aiosqlite:///./invoice_dev.db
  set PYTHONPATH=REPO\packages\invoice-core\src
  REPO\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 18080
- 期望 curl http://127.0.0.1:18080/api/health 返回 {"status":"ok"}
- 期望 REPO\.venv\Scripts\python.exe -m pytest -q 在 REPO\backend 下全部通过
- 自检完把临时起的后端进程关掉，把 18080 端口留给 start.bat

== 约束 ==
- 不要改 .gitignore，不要把 .venv / models / *.db / node_modules 提交进仓库
- 默认全离线，不需要任何 API Key；要接在线模型时在页面「引擎与设置」里保存 Key，不要写进代码
- 最后用一段话汇报：venv 路径、llama-server 路径、WORKSPACE\models 的两层目录树、
  /api/health 与 pytest 的结果、PaddleOCR 是否就绪，然后告诉用户「可以双击 start.bat 了」
```

---

## 本地 MiniCPM 引擎（可选）

两个模型都是真实推理，不走 mock：

| 引擎 | 角色 | 权重 | 服务 |
|---|---|---|---|
| **MiniCPM-OCR 1.0**（1.3B） | 多模态**识别**：整页图 → 票据字段 | `MiniCPM-OCR-1_0-Q8_0.gguf` + `mmproj-model-f16-4x.gguf` | llama-server `:18499`，`/v1/chat/completions` |
| **MiniCPM-OCR-Jev**（2B） | **判卷**：给「原图 + 候选文本」打一致性分，不生成文本 | `MiniCPM-OCR-Jev-Q4_K_M.gguf` + `mmproj-model-f16.gguf` | llama-server `:18498`，`/v1/systemone` |

**统一 llama.cpp 版本**：两者都用 **b13044 及以上**。b13044 起判卷模型不再走 `/v1/chat/completions`（返回 501），必须用 `/v1/systemone`：

```json
{
  "state": "<OCR 文本>",
  "images": ["data:image/png;base64,<原图>", "data:image/png;base64,<候选文本渲染图>"],
  "questions": {"q1": {"type": "choice", "criteria": {"0": null, "1": null}}}
}
```

返回 `answers.q1.probabilities`，索引 `1` 表示「渲染文本与原图一致」。该分数绝对值受渲染保真度影响较大，因此系统**仅用其做相对仲裁**，绝对阈值门禁只在 `rm_score` 模式启用。

### 权重目录

权重体积达 GB 级，**放在与本仓库同级的目录**（即 `../models/`），不随仓库分发：

```text
models/                          # 与仓库根同级
├── minicpm-ocr-1.0-gguf/
│   ├── MiniCPM-OCR-1_0-Q8_0.gguf
│   ├── mmproj-model-f16-4x.gguf
│   └── dspark-MiniCPM-OCR-1_0-Q8_0.gguf   # 可选：投机解码草稿模型
└── jev/
    ├── MiniCPM-OCR-Jev-Q4_K_M.gguf
    └── mmproj-model-f16.gguf
```

下载来源：[`openbmb/MiniCPM-OCR-1.0-gguf`](https://huggingface.co/openbmb/MiniCPM-OCR-1.0-gguf)、[`openbmb/MiniCPM-OCR-Jev-gguf`](https://huggingface.co/openbmb/MiniCPM-OCR-Jev-gguf)。权重位于仓库之外，不在版本控制内；`.gitignore` 另以 `*.gguf` 与仓库根的 `/models/` 兜底，防止误提交。

### 启动引擎

```bash
bash scripts/start_minicpm_ocr_local.sh   # 识别 :18499
bash scripts/start_jev_local.sh           # 判卷 :18498
```

脚本自动优先发现 `llama-b13044-*` 预编译包；可用 `OCR1_MODEL_DIR`、`JEV_MODEL_DIR`、`LLAMA_SERVER_BIN` 等环境变量覆盖路径。

启动后在前端「引擎与设置」中打开对应开关即可接入流水线。

---

## 消融评测

```bash
python scripts/eval_ablation.py \
  --images <票据数据集目录> \
  --limit 3 --api http://127.0.0.1:18080 --out ablation_report.json
```

`--images` 可以先指向仓库自带的 `examples/` 试跑（见上文「测试票据」）；换成自己的票据目录即可做真实评测。

同一批票分别以 **Jev 关闭 / 开启** 跑完整 HTTP 流水线，对比就绪率、待确认率、字段完整率、金额对平率与 `jev_scored`；接入 ground truth 后可额外汇总字段准确率与**误交付率**。脚本直接走台账上传接口，跑完的票据会留在台账里，可按需清理。

---

## 云端模型

云端 Vision LLM 只保留两个通道，避免"预设一堆、实际都不通"：

| 通道 | 标识 | 端点与凭据 |
|---|---|---|
| **ModelBest 面壁智能**（默认） | `modelbest` | `https://api.modelbest.cn/v1/chat/completions`；`MODELBEST_API_KEY` / `MODELBEST_MODEL_ID` |
| **自定义 OpenAI 兼容** | `openai_compatible` | 自填 base_url / api_key / model，兼容 Ollama、vLLM、企业网关 |

不配置任何 Key 也能完整运行——本地识别与判卷全离线。

---

## 目录结构

```text
Invoice-Manager/                           # 仓库根（以下路径均相对此目录）
├── start.bat                              # 一键启动全部四个服务（Windows 双击）
├── examples/                              # 12 张测试发票（来源见「测试票据」）
├── backend/
│   ├── app/services/ocr_service.py        # 识别优先级编排
│   ├── app/services/minicpm_ocr_service.py# MiniCPM-OCR 1.0（direct / sdk）
│   ├── app/services/jev_service.py        # Jev 判卷（systemone / rm_score）
│   ├── requirements.txt                   # 主环境依赖
│   └── requirements-ocr.txt               # PaddleOCR 3.x 专用环境
├── frontend/
│   ├── src/components/layout/             # 道至外壳：深色侧栏 + 顶栏 + 工作页签
│   ├── src/styles/                        # 设计令牌 / 全局样式 / AntD 覆写
│   └── src/assets/                        # 道至标识
├── packages/invoice-core/                 # 纯 Python 发票内核
├── scripts/
│   ├── run-ocr.bat / run-jev.bat          # 本地引擎子脚本（start.bat 调用）
│   ├── run-backend.bat / run-frontend.bat # 前后端子脚本
│   ├── dev.sh / dev.bat                   # 一键启动（纯前后端）
│   ├── start_minicpm_ocr_local.sh         # OCR 1.0 服务
│   ├── start_jev_local.sh                 # Jev 判卷服务
│   ├── eval_ablation.py                   # 消融评测
│   └── paddle_ocr_worker.py               # PaddleOCR 子进程 worker
│
└── ../models/                             # 本地 GGUF 权重，与仓库根同级，不在版本控制内
```

---

## 常见问题

<details>
<summary><b>Q：需要单独装数据库吗？</b></summary>

不需要。默认使用 SQLite（`backend/invoice_dev.db`），首次启动自动建表；后端与前端都是普通进程，`scripts/dev.sh`（或 `dev.bat`）会一起拉起。
</details>

<details>
<summary><b>Q：不配云端 API Key 能用吗？</b></summary>

可以，这是默认状态。数电 PDF 走矢量文字层，图片走本地模型或 PaddleOCR，判卷也在本地，全流程不联网。
</details>

<details>
<summary><b>Q：PaddleOCR 为什么单独一个环境？</b></summary>

Paddle 会拉入自己的 numpy / opencv，与主后端版本冲突。因此主 `.venv` 不装 Paddle，OCR 在 `.venv-ocr`（Python 3.12，PaddleOCR 3.x）里由 `paddle_ocr_worker.py` 子进程调用。
</details>

<details>
<summary><b>Q：前端端口被占用怎么办？</b></summary>

`dev.sh` 支持 `BACKEND_PORT` / `FRONTEND_PORT` 覆盖；前端端口在 `vite.config.ts` 中固定为 15173，如需改动请同时调整该文件。前端默认只监听 `127.0.0.1`（票据数据不出本机），需要局域网或手机访问时加 `VITE_DEV_HOST=0.0.0.0`。
</details>

<details>
<summary><b>Q：识别的金额和税额对不平？</b></summary>

系统内置**金额自洽校验**：当 `金额 + 税额 ≠ 价税合计` 且税率可解析时，按 `金额 = 总额 / (1 + 税率)` 重算，模型原始输出仍保留在 `ocr_results` 供审计，仅台账值被修正。
</details>

---

## 许可

MIT License，详见 [`LICENSE`](LICENSE)。
