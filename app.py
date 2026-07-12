import json
import os
from html import escape
from io import BytesIO

# PyArrow's default mimalloc allocator can crash on some macOS/Python
# combinations while Streamlit serializes DataFrames. Use the system
# allocator before pandas or Streamlit imports PyArrow.
os.environ.setdefault("ARROW_DEFAULT_MEMORY_POOL", "system")

import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from openai import OpenAI

from rule_engine import (
    analyze_timecard_csv,
    build_excel_report,
)


load_dotenv()


@st.cache_data(show_spinner=False)
def analyze_uploaded_csv(file_bytes):
    """Analyze each uploaded file once and reuse it across UI reruns."""
    return analyze_timecard_csv(BytesIO(file_bytes))


st.set_page_config(
    page_title="AI HR Timecard Assistant",
    page_icon="🤖",
    layout="wide",
)

st.markdown(
    """
    <style>
    .block-container {
        padding-top: 1.4rem;
        padding-right: 460px;
        padding-bottom: 2rem;
    }
    div[data-testid="stVerticalBlockBorderWrapper"] {
        border-radius: 14px;
    }
    .st-key-upload_card,
    .st-key-summary_card {
        min-height: 210px;
    }
    .st-key-upload_card [data-testid="stFileUploaderDropzone"] {
        flex-direction: row;
        align-items: center;
        flex-wrap: nowrap;
        min-height: 0;
        padding: 0.75rem 1rem;
    }
    .st-key-upload_card [data-testid="stFileUploaderDropzoneInstructions"] {
        flex: 1;
        min-width: 0;
    }
    .st-key-upload_card
    [data-testid="stFileUploaderDropzone"]:has(button[aria-label="Add files"])
    > div {
        display: flex;
        flex-direction: row;
        align-items: center;
        gap: 0.5rem;
        width: 100%;
    }
    .st-key-upload_card
    [data-testid="stFileUploaderDropzone"]:has(button[aria-label="Add files"])
    ul {
        display: flex;
        flex: 1;
        flex-direction: row;
        align-items: center;
        margin: 0;
        overflow: hidden;
    }
    .st-key-upload_card button[aria-label="Add files"] {
        flex: 0 0 auto;
        margin: 0;
    }
    .st-key-ai_panel {
        position: fixed;
        top: 1rem;
        right: 1rem;
        width: min(420px, calc(100vw - 2rem));
        height: calc(100vh - 2rem);
        z-index: 999999;
        overflow-y: auto;
        padding: 1.1rem;
        background: white;
        border: 1px solid rgba(49, 51, 63, 0.16);
        border-radius: 18px;
        box-shadow: 0 18px 60px rgba(15, 23, 42, 0.22);
    }
    .empty-table-space {
        min-height: 520px;
        background: white;
    }
    .timecard-table-wrap {
        max-height: 520px;
        overflow: auto;
        border: 1px solid #e5e7eb;
        border-radius: 12px;
    }
    .timecard-table {
        width: max-content;
        min-width: 100%;
        border-collapse: separate;
        border-spacing: 0;
        font-size: 0.88rem;
    }
    .timecard-table th {
        position: sticky;
        top: 0;
        z-index: 1;
        padding: 0.7rem 0.75rem;
        text-align: left;
        white-space: nowrap;
        background: #f8fafc;
        border-bottom: 1px solid #dbe2ea;
    }
    .timecard-table td {
        max-width: 320px;
        padding: 0.65rem 0.75rem;
        vertical-align: top;
        white-space: nowrap;
        border-bottom: 1px solid #edf0f4;
    }
    .timecard-table tr:last-child td {border-bottom: 0;}
    .issue-tags {
        display: flex;
        flex-wrap: wrap;
        gap: 0.35rem;
        max-width: 360px;
        white-space: normal;
    }
    .issue-tag {
        display: inline-block;
        padding: 0.2rem 0.55rem;
        border: 1px solid transparent;
        border-radius: 999px;
        font-size: 0.78rem;
        font-weight: 600;
        line-height: 1.35;
    }
    .issue-lunch {background: #fef3c7; border-color: #fde68a; color: #92400e;}
    .issue-overtime {background: #dbeafe; border-color: #bfdbfe; color: #1e40af;}
    .issue-punch {background: #ede9fe; border-color: #ddd6fe; color: #5b21b6;}
    .issue-normal {background: #dcfce7; border-color: #bbf7d0; color: #166534;}
    .issue-other {background: #f3f4f6; border-color: #e5e7eb; color: #374151;}
    .overtime-review-cell {background: #fee2e2; color: #b91c1c; font-weight: 700;}
    .st-key-filter_panel,
    .st-key-table_panel {
        min-height: 650px;
    }
    @media (max-width: 900px) {
        .block-container {padding-right: 1rem;}
        .st-key-ai_panel {
            position: relative;
            top: auto;
            right: auto;
            width: 100%;
            height: auto;
            margin-top: 1rem;
        }
    }
    </style>
    """,
    unsafe_allow_html=True,
)


