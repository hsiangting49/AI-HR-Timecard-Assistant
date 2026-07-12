"""Rule engine for the AI HR Timecard Assistant.

This module:
1. Preserves the original imported CSV data.
2. Applies deterministic timecard validation and correction rules.
3. Produces a daily review table, exception table, and summary tables.
4. Exports a four-sheet Excel workbook.

The AI layer should consume the processed output from this module rather than
recalculating attendance rules independently.
"""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import BinaryIO, Iterable

import pandas as pd
from openpyxl.styles import Font, PatternFill


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RuleConfig:
    """Business-rule settings for the timecard engine."""

    main_work_type: str = "Main Work"
    accepted_lunch_min_minutes: int = 25
    required_lunch_minutes: int = 30
    recovery_window_minutes: int = 5
    regular_daily_hours: float = 8.0
    overtime_review_hours: float = 0.5
    lunch_forward_cutoff_hour: int = 14  # 2:00 PM
    midday_single_record_hour: int = 11
    midday_single_record_minute: int = 30


DEFAULT_CONFIG = RuleConfig()

EXPECTED_COLUMNS = {
    "Employee",
    "Date",
    "In",
    "Out",
    "Type",
    "Source",
}

MISSING_MARKERS = {
    "",
    " ",
    "NULL",
    "null",
    "N/A",
    "n/a",
    "NA",
    "na",
    "-",
}


# ---------------------------------------------------------------------------
# General helpers
# ---------------------------------------------------------------------------

def _format_time(value: object) -> str:
    """Return a datetime-like value as HH:MM, or an empty string."""
    if pd.isna(value):
        return ""
    return pd.Timestamp(value).strftime("%H:%M")


def _format_record(in_time: object, out_time: object) -> str:
    """Return one raw work segment as IN-OUT."""
    return f"{_format_time(in_time)}-{_format_time(out_time)}"


def _format_duration_hours(value: object) -> object:
    """Format decimal hours as a readable hours-and-minutes duration."""
    if pd.isna(value):
        return pd.NA

    total_minutes = round(float(value) * 60)
    hours, minutes = divmod(total_minutes, 60)
    return f"{hours} 小時 {minutes} 分鐘"


def _unique_join(values: Iterable[str], separator: str = "; ") -> str:
    """Join non-empty text values while preserving order and removing repeats."""
    unique_values: list[str] = []
    for value in values:
        value = str(value).strip()
        if value and value not in unique_values:
            unique_values.append(value)
    return separator.join(unique_values)


def _combine_sources(series: pd.Series) -> str:
    """Combine all unique clock sources used on an employee-day."""
    values = [
        str(value).strip()
        for value in series.dropna().tolist()
        if str(value).strip() not in {"", "-"}
    ]
    return ", ".join(dict.fromkeys(values)) if values else "Unknown"


def _ensure_required_columns(dataframe: pd.DataFrame) -> None:
    """Raise a clear error when the uploaded file lacks required columns."""
    missing = EXPECTED_COLUMNS.difference(dataframe.columns)
    if missing:
        missing_text = ", ".join(sorted(missing))
        raise ValueError(
            f"The CSV is missing required columns: {missing_text}. "
            f"Expected at least: {', '.join(sorted(EXPECTED_COLUMNS))}."
        )


def _coerce_input_source(
    source: str | Path | BinaryIO | BytesIO,
) -> pd.DataFrame:
    """Read a CSV path or uploaded file object into a DataFrame."""
    try:
        dataframe = pd.read_csv(source, keep_default_na=True)
    except UnicodeDecodeError:
        # Common fallback for CSV exports created by older Windows systems.
        if hasattr(source, "seek"):
            source.seek(0)
        dataframe = pd.read_csv(
            source,
            keep_default_na=True,
            encoding="latin-1",
        )

    dataframe.columns = dataframe.columns.astype(str).str.strip()
    _ensure_required_columns(dataframe)
    return dataframe


# ---------------------------------------------------------------------------
# Cleaning
# ---------------------------------------------------------------------------

