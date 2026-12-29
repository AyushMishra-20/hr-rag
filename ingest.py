"""Reads data/*.pdf, makes one chunk per numbered section and stores it."""
import glob, os, re
import pdfplumber
from common import embed, get_collection, USE_GEMINI

HEADING = re.compile(r"^(\d+)\. (.+)$")

def read_sections(path):
    doc = os.path.splitext(os.path.basename(path))[0]
    title, sections = doc.replace("_", " ").title(), []
    with pdfplumber.open(path) as pdf:
        for page_number, page in enumerate(pdf.pages, 1):
            for line in (page.extract_text() or "").splitlines():
                match = HEADING.match(line.strip())
                if match:
                    sections.append({"doc": doc, "title": title, "section": int(match[1]),
                                     "heading": match[2], "page": page_number, "text": ""})
                elif sections:
                    sections[-1]["text"] += line.strip() + " "
    return sections

if __name__ == "__main__":
    chunks = [s for path in sorted(glob.glob("data/*.pdf")) for s in read_sections(path)]
    if not chunks:
        raise SystemExit("No sections found. Run make_policies.py first.")
    texts = [f"{c['heading']}. {c['text']}" for c in chunks]
    vectors = embed(texts, titles=[c["title"] for c in chunks])
    get_collection(reset=True).add(
        ids=[f"{c['doc']}#{c['section']}" for c in chunks],
        embeddings=vectors,
        documents=texts,
        metadatas=[{k: c[k] for k in ("doc", "title", "section", "heading", "page")} for c in chunks],
    )
    print(f"Stored {len(chunks)} sections ({'Gemini' if USE_GEMINI else 'offline'} embeddings)")
