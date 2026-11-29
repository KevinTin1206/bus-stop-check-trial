"""Export the Demo's saved observations as one simple comparison sheet."""

from io import BytesIO
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from validation import RESULT_HEADERS, result_rows


def excel_bytes(rows: list[dict[str, Any]]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Results"
    sheet.append(list(RESULT_HEADERS))
    for cell in sheet[1]:
        cell.fill = PatternFill("solid", fgColor="245747")
        cell.font = Font(color="FFFFFF", bold=True)
        cell.alignment = Alignment(vertical="center")
    sheet.row_dimensions[1].height = 28
    colors = {"Match": "E6F2E9", "Mismatch": "FCE7E4", "OSM not recorded": "FFF2D2",
              "Cannot judge": "EEF0F3", "Not checked": "F5F6F8"}
    for record in result_rows(rows):
        sheet.append([record[header] for header in RESULT_HEADERS])
        for cell in sheet[sheet.max_row]:
            # Names/notes are data, even if they begin with an Excel formula character.
            cell.data_type = "s"
            cell.alignment = Alignment(vertical="top", wrap_text=True)
        sheet.cell(sheet.max_row, 6).fill = PatternFill("solid", fgColor=colors[record["Result"]])
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for index, width in enumerate((20, 30, 18, 20, 22, 24, 44), start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
