# Project Specification

## 1. Project Overview

### Project Name
AI HR Timecard Assistant

### Objective
Build a Python and Streamlit application that helps HR review timecard records, detect exceptions, generate suggested corrections, calculate adjusted work hours and overtime, and answer questions about the processed data through an AI assistant.

### Problem
The current HR workflow requires manual review of exported timecard CSV files, identification of missing or incorrect punches, lunch corrections, overtime checks, and manual record tracking.

The process is repetitive, time-consuming, and prone to human error.

---

## 2. Scope

### In Scope
- Upload and process a timecard CSV
- Preserve the original imported data
- Filter records by `Type = Main Work`
- Standardize missing values
- Group records by employee and date
- Detect missing and extra punch records
- Auto-recover clearly identifiable punch errors
- Validate lunch duration
- Generate suggested four-part daily times
- Calculate adjusted work hours
- Calculate preliminary overtime
- Export Excel reports
- Display processed data in Streamlit
- Allow natural-language questions about the processed dataset

### Out of Scope
- Updating the official timeclock system
- Sending real emails
- Using real employee data in the public repository
- Authentication and user accounts
- Persistent database storage
- OCR correction-form processing in version 1
- Direct payroll calculation

---

## 3. Users

### Primary User
Warehouse HR staff responsible for reviewing hourly employee timecards.

### User Goals
- Identify records requiring correction
- Reduce repetitive manual checking
- See suggested corrected times
- Know which records still need manual updates
- Review overtime after lunch adjustments
- Ask questions about attendance trends

---

## 4. Input Data

### Input File
CSV exported from the timecard system.

### Expected Columns
- `Employee`
- `Payroll Id`
- `Day of Week`
- `Date`
- `In`
- `Out`
- `Hours`
- `Hours (decimal)`
- `Type`
- `Source`

### Data Meaning
Each row represents one work segment containing an `In` and `Out` time.

A normal workday usually contains two rows:

1. Morning work segment
2. Afternoon work segment

Example:

| Employee | Date | In | Out |
|---|---|---|---|
| John Smith | 07/06/2026 | 08:00 | 12:00 |
| John Smith | 07/06/2026 | 12:30 | 17:00 |

### Source
`Source` identifies the physical timeclock used, such as `PHL1` or `PHL2`.

It does not identify a different warehouse.

---

## 5. Data Processing

### 5.1 Preserve Raw Data
The original CSV must never be modified.

All corrections must exist only in processed output fields.

### 5.2 Missing Value Standardization
The following values should be treated as missing:

- Blank
- `NULL`
- `null`
- `N/A`
- `NA`
- `-`

Use pandas missing values such as `pd.NA` or `NaT`.

### 5.3 Main Work Filter
Only records where `Type = Main Work` should be included in attendance calculations.

Other records such as holidays should remain available in the raw-data sheet but should not be included in timecard analysis.


### 5.4 Grouping

Records must be grouped by `Employee + Date`.

Do not group by Source.

# 6. Business Rules

Business rules define how the rule engine validates, corrects, and classifies employee timecard records.

The rule engine should always preserve the original imported data and perform all calculations on a processed copy.

---

## 6.1 Record Count Validation

The system first validates the number of work records for each employee on each day.

Expected record count:

```text
2 records per employee per day
```

### Two Records

Two records represent a standard workday.

However, the system must still verify:

- Missing Clock In
- Missing Clock Out
- Lunch duration
- Incorrect punch sequence

Two records do not automatically mean the record is valid.

---

### One Record

One record indicates an incomplete workday.

Possible causes include:

- Missing morning record
- Missing afternoon record
- Employee forgot to clock in
- Employee forgot to clock out

Issue:

```text
Missing Morning Record
```

Status:

```text
Pending Update
```

The system must not assume whether lunch occurred.

Manual confirmation is required.

---

### Three or More Records

Three or more records indicate abnormal punches.

Possible causes include:

- Duplicate punch
- Wrong IN / OUT
- Missing punch followed by correction
- Extra punch

The system should attempt automatic recovery only when the pattern has high confidence.

Otherwise, the record should remain pending for HR review.

---

## 6.2 Missing Punch Detection

The system detects missing punches after record validation.

Possible issues include:

