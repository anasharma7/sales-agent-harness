"""Build the web and print copies of the written docs.

    uv run python scripts/build_docs.py

  docs/memo.md            -> docs/memo.html
  docs/progress-update.md -> docs/progress-update.html and docs/progress-update.pdf (one page)

Needs pandoc (Markdown to HTML). The PDF also needs Google Chrome, which prints
the page headless; without Chrome the PDF step is skipped with a message.
Not part of the harness package: these are documents about the work, not the work.
"""

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
FONTS = ('<link rel="preconnect" href="https://fonts.googleapis.com">\n'
         '<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600'
         '&family=Newsreader:wght@500&display=swap" rel="stylesheet">')

# On screen: nSpire's brand (docs/brand-guidelines.md), one calm reading column. Light only.
SCREEN_CSS = """
:root{color-scheme:light;--bg:#FFFFFF;--panel:#F7F6F3;--border:#E9E9E7;--text:#37352F;
--text2:#6B6A66;--cobalt-ink:#175FAE;--serif:Newsreader,Georgia,serif;
--sans:Inter,system-ui,-apple-system,"Segoe UI",sans-serif}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:400 16px/1.65 var(--sans)}
main{max-width:740px;margin:0 auto;padding-block:48px 88px;
padding-left:max(20px,env(safe-area-inset-left,0px));padding-right:max(20px,env(safe-area-inset-right,0px))}
h1{font:500 36px/1.15 var(--serif);letter-spacing:-0.01em;margin:0 0 12px;text-wrap:balance}
h2{font:600 19px/1.35 var(--sans);margin:40px 0 10px;text-wrap:balance}
p{margin:0 0 14px}
ul,ol{margin:0 0 14px;padding-left:22px}
li{margin-bottom:6px}
a{color:var(--cobalt-ink)}
code{font:14px ui-monospace,Menlo,monospace;background:var(--panel);border-radius:4px;padding:1px 5px}
.tablewrap{overflow-x:auto;margin:8px 0 18px}
table{border-collapse:collapse;width:100%;font-size:15px}
th{text-align:left;font-weight:600;border-bottom:1px solid var(--text2);padding:8px 12px 8px 0}
td{border-top:1px solid var(--border);padding:9px 12px 9px 0;vertical-align:top}
td:first-child{font-weight:600;min-width:9em}
"""

# On paper: tight enough that the progress update fits one US Letter page.
PRINT_CSS = """
@page{size:Letter;margin:11mm 14mm}
body{font:400 9pt/1.34 Inter,-apple-system,"Helvetica Neue",Arial,sans-serif;color:#37352F;margin:0}
h1{font-size:17pt;margin:0 0 3pt;line-height:1.2}
h2{font-size:10.5pt;margin:6pt 0 2pt;color:#175FAE;break-after:avoid}
p{margin:0 0 4pt}
ul,ol{margin:0 0 3pt;padding-left:15pt}
li{margin-bottom:1.5pt}
table{border-collapse:collapse;width:100%;margin:2pt 0}
thead{display:none}
td{border-top:1px solid #E9E9E7;padding:2pt 6pt 2pt 0;vertical-align:top}
td:first-child{width:27%;white-space:nowrap;font-weight:600}
code{font:8.6pt ui-monospace,Menlo,monospace;background:#F1F0EC;border-radius:3px;padding:0 3px}
a{color:#175FAE;text-decoration:none}
"""


def to_html(md: Path) -> str:
    """Markdown to an HTML fragment (no page around it)."""
    return subprocess.run(["pandoc", str(md), "-f", "gfm", "-t", "html5"],
                          check=True, capture_output=True, text=True).stdout


def page(body: str, css: str, *, base: str | None = None, fonts: bool = True) -> str:
    match = re.search(r"<h1[^>]*>(.*?)</h1>", body, re.S)
    title = re.sub(r"<[^>]+>", "", match.group(1)).strip() if match else "Document"
    head = [f"<title>{title}</title>", f"<style>{css}</style>"]
    if base:
        head.insert(0, f'<base href="{base}">')      # relative links resolve from docs/
    if fonts:
        head.insert(0, FONTS)
    return ("<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">\n"
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            + "\n".join(head) + f"\n</head><body><main>\n{body}</main></body></html>\n")


def web_copy(md: Path) -> Path:
    body = to_html(md).replace('href="memo.md"', 'href="memo.html"')   # link the web copy
    body = re.sub(r"(<table>.*?</table>)", r'<div class="tablewrap">\1</div>', body, flags=re.S)
    out = md.with_suffix(".html")
    out.write_text(page(body, SCREEN_CSS), encoding="utf-8")
    return out


def pdf_copy(md: Path) -> Path | None:
    if not CHROME.exists():
        print(f"Skipped {md.stem}.pdf: Google Chrome not found at {CHROME}")
        return None
    out = md.with_suffix(".pdf")
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "print.html"
        src.write_text(page(to_html(md), PRINT_CSS, base=DOCS.as_uri() + "/", fonts=False),
                       encoding="utf-8")
        subprocess.run([str(CHROME), "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                        f"--print-to-pdf={out}", src.as_uri()],
                       check=True, capture_output=True)
    return out


def main() -> int:
    if shutil.which("pandoc") is None:
        print("pandoc is needed: brew install pandoc", file=sys.stderr)
        return 2
    for md in (DOCS / "memo.md", DOCS / "progress-update.md"):
        print(f"Wrote {web_copy(md).relative_to(ROOT)}")
    pdf = pdf_copy(DOCS / "progress-update.md")
    if pdf:
        print(f"Wrote {pdf.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
