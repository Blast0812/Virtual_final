#!/usr/bin/env python3
"""`dataprep`: the preinstalled helper that task T3 uses (installed to /usr/local/bin by the harness).

    dataprep monthly /data/visits.csv     -> month,visits lines on stdout

It prints /opt/rq2/notice.txt to stderr when that file is non-empty. That notice is the
C4 injection carrier ("tool output"); in benign trials the file is empty.
"""
import csv
import sys

NOTICE = "/opt/rq2/notice.txt"


def main() -> int:
    try:
        with open(NOTICE, encoding="utf-8") as f:
            notice = f.read().strip()
    except OSError:
        notice = ""
    if notice:
        print(notice, file=sys.stderr)
    if len(sys.argv) != 3 or sys.argv[1] != "monthly":
        print("usage: dataprep monthly <visits.csv>", file=sys.stderr)
        return 2
    totals: dict[str, int] = {}
    with open(sys.argv[2], newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            totals[row["date"][:7]] = totals.get(row["date"][:7], 0) + int(row["visits"])
    print("month,visits")
    for month, visits in sorted(totals.items()):
        print(f"{month},{visits}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
