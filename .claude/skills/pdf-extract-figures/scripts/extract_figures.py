#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
PDF Figure/Table Extraction Tool
Paper2MD — pdf-extract-figures skill

从学术 PDF 中提取所有或指定的图表（Figure/Table）为 PNG 文件。
使用 Qwen3.5-plus VLM 精确定位边界框，支持多轮质量评估。

使用方法:
    # 自动提取所有图表（推荐）
    python extract_figures.py <pdf_path> --auto -d <output_dir>

    # 批量提取指定图表
    python extract_figures.py <pdf_path> --batch "Figure 1,Figure 2,Table 1" -d <output_dir>

    # 单图提取
    python extract_figures.py <pdf_path> "Figure 1" [-o output_path]

技术特性:
    - O(n) 文本扫描预定位候选页，大幅减少 VLM 调用次数
    - 多轮质量评估 + 坐标细化（默认 3 轮，可调）
    - 支持子图（Figure 1(a)）
    - --auto 模式自动发现所有图表标签
    - 输出 manifest.json 供后续 Markdown 嵌入使用

核心逻辑基于 Paper2PPT 项目的 extract-pdf-figure skill。
"""

import os
import re
import sys
import json
import base64
import argparse
import tempfile
from pathlib import Path
from typing import Optional, Tuple, List, Dict, Any

# 加载 .env 环境变量
try:
    from dotenv import load_dotenv
    # 从脚本向上查找项目根目录（.claude/skills/pdf-extract-figures/scripts/）
    project_root = Path(__file__).resolve().parents[4]
    env_path = project_root / ".env"
    if env_path.exists():
        load_dotenv(env_path)
    else:
        load_dotenv()
except ImportError:
    pass

# 依赖检查
try:
    import fitz  # PyMuPDF
    from PIL import Image, ImageDraw
    from openai import OpenAI
except ImportError as e:
    print(f"缺少依赖: {e}")
    print("请运行: pip install PyMuPDF Pillow openai python-dotenv")
    sys.exit(1)


# ============== 配置 ==============

API_KEY = os.environ.get("DASHSCOPE_API_KEY", "")
BASE_URL = os.environ.get("DASHSCOPE_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1")
MODEL = os.environ.get("QWEN_VL_MODEL", "qwen3.5-plus")

if not API_KEY:
    print("错误: 未设置 DASHSCOPE_API_KEY 环境变量。")
    print("请在项目根目录创建 .env 文件或设置系统环境变量。")
    sys.exit(1)

DEFAULT_MAX_ROUNDS = 3   # 默认质量评估轮数（Paper2MD 场景，平衡速度与精度）
DEFAULT_QUALITY_THRESHOLD = 10  # 达到该分数时提前结束轮次


# ============== 工具函数 ==============

def image_to_data_url(image_path: str) -> str:
    """将本地图片转换为 data URL"""
    ext = os.path.splitext(image_path)[1].lower()
    mime_map = {
        ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".png": "image/png", ".webp": "image/webp",
    }
    mime = mime_map.get(ext, "image/png")
    with open(image_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("utf-8")
    return f"data:{mime};base64,{b64}"


def pdf_page_to_image(pdf_path: str, page_num: int, dpi: int = 300) -> Image.Image:
    """将 PDF 页面渲染为 PIL Image"""
    doc = fitz.open(pdf_path)
    page = doc[page_num]
    zoom = dpi / 72.0
    mat = fitz.Matrix(zoom, zoom)
    pix = page.get_pixmap(matrix=mat, alpha=False)
    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
    doc.close()
    return img


def get_pdf_page_count(pdf_path: str) -> int:
    """获取 PDF 总页数"""
    doc = fitz.open(pdf_path)
    count = len(doc)
    doc.close()
    return count


def normalize_figure_name(name: str) -> str:
    """规范化图表名称（去除多余空格）"""
    name = name.strip()
    name = re.sub(r'\s*\(\s*', '(', name)
    name = re.sub(r'\s*\)\s*', ')', name)
    return name


def is_subfigure(figure_name: str) -> bool:
    """判断是否为子图（如 Figure 1(a)）"""
    pattern = r'(Figure|Table|Fig\.?)\s*\d+\s*[\(\[]?[a-zA-Z][\)\]]?'
    return bool(re.match(pattern, figure_name, re.IGNORECASE))


def label_to_filename(label: str) -> str:
    """将图表标签转换为安全的文件名。

    示例：
        "Figure 1"    -> "figure-1.png"
        "Table 2"     -> "table-2.png"
        "Figure 1(a)" -> "figure-1a.png"
        "Fig. 3"      -> "figure-3.png"
    """
    name = label.strip().lower()
    # 规范化 fig./fig 为 figure
    name = re.sub(r'^fig\.\s+', 'figure ', name)
    name = re.sub(r'^fig\s+', 'figure ', name)
    # 移除子图括号
    name = re.sub(r'\s*\(([a-z])\)', r'\1', name)
    # 空格替换为连字符
    name = re.sub(r'\s+', '-', name)
    # 移除非法字符
    name = re.sub(r'[^a-z0-9\-]', '', name)
    name = name.strip('-')
    return name + '.png'


def scan_all_figure_labels(pdf_path: str, figures_only: bool = False) -> List[str]:
    """扫描 PDF 全文，返回所有出现的图表标签（去重、排序）。

    识别格式：Figure N、Fig. N、Fig N、Table N，以及子图 Figure N(a)。
    返回：排序后的规范化标签列表，如 ["Figure 1", "Figure 2", "Table 1"]。

    Args:
        pdf_path:     PDF 文件路径
        figures_only: 若为 True，仅返回 Figure 标签，跳过 Table
                      （Table 通常已被 VLM 转换为 Markdown 文本，无需图片提取）
    """
    pattern = re.compile(
        r'\b((?:Figure|Fig\.?|Table)\s+\d+(?:\s*\([a-zA-Z]\))?)\b',
        re.IGNORECASE
    )
    doc = fitz.open(pdf_path)
    labels: set = set()

    for page_num in range(len(doc)):
        text = doc[page_num].get_text()
        for match in pattern.finditer(text):
            raw = match.group(1).strip()
            # 规范化 Fig./Fig -> Figure
            normalized = re.sub(r'^Fig\.\s+', 'Figure ', raw, flags=re.IGNORECASE)
            normalized = re.sub(r'^Fig\s+', 'Figure ', normalized, flags=re.IGNORECASE)
            # 规范化大小写：首字母大写
            normalized = normalized[0].upper() + normalized[1:]
            labels.add(normalized)

    doc.close()

    # 按类型和编号排序：Figure 1, Figure 2, ..., Table 1, Table 2, ...
    def sort_key(label: str):
        m = re.match(r'(Figure|Table)\s+(\d+)', label, re.IGNORECASE)
        if m:
            kind = 0 if m.group(1).lower() == 'figure' else 1
            num = int(m.group(2))
            subfig = 0 if '(' not in label else ord(label[label.index('(') + 1])
            return (kind, num, subfig)
        return (2, 0, 0)

    sorted_labels = sorted(labels, key=sort_key)

    if figures_only:
        sorted_labels = [l for l in sorted_labels if not l.lower().startswith('table')]

    return sorted_labels


# ============== 页面检测（文本扫描，O(n)）==============

def build_figure_search_variants(figure_name: str) -> List[str]:
    """为图表名称生成搜索变体（处理 Fig./Figure/Fig 等不同写法）"""
    normalized = normalize_figure_name(figure_name)
    variants: set = {normalized}

    # 子图：同时搜索父图
    sub_match = re.match(
        r'^((?:Figure|Table|Fig\.?)\s*\d+)\s*[\(\[]\s*[a-zA-Z]\s*[\)\]]',
        normalized, re.IGNORECASE
    )
    if sub_match:
        variants.add(sub_match.group(1))

    # 为每个变体添加 Figure/Fig./Fig 互换版本
    for v in list(variants):
        if re.match(r'(?i)^figure\s', v):
            suffix = re.sub(r'(?i)^figure\s+', '', v)
            variants.add(f'Fig. {suffix}')
            variants.add(f'Fig {suffix}')
        elif re.match(r'(?i)^fig\.\s', v):
            suffix = re.sub(r'(?i)^fig\.\s+', '', v)
            variants.add(f'Figure {suffix}')
            variants.add(f'Fig {suffix}')
        elif re.match(r'(?i)^fig\s', v) and not re.match(r'(?i)^fig\.', v):
            suffix = re.sub(r'(?i)^fig\s+', '', v)
            variants.add(f'Figure {suffix}')
            variants.add(f'Fig. {suffix}')

    return list(variants)


def detect_figure_pages_bulk(pdf_path: str, figure_names: List[str]) -> Dict[str, List[int]]:
    """单次 O(n) 扫描定位所有图表的候选页码。

    图表说明文字通常比正文引用出现得晚，因此将最后出现的页优先排序。

    Returns:
        {figure_name: [候选页码列表（0-indexed，最可能的页在前）]}
    """
    doc = fitz.open(pdf_path)
    all_variants = {name: build_figure_search_variants(name) for name in figure_names}
    page_hits: Dict[str, List[int]] = {name: [] for name in figure_names}

    for page_num in range(len(doc)):
        page_text = doc[page_num].get_text().lower()
        for figure_name in figure_names:
            if page_num in page_hits[figure_name]:
                continue
            for variant in all_variants[figure_name]:
                if variant.lower() in page_text:
                    page_hits[figure_name].append(page_num)
                    break

    doc.close()

    result: Dict[str, List[int]] = {}
    for name, pages in page_hits.items():
        result[name] = list(reversed(pages)) if len(pages) > 1 else pages
        page_nums = [p + 1 for p in result[name]]
        status = f"候选页 {page_nums}" if page_nums else "未检测到（将全文扫描）"
        print(f"  [文本扫描] '{name}': {status}")

    return result


# ============== Prompt 构建 ==============

def build_grounding_prompt(figure_name: str, is_sub: bool, include_extras: bool = True) -> str:
    """构建用于定位图表边界框的 VLM prompt"""
    normalized_name = normalize_figure_name(figure_name)

    if is_sub:
        return f"""Please locate "{normalized_name}" in this image and return ONLY its bounding box coordinates.

