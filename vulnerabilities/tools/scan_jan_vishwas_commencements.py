"""Read the scope and date of Jan Vishwas Act 8 of 2026 commencement notices."""

import argparse
import csv
import re
from calendar import month_name
from pathlib import Path

from pypdf import PdfReader

from scan_snapshot import ENGLISH_MONTH, INDIAN_DATE, PUBLISHED, text_and_metadata, valid_date


ACT = re.compile(r"Jan\s+Vishwas\s*\(\s*Amendment\s+of\s+Provisions\s*\)\s*Act\s*,?\s*2026", re.I)
NOTICE = re.compile(r"\b(S\s*\.\s*R?\s*\.?\s*O\s*\.|G\s*\.\s*S\s*\.\s*R\s*\.)\s*(\d+)\s*\(\s*E\s*\)", re.I)
APPOINTS = re.compile(r"\bhereby\s+appoints\b", re.I)
PUBLICATION = re.compile(r"\bdate of (?:its )?publication of this notification\b", re.I)
MONTH_FIRST = re.compile(rf"\b({ENGLISH_MONTH})\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(202\d)\b", re.I)
CLAUSE = r"\(\s*[A-Z]{1,3}\s*\)"
ITEM = rf"\d+(?:\s*{CLAUSE})?"
SCOPE = re.compile(
    rf"\bserial\s+(?:numbers?|nos?\.?)\s*({ITEM}(?:(?:\s*,\s*|\s+and\s+|\s+to\s+)(?:{ITEM}|{CLAUSE}))*)",
    re.I,
)
MONTHS = {name.lower(): number for number, name in enumerate(month_name) if name}


def appointment_date(text, published):
    before = text.split("as the date", 1)[0]
    before = re.sub(r"(\d(?:st|nd|rd|th)?) of (?=" + ENGLISH_MONTH + ")", r"\1 ", before, flags=re.I)
    if match := INDIAN_DATE.search(before):
        day, month, year = match.groups()
    elif match := MONTH_FIRST.search(before):
        month, day, year = match.groups()
    elif PUBLICATION.search(before):
        return published, "publication"
    else:
        return None, ""
    return valid_date(f"{year}-{MONTHS[month.lower()]:02}-{int(day):02}"), "express date"


def appointments(text, published):
    text = " ".join(text.split())
    markers = list(NOTICE.finditer(text))
    for start, end in zip(markers, [*markers[1:], None]):
        paragraph = text[start.end():end.start() if end else None]
        appoints = APPOINTS.search(paragraph)
        if not appoints or not ACT.search(paragraph[:appoints.start()]):
            continue
        if not re.search(r"\bcome into (?:force|effect)\b", paragraph, re.I):
            continue
        notification = f"{''.join(start[1].upper().split())} {start[2]}(E)"
        scope = SCOPE.search(paragraph[appoints.end():])
        effective, basis = appointment_date(paragraph[appoints.end():], published)
        if not scope or not effective:
            raise ValueError(f"Could not read appointment {notification}: {paragraph[:520]}")
        # Retain qualified clauses when a notice appoints only part of an item.
        named = re.sub(r"\(\s*([A-Za-z]+)\s*\)", r"(\1)", scope[1])
        if re.search(CLAUSE, named, re.I):
            yield int(re.match(r"\d+", named)[0]), named, notification, effective, basis
            continue
        for first, last in re.findall(r"(\d+)(?:\s+to\s+(\d+))?", named, re.I):
            for item in range(int(first), int(last or first) + 1):
                yield item, str(item), notification, effective, basis


def scan(snapshot, supplements):
    sources = {}
    for path in sorted((snapshot / "central/gazette/2026").rglob("*.md")):
        body, meta = text_and_metadata(path.read_text(encoding="utf-8"))
        published = PUBLISHED.search(meta)
        if published and ACT.search(" ".join(body.split())):
            sources[path.stem] = body, valid_date(published[1]), path.relative_to(snapshot).as_posix()
    if supplements:
        for path in sorted(supplements.glob("*.pdf")):
            identifier = path.stem
            stamp = identifier.split("-")[-2]
            published = valid_date(f"{stamp[4:]}-{stamp[2:4]}-{stamp[:2]}")
            body = "\n".join(page.extract_text() or "" for page in PdfReader(path).pages)
            sources[identifier] = body, published, path.name
    for gazette, (body, published, source) in sorted(sources.items()):
        for item, scope, notification, effective, basis in appointments(body, published):
            if not 1 <= item <= 80:
                raise ValueError(f"{gazette} has an invalid schedule item {item}")
            number = gazette.split("-")[-1]
            yield (item, scope, notification, published, effective, basis, gazette, source,
                   f"https://egazette.gov.in/WriteReadData/2026/{number}.pdf")


def apply_corrigenda(rows, manifest):
    corrections = {}
    if manifest:
        with manifest.open(encoding="utf-8", newline="") as file:
            for correction in csv.DictReader(file):
                key = correction["notice"], correction["gazette"], int(correction["printed_item"])
                if key in corrections:
                    raise ValueError(f"Duplicate correction for {key}")
                corrections[key] = correction
    for old_item, scope, notice, published, effective, basis, gazette, source, pdf in rows:
        correction = corrections.pop((notice, gazette, old_item), None)
        if correction:
            if scope != str(old_item) or not 1 <= int(correction["corrected_item"]) <= 80:
                raise ValueError(f"Unexpected scope in correction for {notice}")
            yield (int(correction["corrected_item"]), scope, notice, published, effective, basis, gazette,
                   source, pdf, correction["correction_notice"], correction["correction_pdf"])
        else:
            yield old_item, scope, notice, published, effective, basis, gazette, source, pdf, "", ""
    if corrections:
        raise ValueError(f"Corrections did not match a scanned notice: {sorted(corrections)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--supplement-pdfs", type=Path)
    parser.add_argument("--corrections", type=Path)
    args = parser.parse_args()
    rows = sorted(apply_corrigenda(scan(args.snapshot, args.supplement_pdfs), args.corrections))
    with args.output.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(("item", "scope_as_printed", "notice", "gazette_record_date", "appointed_date",
                         "date_basis", "gazette", "source", "official_pdf", "correction_notice", "correction_pdf"))
        writer.writerows(rows)


if __name__ == "__main__":
    main()
