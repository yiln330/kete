from __future__ import annotations

from io import BytesIO

from openpyxl import Workbook


def build_workbook(rows: list[dict], columns: list[tuple[str, str]]) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "Kete"
    sheet.append([label for _key, label in columns])
    for row in rows:
        sheet.append([_cell(row.get(key)) for key, _label in columns])
    for column in sheet.columns:
        width = 14
        for cell in column:
            width = max(width, min(len(str(cell.value or "")) + 2, 48))
        sheet.column_dimensions[column[0].column_letter].width = width
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _cell(value):
    if isinstance(value, (list, dict)):
        return ", ".join(str(item) for item in value) if isinstance(value, list) else str(value)
    return value


RESULT_COLUMNS = [
    ("address", "Address"),
    ("suburb", "Suburb"),
    ("city", "City"),
    ("rent_weekly", "Rent per week (NZD)"),
    ("bedrooms", "Bedrooms"),
    ("bathrooms", "Bathrooms"),
    ("parking", "Parking"),
    ("property_type", "Type"),
    ("sources", "Sources"),
    ("acquisition", "API or scraper"),
    ("fixture", "Fixture data"),
    ("discrepancies", "Discrepancies"),
    ("flood_risk", "Flood risk"),
    ("crime_level", "Suburb crime band"),
    ("crime_detail", "Crime note"),
    ("stage2_status", "Subjective check"),
    ("stage2_reason", "Subjective note"),
    ("is_new", "New"),
    ("urls", "Listing URLs"),
]

FAVORITE_COLUMNS = [
    ("address", "Address"),
    ("suburb", "Suburb"),
    ("rent_weekly", "Rent per week (NZD)"),
    ("bedrooms", "Bedrooms"),
    ("bathrooms", "Bathrooms"),
    ("parking", "Parking"),
    ("property_type", "Type"),
    ("status", "Status"),
    ("notes", "Notes"),
    ("sources", "Sources"),
    ("urls", "Listing URLs"),
    ("crime_level", "Suburb crime band"),
    ("crime_detail", "Crime note"),
    ("starred_at", "Starred at"),
]
