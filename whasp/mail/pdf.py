"""Plain text reports as PDF: A4 landscape, monospaced body, no third-party packages."""

from __future__ import annotations

__all__ = ["COLS", "render"]

COLS = 160  # characters that fit on one line
ROWS = 50  # lines per page


def _esc(text):
    text = "".join(ch if ch >= " " else " " for ch in str(text))
    raw = text.encode("cp1252", "replace").decode("latin-1")
    return raw.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _page(title, lines, n, total):
    out = [f"BT /F2 14 Tf 36 555 Td ({_esc(title)}) Tj ET", "BT /F1 8 Tf 10 TL 36 530 Td"]
    out += [f"({_esc(line[:COLS])}) Tj T*" for line in lines]
    out += ["ET", f"BT /F1 8 Tf 760 24 Td (Page {n} of {total}) Tj ET"]
    return "\n".join(out).encode("latin-1")


def render(title, lines):
    """Return the PDF file as bytes."""
    pages = [lines[i : i + ROWS] for i in range(0, len(lines), ROWS)] or [[]]
    font = "<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding >>"
    kids = " ".join(f"{5 + 2 * i} 0 R" for i in range(len(pages)))
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode(),
        (font % "Courier").encode(),
        (font % "Helvetica-Bold").encode(),
    ]
    for i, chunk in enumerate(pages):
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 595] /Contents {6 + 2 * i} 0 R "
            "/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> >>".encode()
        )
        body = _page(title, chunk, i + 1, len(pages))
        objs.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(body), body))
    pdf, offsets = bytearray(b"%PDF-1.4\n"), []
    for n, obj in enumerate(objs, 1):
        offsets.append(len(pdf))
        pdf += b"%d 0 obj\n%s\nendobj\n" % (n, obj)
    xref = len(pdf)
    pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    pdf += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    pdf += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(pdf)
