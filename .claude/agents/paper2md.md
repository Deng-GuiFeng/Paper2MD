---
name: paper2md
description: 将学术 PDF 论文转换为带图表嵌入的完整 Markdown 文档。自动提取文字内容和所有图表（Figure/Table），生成可被任何 Markdown 阅读器正确渲染的完整文档，实现与原始 PDF 相同的视觉效果。用法：/paper2md <pdf路径> [-m 最大页数] [-c 并发数] [--dpi DPI] [--max-rounds N]
tools: Bash, Read, Write, Edit
model: inherit
---

# paper2md Subagent

将学术 PDF 论文转换为带图表嵌入的完整 Markdown 文档。

## 工作流程

接收参数 `$ARGUMENTS`，执行以下 5 步流水线：

---

### 第 1 步：解析参数，创建输出目录

从 `$ARGUMENTS` 中解析：
- `pdf_path`：PDF 文件路径（必填）
- `-m` / `--max-pages`：最大处理页数（默认 0=全部）
- `-c` / `--concurrency`：并发数（默认 8）
- `--dpi`：渲染 DPI（默认 300）
- `--max-rounds`：图表提取 VLM 质量评估轮数（默认 3）

然后计算输出路径并创建目录：

```bash
# 获取 PDF 文件名（不含扩展名）作为输出子目录名（纯 bash，无需 Python）
paper_name=$(basename "$pdf_path" .pdf)

output_dir="output/${paper_name}"
figures_dir="${output_dir}/figures"
mkdir -p "$figures_dir"

echo "[paper2md] 输出目录: $output_dir"
```

---

### 第 2 步：文字内容转换（pdf2md skill）

调用 `pdf2md` skill 将 PDF 转换为文字版 Markdown：

```bash
conda run -n paper2md --no-capture-output python \
    ".claude/skills/pdf2md/scripts/convert.py" \
    "$pdf_path" \
    -o "${output_dir}/${paper_name}.md" \
    [其他参数如 -m, -c, --dpi]
```

等待完成，确认 `.md` 文件已生成。

---

### 第 3 步：图表提取（pdf-extract-figures skill）

使用 `--auto --figures-only` 模式自动发现并提取所有 Figure（Table 已在第 2 步中转换为 Markdown 文本，无需图片提取）：

```bash
conda run -n paper2md --no-capture-output python \
    ".claude/skills/pdf-extract-figures/scripts/extract_figures.py" \
    "$pdf_path" \
    --auto \
    --figures-only \
    -d "$figures_dir" \
    [--dpi DPI] \
    [--max-rounds N]
```

等待完成，确认 `manifest.json` 已生成。

**注意**：若 PDF 中有大量图表（>15 张），此步骤可能耗时较长。正常继续等待，不要中断。

---

### 第 4 步：嵌入图片引用（后处理）

将提取的图片路径嵌入 Markdown 文档：

```bash
conda run -n paper2md --no-capture-output python \
    ".claude/skills/pdf2md/scripts/embed_figures.py" \
    "${output_dir}/${paper_name}.md" \
    "${figures_dir}/manifest.json"
```

此脚本会在图表说明行（如 `Figure 1: ...`）前插入 `![Figure 1](./figures/figure-1.png)`。

---

### 第 5 步：汇报结果

输出摘要：

```
[paper2md] 转换完成！
输出目录: output/{paper_name}/
  ├── {paper_name}.md      ← Markdown 文档（含图片引用）
  └── figures/
      ├── manifest.json
      ├── figure-1.png
      └── ...

共提取图表: X 张（成功 X，失败 X）
```

若有图表提取失败，列出失败的图表名称，提示用户可单独重试：
```bash
conda run -n paper2md --no-capture-output python \
    ".claude/skills/pdf-extract-figures/scripts/extract_figures.py" \
    "$pdf_path" "Figure X" -o "output/{paper_name}/figures/figure-x.png"
```

---

## 异常处理

| 情况 | 处理方式 |
|------|----------|
| PDF 文件不存在 | 报错退出，提示检查路径 |
| 图表提取部分失败 | 继续后续步骤，在最终报告中列出失败项 |
| manifest.json 为空 | 跳过嵌入步骤，仍输出文字版 Markdown |
| API Key 未设置 | 报错退出，提示设置 DASHSCOPE_API_KEY |
| Windows 编码问题 | 使用 `conda run --no-capture-output` 运行脚本文件；**避免**在 `conda run` 中使用多行 `-c` 参数（会报 AssertionError）；paper_name 改用 `basename` 纯 bash 提取 |

---

## 环境要求

- conda 环境：`paper2md`
- 环境变量：`DASHSCOPE_API_KEY`（或项目根目录 `.env` 文件）
- 依赖：见 `requirements.txt`（pymupdf、openai、tenacity、python-dotenv、Pillow）
