# CLAUDE.md

> 请使用中文与我交流。

## 项目定位

Paper2MD — 将学术 PDF 论文转换为高质量 Markdown 的 Claude Code Skill。
无本地 GPU 依赖，全程 API 驱动（视觉语言模型识别页面图片）。

## 项目结构

```
Paper2MD/
├── .claude/skills/pdf2md/     # Skill 目录（符合 Claude Code 规范）
│   ├── SKILL.md               # Skill 主文件
│   ├── prompt.md              # AI 解析系统提示词
│   └── scripts/
│       └── convert.py         # 转换脚本
├── PDFs/                      # 测试 PDF 语料
├── CLAUDE.md                  # Claude Code 项目指令
├── README.md                  # 项目文档
├── requirements.txt           # Python 依赖
└── .env                       # 环境变量（不上传）
```

## 核心技术栈

- PDF 渲染：pymupdf（import 名为 fitz）
- AI 解析：阿里云 DashScope qwen3.5-plus（OpenAI 兼容协议）
- base_url：https://dashscope.aliyuncs.com/compatible-mode/v1
- API Key：环境变量 DASHSCOPE_API_KEY（支持 .env 自动加载）

## 关键注意事项

- **qwen3.5-plus 是 hybrid thinking 模型**：流式响应同时包含 `reasoning_content`（思考过程）和 `content`（最终回复），文档解析场景只拼接 `content`，忽略 `reasoning_content`
- 并发默认 8，可通过 `-c` 参数调整
- Windows 路径统一用 `pathlib.Path`
- PDF 渲染使用上下文管理器，打开一次文档复用所有页面

## 构建和测试命令

### 激活环境

```bash
conda activate paper2md
```

### 安装依赖

```bash
pip install -r requirements.txt
```

### 测试 Skill

```bash
# 转换 PDF（限前 5 页，适合快速测试）
python .claude/skills/pdf2md/scripts/convert.py PDFs/test.pdf -m 5

# 完整转换
python .claude/skills/pdf2md/scripts/convert.py PDFs/test.pdf
```

### 参数说明

| 参数 | 缩写 | 默认值 | 说明 |
|------|------|--------|------|
| `--max-pages` | `-m` | 0（全部） | 最大处理页数 |
| `--output` | `-o` | 同名 .md | 输出路径 |
| `--concurrency` | `-c` | 8 | 并发数 |
| `--dpi` | — | 300 | 渲染 DPI |

## 测试规范

- 真实 PDF 测试优先，测试语料放在 `PDFs/` 目录
- 评估维度：标题层级、LaTeX 公式、表格、双栏阅读顺序、running header 移除
- 发现质量问题先调整 prompt（`.claude/skills/pdf2md/prompt.md`），其次调整渲染参数

## Skill 调用方式

在 Claude Code 中直接使用：

```
/pdf2md PDFs/paper.pdf
/pdf2md paper.pdf -m 10
```

## 代码规范

- 注释完整，面向开源读者
- 对外接口保持简单：输入路径，输出字符串或文件
- 后处理移除 AI 输出瑕疵（代码块包裹、页码残留、running header）
