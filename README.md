# Paper2MD

将学术 PDF 论文精准转换为结构化 Markdown 的 Claude Code Skill。

## 特性

- **精准转换** — 保持标题层级、数学公式（LaTeX）、表格、算法伪代码
- **双栏识别** — 自动识别双栏论文的正确阅读顺序
- **高效并发** — 默认 8 路并发，页面级并行解析
- **智能后处理** — 自动移除 running header、页码、代码块包裹等瑕疵
- **跨页合并** — 合并跨页断字，保持论文原有结构
- **Claude Code 集成** — 作为 Skill 无缝集成，`/pdf2md` 一键调用

## 工作原理

```
PDF → pymupdf 逐页渲染为 JPEG → VLM (qwen3.5-plus) 识别为 Markdown → 后处理合并
```

无本地 GPU 依赖，全程 API 驱动。

## 环境要求

- Python 3.10+
- 阿里云 DashScope API Key（[获取地址](https://dashscope.console.aliyun.com/)）
- Conda（推荐）

## 安装

```bash
# 1. 创建环境
conda create -n paper2md python=3.10 -y
conda activate paper2md

# 2. 安装依赖
pip install -r requirements.txt

# 3. 配置 API Key（任选一种）
# 方式 A：环境变量
export DASHSCOPE_API_KEY="your-api-key"

# 方式 B：项目根目录 .env 文件
echo 'DASHSCOPE_API_KEY=your-api-key' > .env
```

## 使用方法

### Claude Code Skill（推荐）

```
/pdf2md paper.pdf
/pdf2md paper.pdf -m 10
```

### 命令行

```bash
# 基本用法（输出到同目录同名 .md）
python .claude/skills/pdf2md/scripts/convert.py paper.pdf

# 指定输出路径
python .claude/skills/pdf2md/scripts/convert.py paper.pdf -o output.md

# 只处理前 5 页（快速测试）
python .claude/skills/pdf2md/scripts/convert.py paper.pdf -m 5

# 调整并发数
python .claude/skills/pdf2md/scripts/convert.py paper.pdf -c 16
```

## 参数

| 参数 | 缩写 | 默认值 | 说明 |
|------|------|--------|------|
| `--max-pages` | `-m` | 0（全部） | 最大处理页数 |
| `--output` | `-o` | 同名 .md | 输出文件路径 |
| `--concurrency` | `-c` | 8 | 并发解析数 |
| `--dpi` | — | 300 | PDF 渲染 DPI |

## 项目结构

```
Paper2MD/
├── .claude/skills/pdf2md/     # Skill 目录
│   ├── SKILL.md               # Skill 定义文件
│   ├── prompt.md              # AI 解析提示词
│   └── scripts/
│       └── convert.py         # 转换脚本
├── PDFs/                      # 测试 PDF
├── CLAUDE.md                  # Claude Code 项目指令
├── README.md                  # 项目文档
├── requirements.txt           # Python 依赖
└── .env                       # 环境变量（不上传）
```

## 技术栈

| 组件 | 技术 | 说明 |
|------|------|------|
| PDF 渲染 | pymupdf | 纯 CPU，逐页转 JPEG |
| AI 解析 | DashScope qwen3.5-plus | VLM 视觉理解，OpenAI 兼容协议 |
| 重试机制 | tenacity | 指数退避，仅重试网络错误 |
| 环境变量 | python-dotenv | 自动加载 .env |

## 注意事项

1. **qwen3.5-plus 是 hybrid thinking 模型** — 响应包含 `reasoning_content` 和 `content`，本工具只提取 `content`
2. **API 配额** — 学术论文通常 10-30 页，每页一次 API 调用
3. **.env 文件** — 已在 `.gitignore` 中排除，请勿提交

## License

MIT