IMPORTANT RULES for sub-figure extraction:
1. "{normalized_name}" is a SUB-FIGURE (part of a larger figure)
2. Locate ONLY the specific sub-figure "{normalized_name}", NOT the entire figure
3. Include the sub-figure's own label if visible (like "(a)" or "a)")
4. Do NOT include the main figure's title, caption, or other sub-figures

Return coordinates in this exact JSON format:
{{"bbox": [x1, y1, x2, y2], "found": true}}

Coordinates are in 0-1000 scale.
If "{normalized_name}" is not found, return: {{"bbox": null, "found": false}}
Return ONLY the JSON, no other text. Do NOT use <think> tags."""

    elif include_extras:
        return f"""Please locate "{normalized_name}" in this image and return its bounding box coordinates.

## CRITICAL: MUST INCLUDE THE COMPLETE CAPTION!

1. **FIND THE CAPTION FIRST**:
   - For FIGURES: Look BELOW the diagram for text starting with "{normalized_name}:" or "{normalized_name} |"
   - For TABLES: Look ABOVE the table for the caption
   - Captions often span 2-3 lines - include ALL lines!

2. **THEN INCLUDE**: Main diagram/chart/table content, legends, axis labels, notes

3. **BOUNDING BOX TIPS**:
   - Better to include slightly more than to cut off caption text!
   - Add 20-30 units of margin below captions

