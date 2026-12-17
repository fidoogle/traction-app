"""Starter measurable sets for a new scorecard (church ministry teams).

Each template has a label, the team names it suits (matched case-insensitively
against the team picked in the Add Scorecard form, to suggest it first - every
template stays available to every team) and rows of
(name, unit, goal_direction, goal_value). Goals that depend on the
congregation's size (attendance, giving...) are 0 placeholders - the admin
sets real ones after creating the scorecard. Owners start blank.
"""

from app.models.enums import GoalDirection, MeasurableUnit

N, USD, PCT = MeasurableUnit.NUMBER.value, MeasurableUnit.CURRENCY.value, MeasurableUnit.PERCENT.value
GTE, LTE = GoalDirection.AT_LEAST.value, GoalDirection.AT_MOST.value

TEMPLATES: dict[str, dict] = {
    "church-staff": {
        "label": "Church leadership - whole staff",
        "teams": ["Leadership Team"],
        "rows": [
            ("Worship attendance (total)", N, GTE, 0),
            ("Small group / Sunday School attendance", N, GTE, 0),
            ("First-time guests", N, GTE, 0),
            ("Guest follow-ups completed within 48 hrs", PCT, GTE, 90),
            ("Weekly giving (tithes and offerings)", USD, GTE, 0),
            ("Giving vs. budget (year to date)", PCT, GTE, 100),
            ("Volunteers serving (all ministries)", N, GTE, 0),
            ("Baptisms / professions of faith", N, GTE, 0),
            ("New members joined", N, GTE, 0),
            ("Unresolved facility or safety issues", N, LTE, 0),
        ],
    },
    "church-pastoral": {
        "label": "Pastoral care and preaching",
        "teams": ["Leadership Team"],
        "rows": [
            ("Worship attendance (total)", N, GTE, 0),
            ("Online service views", N, GTE, 0),
            ("Pastoral visits and hospital calls", N, GTE, 0),
            ("Prayer requests followed up", PCT, GTE, 90),
            ("Baptisms / professions of faith", N, GTE, 0),
            ("Sermon preparation complete by Thursday", PCT, GTE, 100),
        ],
    },
    "church-worship": {
        "label": "Worship team",
        "teams": ["Worship Team"],
        "rows": [
            ("Rehearsal attendance", PCT, GTE, 85),
            ("Musicians and vocalists serving", N, GTE, 0),
            ("Service plan and song list sent by Wednesday", PCT, GTE, 100),
            ("New volunteers added to the team", N, GTE, 0),
            ("Sound / media / projection issues during services", N, LTE, 0),
            ("Services with all positions filled", PCT, GTE, 100),
        ],
    },
    "church-connect": {
        "label": "Connect team (guests and assimilation)",
        "teams": ["Connect Team"],
        "rows": [
            ("First-time guests", N, GTE, 0),
            ("Guest follow-ups completed within 48 hrs", PCT, GTE, 90),
            ("Connect cards received", N, GTE, 0),
            ("Guests who attended a second time", N, GTE, 0),
            ("New member class attendance", N, GTE, 0),
            ("New members joined", N, GTE, 0),
            ("New members placed in a group or serving role", PCT, GTE, 75),
        ],
    },
    "church-fellowship": {
        "label": "Men's / women's ministry",
        "teams": ["Men's Ministry", "Women's Ministry"],
        "rows": [
            ("Gathering attendance", N, GTE, 0),
            ("First-time attendees", N, GTE, 0),
            ("Members contacted or encouraged this week", N, GTE, 0),
            ("Absent members followed up", PCT, GTE, 90),
            ("Discipleship / mentoring connections active", N, GTE, 0),
            ("Service or outreach projects completed", N, GTE, 0),
            ("Prayer requests followed up", PCT, GTE, 90),
        ],
    },
    "church-small-groups": {
        "label": "Sunday School and home Bible study",
        "teams": ["Escuela Dominical", "Home Bible Study"],
        "rows": [
            ("Total attendance", N, GTE, 0),
            ("Classes / groups meeting", N, GTE, 0),
            ("Teachers and group leaders present", PCT, GTE, 100),
            ("Visitors / first-time attendees", N, GTE, 0),
            ("Absent members contacted within a week", PCT, GTE, 90),
            ("New people enrolled or joined", N, GTE, 0),
        ],
    },
    "church-next-gen": {
        "label": "Children and youth",
        "teams": ["Next Generation", "Youth"],
        "rows": [
            ("Children's ministry attendance", N, GTE, 0),
            ("Youth group attendance", N, GTE, 0),
            ("Cleared volunteers serving (children/youth)", N, GTE, 0),
            ("Families contacted this week", N, GTE, 0),
            ("First-time guest families followed up", PCT, GTE, 90),
            ("Classes with two or more cleared adults", PCT, GTE, 100),
            ("Parent communication sent on time", PCT, GTE, 100),
        ],
    },
    "church-young-adults": {
        "label": "Young adults and young couples",
        "teams": ["Young Adults", "Young Couples"],
        "rows": [
            ("Gathering attendance", N, GTE, 0),
            ("First-time attendees", N, GTE, 0),
            ("Members connected to a group or serving role", PCT, GTE, 0),
            ("One-on-one connections / meals together", N, GTE, 0),
            ("New attendees followed up within a week", PCT, GTE, 90),
            ("Members serving in another ministry", N, GTE, 0),
        ],
    },
    "church-athletics": {
        "label": "Athletics and recreation",
        "teams": ["Athletics"],
        "rows": [
            ("Participants (all teams / leagues)", N, GTE, 0),
            ("Practices and games held as scheduled", PCT, GTE, 95),
            ("Coaches and volunteers cleared and serving", N, GTE, 0),
            ("Participants from outside the church", N, GTE, 0),
            ("Participants invited to a church event or service", N, GTE, 0),
            ("Injuries or incidents reported", N, LTE, 0),
        ],
    },
    "church-food": {
        "label": "Food ministry",
        "teams": ["Food Ministry"],
        "rows": [
            ("Households served", N, GTE, 0),
            ("Meals or food boxes distributed", N, GTE, 0),
            ("New households served", N, GTE, 0),
            ("Volunteers serving", N, GTE, 0),
            ("Food donated or purchased (pounds)", N, GTE, 0),
            ("Households offered prayer or a gospel conversation", PCT, GTE, 0),
            ("Households invited to a church service", N, GTE, 0),
        ],
    },
    "church-events": {
        "label": "Special events",
        "teams": ["Special Events"],
        "rows": [
            ("Events held as planned", N, GTE, 0),
            ("Event attendance", N, GTE, 0),
            ("First-time guests at events", N, GTE, 0),
            ("Volunteers serving", N, GTE, 0),
            ("Planning tasks completed on time", PCT, GTE, 95),
            ("Spending vs. event budget", PCT, LTE, 100),
            ("Post-event debriefs held", PCT, GTE, 100),
        ],
    },
    "church-finance-admin": {
        "label": "Finance and administration",
        "teams": ["Finance"],
        "rows": [
            ("Weekly giving (tithes and offerings)", USD, GTE, 0),
            ("Giving vs. budget (year to date)", PCT, GTE, 100),
            ("Expenses vs. budget (year to date)", PCT, LTE, 100),
            ("Contribution statements / receipts sent on time", PCT, GTE, 100),
            ("Bills paid on time", PCT, GTE, 100),
            ("Unresolved facility or safety issues", N, LTE, 0),
        ],
    },
}

PREFIX = "template:"


def template_rows(key: str):
    """The (name, unit, direction, goal) rows of a template, or None if unknown."""
    entry = TEMPLATES.get(key)
    return entry["rows"] if entry else None


def team_key(name: str) -> str:
    """How team names are compared when suggesting templates."""
    return " ".join(name.casefold().split())


def starter_options():
    """(key, label, suggested-team keys joined by '|') for each template."""
    return [
        (key, entry["label"], "|".join(team_key(t) for t in entry["teams"]))
        for key, entry in TEMPLATES.items()
    ]
