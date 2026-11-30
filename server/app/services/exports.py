"""CSV (UTF-8 with BOM, Indonesian headers, raw numbers) and XLSX exports for admin lists (spec 14.8, 14.9)."""

import csv
import io
from collections.abc import Sequence

from openpyxl import Workbook
from openpyxl.styles import Font

RUPIAH_FORMAT = '"Rp "#,##0'


def build_csv(headers: Sequence[str], rows: Sequence[Sequence[object]]) -> bytes:
    """Return CSV bytes starting with a UTF-8 BOM so Excel detects the encoding."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=",", lineterminator="\r\n")
    writer.writerow(headers)
    writer.writerows(rows)
    return ("﻿" + buffer.getvalue()).encode("utf-8")


def build_xlsx(
    sheet_title: str,
    headers: Sequence[str],
    rows: Sequence[Sequence[object]],
    money_columns: Sequence[int] = (),
) -> bytes:
    """Return an XLSX workbook with one sheet, bold header, frozen header row, and Rupiah columns."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = sheet_title[:31]
    sheet.append(list(headers))
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for row in rows:
        sheet.append(list(row))
    for column in money_columns:
        for cell in sheet.iter_rows(min_row=2, min_col=column + 1, max_col=column + 1):
            cell[0].number_format = RUPIAH_FORMAT
    for index, header in enumerate(headers, start=1):
        width = max(
            [len(str(header))] + [len(str(r[index - 1])) for r in rows[:200] if len(r) >= index]
        )
        sheet.column_dimensions[sheet.cell(row=1, column=index).column_letter].width = min(
            max(width + 2, 10), 40
        )
    sheet.freeze_panes = "A2"
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
