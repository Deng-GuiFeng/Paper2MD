#!/usr/bin/env python3
"""
Paper2MD — 将学术 PDF 论文转换为高质量 Markdown

用法:
    python convert.py <pdf文件路径> [选项]

选项:
    -m, --max-pages <num>   最大处理页数（默认全部）
    -o, --output <path>     输出路径（默认与 PDF 同目录同名 .md）
    -c, --concurrency <num> 并发数（默认 8）
    --dpi <num>             渲染 DPI（默认 300）
"""

import argparse
import base64
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Dict, List, Optional

# ---------------------------------------------------------------------------
# 依赖检查
# ---------------------------------------------------------------------------

try:
    import fitz  # pymupdf
except ImportError:
    print("错误: 请安装 pymupdf — pip install pymupdf", file=sys.stderr)
    sys.exit(1)

try:
    from openai import OpenAI
except ImportError:
    print("错误: 请安装 openai — pip install openai", file=sys.stderr)
    sys.exit(1)

try:
    from tenacity import (
        retry,
        retry_if_exception_type,
        stop_after_attempt,
        wait_exponential,
    )
except ImportError:
    print("错误: 请安装 tenacity — pip install tenacity", file=sys.stderr)
    sys.exit(1)

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None  # 可选依赖，不强制

# ---------------------------------------------------------------------------
# .env 加载：向上查找项目根目录的 .env
# ---------------------------------------------------------------------------

def _load_dotenv() -> None:
    """从脚本所在目录向上查找并加载 .env 文件。"""
    if load_dotenv is None:
        return
    # 从项目根目录（scripts/ 的三级父目录）开始查找
    search = Path(__file__).resolve().parent
    for _ in range(5):
        env_file = search / ".env"
        if env_file.is_file():
            load_dotenv(env_file)
            return
        search = search.parent

_load_dotenv()

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

SKILL_DIR = Path(__file__).resolve().parent.parent
PROMPT_PATH = SKILL_DIR / "prompt.md"
SYSTEM_PROMPT = (
    PROMPT_PATH.read_text(encoding="utf-8")
    if PROMPT_PATH.exists()
    else "你是一个专业的学术论文解析助手。请将给定的论文页面转换为 Markdown 格式。"
)

DEFAULT_CONCURRENCY = 8
DEFAULT_DPI = 300


# ---------------------------------------------------------------------------
# PDF 渲染器
# ---------------------------------------------------------------------------

class PDFRenderer:
    """使用 pymupdf 将 PDF 页面渲染为 base64 编码的 JPEG 图片。"""

    def __init__(self, pdf_path: str, dpi: int = DEFAULT_DPI):
        self.pdf_path = str(pdf_path)
        self.dpi = dpi
        self._doc: Optional[fitz.Document] = None

    # 上下文管理器：打开一次 PDF，复用到所有页面渲染完成
    def __enter__(self) -> "PDFRenderer":
        self._doc = fitz.open(self.pdf_path)
        return self

    def __exit__(self, *exc) -> None:
        if self._doc:
            self._doc.close()
            self._doc = None

    @property
    def page_count(self) -> int:
        if self._doc is None:
            raise RuntimeError("请在 with 语句中使用 PDFRenderer")
        return len(self._doc)

    def render_page(self, page_num: int) -> str:
        """渲染单页为 base64 JPEG 字符串。"""
        if self._doc is None:
            raise RuntimeError("请在 with 语句中使用 PDFRenderer")
        page = self._doc.load_page(page_num)
        zoom = self.dpi / 72
        mat = fitz.Matrix(zoom, zoom)
        pix = page.get_pixmap(matrix=mat)
        img_bytes = pix.tobytes("jpeg")
        return base64.b64encode(img_bytes).decode("ascii")

    def render_pages(self, page_nums: List[int]) -> Dict[int, str]:
        """批量渲染，返回 {页码: base64_str}。"""
        return {n: self.render_page(n) for n in page_nums}


# ---------------------------------------------------------------------------
# AI 解析器（DashScope qwen3.5-plus，OpenAI 兼容协议）
# ---------------------------------------------------------------------------