DAILY_COLUMNS = [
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

EMPTY_FILTERS = {
    "employees": [],
    "sources": [],
    "statuses": [],
    "issues": [],
}

if "ai_messages" not in st.session_state:
    st.session_state.ai_messages = []
if "applied_filters" not in st.session_state:
    st.session_state.applied_filters = EMPTY_FILTERS.copy()


def clear_filters():
    st.session_state.applied_filters = EMPTY_FILTERS.copy()
    for widget_key in (
        "filter_employees",
        "filter_sources",
        "filter_statuses",
        "filter_issues",
    ):
        st.session_state[widget_key] = []


def issue_tag_class(issue: str) -> str:
    """Return the visual category for one issue label."""
    if issue == "Normal":
        return "issue-normal"
    if "Lunch" in issue:
        return "issue-lunch"
    if "Overtime" in issue:
        return "issue-overtime"
    if any(
        keyword in issue
        for keyword in (
            "Punch", "Clock", "Missing", "Incomplete", "Invalid",
            "Extra", "Auto-Recovered", "Manual Review",
        )
    ):
        return "issue-punch"
    return "issue-other"


def format_table_value(value: object) -> str:
    """Format and escape one value for the custom results table."""
    if pd.isna(value):
        return ""
    if isinstance(value, pd.Timestamp):
        return escape(value.strftime("%Y-%m-%d"))
    return escape(str(value))


def render_timecard_table(dataframe: pd.DataFrame) -> None:
    """Render timecard rows with independently colored Issue tags."""
    header_html = "".join(
        f"<th>{escape(str(column))}</th>"
        for column in dataframe.columns
    )
    row_html: list[str] = []

    for _, row in dataframe.iterrows():
        cells: list[str] = []
        for column in dataframe.columns:
            value = row[column]
            if column == "Issue":
                issues = [
                    issue.strip()
                    for issue in str(value).split(";")
                    if issue.strip()
                ] or ["Normal"]
                tags = "".join(
                    '<span class="issue-tag '
                    f'{issue_tag_class(issue)}">{escape(issue)}</span>'
                    for issue in issues
                )
                cells.append(f'<td><div class="issue-tags">{tags}</div></td>')
                continue

            cell_class = ""
            if (
                column == "Overtime Hours"
                and "Overtime - Review" in str(row.get("Issue", ""))
            ):
                cell_class = ' class="overtime-review-cell"'
            cells.append(f"<td{cell_class}>{format_table_value(value)}</td>")

        row_html.append(f"<tr>{''.join(cells)}</tr>")

    st.markdown(
        '<div class="timecard-table-wrap">'
        '<table class="timecard-table">'
        f"<thead><tr>{header_html}</tr></thead>"
        f"<tbody>{''.join(row_html)}</tbody>"
        "</table></div>",
        unsafe_allow_html=True,
    )


st.title("🤖 AI HR Timecard Assistant")


results = None
analysis_error = None
metrics = {}
daily_review_df = pd.DataFrame(columns=DAILY_COLUMNS)

main_area = st.container()


with main_area:
    top_left, top_right = st.columns([1.15, 2], gap="large")

    with top_left:
        with st.container(border=True, key="upload_card"):
            st.subheader("Timecard Review")
            st.caption(
                "Upload a CSV to review attendance, exceptions, "
                "and overtime."
            )
            uploaded_file = st.file_uploader(
                "Upload Timecard CSV",
                type=["csv"],
                label_visibility="collapsed",
            )

    if uploaded_file is not None:
        try:
            with st.spinner("Analyzing timecard data..."):
                results = analyze_uploaded_csv(uploaded_file.getvalue())
            daily_review_df = results["daily_review"]
            overview_df = results["overview"]
            metrics = dict(zip(overview_df["Metric"], overview_df["Value"]))
        except Exception as error:
            analysis_error = error

    with top_right:
        with st.container(border=True, key="summary_card"):
            st.subheader("Summary")
            metric_cols = st.columns(4)
            metric_cols[0].metric(
                "Employees",
                metrics.get("Unique Employees", 0),
            )
            metric_cols[1].metric(
                "Merged Records",
                metrics.get("Employee-Days Reviewed", 0),
            )
            metric_cols[2].metric(
                "Exceptions",
                metrics.get("Exception Records", 0),
            )
            metric_cols[3].metric(
                "Pending Updates",
                metrics.get("Pending Update Records", 0),
            )

    if analysis_error is not None:
        st.error("The uploaded file could not be processed.")
        st.exception(analysis_error)
    elif results is not None:
        st.success(f"Analysis completed: {uploaded_file.name}")

    has_data = results is not None
    source_options = []
    employee_options = []
    status_options = []
    issue_options = []

    if has_data:
        source_options = sorted(
            results["clean_main_work"]["Source"]
            .dropna().astype(str).unique().tolist()
        )
        employee_options = sorted(
            daily_review_df["Employee"].dropna().astype(str).unique().tolist()
        )
        status_options = sorted(
            daily_review_df["Status"].dropna().astype(str).unique().tolist()
        )
        issue_options = sorted({
            issue.strip()
            for issue_text in daily_review_df["Issue"].dropna()
            for issue in str(issue_text).split(";")
            if issue.strip() and issue.strip() != "Normal"
        })

    with st.container(border=True):
        section_header, export_col = st.columns([5, 1.15])
        section_header.subheader("Timecard Results")

        if has_data:
            excel_bytes = build_excel_report(results)
            export_col.download_button(
                "Export Excel",
                data=excel_bytes,
                file_name="timecard_analysis.xlsx",
                mime=(
                    "application/vnd.openxmlformats-officedocument."
                    "spreadsheetml.sheet"
                ),
                use_container_width=True,
            )
        else:
            export_col.button(
                "Export Excel",
                disabled=True,
                use_container_width=True,
            )

        filter_area, table_area = st.columns([1, 3.6], gap="large")

        with filter_area:
            with st.container(key="filter_panel"):
                st.markdown("#### Filters")
                with st.form("filter_form"):
                    selected_employees = st.multiselect(
                        "Employee",
                        employee_options,
                        disabled=not has_data,
                        key="filter_employees",
                    )
                    selected_sources = st.multiselect(
                        "Clock Source",
                        source_options,
                        disabled=not has_data,
                        key="filter_sources",
                    )
                    selected_statuses = st.multiselect(
                        "Status",
                        status_options,
                        disabled=not has_data,
                        key="filter_statuses",
                    )
                    selected_issues = st.multiselect(
                        "Issue",
                        issue_options,
                        disabled=not has_data,
                        key="filter_issues",
                    )
                    apply_filters = st.form_submit_button(
                        "Apply Filters",
                        type="primary",
                        disabled=not has_data,
                        use_container_width=True,
                    )
                    st.form_submit_button(
                        "Clear Filters",
                        disabled=not has_data,
                        use_container_width=True,
                        on_click=clear_filters,
                    )

        if apply_filters:
            st.session_state.applied_filters = {
                "employees": selected_employees,
                "sources": selected_sources,
                "statuses": selected_statuses,
                "issues": selected_issues,
            }

        applied = st.session_state.applied_filters if has_data else EMPTY_FILTERS
        filtered_daily_df = daily_review_df.copy()

        if applied["employees"]:
            filtered_daily_df = filtered_daily_df[
                filtered_daily_df["Employee"].isin(applied["employees"])
            ]
        if applied["sources"]:
            source_pattern = "|".join(map(str, applied["sources"]))
            filtered_daily_df = filtered_daily_df[
                filtered_daily_df["Source"].astype(str).str.contains(
                    source_pattern, regex=True, na=False
                )
            ]
        if applied["statuses"]:
            filtered_daily_df = filtered_daily_df[
                filtered_daily_df["Status"].isin(applied["statuses"])
            ]
        if applied["issues"]:
            issue_pattern = "|".join(map(str, applied["issues"]))
            filtered_daily_df = filtered_daily_df[
                filtered_daily_df["Issue"].astype(str).str.contains(
                    issue_pattern, regex=True, na=False
                )
            ]
        if has_data:
            filtered_exception_df = filtered_daily_df[
                filtered_daily_df["Issue"] != "Normal"
            ].copy()
        else:
            filtered_exception_df = daily_review_df.copy()

        if filtered_exception_df.empty:
            filtered_issue_summary_df = pd.DataFrame(
                columns=["Issue Type", "Count"]
            )
        else:
            filtered_issue_summary_df = (
                filtered_exception_df["Issue"]
                .str.get_dummies(sep="; ")
                .sum().sort_values(ascending=False).reset_index()
            )
            filtered_issue_summary_df.columns = ["Issue Type", "Count"]

        filtered_status_summary_df = (
            filtered_daily_df["Status"].value_counts()
            .rename_axis("Status").reset_index(name="Count")
        )
        with table_area:
            with st.container(key="table_panel"):
                if not has_data:
                    st.info("Upload a CSV file to view timecard results.")

                daily_tab, exception_tab, summary_tab = st.tabs(
                    ["Daily Review", "Exceptions", "Summary"]
                )

                with daily_tab:
                    st.caption(f"{len(filtered_daily_df)} merged records displayed.")
                    if has_data:
                        render_timecard_table(filtered_daily_df)
                    else:
                        st.markdown(
                            '<div class="empty-table-space"></div>',
                            unsafe_allow_html=True,
                        )

                with exception_tab:
                    st.caption(
                        f"{len(filtered_exception_df)} records require attention "
                        "or overtime review."
                    )
                    if has_data:
                        render_timecard_table(filtered_exception_df)
                    else:
                        st.markdown(
                            '<div class="empty-table-space"></div>',
                            unsafe_allow_html=True,
                        )

                with summary_tab:
                    summary_col1, summary_col2 = st.columns(2)
                    with summary_col1:
                        st.markdown("#### Issue Summary")
                        st.dataframe(
                            filtered_issue_summary_df,
                            width="stretch",
                            hide_index=True,
                        )
                    with summary_col2:
                        st.markdown("#### Status Summary")
                        st.dataframe(
                            filtered_status_summary_df,
                            width="stretch",
                            hide_index=True,
                        )


with st.container(key="ai_panel"):
            st.subheader("AI Assistant")

            st.caption(
                "Answers use the currently filtered results. "
                "The AI does not recalculate attendance rules."
            )

            if not has_data:
                st.info("Upload a CSV file before asking about the results.")

            for message in st.session_state.ai_messages:
                with st.chat_message(message["role"]):
                    st.write(message["content"])

            with st.form("ai_chat_form", clear_on_submit=True):
                user_question = st.text_area(
                    "Message",
                    placeholder="Ask about the filtered results...",
                    height=90,
                    disabled=not has_data,
                    label_visibility="collapsed",
                )
                ask_button = st.form_submit_button(
                    "Send",
                    type="primary",
                    disabled=not has_data,
                    use_container_width=True,
                )

            if ask_button and user_question.strip():
                st.session_state.ai_messages.append({
                    "role": "user",
                    "content": user_question.strip(),
                })

                if not os.getenv("OPENAI_API_KEY"):
                    answer = "OPENAI_API_KEY was not found in the .env file."
                elif filtered_daily_df.empty:
                    answer = "No records are available under the current filters."
                else:
                    try:
                        with st.spinner("Reviewing filtered records..."):
                            client = OpenAI()
                            ai_columns = [
                                "Employee", "Date", "Source", "Issue",
                                "Suggested Four Times", "Adjusted Work Hours",
                                "Overtime Hours",
                                "Status", "Notes",
                            ]
                            ai_df = filtered_daily_df[ai_columns].copy()
                            ai_df["Date"] = pd.to_datetime(
                                ai_df["Date"], errors="coerce"
                            ).dt.strftime("%Y-%m-%d")
                            records_json = json.dumps(
                                ai_df.fillna("").to_dict(orient="records"),
                                ensure_ascii=False,
                            )
                            response = client.responses.create(
                                model="gpt-5.6",
                                reasoning={"effort": "low"},
                                instructions=(
                                    "You are an HR timecard analysis assistant. "
                                    "Answer only from the processed timecard data "
                                    "provided by the Python Rule Engine. Do not "
                                    "invent facts or recalculate attendance or "
                                    "payroll rules. Be concise and operationally "
                                    "useful. If data is insufficient, say so."
                                ),
                                input=(
                                    f"User question:\n{user_question}\n\n"
                                    f"Filtered timecard data:\n{records_json}"
                                ),
                            )
                            answer = response.output_text
                    except Exception as error:
                        if getattr(error, "status_code", None) == 429:
                            answer = (
                                "The API account has no available quota. "
                                "Please check the API project billing settings."
                            )
                        elif getattr(error, "status_code", None) == 401:
                            answer = "The API key could not be authenticated."
                        else:
                            answer = "The AI request could not be completed."

                st.session_state.ai_messages.append({
                    "role": "assistant",
                    "content": answer,
                })
                with st.chat_message("user"):
                    st.write(user_question.strip())
                with st.chat_message("assistant"):
                    st.write(answer)
