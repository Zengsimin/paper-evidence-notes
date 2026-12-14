"""Index paper text, find source spans and audit structured notes. Python 3.8+."""
import argparse
import bisect
from collections import Counter
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import unicodedata

NUMBER = re.compile(
    r"(?<![a-zA-Z0-9_.])(?P<value>[+−-]?(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)(?:[eE][+−-]?\d+)?)"
    r"(?P<magnitude>(?-i:[kKMB]))?[ \t]*(?P<scale>%|个百分点|percentage points?)?(?![a-zA-Z0-9_]|\.\d)",
    re.IGNORECASE,
)
WORD = re.compile(r"\S+")
MAGNITUDE = {"k": 1_000, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000}


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def normalized(text):
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    return " ".join(text.split())


def text_of(path, raw):
    suffix = path.suffix.lower()
    if suffix in {".txt", ".md"}:
        return raw.decode("utf-8-sig"), "utf8"
    if suffix != ".pdf":
        raise ValueError("index expects a PDF, TXT or Markdown file")
    error = ""
    if shutil.which("pdftotext"):
        result = subprocess.run(
            ["pdftotext", "-enc", "UTF-8", str(path.resolve()), "-"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90,
        )
        if result.returncode == 0:
            return result.stdout, "poppler"
        error = result.stderr.strip()[:400]
    try:
        import pymupdf
    except ImportError:
        try:
            import fitz as pymupdf
        except ImportError as exc:
            raise ValueError(error or "PDF indexing needs Poppler or PyMuPDF; use verified TXT fallback") from exc
    with pymupdf.open(str(path)) as doc:
        if doc.needs_pass:
            raise ValueError("PDF requires a password; request an authorized readable source")
        return "\f".join(page.get_text() for page in doc), "pymupdf"


def build_index(path, source_id):
    raw = path.read_bytes()
    text, engine = text_of(path, raw)
    if engine == "poppler" and text.endswith("\f"):
        text = text[:-1]
    pages = [chunk.splitlines() for chunk in text.split("\f")]
    label = "pdf_page" if path.suffix.lower() == ".pdf" else "text_part"
    return {
        "source_id": source_id, "file": path.name, "sha256": hashlib.sha256(raw).hexdigest(),
        "locator_type": label, "engine": engine,
        "pages": [
            {
                "number": i, "lines": lines,
                "needs_visual_review": sum(c.isalnum() for line in lines for c in line) < 30,
            }
            for i, lines in enumerate(pages, start=1)
        ],
    }


def line_hits(lines, phrase):
    # Map positions in a whitespace-normalized page back to original line numbers.
    parts, offsets, numbers = [], [], []
    offset = 0
    for i, line in enumerate(lines, start=1):
        part = normalized(line)
        if part:
            offsets.append(offset)
            numbers.append(i)
            parts.append(part)
            offset += len(part) + 1
    joined = " ".join(parts)
    for hit in re.finditer(re.escape(normalized(phrase)), joined, flags=re.IGNORECASE):
        start = numbers[bisect.bisect_right(offsets, hit.start()) - 1]
        end = numbers[bisect.bisect_right(offsets, hit.end() - 1) - 1]
        yield start, end


def numbers_in(text):
    values = {}
    for match in NUMBER.finditer(normalized(text)):
        value = match["value"].replace(",", "").replace("−", "-")
        scale = (match["scale"] or "").lower()
        scale = scale if scale in {"", "%"} else "pp"
        value = Decimal(value) * MAGNITUDE.get(match["magnitude"], 1)
        values[(value, scale)] = match[0].strip()
    return values


def audit(indexes, notes):
    sources = {}
    for index in indexes:
        source_id = index["source_id"]
        if source_id in sources:
            raise ValueError(f"duplicate source_id: {source_id}")
        sources[source_id] = index
    if not isinstance(notes.get("case_id"), str) or not notes["case_id"].strip():
        raise ValueError("notes require a nonempty case_id")
    claims = notes["claims"]
    if not isinstance(claims, list):
        raise ValueError("claims must be an array")
    expected = notes.get("required_fields", [])
    if not isinstance(expected, list) or not all(isinstance(f, str) and f.strip() for f in expected):
        raise ValueError("required_fields must be an array of nonempty strings")

    issues, checked, seen, covered = [], [], set(), set()

    def flag(kind, claim_id=None, **detail):
        issues.append({"kind": kind, "claim_id": claim_id, **detail})

    for claim in claims:
        claim_id = claim["id"]
        if not isinstance(claim_id, str) or not claim_id.strip():
            raise ValueError("claim id must be a nonempty string")
        if claim_id in seen:
            flag("duplicate_claim_id", claim_id)
        seen.add(claim_id)
        state = claim["status"]
        field = claim["field"]
        statement = claim["statement"]
        anchors = claim.get("evidence", [])
        if not isinstance(statement, str) or not statement.strip():
            raise ValueError(f"{claim_id}: statement must be a nonempty string")
        if not isinstance(field, str) or not field.strip() or not isinstance(anchors, list):
            raise ValueError(f"{claim_id}: expected a field name and evidence array")
        covered.add(field)
        if state not in {"reported", "inferred", "conflicting", "not_reported", "unreadable", "not_applicable"}:
            flag("unknown_claim_status", claim_id, status=state)
        if state != "reported" and not str(claim.get("boundary") or "").strip():
            flag("missing_boundary", claim_id)
        if state in {"reported", "inferred", "conflicting"} and not anchors:
            flag("missing_evidence", claim_id)
        verified_quotes = []
        verified_locations = set()
        for anchor in anchors:
            index = sources.get(anchor["source"])
            number, start, end = anchor["page"], anchor["start"], anchor["end"]
            if not index or type(number) is not int or not 1 <= number <= len(index["pages"]):
                flag("unknown_source_or_page", claim_id, anchor=anchor)
                continue
            page = index["pages"][number - 1]
            lines = page["lines"]
            if type(start) is not int or type(end) is not int or not 1 <= start <= end <= len(lines):
                flag("invalid_line_span", claim_id, anchor=anchor)
                continue
            quote = normalized(anchor["quote"])
            span = normalized(" ".join(lines[start - 1:end]))
            if not quote or quote not in span:
                flag("quote_not_in_span", claim_id, anchor=anchor)
                continue
            if end - start > 12:
                flag("wide_span_review", claim_id, anchor=anchor)
            verified_quotes.append(quote)
            verified_locations.add((index["source_id"], number, start, end, quote))
            checked.append({
                "claim_id": claim_id, "source": index["source_id"], "file": index["file"],
                "locator_type": index["locator_type"], "page": number, "start": start,
                "end": end, "quote": anchor["quote"],
                "span_tokens": len(WORD.findall(span)),
                "page_tokens": sum(len(WORD.findall(line)) for line in lines),
            })

        if state == "conflicting" and len(verified_locations) < 2:
            flag("conflict_needs_two_verified_spans", claim_id)
        if state in {"reported", "inferred", "conflicting"} and verified_quotes:
            wanted = numbers_in(statement)
            available = numbers_in(" ".join(verified_quotes))
            missing = [word for number, word in wanted.items() if number not in available]
            if missing:
                flag("number_or_percent_review", claim_id, literals=missing)
    for field in dict.fromkeys(expected):
        if field not in covered:
            flag("missing_required_field", field=field)

    return {
        "case_id": notes["case_id"], "claim_count": len(claims), "verified_spans": checked,
        "issues": issues, "issue_counts": dict(Counter(issue["kind"] for issue in issues)),
        "review": "Check entailment, group/time scope, units, direction and significance in the original material.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    index_cli = commands.add_parser("index")
    index_cli.add_argument("paper")
    index_cli.add_argument("output")
    index_cli.add_argument("--id", required=True, dest="source_id")
    view_cli = commands.add_parser("view")
    view_cli.add_argument("index")
    view_cli.add_argument("page", type=int)
    find_cli = commands.add_parser("find")
    find_cli.add_argument("index")
    find_cli.add_argument("phrase")
    audit_cli = commands.add_parser("audit")
    audit_cli.add_argument("notes")
    audit_cli.add_argument("report")
    audit_cli.add_argument("indexes", nargs="+")
    args = parser.parse_args()
    try:
        if args.action == "index":
            data = build_index(Path(args.paper), args.source_id)
            write_json(args.output, data)
            low = [page["number"] for page in data["pages"] if page["needs_visual_review"]]
            print(json.dumps({"pages": len(data["pages"]), "engine": data["engine"], "review_pages": low}))
        elif args.action == "view":
            pages = read_json(args.index)["pages"]
            if not 1 <= args.page <= len(pages):
                raise ValueError("page is outside index")
            for number, line in enumerate(pages[args.page - 1]["lines"], start=1):
                print(f"{number:>4} {line}")
        elif args.action == "find":
            if not normalized(args.phrase):
                raise ValueError("phrase must be nonempty")
            data = read_json(args.index)
            for page in data["pages"]:
                for start, end in line_hits(page["lines"], args.phrase):
                    quote = " ".join(page["lines"][start - 1:end]).strip()
                    print(json.dumps({
                        "source": data["source_id"], "page": page["number"],
                        "start": start, "end": end, "quote": quote,
                    }, ensure_ascii=False))
        else:
            report = audit([read_json(p) for p in args.indexes], read_json(args.notes))
            write_json(args.report, report)
            print(json.dumps({"verified_spans": len(report["verified_spans"]), "issues": report["issue_counts"]}))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, subprocess.TimeoutExpired) as exc:
        parser.exit(2, f"evidence: {exc}\n")


if __name__ == "__main__":
    main()
