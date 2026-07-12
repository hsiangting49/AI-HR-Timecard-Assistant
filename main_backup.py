from pathlib import Path

import pandas as pd


# ============================================================
# Project settings
# ============================================================

INPUT_FILE = "input/detail_report_07-06-2026_07-08-2026_total.csv"
OUTPUT_FILE = "output/timecard_mvp.xlsx"

LUNCH_MINIMUM_ACCEPTED = 25
LUNCH_REQUIRED_MINUTES = 30
AUTO_RECOVERY_WINDOW_MINUTES = 5
REGULAR_DAILY_HOURS = 8


# ============================================================
# Helper functions
# ============================================================

def format_time(value) -> str:
    """Convert a datetime value to HH:MM for the output report."""
    if pd.isna(value):
        return ""

    return value.strftime("%H:%M")


def format_record(in_time, out_time) -> str:
    """Display one original In–Out record."""
    return f"{format_time(in_time)}-{format_time(out_time)}"


def unique_join(items: list[str]) -> str:
    """Join text values without repeating the same item."""
    clean_items = [
        item for item in items
        if item and item.strip()
    ]

    return "; ".join(dict.fromkeys(clean_items))


# ============================================================
# Step 1: Read original CSV
# ============================================================

raw_df = pd.read_csv(
    INPUT_FILE,
    keep_default_na=True,
)

raw_df.columns = raw_df.columns.str.strip()


# ============================================================
# Step 2: Create a separate working copy
# raw_df remains unchanged
# ============================================================

clean_df = raw_df.copy()


# ============================================================
# Step 3: Standardize text and missing values
# ============================================================

text_columns = [
    "Employee",
    "Day of Week",
    "Date",
    "In",
    "Out",
    "Type",
    "Source",
]

for column in text_columns:
    clean_df[column] = (
        clean_df[column]
        .astype("string")
        .str.strip()
    )

missing_value_markers = [
    "",
    " ",
    "NULL",
    "null",
    "N/A",
    "n/a",
    "NA",
    "-",
]

clean_df[text_columns] = clean_df[text_columns].replace(
    missing_value_markers,
    pd.NA,
)


# ============================================================
# Step 4: Keep Main Work only
# ============================================================

clean_df = clean_df[
    clean_df["Type"] == "Main Work"
].copy()


# ============================================================
# Step 5: Convert Date, In and Out into datetime values
# ============================================================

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


# ============================================================
# Step 6: Sort records
# ============================================================

clean_df = clean_df.sort_values(
    by=[
        "Employee",
        "Date",
        "in_datetime",
        "out_datetime",
    ],
    na_position="last",
).copy()


# ============================================================
# Step 7: Analyze one employee on one date
# ============================================================

