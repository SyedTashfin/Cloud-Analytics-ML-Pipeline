#!/usr/bin/env python3
"""Render a verified offline aggregate evidence pack into a private Markdown report."""
from __future__ import annotations

import argparse
import json
import re
import sys
from typing import Any

from investigation_pack import PackCliError, export_pack, read_pack_file
from clickstream.investigation.packs import PackError, verify_pack

MAX_REPORT_BYTES = 16 * 1024
_SHA256 = re.compile(r"[a-f0-9]{64}", re.ASCII)


class _Parser(argparse.ArgumentParser):
    def error(self, _message: str) -> None:
        raise PackCliError("invalid_arguments")


def _rate(summary: dict[str, Any]) -> str:
    return f"{summary['numerator']}/{summary['denominator']} ({100 * summary['rate']:.2f}%)"


def _pp(value: float) -> str:
    # Normalize display-level negative zero without altering evidence.
    return f"{0.0 if round(value, 2) == 0 else value:+.2f}"


def render_report(pack: dict[str, Any], *, expected_sha256: str | None = None) -> bytes:
    """Verify before formatting. No source reads or model dispatch."""
    if expected_sha256 is not None and not _SHA256.fullmatch(expected_sha256):
        raise PackCliError("invalid_expected_digest")
    try:
        verify_pack(pack, expected_pack_sha256=expected_sha256)
    except PackError:
        raise PackCliError("verification_refused") from None

    definition, result = pack["definition"], pack["result"]
    quality, comparison = result["evidence"]
    source = (
        "Synthetic fixture" if definition["source"] == "synthetic"
        else "Local session features (Parquet)"
    )
    lines = [
        "# Session conversion investigation",
        "",
        f"- Investigation: `{definition['id']}`",
        f"- Source: {source}",
        f"- Metric: `{definition['metric']}`",
        f"- Before (inclusive, UTC): {' to '.join(result['periods']['before'])}",
        f"- After (inclusive, UTC): {' to '.join(result['periods']['after'])}",
        f"- Status: **{result['status'].capitalize()}**",
        "",
        "Offline integrity checked, not source authentication. The pack digest and",
        "arithmetic were verified against the current calculation contract; the",
        "underlying source was not re-read.",
        "",
    ]
    if result["status"] == "abstained":
        reason = result["reason"]
        lines += [
            "## Findings withheld",
            "",
            f"Reason: `{reason}`.",
            "",
        ]
        if reason == "invalid_data":
            lines += [
                "Quality codes: " + ", ".join(f"`{code}`" for code in sorted(quality["issues"])) + ".",
                "",
                "Action: investigate source integrity and re-run with corrected, complete sessions.",
            ]
        else:
            lines += [
                "Action: obtain sufficient eligible sessions in both windows and dayparts before re-running.",
            ]
        lines += ["", "No conversion rates or small-cell figures are disclosed.", ""]
    else:
        lines += [
            "## Conversion outcome",
            "",
            f"- Before: {_rate(comparison['before'])}",
            f"- After: {_rate(comparison['after'])}",
            f"- Change: {_pp(comparison['delta_pp'])} percentage points",
            f"- Within-daypart component: {_pp(comparison['within_pp'])} pp",
            f"- Daypart-mix component: {_pp(comparison['mix_pp'])} pp",
            "",
            "| UTC daypart | Before converted/total (rate) | After converted/total (rate) | Change (pp) | Within (pp) | Mix (pp) |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for entry in comparison["cohorts"]:
            label = "AM (00–11)" if entry["cohort"] == "am" else "PM (12–23)"
            lines.append(
                f"| {label} | {_rate(entry['before'])} | {_rate(entry['after'])} | "
                f"{_pp(entry['delta_pp'])} | {_pp(entry['within_pp'])} | {_pp(entry['mix_pp'])} |"
            )
        lines += [
            "",
            "Conversion means a session with at least one purchase event. The",
            "midpoint decomposition separates changes in within-daypart rates from",
            "changes in daypart session weights. It is an arithmetic attribution,",
            "not a causal explanation. Displayed figures are rounded to two decimals.",
            "",
        ]
    lines += [
        "## Evidence references",
        "",
        f"- Pack SHA-256: `{pack['pack_sha256']}`",
        f"- Quality evidence: `{quality['evidence_id']}`",
        f"- Comparison evidence: `{comparison['evidence_id']}`",
    ]
    if result["status"] == "verified":
        for period in ("before", "after"):
            lines.append(f"- {period.capitalize()} summary: `{comparison[period]['evidence_id']}`")
        for entry in comparison["cohorts"]:
            for period in ("before", "after"):
                lines.append(
                    f"- {entry['cohort'].upper()} {period} summary: `{entry[period]['evidence_id']}`"
                )
    lines += ["", "| Verified claim field | Evidence ID |", "| --- | --- |"]
    for claim in sorted(result["claims"], key=lambda item: (item["evidence_id"], item["field"])):
        lines.append(f"| `{claim['field']}` | `{claim['evidence_id']}` |")
    lines += [
        "",
        "Privacy: even aggregate figures can be sensitive, including when compared",
        "across reports. Review access and suitability before sharing. This tool",
        "does not send reports automatically.",
        "",
    ]
    encoded = "\n".join(lines).encode("utf-8")
    if len(encoded) > MAX_REPORT_BYTES:
        raise PackCliError("report_too_large")
    return encoded


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("pack")
    parser.add_argument("--expected-sha256")
    parser.add_argument("--output")
    try:
        args = parser.parse_args(argv)
        encoded = render_report(read_pack_file(args.pack), expected_sha256=args.expected_sha256)
        if args.output is None:
            sys.stdout.buffer.write(encoded)
        else:
            export_pack(args.output, encoded)
        return 0
    except PackCliError as exc:
        error = str(exc)
    except Exception:
        error = "operation_failed"
    sys.stderr.write(json.dumps({"error": error}, separators=(",", ":")) + "\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
