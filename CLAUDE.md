# Paper2MD

> 请使用中文与我交流。

学术 PDF → 带图表嵌入的完整 Markdown。1 个 Agent + 2 个 Skills，全程 API 驱动。

## 架构

```
paper2md agent（自然语言触发）
├── pdf2md skill         → PDF 页面 → Markdown 文字（Table 转为 Markdown 文本）
├── pdf-extract-figures  → 提取 Figure 为 PNG（--figures-only，跳过 Table）
└── embed_figures.py     → 嵌入图片引用 + 清理 VLM 占位符 + 跳过已有 Markdown 的 Table
```

## 关键命令

```bash
# 环境
conda activate paper2md

# 调试用：直接运行各脚本
PYTHONIOENCODING=utf-8 python .claude/skills/pdf2md/scripts/convert.py \
    PDFs/paper.pdf -o output/test/paper.md -m 5
PYTHONIOENCODING=utf-8 python .claude/skills/pdf-extract-figures/scripts/extract_figures.py \
    PDFs/paper.pdf --auto --figures-only -d output/test/figures/
PYTHONIOENCODING=utf-8 python .claude/skills/pdf2md/scripts/embed_figures.py \
    output/test/paper.md output/test/figures/manifest.json
```

## 关键注意事项

- **IMPORTANT: qwen3.5-plus 是 hybrid thinking 模型** — 流式响应同时含 `reasoning_content` 和 `content`，只拼接 `content`，忽略 `reasoning_content`
- **IMPORTANT: Windows 编码** — 用 `conda run --no-capture-output` 运行脚本；**禁止** `conda run` 中使用多行 `-c`（会报 AssertionError）；内联 Python 改用 `PYTHONIOENCODING=utf-8 python.exe`
- **输出路径** — `output/{PDF文件名}/`，目录名保留原始 PDF stem（含空格），路径用 `pathlib.Path`
- **API** — DashScope qwen3.5-plus，base_url: `https://dashscope.aliyuncs.com/compatible-mode/v1`，Key: 环境变量 `DASHSCOPE_API_KEY`（支持 .env）
- **图表处理策略** — Table 由 VLM 转为 Markdown 文本（不提取图片）；Figure 提取为 PNG 并嵌入；embed_figures.py 自动移除 VLM 占位符 `[Figure X: ...]`

## 调用方式

- **Agent**（完整流水线）：自然语言触发，如 `用 paper2md 处理 PDFs/paper.pdf`
- **Skill**（单步）：`/pdf2md PDFs/paper.pdf [-m 5]`
- 参数详见各 SKILL.md 和 `--help`

## 测试

真实 PDF 测试优先，语料放 `PDFs/`。评估：文字还原度、图表边界精度、嵌入路径正确性。
