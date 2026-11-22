"""Settings for test_app_integrity.py."""

# These two reports pick their implementation from a mandatory filter.
REPORT_FILTERS = {
	"Audit Trail": {"report": "Detail Report", "date_option": "This Month"},
	"Materialized Report": {"materialized_report": "Materialized View"},
}
