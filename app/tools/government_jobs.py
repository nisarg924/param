from langchain_core.tools import tool

PORTALS = [
    ("National Career Service (NCS)", "national", "https://www.ncs.gov.in"),
    ("Union Public Service Commission (UPSC)", "national", "https://upsc.gov.in"),
    ("Staff Selection Commission (SSC)", "national", "https://ssc.gov.in"),
    ("Institute of Banking Personnel Selection (IBPS)", "national", "https://www.ibps.in"),
    ("Employment News", "national", "https://employmentnews.gov.in"),
    ("Rojgar Mahaswayam", "maharashtra", "https://rojgar.mahaswayam.gov.in"),
    ("PGRKAM", "punjab", "https://www.pgrkam.com"),
    ("Sewayojan", "uttar pradesh", "https://sewayojan.up.nic.in"),
]


@tool
def list_official_portals(state: str | None = None) -> dict[str, list[dict[str, str]]]:
    """List official Indian government job portals, optionally adding one state's portal."""
    wanted = {"national", (state or "").strip().lower()}
    return {
        "portals": [
            {"name": name, "scope": scope, "url": url}
            for name, scope, url in PORTALS
            if scope in wanted
        ]
    }