Return coordinates in this exact JSON format:
{{"bbox": [x1, y1, x2, y2], "found": true}}

Coordinates are in 0-1000 scale.
If "{normalized_name}" is not found, return: {{"bbox": null, "found": false}}
Return ONLY the JSON, no other text. Do NOT use <think> tags."""

    else:
        return f"""Please locate "{normalized_name}" in this image and return its bounding box coordinates.

IMPORTANT: Extract ONLY the MAIN CONTENT, excluding caption and notes.

INCLUDE: The actual chart/diagram/table data, axis labels, sub-figure panels
DO NOT INCLUDE: Figure/Table number and caption text, external legends, footnotes

Return coordinates in this exact JSON format:
{{"bbox": [x1, y1, x2, y2], "found": true}}

Coordinates are in 0-1000 scale.
If "{normalized_name}" is not found, return: {{"bbox": null, "found": false}}
Return ONLY the JSON, no other text. Do NOT use <think> tags."""


def build_quality_assessment_prompt(
    figure_name: str,
    prev_bbox: List[float],
    is_sub: bool,
    include_extras: bool
) -> str:
    """构建质量评估 prompt"""
    normalized_name = normalize_figure_name(figure_name)

    if is_sub:
        return f"""You are evaluating a SUB-FIGURE extraction. The red rectangle shows the CURRENT extraction boundary.

Target: "{normalized_name}" (SUB-FIGURE)
Current bounding box (0-1000 scale): {prev_bbox}

