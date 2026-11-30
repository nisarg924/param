from app.tools.apply_job import check_application_eligibility, start_job_application
from app.tools.government_jobs import list_official_portals
from app.tools.job_search import get_job_details, list_saved_jobs, save_job, search_jobs
from app.tools.notifications import send_notification
from app.tools.user_profile import get_user_profile, update_user_preferences

ALL_TOOLS = [
    get_user_profile,
    update_user_preferences,
    search_jobs,
    get_job_details,
    save_job,
    list_saved_jobs,
    list_official_portals,
    check_application_eligibility,
    start_job_application,
    send_notification,
]
