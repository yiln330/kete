"""Build suburb victimisation CSVs from the NZ Police Time and Place extract.

The workbook is a zip (about 318 MB) even though the URL ends in ``.twb``:

https://public.tableau.com/workbooks/VictimisationsTimeandPlace.twb

Area Unit names in the extract have a trailing full stop. Code ``999999`` is
unassigned and is dropped. Nothing here estimates a count.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import shutil
import tempfile
import zipfile
from pathlib import Path

UNKNOWN_AREA_UNITS = {"999999", "999999."}
NON_RESIDENTIAL_PREFIXES = ("oceanic-", "inlet-", "inland water-")
# ANZSOC 2023 subdivisions excluded as commercial/retail noise:
# 73 = Theft from retail premises, 62 = Burglary of a non-residential building
EXCLUDED_SUBDIVISION_CODES = (73, 62)
MIN_POPULATION_FOR_RATE = 100
WORKBOOK_URL = "https://public.tableau.com/workbooks/VictimisationsTimeandPlace.twb"


def find_hyper(workbook: Path, dest: Path) -> Path:
    with zipfile.ZipFile(workbook) as zf:
        names = zf.namelist()
        preferred = [name for name in names if name.endswith(".hyper") and "Tableau Data" not in name]
        if not preferred:
            preferred = [name for name in names if name.endswith(".hyper")]
        if not preferred:
            raise FileNotFoundError(f"No .hyper extract in {workbook}")
        target = preferred[0]
        zf.extract(target, dest)
        return dest / target


def last_12_months(end: dt.date) -> tuple[dt.date, dt.date]:
    year, month = end.year, end.month - 11
    if month <= 0:
        year -= 1
        month += 12
    return dt.date(year, month, 1), end


def clean_name(value: str | None) -> str:
    if value is None:
        return ""
    return value.rstrip(".").strip()


def is_non_residential_area(name: str) -> bool:
    low = name.strip().lower()
    if not low or low in UNKNOWN_AREA_UNITS:
        return True
    if low.lstrip("-").isdigit():
        return True
    return low.startswith(NON_RESIDENTIAL_PREFIXES)


def filter_area_rows(raw_rows) -> tuple[list[tuple[str, str, int]], int]:
    """Drop unassigned (999999), numeric, blank, and oceanic/inlet Area Units. Strip trailing periods."""
    unassigned = 0
    out: list[tuple[str, str, int]] = []
    for area_unit, authority, victimisations in raw_rows:
        name = clean_name(area_unit)
        territory = clean_name(authority)
        count = int(victimisations)
        if is_non_residential_area(name):
            unassigned += count
            continue
        out.append((name, territory, count))
    return out, unassigned


def load_population_map(outdir: Path | None = None) -> dict[str, int]:
    candidates = []
    if outdir is not None:
        candidates.append(outdir / "nz_au2013_population.csv")
    candidates.append(Path(__file__).resolve().parents[2] / "fixtures" / "crime" / "nz_au2013_population.csv")
    for path in candidates:
        if path.is_file():
            out: dict[str, int] = {}
            with path.open(newline="", encoding="utf-8-sig") as handle:
                reader = csv.reader(handle)
                next(reader, None)
                for row in reader:
                    if len(row) < 2:
                        continue
                    name = clean_name(row[0]).casefold()
                    try:
                        pop = int(float(row[1]))
                    except ValueError:
                        continue
                    if name:
                        out[name] = pop
            return out
    return {}


def query_rows(hyper_path: Path) -> dict:
    import sys
    from tableauhyperapi import Connection, HyperProcess, Telemetry

    hyper_bin = None
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidate = Path(sys._MEIPASS) / "tableauhyperapi" / "bin" / "hyper"
        if candidate.is_dir():
            hyper_bin = str(candidate)

    with HyperProcess(
        telemetry=Telemetry.DO_NOT_SEND_USAGE_DATA_TO_TABLEAU,
        hyper_path=hyper_bin,
        parameters={"log_dir": str(hyper_path.parent)},
    ) as hyper:
        with Connection(endpoint=hyper.endpoint, database=str(hyper_path)) as connection:
            months = [
                dt.date(month.year, month.month, month.day)
                for (month,) in connection.execute_list_query(
                    'SELECT DISTINCT "YEAR_MONTH" FROM "Extract"."Extract"'
                )
            ]
            start, end = last_12_months(max(months))
            excluded_csv = ", ".join(str(code) for code in EXCLUDED_SUBDIVISION_CODES)
            raw = connection.execute_list_query(
                f"""
                SELECT
                  "AREA_UNIT",
                  "TERRITORIAL_AUTHORITY",
                  SUM("VICTIMISATIONS")
                FROM "Extract"."Extract"
                WHERE "YEAR_MONTH" >= DATE '{start.isoformat()}'
                  AND "YEAR_MONTH" <= DATE '{end.isoformat()}'
                  AND "ANZSOC_SUBDIVISION_CD" NOT IN ({excluded_csv})
                GROUP BY 1, 2
                """
            )
    rows, unassigned = filter_area_rows(raw)
    return {
        "start": start,
        "end": end,
        "extract_start": min(months),
        "extract_end": max(months),
        "n_months_in_extract": len(months),
        "rows": rows,
        "unassigned": unassigned,
    }


def write_csv(path: Path, rows: list[tuple], headers: list[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        if headers is not None:
            writer.writerow(headers)
        else:
            has_authority = bool(rows) and len(rows[0]) >= 3
            writer.writerow(["suburb", "victimisations", "authority"] if has_authority else ["suburb", "victimisations"])
        for row in rows:
            writer.writerow(row)


def split_auckland(rows: list[tuple[str, str, int]]) -> tuple[list[tuple[str, int]], list[tuple[str, int]]]:
    nz = sorted(((name, count) for name, _authority, count in rows), key=lambda item: item[0].casefold())
    auckland = sorted(
        ((name, count) for name, authority, count in rows if authority == "Auckland"),
        key=lambda item: item[0].casefold(),
    )
    return auckland, nz


def _enrich_pop(name: str, count: int, pop_map: dict[str, int]) -> tuple[str, str]:
    pop = pop_map.get(name.casefold())
    if pop is None:
        return "", ""
    if pop < MIN_POPULATION_FOR_RATE:
        return str(pop), ""
    rate = round(count / pop * 1000.0, 2)
    return str(pop), f"{rate:.2f}"


def write_outputs(outdir: Path, result: dict) -> dict:
    pop_map = load_population_map(outdir)
    auckland, nz = split_auckland(result["rows"])
    auckland_out = [
        (name, count, *_enrich_pop(name, count, pop_map))
        for name, count in auckland
    ]
    nz_out = sorted(
        (
            (name, count, authority, *_enrich_pop(name, count, pop_map))
            for name, authority, count in result["rows"]
        ),
        key=lambda item: item[0].casefold(),
    )
    write_csv(
        outdir / "auckland_suburb_victimisations.csv",
        auckland_out,
        headers=["suburb", "victimisations", "population", "rate_per_1000"],
    )
    write_csv(
        outdir / "nz_suburb_victimisations.csv",
        nz_out,
        headers=["suburb", "victimisations", "authority", "population", "rate_per_1000"],
    )
    meta = {
        "period_start": result["start"].isoformat(),
        "period_end": result["end"].isoformat(),
        "extract_start": str(result["extract_start"]),
        "extract_end": str(result["extract_end"]),
        "extract_months": result["n_months_in_extract"],
        "auckland_rows": len(auckland),
        "auckland_victimisations": sum(count for _, count in auckland),
        "nz_rows": len(nz),
        "nz_victimisations": sum(count for _, count in nz),
        "unassigned_victimisations_excluded": result["unassigned"],
        "scoring_model": "residential_per_1000",
        "excluded_subdivisions": ["Theft from retail premises", "Burglary of a non-residential building"],
    }
    lines = [f"{key}={value}" for key, value in meta.items()]
    (outdir / "build_metadata.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return meta


def build_from_workbook(workbook: Path, outdir: Path) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="kete-crime-"))
    try:
        hyper = find_hyper(workbook, tmp)
        return write_outputs(outdir, query_rows(hyper))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workbook", type=Path)
    parser.add_argument("--hyper", type=Path)
    parser.add_argument("--outdir", type=Path, default=Path("kete-crime"))
    args = parser.parse_args()
    if args.hyper:
        result = query_rows(args.hyper)
        meta = write_outputs(args.outdir, result)
    elif args.workbook:
        meta = build_from_workbook(args.workbook, args.outdir)
    else:
        raise SystemExit("Provide --workbook or --hyper")
    print("\n".join(f"{key}={value}" for key, value in meta.items()))


if __name__ == "__main__":
    main()