class VLMParser:
    """调用视觉语言模型将页面图片解析为 Markdown。"""

    def __init__(
        self,
        api_key: Optional[str] = None,
        concurrency: int = DEFAULT_CONCURRENCY,
    ):
        self.api_key = api_key or os.getenv("DASHSCOPE_API_KEY")
        if not self.api_key:
            raise ValueError(
                "未找到 API Key。请设置环境变量 DASHSCOPE_API_KEY，"
                "或在项目根目录创建 .env 文件。"
            )
        self.client = OpenAI(
            api_key=self.api_key,
            base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        )
        self.model = "qwen3.5-plus"
        self.concurrency = concurrency

    # 重试策略：仅对网络 / 服务端错误重试，客户端错误（如 400）不重试
    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=30),
        retry=retry_if_exception_type((ConnectionError, TimeoutError, OSError)),
        reraise=True,
    )
    def parse_page(self, base64_image: str, page_label: str = "") -> str:
        """将单页 base64 图片发送给 VLM，返回 Markdown 文本。"""
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/jpeg;base64,{base64_image}",
                        },
                    },
                    {
                        "type": "text",
                        "text": "请将此论文页面精确转换为 Markdown。",
                    },
                ],
            },
        ]

        # 流式请求——只拼接 content，忽略 reasoning_content（qwen3.5-plus hybrid thinking）
        completion = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            stream=True,
        )

        parts: list[str] = []
        for chunk in completion:
            delta = chunk.choices[0].delta
            if hasattr(delta, "content") and delta.content:
                parts.append(delta.content)

        raw = "".join(parts)
        return _postprocess(raw)

    def parse_pages(
        self,
        base64_images: Dict[int, str],
        progress_callback=None,
    ) -> Dict[int, str]:
        """并发解析多页，返回 {页码: markdown}。"""
        results: Dict[int, str] = {}
        total = len(base64_images)
        done = 0

        with ThreadPoolExecutor(max_workers=self.concurrency) as pool:
            futures = {
                pool.submit(self.parse_page, img, f"p{n+1}"): n
                for n, img in base64_images.items()
            }
            for future in as_completed(futures):
                page_num = futures[future]
                done += 1
                try:
                    results[page_num] = future.result()
                    if progress_callback:
                        progress_callback(done, total, page_num, success=True)
                except Exception as exc:
                    results[page_num] = f"\n\n> **[页面 {page_num + 1} 解析失败: {exc}]**\n\n"
                    if progress_callback:
                        progress_callback(done, total, page_num, success=False)

        # 按页码排序
        return dict(sorted(results.items()))


# ---------------------------------------------------------------------------
# 后处理
# ---------------------------------------------------------------------------

def _postprocess(text: str) -> str:
    """清理 VLM 输出中的常见瑕疵。"""
    # 去除首尾空白
    text = text.strip()

    # 移除外层 markdown 代码块包裹（如 ```markdown ... ```）
    code_block = re.match(r"^```(?:markdown|md)?\s*\n(.*?)```\s*$", text, re.DOTALL)
    if code_block:
        text = code_block.group(1).strip()

    # 移除末尾孤立的页码数字（仅当最后一行是纯数字时）
    lines = text.rsplit("\n", 1)
    if len(lines) == 2 and lines[1].strip().isdigit():
        text = lines[0].rstrip()

    # 移除开头孤立的页码数字（仅当第一行是纯数字时）
    lines = text.split("\n", 1)
    if len(lines) == 2 and lines[0].strip().isdigit():
        text = lines[1].lstrip()

    return text


def _merge_pages(pages: Dict[int, str]) -> str:
    """将各页 Markdown 合并为完整文档。

    处理逻辑：
    1. 移除非首页重复出现的论文标题（running header）
    2. 合并跨页断字（如 "responsi-" + "ble" → "responsible"）
    3. 页面间用 HTML 注释标记页码，方便溯源
    """
    sorted_nums = sorted(pages.keys())
    if not sorted_nums:
        return ""

    # 提取首页标题，用于检测后续页面的 running header
    first_page = pages[sorted_nums[0]]
    title_line = ""
    for line in first_page.split("\n"):
        line_stripped = line.strip()
        if line_stripped.startswith("# ") and not line_stripped.startswith("## "):
            title_line = line_stripped
            break

    parts: list[str] = []
    for i, page_num in enumerate(sorted_nums):
        content = pages[page_num]

        # 非首页：移除 running header（与首页标题相同的 # 标题行）
        if i > 0 and title_line:
            content = _remove_running_header(content, title_line)

        if i > 0:
            # 尝试合并跨页断字
            prev = parts[-1]
            prev, content = _merge_hyphenation(prev, content)
            parts[-1] = prev
            parts.append(f"\n\n<!-- page {page_num + 1} -->\n\n")
        parts.append(content)

    return "".join(parts)


def _remove_running_header(text: str, title_line: str) -> str:
    """移除页面开头与论文标题相同的 running header。"""
    lines = text.split("\n")
    # 查找前 5 行中是否有与标题相同的行
    for idx in range(min(5, len(lines))):
        if lines[idx].strip() == title_line:
            # 移除该行及紧跟的空行
            lines.pop(idx)
            while idx < len(lines) and lines[idx].strip() == "":
                lines.pop(idx)
            return "\n".join(lines)
    return text


