"""The setup record lists the old UI's admin screens keep, by the module each belongs to.

Several of these modules may not import `reference`, so the host describes their lists
here and adds them to the registry once per process. Each list is plain stored values a
person sets up (no behaviour of its own); a list that grows behaviour moves into its
module's own tables.
"""

from __future__ import annotations

from functools import cache
from typing import Any

from connect.modules.reference.application.records import RecordRegistry
from connect.modules.reference.domain.records import FieldDef, FieldKind, RecordListDef


def _f(name: str, label: str, kind: FieldKind = "text", **extra: Any) -> FieldDef:
    return FieldDef(name, label, kind, **extra)


SMARTEN_USER_TYPES = ("Viewer", "Designer", "Administrator")
SMARTEN_ROLES = ("Report Viewer", "Report Designer", "Dataset Designer", "Administrator")
OBJECT_TYPES = ("Report", "Dashboard", "Dataset", "Folder")
OPERATIONS = ("Equals", "Not Equals", "In", "Not In", "Greater Than", "Less Than", "Contains")
POWER_BI_KINDS = ("Report", "Dashboard", "Paginated Report")
POWER_BI_ROLES = ("Viewer", "Contributor", "Member", "Admin")
CLAIM_TYPES = ("Primary", "Secondary", "Tertiary", "Patient")
GENDERS = ("Male", "Female", "Other", "Unknown")
TIME_ZONES = (
    "America/New_York",
    "America/Chicago",
    "America/Denver",
    "America/Phoenix",
    "America/Los_Angeles",
    "America/Anchorage",
    "Pacific/Honolulu",
    "America/Puerto_Rico",
    "UTC",
)

