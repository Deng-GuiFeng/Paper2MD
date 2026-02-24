# Paper2MD

将学术 PDF 论文转换为**带图表嵌入的完整 Markdown** 的 Claude Code 项目。

无本地 GPU 依赖，全程 API 驱动，输出效果与原始 PDF 视觉一致。

## 特性

- **完整还原** — 文字内容（含 LaTeX 公式、表格、双栏布局）+ 所有 Figure 截图
- **智能图表处理** — Table 由 VLM 转为 Markdown 文本，Figure 提取为 PNG 图片嵌入，避免重复
- **高精度图表定位** — Qwen3.5-plus VLM 多轮质量评估，精确裁剪图表边界
- **占位符清理** — 自动移除 VLM 生成的图表占位符，消除重复 Caption
- **整洁输出** — 每篇论文独立子目录，互不干扰
- **Claude Code 集成** — 1 个 agent + 2 个 skills，自然语言驱动完整流水线

## 架构

```
paper2md agent（自然语言触发）
    ├── pdf2md skill              PDF 页面 → Markdown 文字（含公式/表格）
    ├── pdf-extract-figures skill 自动提取所有 Figure 为 PNG（--figures-only）
    └── embed_figures.py          智能嵌入：插入图片、跳过已有 Markdown 表格、清理 VLM 占位符
```

## 输出结构

```
output/
└── {论文名}/
    ├── {论文名}.md       ← 含图片嵌入的完整 Markdown
    └── figures/
        ├── manifest.json ← {"Figure 1": "figure-1.png", ...}
        ├── figure-1.png
        ├── figure-2.png
        └── table-1.png
```

## 快速开始

### 1. 环境配置

```bash
# 创建 conda 环境
conda create -n paper2md python=3.11 -y
conda activate paper2md
pip install -r requirements.txt

# 配置 API Key（任选一种）
echo 'DASHSCOPE_API_KEY=your-api-key' > .env   # 方式 A：.env 文件
export DASHSCOPE_API_KEY="your-api-key"         # 方式 B：环境变量
```

### 2. 使用

#### 完整流水线（文字 + 图表 + 嵌入）

`paper2md` 是一个 **Claude Code agent**，通过自然语言触发，不支持 `/` 斜杠命令：

```
用 paper2md 处理 PDFs/paper.pdf
用 paper2md 将 PDFs/paper.pdf 转换成 Markdown，只处理前 5 页
用 paper2md 转换 PDFs/paper.pdf，参数 -m 10 --max-rounds 5
```

#### 仅文字转换（不提取图表）

`pdf2md` 是一个 **Claude Code skill**，支持 `/` 斜杠命令：

```
/pdf2md PDFs/paper.pdf
/pdf2md PDFs/paper.pdf -m 5
```

### 3. 参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `-m` / `--max-pages` | 0（全部） | 最大处理页数 |
| `-c` / `--concurrency` | 8 | 文字转换并发数 |
| `--dpi` | 300 | 渲染分辨率 |
| `--max-rounds` | 3 | 图表提取质量评估轮数（越高越精确，越慢） |
| `--figures-only` | 开启 | 仅提取 Figure，跳过 Table（agent 默认开启） |

## 工作原理

```
PDF
 ├─ pymupdf 逐页渲染 → base64 JPEG
 │   └─ qwen3.5-plus VLM → Markdown 文字（流式，忽略 reasoning_content）
 │
 ├─ pymupdf 文本扫描 → 图表候选页（O(n)，无 API 消耗）
 │   └─ qwen3.5-plus VLM → 边界框坐标（多轮质量评估）→ PNG 裁剪
 │
 └─ embed_figures.py → 嵌入图片、跳过已有 Markdown 表格、清理 VLM 占位符
```

## 项目结构

```
Paper2MD/
├── .claude/
│   ├── agents/
│   │   └── paper2md.md              # Agent 定义 + 工作流（自然语言触发）
│   └── skills/
│       ├── pdf2md/                  # Skill 1: PDF → 文字 Markdown + 图片嵌入
│       │   ├── SKILL.md
│       │   └── scripts/
│       │       ├── convert.py       # PDF 页面 → Markdown 文字
│       │       ├── embed_figures.py # 图片引用嵌入后处理
│       │       └── prompt.md        # VLM system prompt（qwen3.5-plus 用）
│       └── pdf-extract-figures/     # Skill 2: 提取 Figure/Table
│           ├── SKILL.md
│           └── scripts/
│               └── extract_figures.py
├── PDFs/                            # 输入 PDF
├── output/                          # 所有输出
├── CLAUDE.md                        # Claude Code 项目指令（Claude 自动读取）
├── README.md
└── requirements.txt
```

## 技术栈

| 组件 | 技术 |
|------|------|
| PDF 渲染 | PyMuPDF（fitz） |
| 图片处理 | Pillow |
| AI 识别 | 阿里云 DashScope qwen3.5-plus（OpenAI 兼容协议） |
| 重试机制 | tenacity（指数退避） |
| 环境变量 | python-dotenv |

## 注意事项

- **API Key**：需要阿里云 DashScope API Key（[获取地址](https://dashscope.console.aliyun.com/)）
- **图表提取耗时**：每张图约 1-3 次 VLM 调用，10-20 张图约需 5-15 分钟
- **qwen3.5-plus**：hybrid thinking 模型，仅采用 `content` 字段，忽略 `reasoning_content`
- **Windows**：使用 `conda run --no-capture-output` 避免 GBK 编码问题
- **.env 文件**：已在 `.gitignore` 排除，请勿提交

## License

[MIT](LICENSE)
