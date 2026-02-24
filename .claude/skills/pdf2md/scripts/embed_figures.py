#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Figure Embedding Post-processor
Paper2MD — paper2md subagent 后处理脚本

将图表提取结果嵌入 Markdown 文档：
- 读取 manifest.json（图表标签 → 文件名映射）
- 在 Markdown 中找到图表说明行（如 "Figure 1: ..."）
- 在说明行前插入图片嵌入（![Figure 1](./figures/figure-1.png)）
- 移除 VLM 生成的图表占位符（[Figure X: 描述]）
- 跳过已有 Markdown 表格渲染的 Table 图片嵌入

使用方法:
    python embed_figures.py <markdown_path> <manifest_path>

说明:
    - 只处理"说明行"（独立成行、以 Figure/Table 开头的行）
    - 不修改段落内的文字引用（如 "...as shown in Figure 1..."）
    - 若图表未被成功提取（不在 manifest 中），跳过该行不作修改
    - Table 已被 VLM 转换为 Markdown 表格时，跳过图片嵌入
    - Figure 的 VLM 占位符（[Figure X: ...]）在嵌入真实图片后自动移除
"""

import re
import sys
import json
from pathlib import Path


def normalize_label(label: str) -> str:
    """规范化图表标签以匹配 manifest 键。

    处理：
        - 去除 bold/italic 标记：**Figure 1** -> Figure 1
        - 去除末尾标点：Figure 1: -> Figure 1
        - 规范化 Fig./Fig -> Figure
    """
    # 去除 Markdown 强调标记
    label = re.sub(r'\*+', '', label)
    label = re.sub(r'_+', '', label)
    label = label.strip()
    # 去除末尾 :、.、，
    label = label.rstrip(':.,')
    label = label.strip()
    # 规范化缩写
    label = re.sub(r'^Fig\.\s+', 'Figure ', label, flags=re.IGNORECASE)
    label = re.sub(r'^Fig\s+', 'Figure ', label, flags=re.IGNORECASE)
    # 统一大小写：首字母大写
    if label:
        label = label[0].upper() + label[1:]
    return label


# 匹配图表说明行的正则：
# 行首可有 ** 或 * 标记，然后是 Figure/Table N（可选子图），
# 标签后可有关闭的 ** 标记，然后 : 或 .
# 兼容模式：**Figure 1: ...、**Figure 1**: ...、**Figure 1.**、Figure 1: ...
CAPTION_LINE_RE = re.compile(
    r'^(\*{0,2})((?:Figure|Table|Fig\.?)\s+\d+(?:\s*\([a-zA-Z]\))?)[\s*]*[:\.]',
    re.IGNORECASE
)

# 匹配 VLM 生成的图表占位符行的开头（如 [Figure 1: 描述...]）
PLACEHOLDER_START_RE = re.compile(
    r'^\[((?:Figure|Table|Fig\.?)\s+\d+(?:\s*\([a-zA-Z]\))?)\s*[:\|]',
    re.IGNORECASE
)

# 匹配已嵌入的图片引用（防止重复运行导致重复嵌入）
EXISTING_EMBED_RE = re.compile(
    r'^!\[((?:Figure|Table|Fig\.?)\s+\d+(?:\s*\([a-zA-Z]\))?)\]\(',
    re.IGNORECASE
)


def has_markdown_table_nearby(lines: list, caption_idx: int, lookahead: int = 15) -> bool:
    """检查 caption 行之后是否有 Markdown 表格（| 开头的行）。

    用于判断 Table 是否已被 VLM 渲染为 Markdown 文本格式，
    若已渲染则无需再嵌入图片。
    """
    for j in range(caption_idx + 1, min(caption_idx + 1 + lookahead, len(lines))):
        stripped = lines[j].strip()
        if stripped.startswith('|') and '|' in stripped[1:]:
            return True
        # 遇到下一个标题或分隔线时停止搜索
        if stripped.startswith('#') or stripped == '---':
            break
    return False


def embed_figures(md_path: str, manifest_path: str) -> int:
    """将图片嵌入引用插入 Markdown 文档。

    核心逻辑：
    1. 移除 VLM 占位符：[Figure X: 描述] → 删除（真实图片将替代）
    2. Table 智能处理：若 Markdown 中已有表格渲染 → 跳过图片嵌入
    3. Figure 嵌入：在说明行前插入 ![Figure X](./figures/figure-x.png)
    4. 防重复：已嵌入的图片不会再次嵌入（支持多次运行）

    Args:
        md_path:       Markdown 文件路径（将被就地修改）
        manifest_path: manifest.json 路径

    Returns:
        成功嵌入的图片数量
    """
    md_file = Path(md_path)
    manifest_file = Path(manifest_path)

    if not md_file.exists():
        print(f"错误: Markdown 文件不存在: {md_path}", file=sys.stderr)
        return 0

    if not manifest_file.exists():
        print(f"警告: manifest.json 不存在: {manifest_path}，跳过图片嵌入", file=sys.stderr)
        return 0

    manifest: dict = json.loads(manifest_file.read_text(encoding="utf-8"))

    if not manifest:
        print("manifest.json 为空，无图片可嵌入")
        return 0

    md_text = md_file.read_text(encoding="utf-8")
    lines = md_text.split('\n')
    new_lines = []
    embed_count = 0
    table_skip_count = 0
    placeholder_remove_count = 0
    embedded_labels = set()  # 避免同一图表嵌入多次

    # 预扫描已有的图片嵌入（防止重复运行导致重复嵌入）
    for line in lines:
        m = EXISTING_EMBED_RE.match(line.strip())
        if m:
            norm = normalize_label(m.group(1))
            embedded_labels.add(norm)

    # 多行占位符追踪状态
    in_placeholder = False

    for i, line in enumerate(lines):
        stripped = line.strip()

        # === 处理多行占位符内的行 ===
        if in_placeholder:
            if stripped.endswith(']'):
                in_placeholder = False
                placeholder_remove_count += 1
            continue  # 跳过占位符内的所有行

        # === 检测 VLM 占位符起始行 ===
        ph_match = PLACEHOLDER_START_RE.match(stripped)
        if ph_match:
            raw_label = ph_match.group(1)
            norm_label = normalize_label(raw_label)
            if norm_label in manifest:
                if stripped.endswith(']'):
                    # 单行占位符，直接跳过
                    placeholder_remove_count += 1
                    continue
                else:
                    # 多行占位符开始
                    in_placeholder = True
                    continue

        # === 处理图表说明行 ===
        match = CAPTION_LINE_RE.match(stripped)
        if match:
            raw_label = match.group(2)
            norm_label = normalize_label(raw_label)

            # 检查 manifest 中是否有对应图片
            if norm_label in manifest and norm_label not in embedded_labels:
                # Table 特殊处理：如果 Markdown 中已有表格渲染，跳过图片嵌入
                if norm_label.startswith('Table') and has_markdown_table_nearby(lines, i):
                    embedded_labels.add(norm_label)
                    table_skip_count += 1
                    print(f"  [跳过] {norm_label} — Markdown 表格已存在，无需图片嵌入")
                    new_lines.append(line)
                    continue

                filename = manifest[norm_label]
                img_ref = f'![{norm_label}](./figures/{filename})'
                new_lines.append(img_ref)
                new_lines.append('')  # 空行分隔
                embedded_labels.add(norm_label)
                embed_count += 1
                print(f"  [嵌入] {norm_label} -> ./figures/{filename}")

        new_lines.append(line)

    # 清理占位符移除后可能产生的多余空行
    cleaned_lines = _collapse_blank_lines(new_lines)

    modified = embed_count > 0 or placeholder_remove_count > 0 or table_skip_count > 0
    if modified:
        md_file.write_text('\n'.join(cleaned_lines), encoding="utf-8")
        summary = []
        if embed_count > 0:
            summary.append(f"嵌入 {embed_count} 张图片")
        if table_skip_count > 0:
            summary.append(f"跳过 {table_skip_count} 个已有 Markdown 的表格")
        if placeholder_remove_count > 0:
            summary.append(f"移除 {placeholder_remove_count} 个 VLM 占位符")
        print(f"{'，'.join(summary)} -> {md_path}")
    else:
        print("未找到匹配的图表说明行，Markdown 未修改")

    return embed_count


def _collapse_blank_lines(lines: list) -> list:
    """将连续 3 个以上空行压缩为 2 个。"""
    result = []
    blank_count = 0
    for line in lines:
        if line.strip() == '':
            blank_count += 1
            if blank_count <= 2:
                result.append(line)
        else:
            blank_count = 0
            result.append(line)
    return result


def main():
    if len(sys.argv) != 3:
        print(f"用法: python {Path(sys.argv[0]).name} <markdown_path> <manifest_path>")
        sys.exit(1)

    md_path = sys.argv[1]
    manifest_path = sys.argv[2]

    count = embed_figures(md_path, manifest_path)
    if count == 0 and not Path(manifest_path).exists():
        sys.exit(1)


if __name__ == "__main__":
    main()
