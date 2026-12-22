"""O. Document & File Management Service — scoped scans, CSV + monthly totals, real XLSX charts, DOCX, output-folder saving & independent verification."""

from __future__ import annotations

import csv
import math
import re
import shutil
import statistics
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from docx import Document
from docx.shared import Pt, RGBColor
from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill

from packages.core.security import assert_path_within_scopes, sha256_file

SUPPORTED_DOC_EXTS = {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt"}
_MONTH_COL_RE = re.compile(r"(month|date|period|quarter|week|year_month)", re.IGNORECASE)


def _normalize_month_label(raw: str) -> str:
    val = raw.strip()
    if not val:
        return "Unknown"
    # Match YYYY-MM-DD or YYYY-MM or YYYY/MM/DD
    m = re.match(r"^(\d{4})[-/](\d{1,2})(?:[-/]\d{1,2})?", val)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}"
    return val[:24]


class DocumentService:
    def __init__(self, artifacts_dir: str | Path) -> None:
        self.artifacts_dir = Path(artifacts_dir)
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)

    def scan_folder(
        self,
        folder_path: str,
        allowed_scopes: list[dict[str, Any]],
        *,
        max_files: int = 250,
    ) -> dict[str, Any]:
        root = assert_path_within_scopes(folder_path, allowed_scopes, required_permission="allow_read")
        if not root.exists() or not root.is_dir():
            raise FileNotFoundError(f"Authorized folder does not exist or is not a directory: '{root}'")

        files: list[dict[str, Any]] = []
        csv_files: list[str] = []
        doc_files: list[str] = []
        by_ext: dict[str, int] = {}

        for item in sorted(root.rglob("*")):
            if not item.is_file():
                continue
            # Avoid re-scanning generated output folder artifacts as input sources
            if "orchestra_output" in item.parts:
                continue
            if len(files) >= max_files:
                break
            ext = item.suffix.lower() or "<none>"
            stat = item.stat()
            by_ext[ext] = by_ext.get(ext, 0) + 1
            entry = {
                "name": item.name,
                "path": str(item.resolve()),
                "relative_path": str(item.relative_to(root)),
                "extension": ext,
                "size_bytes": stat.st_size,
                "modified_at": datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat(),
            }
            files.append(entry)
            if ext == ".csv":
                csv_files.append(str(item.resolve()))
            elif ext in SUPPORTED_DOC_EXTS:
                doc_files.append(str(item.resolve()))

        return {
            "folder": str(root),
            "total_files": len(files),
            "total_size_bytes": sum(f["size_bytes"] for f in files),
            "by_extension": by_ext,
            "csv_files": csv_files,
            "document_files": doc_files,
            "files": files,
        }

    def analyze_csv(self, csv_path: str, allowed_scopes: list[dict[str, Any]]) -> dict[str, Any]:
        path = assert_path_within_scopes(csv_path, allowed_scopes, required_permission="allow_read")
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            headers = reader.fieldnames or []
            rows = list(reader)

        row_count = len(rows)
        column_profiles: dict[str, dict[str, Any]] = {}
        numeric_columns: list[str] = []

        for col in headers:
            values = [(r.get(col) or "").strip() for r in rows]
            non_empty = [v for v in values if v != ""]
            missing = row_count - len(non_empty)
            nums: list[float] = []
            all_numeric = len(non_empty) > 0
            for v in non_empty:
                try:
                    num = float(v.replace(",", "").replace("$", ""))
                    if math.isfinite(num):
                        nums.append(num)
                    else:
                        all_numeric = False
                except ValueError:
                    all_numeric = False
                    break

            if all_numeric and nums:
                numeric_columns.append(col)
                column_profiles[col] = {
                    "type": "numeric",
                    "non_empty": len(non_empty),
                    "missing": missing,
                    "min": round(min(nums), 4),
                    "max": round(max(nums), 4),
                    "sum": round(sum(nums), 4),
                    "mean": round(statistics.fmean(nums), 4),
                    "median": round(statistics.median(nums), 4),
                    "stdev": round(statistics.stdev(nums), 4) if len(nums) > 1 else 0.0,
                }
            else:
                freq: dict[str, int] = {}
                for v in non_empty:
                    freq[v] = freq.get(v, 0) + 1
                top = sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
                column_profiles[col] = {
                    "type": "categorical",
                    "non_empty": len(non_empty),
                    "missing": missing,
                    "unique_count": len(freq),
                    "top_values": [{"value": k, "count": v} for k, v in top],
                }

        # Deterministic monthly totals calculation when a month/date/period column exists
        month_col = next((c for c in headers if _MONTH_COL_RE.search(c)), None)
        monthly_totals: list[dict[str, Any]] = []
        if month_col and numeric_columns:
            buckets: dict[str, dict[str, float]] = {}
            for r in rows:
                label = _normalize_month_label(r.get(month_col) or "")
                b = buckets.setdefault(label, {})
                for nc in numeric_columns:
                    raw = (r.get(nc) or "").strip().replace(",", "").replace("$", "")
                    if not raw:
                        continue
                    try:
                        b[nc] = round(b.get(nc, 0.0) + float(raw), 4)
                    except ValueError:
                        continue
            for label, totals in buckets.items():
                monthly_totals.append({"period": label, "totals": totals})

        return {
            "file_name": path.name,
            "file_path": str(path),
            "sha256": sha256_file(path),
            "row_count": row_count,
            "column_count": len(headers),
            "columns": headers,
            "numeric_columns": numeric_columns,
            "month_column": month_col,
            "monthly_totals": monthly_totals,
            "profiles": column_profiles,
            "sample_rows": rows[:15],
        }

    def create_excel_summary(
        self,
        workflow_id: str,
        folder_scan: dict[str, Any],
        csv_analyses: list[dict[str, Any]],
        *,
        output_filename: str = "orchestra_summary.xlsx",
        target_dir: str | Path | None = None,
    ) -> dict[str, Any]:
        out_dir = Path(target_dir) if target_dir else (self.artifacts_dir / workflow_id)
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / output_filename

        wb = Workbook()
        header_fill = PatternFill("solid", fgColor="141418")
        accent_fill = PatternFill("solid", fgColor="ECFCCB")
        header_font = Font(color="FFFFFF", bold=True, size=11)
        title_font = Font(color="09090B", bold=True, size=15)

        # Sheet 1: Executive Summary
        ws = wb.active
        ws.title = "Summary"
        ws["A1"] = "ORCHESTRA AI — Autonomous Project & Dataset Summary"
        ws["A1"].font = title_font
        ws.merge_cells("A1:D1")
        ws["A2"] = f"Generated UTC: {datetime.now(UTC).isoformat()}"
        ws["A3"] = f"Source Folder: {folder_scan.get('folder', 'N/A')}"
        ws["A4"] = f"Output Folder: {out_dir.resolve()}"
        ws["A6"] = "Metric"
        ws["B6"] = "Value"
        for cell in (ws["A6"], ws["B6"]):
            cell.fill = header_fill
            cell.font = header_font

        summary_rows = [
            ("Total Discovered Files", folder_scan.get("total_files", 0)),
            ("Total Size (Bytes)", folder_scan.get("total_size_bytes", 0)),
            ("CSV Datasets Analyzed", len(csv_analyses)),
            ("Document Files Found", len(folder_scan.get("document_files", []))),
            ("Total CSV Rows Processed", sum(a.get("row_count", 0) for a in csv_analyses)),
        ]
        for idx, (label, val) in enumerate(summary_rows, start=7):
            ws.cell(row=idx, column=1, value=label)
            ws.cell(row=idx, column=2, value=val)

        ws.cell(row=13, column=1, value="Formula Check (Datasets + Docs)")
        ws.cell(row=13, column=2, value="=B9+B10")
        ws.column_dimensions["A"].width = 36
        ws.column_dimensions["B"].width = 24

        # Sheet 2: Monthly Totals (if any CSV had date/month columns) + Embedded Chart
        monthly_rows_count = 0
        ws_monthly = wb.create_sheet("Monthly Totals")
        m_row = 1
        for analysis in csv_analyses:
            mt = analysis.get("monthly_totals") or []
            if not mt:
                continue
            num_cols = analysis.get("numeric_columns", [])[:5]
            ws_monthly.cell(row=m_row, column=1, value=f"Dataset: {analysis['file_name']}").font = Font(bold=True, size=12)
            m_row += 1
            hdrs = ["Period", *num_cols]
            header_row_idx = m_row
            for ci, h in enumerate(hdrs, start=1):
                c = ws_monthly.cell(row=m_row, column=ci, value=h)
                c.fill = header_fill
                c.font = header_font
                c.alignment = Alignment(horizontal="center")
            m_row += 1
            data_start = m_row
            for entry in mt:
                ws_monthly.cell(row=m_row, column=1, value=entry["period"])
                for ci, nc in enumerate(num_cols, start=2):
                    ws_monthly.cell(row=m_row, column=ci, value=entry["totals"].get(nc, 0.0))
                m_row += 1
                monthly_rows_count += 1
            data_end = m_row - 1
            if data_end >= data_start:
                # Add Excel SUM formulas row
                ws_monthly.cell(row=m_row, column=1, value="TOTAL").font = Font(bold=True)
                ws_monthly.cell(row=m_row, column=1).fill = accent_fill
                for ci in range(2, len(hdrs) + 1):
                    col_letter = chr(64 + ci)
                    tc = ws_monthly.cell(row=m_row, column=ci, value=f"=SUM({col_letter}{data_start}:{col_letter}{data_end})")
                    tc.font = Font(bold=True)
                    tc.fill = accent_fill
                chart = BarChart()
                chart.title = f"Monthly Totals — {analysis['file_name']}"
                chart.y_axis.title = "Total"
                data_ref = Reference(ws_monthly, min_col=2, max_col=len(hdrs), min_row=header_row_idx, max_row=data_end)
                cats_ref = Reference(ws_monthly, min_col=1, min_row=data_start, max_row=data_end)
                chart.add_data(data_ref, titles_from_data=True)
                chart.set_categories(cats_ref)
                chart.width = 20
                chart.height = 10
                ws_monthly.add_chart(chart, f"A{m_row + 2}")
                m_row += 18
        if monthly_rows_count == 0:
            ws_monthly["A1"] = "No date/month column detected across analyzed CSV files."
        ws_monthly.column_dimensions["A"].width = 24
        for cl in "BCDEFG":
            ws_monthly.column_dimensions[cl].width = 16

        # Sheet 3: Numeric Dataset Statistics + Embedded Chart
        ws_stats = wb.create_sheet("Numeric Stats")
        stats_headers = ["Dataset", "Column", "Non-Empty", "Missing", "Min", "Max", "Sum", "Mean", "Median", "StdDev"]
        for col_idx, h in enumerate(stats_headers, start=1):
            c = ws_stats.cell(row=1, column=col_idx, value=h)
            c.fill = header_fill
            c.font = header_font
            c.alignment = Alignment(horizontal="center")

        r_idx = 2
        for analysis in csv_analyses:
            for col_name, prof in analysis.get("profiles", {}).items():
                if prof.get("type") != "numeric":
                    continue
                vals = [
                    analysis["file_name"],
                    col_name,
                    prof["non_empty"],
                    prof["missing"],
                    prof["min"],
                    prof["max"],
                    prof["sum"],
                    prof["mean"],
                    prof["median"],
                    prof["stdev"],
                ]
                for c_idx, v in enumerate(vals, start=1):
                    ws_stats.cell(row=r_idx, column=c_idx, value=v)
                r_idx += 1

        if r_idx > 2:
            ws_stats.cell(row=r_idx, column=1, value="TOTAL (Sum Column)").font = Font(bold=True)
            ws_stats.cell(row=r_idx, column=7, value=f"=SUM(G2:G{r_idx - 1})").font = Font(bold=True)
            chart = BarChart()
            chart.title = "Numeric Column Means"
            chart.y_axis.title = "Mean"
            data_ref = Reference(ws_stats, min_col=8, min_row=1, max_row=r_idx - 1)
            cats_ref = Reference(ws_stats, min_col=2, min_row=2, max_row=r_idx - 1)
            chart.add_data(data_ref, titles_from_data=True)
            chart.set_categories(cats_ref)
            chart.width = 18
            chart.height = 10
            ws_stats.add_chart(chart, f"A{r_idx + 2}")

        for col_letter, width in zip("ABCDEFGHIJ", [24, 20, 12, 10, 12, 12, 14, 12, 12, 12], strict=False):
            ws_stats.column_dimensions[col_letter].width = width

        # Sheet 4: File Inventory
        ws_inv = wb.create_sheet("File Inventory")
        inv_headers = ["File Name", "Relative Path", "Extension", "Size (Bytes)", "Modified UTC"]
        for c_idx, h in enumerate(inv_headers, start=1):
            c = ws_inv.cell(row=1, column=c_idx, value=h)
            c.fill = header_fill
            c.font = header_font
        for row_i, item in enumerate(folder_scan.get("files", []), start=2):
            ws_inv.cell(row=row_i, column=1, value=item["name"])
            ws_inv.cell(row=row_i, column=2, value=item["relative_path"])
            ws_inv.cell(row=row_i, column=3, value=item["extension"])
            ws_inv.cell(row=row_i, column=4, value=item["size_bytes"])
            ws_inv.cell(row=row_i, column=5, value=item["modified_at"])
        for col_letter, width in zip("ABCDE", [28, 36, 12, 14, 26], strict=False):
            ws_inv.column_dimensions[col_letter].width = width

        tmp_path = out_path.with_suffix(".tmp.xlsx")
        wb.save(tmp_path)
        tmp_path.replace(out_path)

        return {
            "artifact_type": "xlsx",
            "file_name": out_path.name,
            "file_path": str(out_path.resolve()),
            "size_bytes": out_path.stat().st_size,
            "sha256": sha256_file(out_path),
            "sheets": wb.sheetnames,
            "monthly_rows": monthly_rows_count,
            "numeric_rows_summarized": max(0, r_idx - 2),
        }

    def create_word_report(
        self,
        workflow_id: str,
        goal: str,
        folder_scan: dict[str, Any],
        csv_analyses: list[dict[str, Any]],
        excel_meta: dict[str, Any] | None = None,
        *,
        output_filename: str = "orchestra_report.docx",
        target_dir: str | Path | None = None,
    ) -> dict[str, Any]:
        out_dir = Path(target_dir) if target_dir else (self.artifacts_dir / workflow_id)
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / output_filename

        doc = Document()
        title = doc.add_heading("ORCHESTRA AI — Executive Project Report", level=0)
        for run in title.runs:
            run.font.color.rgb = RGBColor(0x09, 0x09, 0x0B)

        meta = doc.add_paragraph()
        meta.add_run("Workflow ID: ").bold = True
        meta.add_run(f"{workflow_id}\n")
        meta.add_run("Generated UTC: ").bold = True
        meta.add_run(f"{datetime.now(UTC).isoformat()}\n")
        meta.add_run("Source Folder: ").bold = True
        meta.add_run(f"{folder_scan.get('folder', 'N/A')}")

        doc.add_heading("1. Objective", level=1)
        doc.add_paragraph(goal)

        doc.add_heading("2. Folder Inventory Summary", level=1)
        doc.add_paragraph(
            f"Discovered {folder_scan.get('total_files', 0)} file(s) totaling "
            f"{folder_scan.get('total_size_bytes', 0):,} bytes, including "
            f"{len(csv_analyses)} CSV dataset(s) and "
            f"{len(folder_scan.get('document_files', []))} document file(s)."
        )

        files = folder_scan.get("files", [])
        if files:
            tbl = doc.add_table(rows=1, cols=3)
            tbl.style = "Table Grid"
            hdr = tbl.rows[0].cells
            hdr[0].text = "File Name"
            hdr[1].text = "Type"
            hdr[2].text = "Size (Bytes)"
            for f in files[:30]:
                row_cells = tbl.add_row().cells
                row_cells[0].text = f["name"]
                row_cells[1].text = f["extension"]
                row_cells[2].text = f"{f['size_bytes']:,}"

        doc.add_heading("3. CSV Dataset Analysis & Monthly Totals", level=1)
        if not csv_analyses:
            doc.add_paragraph("No CSV files were found in the authorized project folder.")
        for analysis in csv_analyses:
            doc.add_heading(f"Dataset: {analysis['file_name']}", level=2)
            doc.add_paragraph(
                f"Rows: {analysis['row_count']} | Columns: {analysis['column_count']} | "
                f"SHA-256: {analysis['sha256'][:16]}…"
            )
            num_items = [
                (col, p) for col, p in analysis.get("profiles", {}).items() if p.get("type") == "numeric"
            ]
            if num_items:
                tbl = doc.add_table(rows=1, cols=6)
                tbl.style = "Table Grid"
                for i, label in enumerate(("Column", "Min", "Max", "Sum", "Mean", "Missing")):
                    tbl.rows[0].cells[i].text = label
                for col, p in num_items:
                    rc = tbl.add_row().cells
                    rc[0].text = col
                    rc[1].text = str(p["min"])
                    rc[2].text = str(p["max"])
                    rc[3].text = str(p["sum"])
                    rc[4].text = str(p["mean"])
                    rc[5].text = str(p["missing"])

            mt = analysis.get("monthly_totals") or []
            if mt:
                doc.add_heading("Monthly Totals Breakdown", level=3)
                mcols = analysis.get("numeric_columns", [])[:4]
                mtbl = doc.add_table(rows=1, cols=1 + len(mcols))
                mtbl.style = "Table Grid"
                mtbl.rows[0].cells[0].text = "Period"
                for idx, mc in enumerate(mcols, start=1):
                    mtbl.rows[0].cells[idx].text = mc
                for entry in mt:
                    rc = mtbl.add_row().cells
                    rc[0].text = entry["period"]
                    for idx, mc in enumerate(mcols, start=1):
                        rc[idx].text = f"{entry['totals'].get(mc, 0.0):,.2f}"

            cat_items = [
                (col, p) for col, p in analysis.get("profiles", {}).items() if p.get("type") == "categorical"
            ]
            for col, p in cat_items:
                top_str = ", ".join(f"{t['value']} ({t['count']})" for t in p.get("top_values", [])[:3])
                p_el = doc.add_paragraph()
                r = p_el.add_run(f"{col}: ")
                r.bold = True
                r.font.size = Pt(10)
                p_el.add_run(f"{p['unique_count']} unique values; missing={p['missing']}; top: {top_str or 'N/A'}")

        doc.add_heading("4. Generated Artifacts & Integrity", level=1)
        if excel_meta:
            doc.add_paragraph(
                f"Excel Workbook: {excel_meta['file_name']} ({excel_meta['size_bytes']:,} bytes) | "
                f"Sheets: {', '.join(excel_meta.get('sheets', []))} | SHA-256: {excel_meta['sha256']}"
            )
        doc.add_paragraph(
            "All statistics and monthly totals were computed deterministically by ORCHESTRA AI "
            "from user-authorized files. No values were fabricated or approximated."
        )

        tmp_path = out_path.with_suffix(".tmp.docx")
        doc.save(tmp_path)
        tmp_path.replace(out_path)

        return {
            "artifact_type": "docx",
            "file_name": out_path.name,
            "file_path": str(out_path.resolve()),
            "size_bytes": out_path.stat().st_size,
            "sha256": sha256_file(out_path),
        }

    def save_to_output_folder(
        self,
        source_folder: str,
        artifacts: list[dict[str, Any]],
        *,
        allowed_scopes: list[dict[str, Any]],
        subfolder_name: str = "orchestra_output",
    ) -> dict[str, Any]:
        """Save verified copies of generated Excel & Word files inside a new output subfolder."""
        root = assert_path_within_scopes(source_folder, allowed_scopes, required_permission="allow_read")
        out_dir = root / subfolder_name
        out_dir.mkdir(parents=True, exist_ok=True)
        saved: list[dict[str, Any]] = []
        for meta in artifacts:
            src = Path(meta["file_path"])
            if not src.exists():
                continue
            dest = out_dir / meta["file_name"]
            if src.resolve() != dest.resolve():
                shutil.copy2(src, dest)
            saved.append(
                {
                    "artifact_type": meta["artifact_type"],
                    "file_name": dest.name,
                    "file_path": str(dest.resolve()),
                    "size_bytes": dest.stat().st_size,
                    "sha256": sha256_file(dest),
                }
            )
        return {"output_folder": str(out_dir.resolve()), "saved_files": saved}

    def validate_artifact(self, artifact_meta: dict[str, Any]) -> dict[str, Any]:
        path = Path(artifact_meta["file_path"])
        checks: list[str] = []
        errors: list[str] = []
        if not path.exists() or path.stat().st_size == 0:
            return {"valid": False, "checks": checks, "errors": [f"Missing or empty artifact: {path}"]}
        checks.append("file_exists_non_empty")

        actual_hash = sha256_file(path)
        if artifact_meta.get("sha256") and actual_hash != artifact_meta["sha256"]:
            errors.append("sha256_mismatch")
        else:
            checks.append("sha256_verified")

        art_type = artifact_meta.get("artifact_type")
        if art_type == "xlsx":
            try:
                wb = load_workbook(path, read_only=True)
                if len(wb.sheetnames) >= 2:
                    checks.append(f"xlsx_opened:{len(wb.sheetnames)}_sheets")
                else:
                    errors.append("xlsx_insufficient_sheets")
                wb.close()
            except Exception as exc:
                errors.append(f"xlsx_corrupt:{exc}")
        elif art_type == "docx":
            try:
                d = Document(path)
                if len(d.paragraphs) >= 3:
                    checks.append(f"docx_opened:{len(d.paragraphs)}_paragraphs")
                else:
                    errors.append("docx_insufficient_content")
            except Exception as exc:
                errors.append(f"docx_corrupt:{exc}")

        return {
            "valid": len(errors) == 0,
            "file_name": path.name,
            "file_path": str(path.resolve()),
            "sha256": actual_hash,
            "size_bytes": path.stat().st_size,
            "checks": checks,
            "errors": errors,
        }