def _merge_hyphenation(prev_text: str, next_text: str) -> tuple:
    """合并跨页断字：如果前页末尾以 "xxx-" 结束，尝试与后页首词拼接。"""
    prev_lines = prev_text.rstrip().rsplit("\n", 1)
    if len(prev_lines) < 2:
        return prev_text, next_text

    last_line = prev_lines[1]

    # 检测末尾是否为断字连字符（英文单词后紧跟 -）
    hyphen_match = re.search(r"([a-zA-Z]+)-\s*$", last_line)
    if not hyphen_match:
        return prev_text, next_text

    # 获取后页首个单词
    next_stripped = next_text.lstrip("\n")
    word_match = re.match(r"([a-zA-Z]+)", next_stripped)
    if not word_match:
        return prev_text, next_text

    # 拼接：移除连字符，合并单词
    word_suffix = word_match.group(1)
    merged_line = last_line[:hyphen_match.end() - 1] + word_suffix
    new_prev = prev_lines[0] + "\n" + merged_line
    new_next = next_stripped[len(word_suffix):]

    return new_prev, new_next


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def convert_pdf(
    pdf_path: str,
    output_path: Optional[str] = None,
    dpi: int = DEFAULT_DPI,
    concurrency: int = DEFAULT_CONCURRENCY,
    max_pages: int = 0,
) -> str:
    """将 PDF 转换为 Markdown 并写入文件。

    Args:
        pdf_path:    输入 PDF 路径
        output_path: 输出 .md 路径（默认同名同目录）
        dpi:         渲染 DPI
        concurrency: 并发数
        max_pages:   最大页数（0 = 全部）

    Returns:
        生成的 Markdown 全文
    """
    pdf_path = Path(pdf_path).resolve()
    if not pdf_path.exists():
        raise FileNotFoundError(f"PDF 文件不存在: {pdf_path}")

    if output_path is None:
        output_path = pdf_path.with_suffix(".md")
    else:
        output_path = Path(output_path).resolve()

    # ── 渲染 ──
    with PDFRenderer(pdf_path, dpi=dpi) as renderer:
        total_pages = renderer.page_count
        page_nums = list(range(min(max_pages, total_pages) if max_pages > 0 else total_pages))

        print(f"[Paper2MD] 文件: {pdf_path.name}")
        print(f"[Paper2MD] 总页数: {total_pages}，处理: {len(page_nums)} 页，DPI: {dpi}")

        t0 = time.time()
        print("[Paper2MD] 渲染页面图片...", flush=True)
        images = renderer.render_pages(page_nums)
        print(f"[Paper2MD] 渲染完成 ({time.time() - t0:.1f}s)", flush=True)

    # ── 解析 ──
    def _progress(done, total, page_num, success):
        status = "✓" if success else "✗"
        print(f"[Paper2MD] [{done}/{total}] 页 {page_num + 1} {status}", flush=True)

    parser = VLMParser(concurrency=concurrency)
    print(f"[Paper2MD] 调用 {parser.model} 解析（并发 {concurrency}）...", flush=True)
    t1 = time.time()
    md_pages = parser.parse_pages(images, progress_callback=_progress)
    print(f"[Paper2MD] 解析完成 ({time.time() - t1:.1f}s)", flush=True)

    # ── 合并 & 写入 ──
    full_md = _merge_pages(md_pages)
    output_path.write_text(full_md, encoding="utf-8")
    print(f"[Paper2MD] 输出: {output_path}")

    return full_md


# ---------------------------------------------------------------------------
# CLI 入口
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Paper2MD — 将学术 PDF 论文转换为 Markdown",
    )
    parser.add_argument("pdf_path", help="PDF 文件路径")
    parser.add_argument("-m", "--max-pages", type=int, default=0,
                        help="最大处理页数，0 = 全部（默认 0）")
    parser.add_argument("-o", "--output", type=str, default=None,
                        help="输出 .md 文件路径")
    parser.add_argument("-c", "--concurrency", type=int, default=DEFAULT_CONCURRENCY,
                        help=f"并发数（默认 {DEFAULT_CONCURRENCY}）")
    parser.add_argument("--dpi", type=int, default=DEFAULT_DPI,
                        help=f"渲染 DPI（默认 {DEFAULT_DPI}）")
    args = parser.parse_args()

    try:
        convert_pdf(
            pdf_path=args.pdf_path,
            output_path=args.output,
            dpi=args.dpi,
            concurrency=args.concurrency,
            max_pages=args.max_pages,
        )
    except Exception as exc:
        print(f"[Paper2MD] 错误: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
