"""Preview, stage, or verify a byte-preserving split of an approved UTF-8 batch."""

import argparse
import codecs
import re
from dataclasses import dataclass
from pathlib import Path


HEADING = re.compile(r"^第([0-9]+)章[ \t\u3000]+([^\r\n]+)\r?$", re.MULTILINE)
CHAPTER_FILE = re.compile(r"([0-9]+)_.*\.txt", re.IGNORECASE)
UNSAFE_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


@dataclass(frozen=True)
class Chapter:
    number: int
    filename: str
    data: bytes


def chapter_span(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"([0-9]+)-([0-9]+)", value)
    if match:
        first, last = map(int, match.groups())
        if 0 < first <= last:
            return first, last
    raise argparse.ArgumentTypeError("使用正数范围，例如 618-629。")


def split_batch(source: bytes, first: int, last: int) -> list[Chapter]:
    bom = codecs.BOM_UTF8 if source.startswith(codecs.BOM_UTF8) else b""
    body = source[len(bom):].decode("utf-8")
    if re.search(r"\r(?!\n)", body):
        raise ValueError("源稿需使用 LF 或 CRLF 换行。")

    headings = list(HEADING.finditer(body))
    if not headings or headings[0].start() != 0:
        raise ValueError("首行必须是“第618章 章名”格式的章节标题。")

    numbers = [int(heading[1]) for heading in headings]
    expected = range(first, last + 1)
    if len(numbers) != len(expected) or any(
        actual != wanted for actual, wanted in zip(numbers, expected)
    ):
        raise ValueError(f"章号与指定范围 {first}-{last} 不符。检测到：{numbers}")

    chapters = []
    chunks = []
    for index, (number, heading) in enumerate(zip(numbers, headings)):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(body)
        title = heading[2].strip()
        if not title or UNSAFE_FILENAME.search(title):
            raise ValueError(f"第 {number} 章的标题无法安全用于文件名，请单独处理。")
        if not body[heading.end():end].strip():
            raise ValueError(f"第 {number} 章没有正文。")
        chunk = body[heading.start():end].encode("utf-8")
        chunks.append(chunk)
        chapters.append(Chapter(number, f"{number:04d}_{title}.txt", bom + chunk))

    if bom + b"".join(chunks) != source:
        raise ValueError("拆转回拼与源文件字节不一致。")
    return chapters


def check_directory(directory: Path, chapters: list[Chapter]) -> None:
    expected = {chapter.number: chapter.filename for chapter in chapters}
    for path in directory.iterdir():
        match = CHAPTER_FILE.fullmatch(path.name)
        if match:
            number = int(match[1])
            if number in expected and path.name != expected[number]:
                raise ValueError(f"第 {number} 章另有不同文件名，请核对版本。")
    for chapter in chapters:
        destination = directory / chapter.filename
        if not destination.is_file() or destination.read_bytes() != chapter.data:
            raise ValueError(f"第 {chapter.number} 章缺失或字节不一致。")


def main() -> None:
    parser = argparse.ArgumentParser(description="无损拆转作者已修订的 TXT 合稿。")
    parser.add_argument("source", type=Path, help="作者指定的 UTF-8 合稿")
    parser.add_argument("--chapters", required=True, type=chapter_span, help="连续章号范围")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--extract", type=Path, help="写入一个尚不存在的暂存目录")
    action.add_argument("--check", type=Path, help="只读核对已有拆章目录")
    args = parser.parse_args()
    first, last = args.chapters

    try:
        chapters = split_batch(args.source.read_bytes(), first, last)
        result = "已通过回拼预检"
        if args.extract:
            args.extract.mkdir()
            for chapter in chapters:
                with (args.extract / chapter.filename).open("xb") as file:
                    file.write(chapter.data)
            check_directory(args.extract, chapters)
            result = "已写入并核对暂存拆章"
        elif args.check:
            check_directory(args.check, chapters)
            result = "已与现有拆章逐章核对字节"
    except (OSError, ValueError) as error:
        parser.exit(1, f"失败：{error}\n")
    print(f"{result}：{first}-{last}，共 {len(chapters)} 章。")


if __name__ == "__main__":
    main()