- Missing Clock In
- Missing Clock Out
- Missing Morning Record
- Lunch Cannot Be Confirmed

If any required punch cannot be recovered automatically, work hours and overtime should not be finalized.

The record remains:

```text
Pending Update
```

## 6.3 Automatic Recovery

Some punch patterns are predictable and can be safely corrected without manual calculation.

The rule engine should only perform automatic recovery when confidence is high.

The original imported records must never be modified.

All recovered values should be stored only in the processed output.

---

### Recover Missing Clock Out

Example:

```text
09:21 - 12:38
13:00 - NULL
17:56 - 17:57
```

Interpretation:

- The second work segment is missing its clock-out time.
- The final short record is likely a correction punch.
- The final clock-out time should be used as the second shift clock-out.

Suggested result:

```text
09:21 | 12:38 | 13:00 | 17:57
```

Conditions:

- The second record has a missing clock-out.
- The third record contains both IN and OUT.
- The duration of the third record is less than or equal to 5 minutes.

Issue:

```text
Auto-Recovered Clock Out
```

Status:

```text
Auto Adjusted
```

---

### Ignore Incorrect Extra Punch

Example:

```text
08:44 - 13:14
13:45 - 17:30
NULL - 13:44
```

Interpretation:

- The employee accidentally clocked OUT immediately before clocking IN again.
- The first two complete work records remain valid.
- The extra punch should be ignored in the suggested calculation.

Suggested result:

```text
08:44 | 13:14 | 13:45 | 17:30
```

Conditions:

- Two complete work records already exist.
- The extra punch occurs within 5 minutes of the second shift start.

Issue:

```text
Ignored Incorrect Extra Punch
```

Status:

```text
Auto Adjusted
```

---

### Safety Rule

Automatic recovery should only be performed when the correction is highly predictable.

If multiple interpretations are possible, the system must not modify the record automatically.

Instead, the record should remain:

```text
Pending Update
```

for HR review.

## 6.4 Lunch Validation

Lunch duration is calculated as:

```text
Second Shift Clock In - First Shift Clock Out
```

The company requires a standard lunch duration of:

```text
30 minutes
```

However, lunch durations between:

```text
25–30 minutes
```

are considered acceptable and require no adjustment.

---

### Accepted Lunch

Condition:

```text
25 ≤ Lunch Duration ≤ 30 minutes
```

Result:

```text
Issue: Normal
Status: Normal
```

No correction is required.

---

### Short Lunch

Condition:

```text
Lunch Duration < 25 minutes
```

The system should automatically adjust the lunch duration to:

```text
30 minutes
```

The original records must remain unchanged.

The adjusted time should only appear in the Suggested Four Times field.

Issue:

```text
Short Lunch
```

Status:

```text
Auto Adjusted
```

---

### Forward Adjustment

Normally, the adjustment should extend the second shift start time.

Example:

```text
Original

12:00 | 12:20

↓

Suggested

12:00 | 12:30
```

---

### Backward Adjustment

If extending lunch forward would cause the adjusted lunch end time to exceed:

```text
2:00 PM
```

the system should instead move the lunch start earlier while preserving the original lunch end time.

Example:

```text
Original

1:55 PM | 2:15 PM
```

Suggested:

```text
1:45 PM | 2:15 PM
```

This prevents employees from appearing to return from lunch after the company's preferred lunch period.

---

### Lunch Cannot Be Confirmed

If lunch cannot be calculated because one or more required punches are missing, the system should not estimate the lunch duration.

Issue:

```text
Lunch Cannot Be Confirmed
```

Status:

```text
Pending Update
```

Manual confirmation is required before calculating work hours or overtime.

---

### Long Lunch

Lunch durations greater than 30 minutes are not treated as exceptions in Version 1.

The system records the actual duration but does not generate an issue.

## 6.5 Work Hours and Overtime

The system calculates work hours only after all automatic recovery and lunch adjustments have been completed.

Work hours should never be calculated directly from the raw imported records.

The calculation must always use the Suggested Four Times.

---

### Adjusted Work Hours

Adjusted work hours are calculated as:

```text
(Shift 1 Clock Out - Shift 1 Clock In)

+

(Shift 2 Clock Out - Shift 2 Clock In)
```

Lunch time is not included in work hours.

---