def clean_timecard_data(
    raw_df: pd.DataFrame,
    config: RuleConfig = DEFAULT_CONFIG,
) -> pd.DataFrame:
    """Create a cleaned working copy while leaving raw_df unchanged."""

    clean_df = raw_df.copy(deep=True)

    text_columns = [
        column
        for column in [
            "Employee",
            "Payroll Id",
            "Day of Week",
            "Date",
            "In",
            "Out",
            "Type",
            "Source",
        ]
        if column in clean_df.columns
    ]

    for column in text_columns:
        clean_df[column] = (
            clean_df[column]
            .astype("string")
            .str.strip()
            .replace(list(MISSING_MARKERS), pd.NA)
        )

    # Only Main Work records participate in attendance calculations.
    clean_df = clean_df[
        clean_df["Type"].eq(config.main_work_type)
    ].copy()

    clean_df["Date"] = pd.to_datetime(
        clean_df["Date"],
        format="%m/%d/%Y",
        errors="coerce",
    )

    date_text = clean_df["Date"].dt.strftime("%Y-%m-%d")

    clean_df["in_datetime"] = pd.to_datetime(
        date_text + " " + clean_df["In"],
        errors="coerce",
    )
    clean_df["out_datetime"] = pd.to_datetime(
        date_text + " " + clean_df["Out"],
        errors="coerce",
    )

    clean_df = clean_df.sort_values(
        ["Employee", "Date", "in_datetime", "out_datetime"],
        na_position="last",
    ).reset_index(drop=True)

    return clean_df


# ---------------------------------------------------------------------------
# Daily rule analysis
# ---------------------------------------------------------------------------