def analyze_day(group: pd.DataFrame) -> pd.Series:
    """
    Analyze all timecard rows belonging to one employee/date group.

    group.name contains:
        (Employee, Date)

    This works with include_groups=False and avoids the Employee KeyError.
    """

    employee, work_date = group.name

    group = group.copy().sort_values(
        by=["in_datetime", "out_datetime"],
        na_position="last",
    )

    record_count = len(group)

    issues: list[str] = []
    notes: list[str] = []

    original_record_text = " | ".join(
        format_record(
            row["in_datetime"],
            row["out_datetime"],
        )
        for _, row in group.iterrows()
    )

    # Keep a separate adjusted version.
    adjusted_df = group[
        ["in_datetime", "out_datetime"]
    ].copy().reset_index(drop=True)

    auto_adjusted = False

    # --------------------------------------------------------
    # Basic objective findings
    # --------------------------------------------------------

    missing_in_count = int(
        adjusted_df["in_datetime"].isna().sum()
    )

    missing_out_count = int(
        adjusted_df["out_datetime"].isna().sum()
    )

    if missing_in_count > 0:
        issues.append("Missing Clock In")

    if missing_out_count > 0:
        issues.append("Missing Clock Out")

    if record_count == 1:
        only_in = adjusted_df.iloc[0]["in_datetime"]

        if (
            pd.notna(only_in)
            and only_in.hour >= 12
        ):
            issues.append("Missing Morning Record")
        else:
            issues.append("Single Record - Manual Review")

    if record_count > 2:
        issues.append("Extra Record")

    # --------------------------------------------------------
    # Pattern A:
    # Second shift has no OUT.
    # Third record is a short correction punch within 5 minutes.
    #
    # Example:
    # 09:21-12:38
    # 13:00-blank
    # 17:56-17:57
    #
    # Adjusted:
    # 09:21-12:38
    # 13:00-17:57
    # --------------------------------------------------------

    if record_count >= 3:
        second_row = adjusted_df.iloc[1]
        third_row = adjusted_df.iloc[2]

        third_duration = pd.NaT

        if (
            pd.notna(third_row["in_datetime"])
            and pd.notna(third_row["out_datetime"])
        ):
            third_duration = (
                third_row["out_datetime"]
                - third_row["in_datetime"]
            )

        is_short_final_punch = (
            pd.notna(third_duration)
            and pd.Timedelta(0) <= third_duration
            <= pd.Timedelta(
                minutes=AUTO_RECOVERY_WINDOW_MINUTES
            )
        )

        if (
            pd.isna(second_row["out_datetime"])
            and is_short_final_punch
        ):
            adjusted_df.loc[
                1,
                "out_datetime",
            ] = third_row["out_datetime"]

            adjusted_df = adjusted_df.iloc[:2].copy()

            auto_adjusted = True

            notes.append(
                "Recovered the second shift clock-out "
                f"using {format_time(third_row['out_datetime'])}; "
                "ignored the final short correction record."
            )

            issues = [
                issue for issue in issues
                if issue not in {
                    "Missing Clock Out",
                    "Extra Record",
                }
            ]

            issues.append("Auto-Recovered Clock Out")

    # --------------------------------------------------------
    # Pattern B:
    # Third record has only OUT, and it is within 5 minutes
    # before the second shift IN.
    #
    # Example:
    # 08:44-13:14
    # 13:45-17:30
    # blank-13:44
    #
    # The extra 13:44 OUT was likely an incorrect punch.
    # Keep the first two complete shifts.
    # --------------------------------------------------------

    if len(adjusted_df) >= 3:
        second_row = adjusted_df.iloc[1]
        third_row = adjusted_df.iloc[2]

        if (
            pd.isna(third_row["in_datetime"])
            and pd.notna(third_row["out_datetime"])
            and pd.notna(second_row["in_datetime"])
        ):
            time_difference = abs(
                second_row["in_datetime"]
                - third_row["out_datetime"]
            )

            if time_difference <= pd.Timedelta(
                minutes=AUTO_RECOVERY_WINDOW_MINUTES
            ):
                adjusted_df = adjusted_df.iloc[:2].copy()

                auto_adjusted = True

                notes.append(
                    "Ignored an extra OUT punch at "
                    f"{format_time(third_row['out_datetime'])}; "
                    "it occurred within five minutes of the "
                    "second shift clock-in."
                )

                issues = [
                    issue for issue in issues
                    if issue not in {
                        "Missing Clock In",
                        "Extra Record",
                    }
                ]

                issues.append("Ignored Incorrect Extra Punch")

    # --------------------------------------------------------
    # After safe recovery, retain the first two records
    # for daily/lunch calculations.
    # --------------------------------------------------------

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

    # Suggested values start from the adjusted punch version.
    suggested_shift1_in = shift1_in
    suggested_shift1_out = shift1_out
    suggested_shift2_in = shift2_in
    suggested_shift2_out = shift2_out

    # --------------------------------------------------------
    # Lunch validation
    # --------------------------------------------------------

    lunch_duration_minutes = pd.NA
    adjusted_lunch_minutes = pd.NA

    can_calculate_lunch = (
        pd.notna(shift1_out)
        and pd.notna(shift2_in)
    )

    if can_calculate_lunch:
        lunch_duration_minutes = round(
            (
                shift2_in - shift1_out
            ).total_seconds() / 60,
            2,
        )

        adjusted_lunch_minutes = lunch_duration_minutes

        if lunch_duration_minutes < 0:
            issues.append("Invalid Punch Sequence")

        elif lunch_duration_minutes < LUNCH_MINIMUM_ACCEPTED:
            issues.append("Short Lunch")

            forward_lunch_in = (
                shift1_out
                + pd.Timedelta(
                    minutes=LUNCH_REQUIRED_MINUTES
                )
            )

            two_pm = (
                shift1_out.normalize()
                + pd.Timedelta(hours=14)
            )

            # If extending lunch forward stays at or before 2 PM,
            # keep lunch-out and move lunch-in later.
            if forward_lunch_in <= two_pm:
                suggested_shift2_in = forward_lunch_in

                notes.append(
                    "Short lunch adjusted forward to "
                    f"{format_time(suggested_shift2_in)} "
                    "for the calculation version."
                )

            # If extending forward would go past 2 PM,
            # keep lunch-in and move lunch-out earlier.
            else:
                suggested_shift1_out = (
                    shift2_in
                    - pd.Timedelta(
                        minutes=LUNCH_REQUIRED_MINUTES
                    )
                )

                notes.append(
                    "Short lunch adjusted backward to "
                    f"{format_time(suggested_shift1_out)} "
                    "for the calculation version."
                )

            adjusted_lunch_minutes = (
                LUNCH_REQUIRED_MINUTES
            )

    else:
        # Avoid adding this label when the day is already clearly
        # missing a morning record.
        if "Missing Morning Record" not in issues:
            issues.append("Lunch Cannot Be Confirmed")

    # --------------------------------------------------------
    # Calculate adjusted work hours
    # only when all four required times exist.
    # --------------------------------------------------------

    adjusted_work_hours = pd.NA
    overtime_minutes = pd.NA
    overtime_status = "Cannot Calculate"

    complete_adjusted_day = all(
        pd.notna(value)
        for value in [
            suggested_shift1_in,
            suggested_shift1_out,
            suggested_shift2_in,
            suggested_shift2_out,
        ]
    )

    if complete_adjusted_day:
        shift1_hours = (
            suggested_shift1_out
            - suggested_shift1_in
        ).total_seconds() / 3600

        shift2_hours = (
            suggested_shift2_out
            - suggested_shift2_in
        ).total_seconds() / 3600

        if shift1_hours >= 0 and shift2_hours >= 0:
            adjusted_work_hours = round(
                shift1_hours + shift2_hours,
                2,
            )

            overtime_minutes = max(
                0,
                round(
                    (
                        adjusted_work_hours
                        - REGULAR_DAILY_HOURS
                    )
                    * 60
                ),
            )

            if overtime_minutes == 0:
                overtime_status = "No OT"

            elif overtime_minutes <= 30:
                overtime_status = "OT ≤ 30 Min - Log Only"

            else:
                overtime_status = "OT > 30 Min - Review"

                issues.append(
                    "Overtime Over 30 Minutes"
                )

    # --------------------------------------------------------
    # Build output text
    # --------------------------------------------------------

    original_four_times = " | ".join([
        format_time(shift1_in),
        format_time(shift1_out),
        format_time(shift2_in),
        format_time(shift2_out),
    ])

    suggested_four_times = " | ".join([
        format_time(suggested_shift1_in),
        format_time(suggested_shift1_out),
        format_time(suggested_shift2_in),
        format_time(suggested_shift2_out),
    ])

    issue_text = unique_join(issues)

    if not issue_text:
        issue_text = "Normal"

    # Status is only HR's own record of whether the official
    # timecard system has already been manually updated.
    status = (
        "No Action"
        if issue_text == "Normal"
        else "Unmodified"
    )

    return pd.Series({
        "Employee": employee,
        "Date": work_date,
        "Record Count": record_count,
        "Original Raw Records": original_record_text,
        "Original Four Times": original_four_times,
        "Issue": issue_text,
        "Suggested Four Times": suggested_four_times,
        "Lunch Minutes": lunch_duration_minutes,
        "Adjusted Lunch Minutes": adjusted_lunch_minutes,
        "Adjusted Work Hours": adjusted_work_hours,
        "Overtime Minutes": overtime_minutes,
        "OT Status": overtime_status,
        "Auto Adjusted": "Yes" if auto_adjusted else "No",
        "Notes": unique_join(notes),
        "Status": status,
    })


