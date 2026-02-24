---
name: pdf2md
description: 将 PDF 学术论文转换为高质量 Markdown 文本（不含图片嵌入）。支持 LaTeX 公式、表格、双栏布局。可单独使用，或由 paper2md subagent 调用作为流水线第一步。使用方法：/pdf2md <pdf文件路径> [-m 页数] [-o 输出路径] [-c 并发数] [--dpi DPI]
argument-hint: <pdf文件路径> [选项]
disable-model-invocation: true
allowed-tools: Bash(python *)
---

# PDF 转 Markdown 工具

将 PDF 学术论文转换为高质量 Markdown 格式。

## 参数

- `$ARGUMENTS`: PDF 文件路径及可选参数

## 使用前提

1. 已激活 `paper2md` conda 环境
2. 已设置 `DASHSCOPE_API_KEY` 环境变量（或项目根目录有 `.env` 文件）

## 执行步骤

1. 解析 `$ARGUMENTS`，提取 PDF 路径和可选参数
2. 调用 `scripts/convert.py` 执行转换
3. 返回转换结果路径

## 命令格式

```bash
python .claude/skills/pdf2md/scripts/convert.py $ARGUMENTS
```

## 可选参数

| 参数 | 缩写 | 默认值 | 说明 |
|------|------|--------|------|
| `--max-pages` | `-m` | 0（全部） | 最大处理页数 |
| `--output` | `-o` | 同名 .md | 输出路径 |
| `--concurrency` | `-c` | 8 | 并发数 |
| `--dpi` | — | 300 | 渲染 DPI |