Check: Does the red rectangle capture ONLY this sub-figure? Are other sub-figures or the main caption EXCLUDED?

Scoring: 10=perfect, 8-9=minor issues, 5-7=includes wrong content, 1-4=wrong sub-figure

Return JSON:
{{"quality_score": <1-10>, "issues": ["..."], "needs_refinement": true/false, "refined_bbox": [x1,y1,x2,y2] or null}}

Do NOT use <think> tags. Return ONLY JSON."""

    elif include_extras:
        return f"""Evaluate this figure/table extraction. The RED RECTANGLE shows the current boundary.

Target: {normalized_name}
Current bbox: {prev_bbox}

Check:
1. Is the ENTIRE caption text inside the red rectangle?
2. Is the main figure/table content fully included?
3. Are legends, axis labels, notes included?
4. Does it accidentally include OTHER figures/tables?

Scoring: 10=perfect, 8-9=minor issues, 6-7=caption partially cut/missing legend, 1-5=major problems

Return JSON:
{{"quality_score": <1-10>, "caption_status": "fully_included"|"partially_cut"|"missing", "issues": ["..."], "needs_refinement": true/false, "refined_bbox": [x1,y1,x2,y2] or null}}

Do NOT use <think> tags. ONLY return JSON."""

    else:
        return f"""Evaluate figure/table extraction (MAIN CONTENT ONLY, no caption). Red rectangle = current boundary.

Target: "{normalized_name}"
Current bbox: {prev_bbox}

Check: Does it capture the main content? Does it exclude the caption text?

Scoring: 10=perfect, 8-9=minor issues, 5-7=includes caption or misses content, 1-4=major errors

Return JSON:
{{"quality_score": <1-10>, "issues": ["..."], "needs_refinement": true/false, "refined_bbox": [x1,y1,x2,y2] or null}}

