---
name: pdf-extract-figures
description: 从 PDF 学术论文中批量提取所有图表（Figure/Table）为 PNG 文件。使用 Qwen3.5-plus VLM 精确定位边界框，支持 --auto 自动发现所有图表，或指定图表名称提取。可单独使用或由 paper2md subagent 调用。
argument-hint: <pdf文件路径> -d <输出目录> [--auto] [--batch "Figure 1,Table 2"] [--dpi DPI] [--max-rounds N]
disable-model-invocation: true
allowed-tools: Bash(python *), Bash(conda *)
---

# PDF 图表提取工具

从学术 PDF 中提取 Figure（和可选 Table）为 PNG 文件。

## 使用前提

1. 已激活 `paper2md` conda 环境
2. 已设置 `DASHSCOPE_API_KEY` 环境变量（或项目根目录有 `.env` 文件）

## 模式

### 自动模式（推荐）

自动发现并提取 PDF 中所有图表：

```bash
python .claude/skills/pdf-extract-figures/scripts/extract_figures.py \
    "<pdf_path>" --auto -d "<output_dir>"
```

### 批量模式

提取指定的图表：

```bash
python .claude/skills/pdf-extract-figures/scripts/extract_figures.py \
    "<pdf_path>" --batch "Figure 1,Figure 2,Table 1" -d "<output_dir>"
```

### 单图模式

```bash
python .claude/skills/pdf-extract-figures/scripts/extract_figures.py \
    "<pdf_path>" "Figure 1" -o "<output_path>"
```

## 参数说明

| 参数 | 说明 |
|------|------|
| `--auto` | 自动扫描并提取所有 Figure/Table |
| `--batch` / `-b` | 逗号分隔的图表名称列表 |
| `--output-dir` / `-d` | 输出目录（批量/自动模式） |
| `--output` / `-o` | 输出路径（单图模式） |
| `--dpi` | 渲染 DPI（默认 300） |
| `--max-rounds` | VLM 质量评估最大轮数（默认 3） |
| `--no-extras` | 仅提取图表主体，不含说明文字 |
| `--figures-only` | 仅提取 Figure，跳过 Table（配合 pdf2md 使用时推荐） |

## 输出

- PNG 文件命名：`figure-1.png`、`table-2.png`、`figure-1a.png`（子图）
- `manifest.json`：`{"Figure 1": "figure-1.png", ...}`（自动/批量模式）