### Cannot Calculate

If any required punch is still missing after automatic recovery, the system must not calculate work hours or overtime.

Examples include:

- Missing Clock In
- Missing Clock Out
- Missing Morning Record
- Lunch Cannot Be Confirmed

Result:

```text
Adjusted Work Hours = NULL

OT Status = Cannot Calculate
```

Status:

```text
Pending Update
```

---

### Daily Overtime

Regular working hours are:

```text
8 hours per day
```

Overtime is calculated as:

```text
Adjusted Work Hours

-

8 Hours
```

Possible results:

```text
No OT

OT ≤ 30 Minutes

OT > 30 Minutes
```

---

### OT ≤ 30 Minutes

Condition:

```text
Overtime ≤ 30 minutes
```

Result:

```text
OT Status

OT ≤ 30 Minutes - Log Only
```

This record should be logged but normally does not require additional HR follow-up.

---

### OT > 30 Minutes

Condition:

```text
Overtime > 30 minutes
```

Result:

```text
OT Status

OT > 30 Minutes - Review
```

These records should be highlighted for HR review to verify whether the overtime is legitimate or caused by missing or incorrect punches.

---

### Important Rule

The overtime calculation generated by this system is a preliminary result.

The official overtime should only be finalized after:

1. Employee confirmation (if required)
2. Manual update in the official timecard system
3. HR verification

The rule engine should never overwrite the official payroll records.

# 7. Output Specification

The system generates an Excel workbook after processing the uploaded timecard data.

The workbook should contain four worksheets.

---

## 7.1 Daily Review

This worksheet contains one summarized record for each employee per workday.

Columns:

| Column | Description |
|---------|-------------|
| Employee | Employee name |
| Date | Work date |
| Source | Timeclock source (e.g. PHL1, PHL2) |
| Record Count | Number of work records detected |
| Original Raw Records | Original imported punch records |
| Original Four Times | Original four punch times |
| Issue | Validation result |
| Suggested Four Times | Suggested corrected punch sequence |
| Lunch Minutes | Original lunch duration |
| Adjusted Lunch Minutes | Lunch duration after automatic adjustment |
| Adjusted Work Hours | Calculated work hours after adjustment |
| Overtime Minutes | Preliminary overtime |
| OT Status | Overtime classification |
| Auto Adjusted | Indicates whether automatic recovery occurred |
| Notes | Explanation of automatic adjustments |
| Status | HR processing status |

---

## 7.2 Exception Report

This worksheet contains only records requiring HR attention.

Include records with:

- Missing Punch
- Missing Morning Record
- Extra Punch
- Short Lunch
- Pending Update

Normal records should not appear in this worksheet.

---

## 7.3 Summary

Generate a summary table showing the total count of each issue type.

Example:

| Issue | Count |
|--------|------:|
| Short Lunch | 12 |
| Missing Clock Out | 5 |
| Missing Clock In | 3 |
| Missing Morning Record | 2 |
| Extra Punch | 4 |

This worksheet provides a quick overview for HR.

---

## 7.4 Raw Data

Store the original imported CSV without modification.

This worksheet serves as an audit reference.

The original data must never be overwritten by the rule engine.

# 8. Streamlit User Interface

The application provides a web-based interface for HR staff to review timecard records without interacting directly with the Python scripts.

The interface should be simple, intuitive, and optimized for daily operational use.

---

## 8.1 Upload Timecard

The user uploads a timecard CSV exported from the attendance system.

Supported format:

```text
CSV
```

After uploading, the system automatically executes the rule engine.

---

## 8.2 Summary

Display a summary of the processed dataset.

Metrics include:

- Total Employees
- Total Employee-Days Reviewed
- Total Exceptions
- Auto Adjusted Records
- Pending Update Records
- Employees with Overtime

These values provide HR with a quick overview before reviewing detailed records.

---

## 8.3 Daily Review Table

Display the processed Daily Review worksheet inside the application.

Each row represents one employee for one workday.

The table should support sorting and filtering.

---

## 8.4 Filters

Users should be able to filter the processed dataset without rerunning the analysis.

Supported filters:

- Employee
- Date
- Source
- Issue
- Status
- OT Status

Filters should only affect the displayed dataset.

The original processed data should remain unchanged.

---

