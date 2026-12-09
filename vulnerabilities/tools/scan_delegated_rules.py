"""Screen numbered rules and their forms in paginated Gazette text."""

import argparse
import csv
import hashlib
import re
from bisect import bisect_right
from pathlib import Path


PAGE_BREAK = re.compile(r"^--- PDF (\d+) ---\n", re.M)
RULE_HEADING = re.compile(
    r"(?m)^(?:[^\n]*(?:शास|शाास)[^\n]*?\s)?[ \t]*(\d{1,3})[ \t]*\.[ \t]*([A-Za-z(])"
)
FIRST_RULE = re.compile(r"(?im)^[ \t]*1[ \t]*\.[ \t]*Short title\b")
FORM_LABEL = r"([IVXLCDM]+(?:[ \t]*[-–][ \t]*[A-Z]|(?-i:A))?)\b"
FORM_HEADING = re.compile(
    r"(?im)^\s*(?:[^\n]*(?:शास|शाास)[^\n]*?)?form\s*[-–—]?\s*"
    + FORM_LABEL + r"[.,]?\s*(?=\n|\[|\()"
)
FORM_REF = re.compile(r"(?i)\bform\s*[-–—]?\s*" + FORM_LABEL)
RULE_REF = re.compile(r"(?i)(?<![\w-])rules?\s*[-–—]?\s*(\d{1,3})\b(?:[ \t]*\(\s*([0-9]+)\s*\))?")
SUBSECTION_REF = re.compile(
    r"(?i)\bsub\s*[-–]?\s*section\s*\(\s*(\d+)\s*\)"
    r"\s+of\s+section\s*\(?\s*(\d+)\)?"
)
SUBUNIT = re.compile(r"(?m)(?:^[ \t]*|[-–—.:][ \t]*)\([ \t]*(\d+)[ \t]*\)(?=[ \t(])")
FOREIGN_ACT = re.compile(r"(?i)\s+of\s+the\s+[^,.\n]{2,100}\s+Act\b")


def form_id(value):
    return re.sub(r"\s+", "", value.upper().replace("–", "-").replace("-A", "A"))


def write_csv(path, header, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def read_pages(text):
    parts = PAGE_BREAK.split(text)
    return {int(number): body for number, body in zip(parts[1::2], parts[2::2])}


def join_pages(pages, first, last):
    offsets = []
    contents = ""
    for page in range(first, last + 1):
        offsets.append(len(contents))
        contents += pages[page] + "\n"
    return contents, offsets


def scan(entry, pdf_dir, code_dir):
    document = entry["document"]
    pdf = pdf_dir / f"{document}.pdf"
    raw = pdf.with_suffix(".txt").read_bytes()
    for data, key in ((pdf.read_bytes(), "pdf_sha256"), (raw, "text_sha256")):
        if hashlib.sha256(data).hexdigest() != entry[key]:
            raise ValueError(f"{document} does not match {key}")
    pages = read_pages(raw.decode("utf-8"))
    first, forms_start, last, rule_count = (
        int(entry[key]) for key in ("first_page", "first_form_page", "last_page", "last_rule")
    )
    text, offsets = join_pages(pages, first, last)
    forms_offset = offsets[forms_start - first]
    if entry.get("forms_share_page") == "yes":
        heading = FORM_HEADING.search(text, forms_offset, offsets[forms_start - first + 1])
        if heading is None:
            raise ValueError(f"{document}: missing form heading on page {forms_start}")
        forms_offset = heading.start()

    def page_at(offset):
        return first + bisect_right(offsets, offset) - 1

    hits = []

    def flag(offset, source, check, target, evidence):
        hits.append((document, page_at(offset), source, check,
                     " ".join(target.split()), " ".join(evidence.split())))

    rule_starts = []
    first_rule = FIRST_RULE.search(text, 0, forms_offset)
    for match in RULE_HEADING.finditer(text, first_rule.start() if first_rule else 0, forms_offset):
        expected = len(rule_starts) + 1
        if int(match[1]) == expected:
            rule_starts.append(match.start(1))
    if len(rule_starts) != rule_count:
        raise ValueError(f"{document}: indexed {len(rule_starts)} of {rule_count} rules")
    rule_starts.append(forms_offset)
    rules = {
        number: text[start:end]
        for number, (start, end) in enumerate(zip(rule_starts, rule_starts[1:]), 1)
    }
    subunits = {
        number: set(SUBUNIT.findall(body))
        for number, body in rules.items()
    }
    form_headings = list(FORM_HEADING.finditer(text, forms_offset))
    form_names = {form_id(h[1]) for h in form_headings}
    code = code_dir / entry["code"]
    if not (code / "sec-001.md").is_file():
        raise ValueError(f"Missing parent Code at {code}")
    code_units = {
        int(path.stem[4:]): set(SUBUNIT.findall(path.read_text(encoding="utf-8")))
        for path in code.glob("sec-*.md") if path.stem[4:].isdigit()
    }
    forward_forms = {}
    for number, body in rules.items():
        offset = rule_starts[number - 1]
        seen = set()
        for match in SUBUNIT.finditer(body):
            label = match[1]
            if label in seen:
                flag(offset + match.start(), f"rule {number}", "repeated_subrule_label", label, match[0])
            seen.add(label)
        forward_forms[number] = {form_id(ref[1]) for ref in FORM_REF.finditer(body)}
        for match in FORM_REF.finditer(body):
            name = form_id(match[1])
            if name not in form_names:
                flag(offset + match.start(), f"rule {number}", "unindexed_form", name, match[0])
        for match in RULE_REF.finditer(body):
            target, subrule = int(match[1]), match[2]
            if target not in rules or subrule and subrule not in subunits[target]:
                flag(offset + match.start(), f"rule {number}", "rule_address", match[0], match[0])
        for match in SUBSECTION_REF.finditer(body):
            subsection, section = match[1], int(match[2])
            if FOREIGN_ACT.match(body, match.end()):
                continue
            if section not in code_units or subsection not in code_units[section]:
                flag(offset + match.start(), f"rule {number}", "parent_address", match[0], match[0])
    form_ends = [h.start() for h in form_headings[1:]] + [len(text)]
    for heading, end in zip(form_headings, form_ends):
        name = form_id(heading[1])
        body = text[heading.end():end]
        for match in RULE_REF.finditer(body):
            target, subrule = int(match[1]), match[2]
            if target not in rules or subrule and subrule not in subunits[target]:
                flag(heading.end() + match.start(), f"Form {name}", "rule_address", match[0], match[0])
            elif "see" in body[max(0, match.start() - 6):match.start()].lower() and name not in forward_forms[target]:
                flag(heading.end() + match.start(), f"Form {name}", "form_backlink", match[0], match[0])

    coverage = (document, len(pages), last - first + 1, len(rules), len(form_names), len(set(hits)))
    return coverage, sorted(set(hits))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("documents", type=Path)
    parser.add_argument("codes", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.manifest.open(encoding="utf-8", newline="") as stream:
        entries = list(csv.DictReader(stream))
    reports = [scan(entry, args.documents, args.codes) for entry in entries]
    args.output.mkdir(parents=True, exist_ok=True)
    write_csv(
        args.output / "analysis.csv",
        ("document", "pdf_pages", "screened_pages", "indexed_rules", "indexed_forms", "leads"),
        [coverage for coverage, _ in reports],
    )
    write_csv(
        args.output / "candidates.csv",
        ("document", "pdf_page", "source", "check", "target", "excerpt"),
        [row for _, hits in reports for row in hits],
    )


if __name__ == "__main__":
    main()
