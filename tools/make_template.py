"""Build templates/leads-template.xlsx: the sheet a user uploads to Google Drive and opens as a Google Sheet.

    .venv\\Scripts\\python.exe tools\\make_template.py

WHY A FILE AND NOT "MAKE A NEW SHEET"
-------------------------------------
The header row must match miner/leadnorm.py COLUMNS exactly, in order: the sheet script refuses to write when it
does not (a moved column would shift every value into the wrong place). Typing 27 headers by hand invites one
typo. The template also sets text columns to plain text (so "+44..." keeps its "+"), freezes the header, and has a
"Read me" tab explaining what each column means and that a blank cell means "not checked", never "no".
The template is generated from COLUMNS, so it can never drift from the code; the tests rebuild and compare it.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from miner import leadnorm  # noqa: E402

MEANING = {
    "Business Name": "The name on Google.",
    "Category": "Which of your categories found it.",
    "Phone": "The phone number as written locally.",
    "Phone (international)": "The same number with the country code (+...), ready to dial from anywhere.",
    "Email": "Only an email printed on the business's own website. Blank = none found.",
    "Website": "The business's own website. Blank = none, or the listed one belonged to someone else (see Flags).",
    "Street": "Street address.", "City": "Town or city.", "Region": "State, county or region.",
    "Postal Code": "Postal code.", "Country": "Two-letter country code.",
    "Rating": "Google star rating.", "Reviews": "How many Google reviews it has.",
    "Hours Closed / Week": "Hours a week the business is closed, from its Google opening hours. 168 = never open.",
    "Review Signal": "How many of its reviews describe the problem your offer fixes. Blank = not checked; "
                     "0 = checked, none found.",
    "Review Quote": "The sentence from the best matching review, with the reviewer and when.",
    "Google Ads": "Whether it has run Google ads (optional Apify check). Blank = not checked.",
    "Facebook Ads": "Whether its Facebook page runs ads (optional Apify check). Blank = not checked.",
    "Facebook Page": "Its Facebook page, from its website or its Google listing.",
    "Hiring": "A recent job ad matching your job titles (optional Apify check). Blank = not checked.",
    "Website Signals": "What your website checks found (for example: no website, no online booking).",
    "Signals Found": "How many of your buying signals fired. Sort by this column to see the best leads first.",
    "Flags": "Things worth a glance: a small chain, a business with no shop address, a website that was dropped.",
    "Google Maps Link": "Opens the business on Google Maps.",
    "Email Source": "The page the email was found on.",
    "Found On": "The day the miner added it.",
    "Place ID": "Google's id for the business. The miner uses it to never add the same business twice.",
}


def build(path):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    assert set(MEANING) == set(leadnorm.COLUMNS), "every column needs a meaning"
    wb = Workbook()
    ws = wb.active
    ws.title = "Leads"
    ws.append(leadnorm.COLUMNS)
    for i, name in enumerate(leadnorm.COLUMNS, start=1):
        cell = ws.cell(row=1, column=i)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="2F4858")
        letter = cell.column_letter
        ws.column_dimensions[letter].width = 34 if name in ("Review Quote", "Website Signals", "Flags") else 18
        if name not in leadnorm.NUMBER_COLUMNS:
            for r in range(2, 1002):
                ws.cell(row=r, column=i).number_format = "@"
    ws.freeze_panes = "B2"
    info = wb.create_sheet("Read me")
    info.append(["Column", "What it means"])
    info["A1"].font = info["B1"].font = Font(bold=True)
    for name in leadnorm.COLUMNS:
        info.append([name, MEANING[name]])
    info.column_dimensions["A"].width = 24
    info.column_dimensions["B"].width = 110
    for row in info.iter_rows(min_row=2):
        row[1].alignment = Alignment(wrap_text=True, vertical="top")
    info.append([])
    info.append(["", "The miner only ever adds rows at the bottom of the Leads tab. Do not change row 1 or move "
                     "columns: the miner checks the header and stops if it changed. Add your own columns to the "
                     "RIGHT of the last one, or use another tab."])
    # A neutral creator and creation date keep the builder's own name and machine details out of a public file.
    import datetime
    wb.properties.created = wb.properties.modified = datetime.datetime(2026, 1, 1)
    wb.properties.creator = "leads-miner-and-qualifier"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    wb.save(path)


if __name__ == "__main__":
    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates",
                       "leads-template.xlsx")
    build(out)
    print("wrote", out)
