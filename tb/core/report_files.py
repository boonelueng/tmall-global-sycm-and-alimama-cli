"""官方原件的本地处理。"""
import csv
import io
import re
import zipfile
from pathlib import Path
from .errors import TbError


def archive(root, shop, period, name):
    if not re.fullmatch(r"[\w ()（）-]{1,80}", shop) or not shop.strip():
        raise TbError("请提供有效店铺目录名")
    dates = re.findall(r"\d{4}-\d\d-\d\d", period)
    if len(dates) != 2:
        raise TbError("无法识别任务日期范围")
    return root / shop.strip() / "万相台国际" / "_".join(dates) / name.split("_")[0]


def process(path, extract, excel, reuse=False):
    if not (extract or excel):
        return []
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    outputs = []
    with zipfile.ZipFile(path) as z:
        for index, item in enumerate(z.infolist(), 1):
            if not item.filename.lower().endswith(".csv"):
                continue
            raw = z.read(item)
            stem = path.stem + (f"_{index}" if len(z.infolist()) > 1 else "")
            if extract:
                target = path.parent / (stem + ".csv")
                if not target.exists():
                    with target.open("xb") as f:
                        f.write(raw)
                elif target.read_bytes() != raw:
                    raise TbError("同名 CSV 内容不同，未覆盖")
                outputs.append(str(target))
            if excel:
                target = path.parent / (stem + ".xlsx")
                if target.exists():
                    if reuse and target.is_file() and not target.is_symlink():
                        outputs.append(str(target))
                        continue
                    raise TbError("同名 Excel 已存在，未覆盖")
                try:
                    text = raw.decode("utf-8-sig")
                except UnicodeDecodeError:
                    text = raw.decode("gb18030")
                book = Workbook(write_only=True)
                sheet = book.create_sheet("官方报表")
                for row in csv.reader(io.StringIO(text, newline="")):
                    cells = []
                    for value in row:
                        cell = WriteOnlyCell(sheet, value=value)
                        cell.data_type = "s"
                        cells.append(cell)
                    sheet.append(cells)
                with target.open("xb") as f:
                    book.save(f)
                outputs.append(str(target))
    if not outputs:
        raise TbError("压缩包内没有 CSV，已保留原件")
    return outputs