# ============================================================
# Step 8: Run daily analysis
# ============================================================

daily_review_df = (
    clean_df
    .groupby(
        ["Employee", "Date"],
        dropna=False,
        group_keys=False,
    )
    .apply(
        analyze_day,
        include_groups=False,
    )
    .reset_index(drop=True)
)


# ============================================================
# Step 9: Create exception table
# ============================================================

exception_df = daily_review_df[
    daily_review_df["Issue"] != "Normal"
].copy()


# ============================================================
# Step 10: Create summary
# ============================================================

if exception_df.empty:
    summary_df = pd.DataFrame(
        columns=["Issue Type", "Count"]
    )

else:
    summary_df = (
        exception_df["Issue"]
        .str.get_dummies(sep="; ")
        .sum()
        .sort_values(ascending=False)
        .reset_index()
    )

    summary_df.columns = [
        "Issue Type",
        "Count",
    ]


# ============================================================
# Step 11: Export Excel workbook
# ============================================================

Path("output").mkdir(exist_ok=True)

with pd.ExcelWriter(
    OUTPUT_FILE,
    engine="openpyxl",
    datetime_format="mm/dd/yyyy hh:mm",
    date_format="mm/dd/yyyy",
) as writer:

    daily_review_df.to_excel(
        writer,
        sheet_name="Daily Review",
        index=False,
    )

    exception_df.to_excel(
        writer,
        sheet_name="Exceptions",
        index=False,
    )

    summary_df.to_excel(
        writer,
        sheet_name="Summary",
        index=False,
    )

    clean_df.to_excel(
        writer,
        sheet_name="Raw Main Work",
        index=False,
    )


# ============================================================
# Step 12: Terminal result
# ============================================================

print(f"\nCreated: {OUTPUT_FILE}")

print(
    f"Daily records reviewed: "
    f"{len(daily_review_df)}"
)

print(
    f"Exception records: "
    f"{len(exception_df)}"
)

print("\nIssue summary:")
print(summary_df.to_string(index=False))

print("\nFirst exception records:")
print(
    exception_df[
        [
            "Employee",
            "Date",
            "Issue",
            "Suggested Four Times",
            "Adjusted Work Hours",
            "OT Status",
            "Status",
        ]
    ]
    .head(20)
    .to_string(index=False)
)