def _analyze_employee_day(
    employee: str,
    work_date: pd.Timestamp,
    group: pd.DataFrame,
    config: RuleConfig,
) -> dict[str, object]:
    """Apply all deterministic rules to one employee on one date."""

    group = group.copy().sort_values(
        ["in_datetime", "out_datetime"],
        na_position="last",
    ).reset_index(drop=True)

    record_count = len(group)
    sources = _combine_sources(group["Source"])

    issues: list[str] = []
    notes: list[str] = []
    auto_adjusted = False
    unresolved = False

    original_raw_records = " | ".join(
        _format_record(row["in_datetime"], row["out_datetime"])
        for _, row in group.iterrows()
    )

    adjusted_df = group[
        ["in_datetime", "out_datetime"]
    ].copy().reset_index(drop=True)

    # ------------------------------------------------------------------
    # Known high-confidence extra-punch recovery patterns
    # ------------------------------------------------------------------

    # Pattern 1:
    # 09:21-12:38
    # 13:00-NULL
    # 17:56-17:57
    # Use 17:57 as the second shift clock-out.
    if len(adjusted_df) >= 3:
        second = adjusted_df.iloc[1]
        third = adjusted_df.iloc[2]

        if (
            pd.isna(second["out_datetime"])
            and pd.notna(third["in_datetime"])
            and pd.notna(third["out_datetime"])
        ):
            third_duration = (
                third["out_datetime"] - third["in_datetime"]
            )
            if (
                pd.Timedelta(0)
                <= third_duration
                <= pd.Timedelta(
                    minutes=config.recovery_window_minutes
                )
            ):
                adjusted_df.loc[1, "out_datetime"] = third["out_datetime"]
                adjusted_df = adjusted_df.iloc[:2].copy()
                auto_adjusted = True
                issues.append("Auto-Recovered Clock Out")
                notes.append(
                    "Used the final short correction record's OUT time "
                    f"({_format_time(third['out_datetime'])}) as the second "
                    "shift clock-out."
                )

    # Pattern 2:
    # 08:44-13:14
    # 13:45-17:30
    # NULL-13:44
    # Ignore the extra OUT because it is within five minutes of shift 2 IN.
    if len(adjusted_df) >= 3:
        second = adjusted_df.iloc[1]
        extra = adjusted_df.iloc[2]

        if (
            pd.isna(extra["in_datetime"])
            and pd.notna(extra["out_datetime"])
            and pd.notna(second["in_datetime"])
            and pd.notna(second["out_datetime"])
        ):
            gap = abs(second["in_datetime"] - extra["out_datetime"])
            if gap <= pd.Timedelta(
                minutes=config.recovery_window_minutes
            ):
                adjusted_df = adjusted_df.iloc[:2].copy()
                auto_adjusted = True
                issues.append("Ignored Incorrect Extra Punch")
                notes.append(
                    "Ignored an extra OUT punch at "
                    f"{_format_time(extra['out_datetime'])}; it occurred "
                    "within the recovery window of the second shift clock-in."
                )

    # More than two rows remain after known recovery patterns.
    if len(adjusted_df) > 2:
        issues.append("Extra Punch - Manual Review")
        unresolved = True

    # The calculation model supports two work segments.
    adjusted_df = adjusted_df.iloc[:2].copy()

    shift1_in = pd.NaT
    shift1_out = pd.NaT
    shift2_in = pd.NaT
    shift2_out = pd.NaT

    if len(adjusted_df) >= 1:
        shift1_in = adjusted_df.iloc[0]["in_datetime"]
        shift1_out = adjusted_df.iloc[0]["out_datetime"]

    if len(adjusted_df) >= 2:
        shift2_in = adjusted_df.iloc[1]["in_datetime"]
        shift2_out = adjusted_df.iloc[1]["out_datetime"]

    suggested_shift1_in = shift1_in
    suggested_shift1_out = shift1_out
    suggested_shift2_in = shift2_in
    suggested_shift2_out = shift2_out

    # ------------------------------------------------------------------
    # Record-count and missing-punch rules
    # ------------------------------------------------------------------

    if record_count == 1:
        if pd.notna(shift1_in):
            threshold = (
                shift1_in.normalize()
                + pd.Timedelta(
                    hours=config.midday_single_record_hour,
                    minutes=config.midday_single_record_minute,
                )
            )
            if shift1_in >= threshold:
                issues.append("Missing Morning Record")
            else:
                issues.append("Incomplete Single Record")
        else:
            issues.append("Incomplete Single Record")
        unresolved = True

    # Start-of-day missing punch cannot be inferred.
    if pd.isna(suggested_shift1_in):
        issues.append("Missing Clock In")
        unresolved = True

    # End-of-day missing punch cannot be inferred unless recovered above.
    if pd.isna(suggested_shift2_out):
        issues.append("Missing Clock Out")
        unresolved = True

    # ------------------------------------------------------------------
    # Single missing lunch-boundary punch
    # ------------------------------------------------------------------

    # Missing lunch OUT, but lunch IN exists: move lunch OUT 30 min earlier.
    if (
        pd.isna(suggested_shift1_out)
        and pd.notna(suggested_shift2_in)
        and pd.notna(suggested_shift1_in)
    ):
        suggested_shift1_out = (
            suggested_shift2_in
            - pd.Timedelta(minutes=config.required_lunch_minutes)
        )
        auto_adjusted = True
        issues.append("Missing Lunch Out")
        notes.append(
            "Added a suggested lunch-out time 30 minutes before "
            "the recorded lunch-in time."
        )

    # Missing lunch IN, but lunch OUT exists: move lunch IN 30 min later.
    if (
        pd.notna(suggested_shift1_out)
        and pd.isna(suggested_shift2_in)
        and pd.notna(suggested_shift2_out)
    ):
        suggested_shift2_in = (
            suggested_shift1_out
            + pd.Timedelta(minutes=config.required_lunch_minutes)
        )
        auto_adjusted = True
        issues.append("Missing Lunch In")
        notes.append(
            "Added a suggested lunch-in time 30 minutes after "
            "the recorded lunch-out time."
        )

    # If both lunch boundary punches remain missing, do not estimate.
    if (
        pd.isna(suggested_shift1_out)
        or pd.isna(suggested_shift2_in)
    ):
        if "Missing Morning Record" not in issues:
            issues.append("Lunch Cannot Be Confirmed")
        unresolved = True

    # ------------------------------------------------------------------
    # Lunch duration and adjustment
    # ------------------------------------------------------------------

    lunch_minutes: float | pd._libs.missing.NAType = pd.NA
    adjusted_lunch_minutes: float | pd._libs.missing.NAType = pd.NA

    # Report the recorded lunch duration, not a duration inferred from a
    # suggested missing-punch correction.
    if pd.notna(shift1_out) and pd.notna(shift2_in):
        lunch_minutes = round(
            (shift2_in - shift1_out).total_seconds() / 60
        )

    if (
        pd.notna(suggested_shift1_out)
        and pd.notna(suggested_shift2_in)
    ):
        calculation_lunch_minutes = round(
            (
                suggested_shift2_in - suggested_shift1_out
            ).total_seconds() / 60
        )

        if calculation_lunch_minutes < 0:
            issues.append("Invalid Punch Sequence")
            unresolved = True

        elif calculation_lunch_minutes < config.accepted_lunch_min_minutes:
            issues.append("Short Lunch")
            auto_adjusted = True

            forward_lunch_in = (
                suggested_shift1_out
                + pd.Timedelta(minutes=config.required_lunch_minutes)
            )
            cutoff = (
                suggested_shift1_out.normalize()
                + pd.Timedelta(
                    hours=config.lunch_forward_cutoff_hour
                )
            )

            if forward_lunch_in <= cutoff:
                suggested_shift2_in = forward_lunch_in
                notes.append(
                    "Extended lunch forward to 30 minutes in the "
                    "suggested calculation version."
                )
            else:
                suggested_shift1_out = (
                    suggested_shift2_in
                    - pd.Timedelta(
                        minutes=config.required_lunch_minutes
                    )
                )
                notes.append(
                    "Moved lunch start earlier to preserve the recorded "
                    "return time and create a 30-minute lunch."
                )

            adjusted_lunch_minutes = config.required_lunch_minutes

    # ------------------------------------------------------------------
    # Work hours and preliminary overtime
    # ------------------------------------------------------------------

    adjusted_work_hours: float | pd._libs.missing.NAType = pd.NA
    overtime_hours: float | pd._libs.missing.NAType = pd.NA

    suggested_values = [
        suggested_shift1_in,
        suggested_shift1_out,
        suggested_shift2_in,
        suggested_shift2_out,
    ]

    complete_day = all(pd.notna(value) for value in suggested_values)

    if complete_day and not unresolved:
        shift1_hours = (
            suggested_shift1_out - suggested_shift1_in
        ).total_seconds() / 3600
        shift2_hours = (
            suggested_shift2_out - suggested_shift2_in
        ).total_seconds() / 3600

        if shift1_hours >= 0 and shift2_hours >= 0:
            adjusted_work_hours = round(
                shift1_hours + shift2_hours,
                2,
            )
            overtime_hours = round(
                max(
                    0.0,
                    adjusted_work_hours - config.regular_daily_hours,
                ),
                2,
            )

            if overtime_hours > config.overtime_review_hours:
                issues.append("Overtime - Review")
            elif overtime_hours > 0:
                issues.append("Overtime - Log Only")

    # ------------------------------------------------------------------
    # Final labels and output fields
    # ------------------------------------------------------------------

    issue_text = _unique_join(issues) or "Normal"

    if unresolved:
        status = "Pending Update"
    elif auto_adjusted:
        status = "Auto Adjusted"
    else:
        status = "Normal"

    suggested_four_times = " | ".join(
        [
            _format_time(suggested_shift1_in),
            _format_time(suggested_shift1_out),
            _format_time(suggested_shift2_in),
            _format_time(suggested_shift2_out),
        ]
    )

    return {
        "Employee": employee,
        "Date": work_date,
        "Source": sources,
        "Original Raw Records": original_raw_records,
        "Issue": issue_text,
        "Suggested Four Times": suggested_four_times,
        "Lunch Minutes": lunch_minutes,
        "Adjusted Lunch Minutes": adjusted_lunch_minutes,
        "Adjusted Work Hours": _format_duration_hours(adjusted_work_hours),
        "Overtime Hours": _format_duration_hours(overtime_hours),
        "Notes": _unique_join(notes),
        "Status": status,
    }


