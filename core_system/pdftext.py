# -----------------------------------------------------------------------------
# PERIDOT SOVEREIGN KERNEL | PDF TEXT
# Copyright (C) 2026 uncoalesced
# Licensed under the MIT License.
# -----------------------------------------------------------------------------

"""PDF text extraction via pypdf (BSD-3). v1.6.1 A24 replaced PyMuPDF (AGPL-3.0).

Encrypted PDFs with an empty user password (common for published study
material) need the `cryptography` package, which pypdf uses for AES.
"""


def page_texts(path):
    """Yield each page's text lazily, so callers can stop early on huge files."""
    from pypdf import PdfReader  # lazy: tests stub it, and boot stays fast

    for page in PdfReader(str(path)).pages:
        yield page.extract_text() or ""