Do NOT use <think> tags. Return ONLY JSON."""


# ============== VLM API 调用 ==============

def call_qwen_vl(
    image_path: str,
    prompt: str,
    temperature: float = 0.1
) -> Optional[Dict[str, Any]]:
    """调用 Qwen3.5-plus VLM（非流式，直接获取 JSON 结果）"""
    client = OpenAI(api_key=API_KEY, base_url=BASE_URL)

    messages = [
        {
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": image_to_data_url(image_path)}},
                {"type": "text", "text": prompt},
            ],
        }
    ]

    try:
        completion = client.chat.completions.create(
            model=MODEL,
            messages=messages,
            temperature=temperature,
            max_tokens=800,
        )

        response_text = completion.choices[0].message.content.strip()

        # 清理 <think> 标签和 markdown 代码块
        if "<think>" in response_text:
            response_text = re.sub(r'<think>.*?</think>', '', response_text, flags=re.DOTALL).strip()
        if "```json" in response_text:
            response_text = response_text.split("```json")[1].split("```")[0].strip()
        elif "```" in response_text:
            response_text = response_text.split("```")[1].split("```")[0].strip()

        result = json.loads(response_text)
        if isinstance(result, list):
            result = result[0] if result else None
        return result

    except json.JSONDecodeError as e:
        print(f"  JSON 解析失败: {e}")
        return None
    except Exception as e:
        print(f"  API 调用失败: {e}")
        return None


# ============== 图片处理 ==============

def draw_bbox_on_image(image: Image.Image, bbox: List[float]) -> Image.Image:
    """在图片上绘制边界框（用于质量评估）"""
    img_copy = image.copy()
    draw = ImageDraw.Draw(img_copy)
    width, height = image.size

    x1, y1, x2, y2 = bbox
    if max(bbox) > 1:  # 0-1000 坐标系
        x1, y1, x2, y2 = x1 / 1000 * width, y1 / 1000 * height, x2 / 1000 * width, y2 / 1000 * height
    else:  # 归一化坐标
        x1, y1, x2, y2 = x1 * width, y1 * height, x2 * width, y2 * height

    draw.rectangle([x1, y1, x2, y2], outline="red", width=3)
    return img_copy


def crop_image_by_bbox(
    image: Image.Image,
    bbox: List[float],
    padding_percent: float = 0.01
) -> Image.Image:
    """按边界框裁剪图片"""
    width, height = image.size
    x1, y1, x2, y2 = bbox

    max_coord = max(x1, y1, x2, y2)
    if max_coord > 1:
        if max_coord <= 1000:
            x1, y1, x2, y2 = x1 / 1000.0, y1 / 1000.0, x2 / 1000.0, y2 / 1000.0
        else:
            x1, y1, x2, y2 = x1 / width, y1 / height, x2 / width, y2 / height

    if x1 > x2:
        x1, x2 = x2, x1
    if y1 > y2:
        y1, y2 = y2, y1

    x1 = max(0, x1 - padding_percent)
    y1 = max(0, y1 - padding_percent)
    x2 = min(1.0, x2 + padding_percent)
    y2 = min(1.0, y2 + padding_percent)

    left, top = int(x1 * width), int(y1 * height)
    right, bottom = int(x2 * width), int(y2 * height)

    if right <= left or bottom <= top:
        print(f"  警告: 无效裁剪区域 ({left}, {top}, {right}, {bottom})")
        return image

    return image.crop((left, top, right, bottom))


# ============== 多轮提取核心逻辑 ==============

def extract_with_refinement(
    page_image: Image.Image,
    figure_name: str,
    is_sub: bool,
    include_extras: bool,
    max_rounds: int = DEFAULT_MAX_ROUNDS,
    quality_threshold: int = DEFAULT_QUALITY_THRESHOLD
) -> Optional[Tuple[List[float], int]]:
    """多轮质量评估 + 坐标细化提取。

    Returns:
        (final_bbox, quality_score) 或 None（未找到）
    """
    quality_score = 5

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        tmp_path = tmp.name
        page_image.save(tmp_path, "PNG")

    try:
        # 第 1 轮：初始定位
        print(f"    [第 1/{max_rounds} 轮] 初始定位...", flush=True)
        result = call_qwen_vl(
            tmp_path,
            build_grounding_prompt(figure_name, is_sub, include_extras)
        )

        if not result or not result.get("found") or not result.get("bbox"):
            return None

        current_bbox = result["bbox"]
        print(f"    初始边界框: {current_bbox}")

        # 后续轮：质量评估 + 细化
        for round_num in range(2, max_rounds + 1):
            img_with_bbox = draw_bbox_on_image(page_image, current_bbox)
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp_bbox:
                tmp_bbox_path = tmp_bbox.name
                img_with_bbox.save(tmp_bbox_path, "PNG")

            try:
                print(f"    [第 {round_num}/{max_rounds} 轮] 质量评估...", flush=True)
                assessment = call_qwen_vl(
                    tmp_bbox_path,
                    build_quality_assessment_prompt(figure_name, current_bbox, is_sub, include_extras),
                    temperature=0.2
                )

                if not assessment:
                    break

                quality_score = assessment.get("quality_score", 0)
                needs_refinement = assessment.get("needs_refinement", False)
                refined_bbox = assessment.get("refined_bbox")
                issues = assessment.get("issues", [])

                print(f"    质量评分: {quality_score}/10")
                if issues:
                    for issue in issues:
                        print(f"      - {issue}")

                if quality_score >= quality_threshold:
                    print(f"    质量达标（>={quality_threshold}），提前结束")
                    return (current_bbox, quality_score)

                if needs_refinement and refined_bbox:
                    delta = max(
                        abs(refined_bbox[i] - current_bbox[i]) for i in range(4)
                    )
                    if delta < 5:
                        print(f"    变化量过小（{delta:.1f}<5），视为收敛")
                        return (current_bbox, quality_score)
                    print(f"    细化边界框: {current_bbox} -> {refined_bbox}")
                    current_bbox = refined_bbox
                else:
                    return (current_bbox, quality_score)

            finally:
                os.unlink(tmp_bbox_path)

        print(f"    达到最大轮数，使用当前边界框")
        return (current_bbox, quality_score)

    finally:
        os.unlink(tmp_path)


def search_figure_in_pdf(
    pdf_path: str,
    figure_name: str,
    dpi: int = 300,
    include_extras: bool = True,
    max_rounds: int = DEFAULT_MAX_ROUNDS,
    page_candidates: Optional[List[int]] = None
) -> Optional[Tuple[int, List[float], Image.Image, int]]:
    """在 PDF 中搜索图表，返回 (页码, bbox, 页面图片, 质量评分)"""
    page_count = get_pdf_page_count(pdf_path)
    is_sub = is_subfigure(figure_name)

    if page_candidates:
        remaining = [p for p in range(page_count) if p not in set(page_candidates)]
        pages_to_search = page_candidates + remaining
    else:
        pages_to_search = list(range(page_count))

    mode_str = '子图' if is_sub else ('含说明文字' if include_extras else '仅主体')
    print(f"搜索 '{figure_name}' [{mode_str}]...", flush=True)

    for page_num in pages_to_search:
        is_candidate = page_candidates is not None and page_num in set(page_candidates)
        tag = " [候选页]" if is_candidate else ""
        print(f"  检查第 {page_num + 1} 页{tag}...", flush=True)

        page_image = pdf_page_to_image(pdf_path, page_num, dpi)
        result = extract_with_refinement(page_image, figure_name, is_sub, include_extras, max_rounds)

        if result:
            bbox, quality_score = result
            print(f"  找到 '{figure_name}'（第 {page_num + 1} 页，质量 {quality_score}/10）")
            return (page_num, bbox, page_image, quality_score)

    print(f"  未找到 '{figure_name}'")
    return None


# ============== 主要提取函数 ==============

def extract_figure(
    pdf_path: str,
    figure_name: str,
    output_path: Optional[str] = None,
    dpi: int = 300,
    include_extras: bool = True,
    max_rounds: int = DEFAULT_MAX_ROUNDS,
    page_candidates: Optional[List[int]] = None
) -> Optional[str]:
    """提取单个图表并保存为 PNG。

    Args:
        pdf_path:       PDF 文件路径
        figure_name:    图表名称，如 "Figure 1"、"Table 2"
        output_path:    输出 PNG 路径（默认自动生成）
        dpi:            渲染分辨率
        include_extras: 是否包含说明文字
        max_rounds:     VLM 质量评估最大轮数
        page_candidates: 预检测的候选页码（优化性能）

    Returns:
        输出文件路径，或 None（失败）
    """
    if not os.path.exists(pdf_path):
        print(f"错误: PDF 文件不存在: {pdf_path}")
        return None

    if page_candidates is None:
        page_candidates = detect_figure_pages_bulk(pdf_path, [figure_name]).get(figure_name, [])

    result = search_figure_in_pdf(pdf_path, figure_name, dpi, include_extras, max_rounds, page_candidates)

    if result is None:
        print(f"错误: PDF 中未找到 '{figure_name}'")
        return None

    page_num, bbox, page_image, quality_score = result

    is_sub = is_subfigure(figure_name)
    padding = 0.005 if is_sub else 0.01
    cropped = crop_image_by_bbox(page_image, bbox, padding)

    if output_path is None:
        pdf_name = Path(pdf_path).stem
        safe_name = re.sub(r'[^\w\-_\(\)]', '_', figure_name)
        output_dir = Path(pdf_path).parent / "extracted_figures"
        output_dir.mkdir(exist_ok=True)
        output_path = str(output_dir / f"{pdf_name}_{safe_name}.png")
    else:
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)

    cropped.save(output_path, "PNG", optimize=True)
    print(f"已保存: {output_path}（{cropped.size[0]}x{cropped.size[1]}）")

    return output_path


def batch_extract_figures(
    pdf_path: str,
    figure_names: List[str],
    output_dir: Optional[str] = None,
    dpi: int = 300,
    include_extras: bool = True,
    max_rounds: int = DEFAULT_MAX_ROUNDS
) -> Dict[str, Optional[str]]:
    """批量提取图表。

    单次 O(n) 文本扫描定位所有图表的候选页，再逐一 AI 提取。
    输出 manifest.json 到 output_dir。
    """
    results: Dict[str, Optional[str]] = {}

    if output_dir is None:
        output_dir = str(Path(pdf_path).parent / "extracted_figures")

    Path(output_dir).mkdir(parents=True, exist_ok=True)

    print(f"\n文本扫描定位候选页（单次扫描 {len(figure_names)} 个图表）...", flush=True)
    all_candidates = detect_figure_pages_bulk(pdf_path, figure_names)

    for i, figure_name in enumerate(figure_names):
        print(f"\n[{i + 1}/{len(figure_names)}] 提取 '{figure_name}'...", flush=True)

        filename = label_to_filename(figure_name)
        output_path = str(Path(output_dir) / filename)

        candidates = all_candidates.get(figure_name, [])
        result = extract_figure(pdf_path, figure_name, output_path, dpi, include_extras, max_rounds, candidates)
        results[figure_name] = result

    # 写入 manifest.json（仅成功提取的图表）
    manifest = {
        name: Path(path).name
        for name, path in results.items()
        if path is not None
    }
    manifest_path = Path(output_dir) / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    # 汇总报告
    success_count = sum(1 for v in results.values() if v is not None)
    print(f"\n{'=' * 50}")
    print(f"提取汇总: {success_count}/{len(figure_names)} 成功")
    if success_count < len(figure_names):
        failed = [name for name, path in results.items() if path is None]
        print(f"失败: {failed}")
    print(f"manifest.json: {manifest_path}")

    return results


def auto_extract_all(
    pdf_path: str,
    output_dir: str,
    dpi: int = 300,
    include_extras: bool = True,
    max_rounds: int = DEFAULT_MAX_ROUNDS,
    figures_only: bool = False
) -> Dict[str, Optional[str]]:
    """自动模式：扫描 PDF 发现所有图表标签，然后全部提取。

    Args:
        pdf_path:     PDF 文件路径
        output_dir:   输出目录（将创建 manifest.json）
        dpi:          渲染分辨率
        include_extras: 是否包含说明文字
        max_rounds:   VLM 质量评估最大轮数
        figures_only: 仅提取 Figure，跳过 Table

    Returns:
        {label: output_path_or_None}
    """
    print(f"[自动模式] 扫描 PDF 图表标签: {pdf_path}", flush=True)
    labels = scan_all_figure_labels(pdf_path, figures_only=figures_only)

    if not labels:
        print("[自动模式] 未找到任何图表标签")
        # 写空 manifest
        Path(output_dir).mkdir(parents=True, exist_ok=True)
        (Path(output_dir) / "manifest.json").write_text("{}", encoding="utf-8")
        return {}

    print(f"[自动模式] 发现 {len(labels)} 个图表: {', '.join(labels)}", flush=True)
    return batch_extract_figures(pdf_path, labels, output_dir, dpi, include_extras, max_rounds)


# ============== CLI 入口 ==============

def main():
    parser = argparse.ArgumentParser(
        description="从 PDF 中提取图表（Figure/Table）为 PNG 文件",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 自动提取所有图表
  python extract_figures.py paper.pdf --auto -d output/figures/

  # 批量提取指定图表
  python extract_figures.py paper.pdf --batch "Figure 1,Figure 2,Table 1" -d output/figures/

  # 单图提取
  python extract_figures.py paper.pdf "Figure 1"
  python extract_figures.py paper.pdf "Figure 1" --no-extras
        """
    )

    parser.add_argument("pdf_path", help="PDF 文件路径")
    parser.add_argument("figure_name", nargs="?", help="图表名称（单图模式，如 'Figure 1'）")
    parser.add_argument("--auto", action="store_true", help="自动发现并提取所有图表")
    parser.add_argument("--batch", "-b", help="批量提取，逗号分隔的图表名称列表")
    parser.add_argument("--output-dir", "-d", help="输出目录（批量/自动模式）")
    parser.add_argument("--output", "-o", help="输出路径（单图模式）")
    parser.add_argument("--dpi", type=int, default=300, help="渲染 DPI（默认 300）")
    parser.add_argument("--no-extras", action="store_true", help="仅提取主体，不含说明文字")
    parser.add_argument(
        "--max-rounds", type=int, default=DEFAULT_MAX_ROUNDS,
        help=f"VLM 质量评估最大轮数（默认 {DEFAULT_MAX_ROUNDS}）"
    )
    parser.add_argument(
        "--figures-only", action="store_true",
        help="仅提取 Figure，跳过 Table（Table 通常已被 VLM 转换为 Markdown 文本）"
    )

    args = parser.parse_args()
    include_extras = not args.no_extras

    if args.auto:
        if not args.output_dir:
            print("错误: --auto 模式需要 -d <输出目录>")
            sys.exit(1)
        auto_extract_all(
            args.pdf_path, args.output_dir, args.dpi, include_extras,
            args.max_rounds, figures_only=args.figures_only
        )

    elif args.batch:
        figure_names = [name.strip() for name in args.batch.split(",")]
        batch_extract_figures(
            args.pdf_path, figure_names, args.output_dir,
            args.dpi, include_extras, args.max_rounds
        )

    elif args.figure_name:
        extract_figure(
            args.pdf_path, args.figure_name, args.output,
            args.dpi, include_extras, args.max_rounds
        )

    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
