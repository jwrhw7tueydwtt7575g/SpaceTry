"""One representation across downloadable tables, with explicit PDF capability."""

import io
import json
import html
import textwrap
from fastapi import HTTPException
from .access import attachment, csv_text


def report(title, rows, columns, fmt):
    if fmt == "json":
        return rows
    if fmt == "csv":
        return attachment(csv_text(rows, columns), "text/csv", title + ".csv")
    if fmt == "html":

        def cell(x):
            return "<td>" + html.escape(str(x)) + "</td>"

        table = "".join(
            "<tr>" + "".join(cell(r.get(k, "")) for k in columns) + "</tr>"
            for r in rows
        )
        data = (
            f'<!doctype html><meta charset=utf-8><title>{title}</title><h1>{title}</h1><p>Decision support only. Not flight certification.</p><table border="1"><tr>'
            + "".join("<th>" + html.escape(k) + "</th>" for k in columns)
            + "</tr>"
            + table
            + "</table>"
        )
        return attachment(data, "text/html", title + ".html")
    if fmt != "pdf":
        raise HTTPException(422, "Unsupported format")
    try:
        from reportlab.pdfgen.canvas import Canvas
    except ImportError:
        raise HTTPException(406, "PDF library unavailable. Choose HTML.") from None
    out = io.BytesIO()
    pdf = Canvas(out, pagesize=(612, 792))
    y = 752
    for line in [
        title,
        "Decision support only. Not flight certification. See JSON for original Unicode.",
        "",
    ] + [
        item
        for r in rows
        for item in [
            *(k + " = " + json.dumps(r.get(k), ensure_ascii=True) for k in columns),
            "",
        ]
    ]:
        for part in textwrap.wrap(line, 96) or [""]:
            if y < 42:
                pdf.showPage()
                y = 752
            pdf.setFont("Courier", 9)
            pdf.drawString(36, y, part)
            y -= 12
    pdf.save()
    return attachment(out.getvalue(), "application/pdf", title + ".pdf")