# ---------------------------------------------------------------------------
# Public analysis functions
# ---------------------------------------------------------------------------

def analyze_timecard_dataframe(
    raw_df: pd.DataFrame,
    config: RuleConfig = DEFAULT_CONFIG,
) -> dict[str, pd.DataFrame]:
    """Analyze an already-loaded timecard DataFrame."""

    raw_copy = raw_df.copy(deep=True)
    raw_copy.columns = raw_copy.columns.astype(str).str.strip()
    _ensure_required_columns(raw_copy)

    clean_df = clean_timecard_data(raw_copy, config=config)

    daily_rows: list[dict[str, object]] = []

    for (employee, work_date), group in clean_df.groupby(
        ["Employee", "Date"],
        dropna=False,
        sort=True,
    ):
        daily_rows.append(
            _analyze_employee_day(
                employee=str(employee),
                work_date=work_date,
                group=group,
                config=config,
            )
        )

    daily_review_df = pd.DataFrame(daily_rows)

    if daily_review_df.empty:
        daily_review_df = pd.DataFrame(
            columns=[
                "Employee",
                "Date",
                "Source",
                "Original Raw Records",
                "Issue",
                "Suggested Four Times",
                "Lunch Minutes",
                "Adjusted Lunch Minutes",
                "Adjusted Work Hours",
                "Overtime Hours",
                "Notes",
                "Status",
            ]
        )

    needs_attention = daily_review_df["Issue"].ne("Normal")

    exceptions_df = daily_review_df[needs_attention].copy()

    issue_series = exceptions_df.loc[
        exceptions_df["Issue"].ne("Normal"),
        "Issue",
    ]

    if issue_series.empty:
        issue_summary_df = pd.DataFrame(
            columns=["Issue Type", "Count"]
        )
    else:
        issue_summary_df = (
            issue_series
            .str.get_dummies(sep="; ")
            .sum()
            .sort_values(ascending=False)
            .reset_index()
        )
        issue_summary_df.columns = ["Issue Type", "Count"]

    status_summary_df = (
        daily_review_df["Status"]
        .value_counts(dropna=False)
        .rename_axis("Status")
        .reset_index(name="Count")
    )

    overview_df = pd.DataFrame(
        {
            "Metric": [
                "Unique Employees",
                "Employee-Days Reviewed",
                "Exception Records",
                "Auto Adjusted Records",
                "Pending Update Records",
                "Employees with OT",
                "OT > 0.5 Hours Records",
            ],
            "Value": [
                int(daily_review_df["Employee"].nunique()),
                int(len(daily_review_df)),
                int(len(exceptions_df)),
                int(daily_review_df["Status"].eq("Auto Adjusted").sum()),
                int(daily_review_df["Status"].eq("Pending Update").sum()),
                int(
                    daily_review_df.loc[
                        daily_review_df["Issue"].str.contains(
                            "Overtime", regex=False, na=False
                        ),
                        "Employee",
                    ].nunique()
                ),
                int(
                    daily_review_df["Issue"].str.contains(
                        "Overtime - Review", regex=False, na=False
                    ).sum()
                ),
            ],
        }
    )

    return {
        "daily_review": daily_review_df,
        "exceptions": exceptions_df,
        "issue_summary": issue_summary_df,
        "status_summary": status_summary_df,
        "overview": overview_df,
        "raw_data": raw_copy,
        "clean_main_work": clean_df,
    }