## 8.5 Download Report

Users can download the generated Excel workbook.

The exported workbook should include:

- Daily Review
- Exception Report
- Summary
- Raw Data

---

## 8.6 User Workflow

Typical workflow:

```text
Upload CSV

↓

Run Rule Engine

↓

Review Summary

↓

Review Exceptions

↓

Filter Records

↓

Download Excel Report

↓

(Optional)

Ask AI Questions
```

# 9. AI Assistant

The AI Assistant is designed to improve HR productivity by providing natural language interaction with the processed attendance data.

The AI does not replace the rule engine.

Instead, it reads the structured output generated by the rule engine and helps HR interpret, summarize, and search the results.

---

## 9.1 Design Principle

The system follows a hybrid architecture.

Responsibilities are divided as follows:

### Rule Engine

Responsible for deterministic business logic.

Examples:

- Missing punch detection
- Record validation
- Lunch calculation
- Automatic recovery
- Work hour calculation
- Overtime calculation

The rule engine always produces the same result given the same input.

---

### AI Assistant

Responsible for language understanding and decision support.

Examples:

- Summarizing attendance issues
- Answering HR questions
- Finding employee records
- Explaining detected issues
- Generating email drafts
- Producing weekly summaries

The AI never recalculates attendance rules.

---

## 9.2 Data Source

The AI Assistant only reads the processed dataset generated by the Python Rule Engine.

It should not read the raw CSV directly.

This ensures all answers are based on validated and standardized data.

---

## 9.3 Supported Questions

Example questions include:

### Exception Summary

- How many records need manual updates?
- How many records were automatically adjusted?
- What is the most common attendance issue?

---

### Employee Search

- Which employee has the most exceptions?
- Show all records for John Smith.
- Which employees had missing clock out punches?

---

### Overtime

- Who worked overtime today?
- Which employees exceeded 30 minutes of overtime?
- Show all employees with overtime this week.

---

### Lunch

- Which employees had short lunches?
- Who started lunch after 2:00 PM?
- Which lunch records were automatically adjusted?

---

### Daily Summary

- Summarize today's attendance review.
- Summarize this week's attendance issues.

---

## 9.4 AI Limitations

The AI Assistant must not:

- Modify attendance records
- Update payroll data
- Calculate work hours
- Calculate overtime
- Guess missing punches
- Invent employee information

If the required information is unavailable, the AI should clearly state that additional information is needed.

---

## 9.5 Future Capabilities

Future versions may support:

- OCR of signed correction forms
- Automatic email draft generation
- Weekly HR reports
- KPI dashboard summaries
- Attendance trend analysis
- Repeated attendance issue detection

These features are outside the scope of Version 1.


# 10. Future Roadmap

The following features are planned for future versions of the project.

These items are intentionally excluded from Version 1 in order to prioritize a stable and reliable rule engine.

---

## Version 1 (Current)

Core attendance review workflow.

Features:

- CSV import
- Rule-based attendance validation
- Automatic recovery of known punch patterns
- Lunch validation
- Adjusted work hour calculation
- Preliminary overtime calculation
- Excel report generation
- Streamlit interface
- AI-powered attendance Q&A

---

## Version 2

Employee correction workflow.

Planned features:

- Upload signed correction forms
- OCR-based form recognition
- Employee and date extraction
- Suggested time extraction
- Preview before updating
- One-click status update
- Audit history

The AI should never update attendance records automatically without HR confirmation.

---

## Version 3

Communication automation.

Planned features:

- Generate employee confirmation emails
- Generate weekly attendance summaries
- Generate manager reports
- Export attendance statistics
- Batch email support

The AI should generate drafts only.

HR remains responsible for reviewing and sending all communications.

---

## Version 4

Analytics and decision support.

Planned features:

- Attendance KPI dashboard
- Weekly attendance trends
- Repeated attendance issue detection
- Employee attendance history
- Department-level analytics
- AI-generated attendance insights

These features are intended to support operational decision making rather than payroll processing.

---

## Long-Term Vision

Transform the project from a timecard review tool into an AI-powered HR operations assistant.

Future capabilities may include:

- Workflow automation
- HR document processing
- Attendance analytics
- Employee communication assistance
- Internal knowledge search
- AI decision support for HR operations