RECORD_LISTS: tuple[RecordListDef, ...] = (
    # ---- intake: New Fax and AI Config ----
    RecordListDef(
        "intake",
        "fax_shifts",
        "Fax shifts",
        (
            _f("name", "Name", required=True, max_length=100),
            _f("description", "Description", max_length=500),
            _f("group", "Group", "choice"),
            _f("start_time", "Start Time", "time", required=True),
            _f("end_time", "End Time", "time", required=True),
        ),
        unique="name",
    ),
    RecordListDef(
        "intake",
        "fax_whitelist",
        "Whitelist email",
        (
            _f("mailbox", "Email", "choice"),
            _f("whitelist_email", "Whitelist Email", max_length=320),
            _f("whitelist_domain", "Whitelist Domain", max_length=253),
            _f("first_poll_date", "First Poll Date", "date"),
        ),
    ),
    RecordListDef(
        "intake",
        "ai_classifications",
        "AI classification",
        (
            _f("category", "Category", "choice", required=True, max_length=80),
            _f("code", "Code", required=True, max_length=40),
            _f("description", "Description", max_length=500),
        ),
        unique="code",
    ),
    RecordListDef(
        "intake",
        "ai_rules",
        "AI rules",
        (
            _f("rule_name", "Rule Name", required=True, max_length=120),
            _f(
                "acceptance_score",
                "Acceptance Score",
                "number",
                required=True,
                minimum=0,
                maximum=100,
            ),
            _f("condition_value", "Condition Value", "long_text", max_length=2000),
        ),
        unique="rule_name",
    ),
    # ---- compliance ----
    RecordListDef(
        "compliance",
        "rule_groups",
        "Compliance rule groups",
        (
            _f("name", "Group Name", required=True, max_length=120),
            _f("description", "Group Description", max_length=500),
            _f("long_term", "Long Term Rule Group", "bool"),
            _f("rules", "Rules", "choices", max_length=60),
        ),
        unique="name",
    ),
    RecordListDef(
        "compliance",
        "task_config",
        "Compliance task config",
        (_f("before_days", "Before Days", "number", minimum=0, maximum=365),),
    ),
    # ---- reporting: Business Intelligence (Smarten) ----
    RecordListDef(
        "reporting",
        "smarten_licenses",
        "Tenant license",
        (
            _f("tenant_name", "Tenant Name", required=True, max_length=120),
            _f("license_key", "License Key", required=True, max_length=200),
            _f("users", "Users", "number", minimum=0, maximum=100000),
            _f("valid_till", "Valid Till", "date"),
        ),
    ),
    RecordListDef(
        "reporting",
        "smarten_report_groups",
        "Report groups",
        (
            _f("name", "Name", required=True, max_length=120),
            _f("description", "Description", max_length=500),
            _f("seq_no", "Seq No", "number", minimum=0, maximum=100000),
        ),
        unique="name",
    ),
    RecordListDef(
        "reporting",
        "smarten_users",
        "BI users",
        (
            _f("user", "User", "choice", required=True, max_length=60),
            _f("user_type", "BI User Type", "choice", required=True, choices=SMARTEN_USER_TYPES),
            _f("roles", "BI Roles", "choices", choices=SMARTEN_ROLES),
        ),
        unique="user",
    ),
    RecordListDef(
        "reporting",
        "smarten_group_permissions",
        "Report group permissions",
        (
            _f("user", "User", "choice", required=True, max_length=60),
            _f("report_groups", "Report Groups", "choices", max_length=60),
        ),
        unique="user",
    ),
    RecordListDef(
        "reporting",
        "smarten_object_permissions",
        "Object permissions",
        (
            _f("type", "Type", "choice", required=True, choices=OBJECT_TYPES),
            _f("name", "Name", required=True, max_length=200),
            _f("report_groups", "Report Groups", "choices", max_length=60),
            _f("dataset", "Dataset", max_length=200),
            _f("folder_path", "Folder Path", max_length=500),
        ),
    ),
    RecordListDef(
        "reporting",
        "smarten_data_permissions",
        "Data permissions",
        (
            _f("users", "Users", "choices", required=True, max_length=60),
            _f("dataset", "Data Set", required=True, max_length=200),
            _f("column", "Column", required=True, max_length=200),
            _f("operation", "Operation", "choice", required=True, choices=OPERATIONS),
            _f("value", "Value", max_length=500),
        ),
    ),
    # ---- reporting: Power BI ----
    RecordListDef(
        "reporting",
        "powerbi_reports",
        "Power BI reports",
        (
            _f("report_name", "Report Name", required=True, max_length=200),
            _f("kind", "Kind", "choice", required=True, choices=POWER_BI_KINDS),
            _f("workspace_id", "Workspace Id", max_length=64),
            _f("report_id", "Report Id", max_length=64),
        ),
        unique="report_name",
    ),
    RecordListDef(
        "reporting",
        "powerbi_groups",
        "Power BI report groups",
        (
            _f("report_group", "Report Group", required=True, max_length=120),
            _f("description", "Description", max_length=500),
            _f("reports", "Reports", "choices", max_length=60),
        ),
        unique="report_group",
    ),
    RecordListDef(
        "reporting",
        "powerbi_users",
        "Power BI users",
        (
            _f("user", "User", "choice", required=True, max_length=60),
            _f("role", "Role", "choice", required=True, choices=POWER_BI_ROLES),
            _f("report_group", "Report Group", "choice", max_length=60),
        ),
    ),
    RecordListDef(
        "reporting",
        "dashboard_extras",
        "Dashboard icons",
        (
            _f("dashboard_id", "Dashboard", required=True, max_length=60),
            _f("icon", "Dashboard Icon", max_length=80),
            _f("favicon", "Dashboard Favicon Icon", max_length=80),
        ),
        unique="dashboard_id",
    ),
    # ---- identity and the platform audit ----
    RecordListDef(
        "identity",
        "role_settings",
        "Role settings",
        (
            _f("role_code", "Role", required=True, max_length=80),
            _f("dashboard_id", "Custom Dashboard", "choice", max_length=60),
            _f("active", "Active", "bool"),
        ),
        unique="role_code",
    ),
    RecordListDef(
        "identity",
        "my_profile",
        "My profile",
        (
            _f("gender", "Gender", "choice", choices=GENDERS),
            _f("home_phone", "Home Phone", max_length=30),
            _f("office_phone", "Office Phone", max_length=30),
            _f("mobile", "Mobile", max_length=30),
            _f("fax", "Fax", max_length=30),
            _f("secondary_email", "Secondary Email", "email", max_length=320),
            _f("time_zone", "Timezone", "choice", choices=TIME_ZONES),
            _f("image", "Profile Image", "image", max_length=400_000),
        ),
        personal=True,
    ),
    RecordListDef(
        "identity",
        "support_tickets",
        "Support tickets",
        (
            _f("from_email", "From", "email", required=True, max_length=320),
            _f("subject", "Subject", required=True, max_length=2000),
            _f("description", "Description", "long_text", required=True, max_length=20000),
            _f("files", "Attached files", "choices", max_length=60),
        ),
        personal=True,
    ),
    RecordListDef(
        "platform",
        "audit_fields",
        "CA audit setup",
        (
            _f("event", "Event", required=True, max_length=300),
            _f("audited", "Audit", "bool"),
        ),
        unique="event",
    ),
    # ---- billing ----
    RecordListDef(
        "billing",
        "scrub_notes",
        "Scrub check descriptions",
        (
            _f("check_key", "Error Code", required=True, max_length=80),
            _f("description", "Error Description", "long_text", max_length=1000),
        ),
        unique="check_key",
    ),
    RecordListDef(
        "billing",
        "setup",
        "Billing setup",
        (_f("trigger_stage", "Billing Triggering Workflow Code", "choice", max_length=80),),
    ),
    # ---- messaging ----
    RecordListDef(
        "messaging",
        "email_providers",
        "Incoming email providers",
        (
            _f("name", "Email Provider Name", required=True, max_length=120),
            _f("attachment_size", "Attachment Size", "number", minimum=0, maximum=150),
            _f("smtp_host", "SMTP Host", required=True, max_length=253),
            _f("smtp_port", "SMTP Port", "number", required=True, minimum=1, maximum=65535),
        ),
        unique="name",
    ),
    RecordListDef(
        "messaging",
        "after_hours",
        "After hours replies",
        (
            _f("reply_1", "Replay Message 1", "long_text", max_length=480),
            _f("reply_2", "Replay Message 2", "long_text", max_length=480),
            _f("holiday_reply_1", "Replay Holiday Message 1", "long_text", max_length=480),
            _f("holiday_reply_2", "Replay Holiday Message 2", "long_text", max_length=480),
        ),
    ),
    RecordListDef(
        "messaging",
        "template_extras",
        "Template details",
        (
            _f("template", "Template", required=True, max_length=200),
            _f("subject", "Subject", max_length=300),
            _f("documents", "Documents", max_length=500),
            _f("response_action", "Response Action", max_length=500),
            _f("schedule_time", "Schedule Notification Time", "time"),
        ),
        unique="template",
    ),
    RecordListDef(
        "messaging",
        "custom_templates",
        "Added email and text templates",
        (
            _f("name", "Template Name", required=True, max_length=200),
            _f("channel", "Channel", "choice", required=True, choices=("email", "sms")),
            _f("template_type", "Template Type", max_length=120),
            _f("subject", "Subject", max_length=300),
            _f("body", "Message", "long_text", required=True, max_length=9000),
        ),
        unique="name",
    ),
    # ---- resupply, scheduling, workflows, reference, portal ----
    RecordListDef(
        "resupply",
        "campaign_extras",
        "Campaign details",
        (
            _f("program_id", "Campaign", required=True, max_length=60),
            _f("history_months", "Order History Search (Months)", "number", minimum=0, maximum=120),
            _f("description", "Description", "long_text", max_length=2000),
            _f("notify_time", "Schedule Notification Time", "time"),
        ),
        unique="program_id",
    ),
    RecordListDef(
        "scheduling",
        "resource_extras",
        "Resource details",
        (
            _f("resource_id", "Resource", required=True, max_length=60),
            _f("appointment_type_id", "Appointment Booking Type", "choice", max_length=60),
            _f("note", "Note", "long_text", max_length=1000),
        ),
        unique="resource_id",
    ),
    RecordListDef(
        "workflows",
        "stage_buckets",
        "Status buckets",
        (
            _f("stage_ref", "Status", required=True, max_length=200),
            _f("claim_type", "Bucket Claim Type", "choice", choices=CLAIM_TYPES),
        ),
        unique="stage_ref",
    ),
    RecordListDef(
        "reference",
        "status_info",
        "Status details",
        (
            _f("status_ref", "Status", required=True, max_length=200),
            _f("info", "Additional Info", max_length=500),
        ),
        unique="status_ref",
    ),
    RecordListDef(
        "portal",
        "facility_sections",
        "Facility portal sections",
        (
            _f("facility", "Facility", max_length=120),
            _f("doctor", "Doctor", max_length=120),
            _f("download_name", "Download Name", max_length=120),
        ),
    ),
    RecordListDef(
        "portal",
        "facility_downloads",
        "Facility portal downloads",
        (
            _f("download_name", "Download Name", required=True, max_length=200),
            _f("bundle_id", "Bundle", max_length=60),
            _f("status", "Download Status", max_length=40),
            _f("total_documents", "Total Documents", "number", minimum=0),
            _f("total_zip_files", "Total Zip Files", "number", minimum=0),
            _f("total_zip_size", "Total Zip Size", "number", minimum=0),
            _f("error_attempts", "Total Error Attempt", "number", minimum=0),
        ),
    ),
)


@cache
def record_registry() -> RecordRegistry:
    return RecordRegistry(RECORD_LISTS)