def analyze_timecard_csv(
    source: str | Path | BinaryIO | BytesIO,
    config: RuleConfig = DEFAULT_CONFIG,
) -> dict[str, pd.DataFrame]:
    """Read and analyze a CSV path or uploaded file."""
    raw_df = _coerce_input_source(source)
    return analyze_timecard_dataframe(raw_df, config=config)


# ---------------------------------------------------------------------------
# Excel export
# ---------------------------------------------------------------------------

def build_excel_report(
    results: dict[str, pd.DataFrame],
) -> bytes:
    """Build the four-sheet Excel report and return it as bytes."""

    output = BytesIO()

    with pd.ExcelWriter(
        output,
        engine="openpyxl",
        datetime_format="mm/dd/yyyy hh:mm",
        date_format="mm/dd/yyyy",
    ) as writer:
        results["daily_review"].to_excel(
            writer,
            sheet_name="Daily Review",
            index=False,
        )
        results["exceptions"].to_excel(
            writer,
            sheet_name="Exceptions",
            index=False,
        )

        start_row = 0
        for title, key in [
            ("Overview", "overview"),
            ("Issue Summary", "issue_summary"),
            ("Status Summary", "status_summary"),
        ]:
            pd.DataFrame({title: []}).to_excel(
                writer,
                sheet_name="Summary",
                startrow=start_row,
                index=False,
            )
            start_row += 1
            results[key].to_excel(
                writer,
                sheet_name="Summary",
                startrow=start_row,
                index=False,
            )
            start_row += len(results[key]) + 3

        results["raw_data"].to_excel(
            writer,
            sheet_name="Raw Data",
            index=False,
        )

        # Basic usability formatting.
        for worksheet in writer.book.worksheets:
            worksheet.freeze_panes = "A2"
            worksheet.auto_filter.ref = worksheet.dimensions

            for column_cells in worksheet.columns:
                max_length = 0
                column_letter = column_cells[0].column_letter

                for cell in column_cells:
                    value = "" if cell.value is None else str(cell.value)
                    max_length = max(max_length, len(value))

                worksheet.column_dimensions[column_letter].width = min(
                    max(max_length + 2, 12),
                    45,
                )

        # Make overtime requiring review visible in both report sheets.
        overtime_fill = PatternFill(
            fill_type="solid",
            fgColor="FEE2E2",
        )
        overtime_font = Font(color="B91C1C", bold=True)
        for sheet_name in ("Daily Review", "Exceptions"):
            worksheet = writer.book[sheet_name]
            headers = {
                cell.value: cell.column
                for cell in worksheet[1]
            }
            overtime_column = headers.get("Overtime Hours")
            issue_column = headers.get("Issue")
            if overtime_column is None or issue_column is None:
                continue

            for row_number in range(2, worksheet.max_row + 1):
                cell = worksheet.cell(row=row_number, column=overtime_column)
                issue = worksheet.cell(
                    row=row_number,
                    column=issue_column,
                ).value
                if "Overtime - Review" in str(issue):
                    cell.fill = overtime_fill
                    cell.font = overtime_font

    output.seek(0)
    return output.getvalue()


def export_excel_report(
    results: dict[str, pd.DataFrame],
    output_path: str | Path,
) -> Path:
    """Write the generated workbook to disk and return the saved path."""

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(build_excel_report(results))
    return output_path


# ---------------------------------------------------------------------------
# Command-line execution
# ---------------------------------------------------------------------------

def main() -> None:
    """Run the rule engine from the command line."""

    input_path = Path(
        "input/detail_report_07-06-2026_07-08-2026_total.csv"
    )
    output_path = Path("output/timecard_analysis.xlsx")

    if not input_path.exists():
        raise FileNotFoundError(
            f"Input file not found: {input_path}. "
            "Place a CSV in the input folder or call "
            "analyze_timecard_csv() from app.py."
        )

    results = analyze_timecard_csv(input_path)
    saved_path = export_excel_report(results, output_path)

    print(f"Created report: {saved_path}")
    print("\nOverview:")
    print(results["overview"].to_string(index=False))
    print("\nTop issues:")
    print(results["issue_summary"].head(10).to_string(index=False))


if __name__ == "__main__":
    main()
