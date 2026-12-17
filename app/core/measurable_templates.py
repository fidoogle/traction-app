"""Starter measurable sets for a new scorecard (church staff).

Each row is (name, unit, goal_direction, goal_value). Goals that depend on the
congregation's size (attendance, giving...) are 0 placeholders - the admin
sets real ones after creating the scorecard. Owners start blank.
"""

from app.models.enums import GoalDirection, MeasurableUnit

N, USD, PCT = MeasurableUnit.NUMBER.value, MeasurableUnit.CURRENCY.value, MeasurableUnit.PERCENT.value
GTE, LTE = GoalDirection.AT_LEAST.value, GoalDirection.AT_MOST.value

TEMPLATES: dict[str, dict] = {
    "church-staff": {
        "label": "Church - whole staff (general)",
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
        "label": "Church - worship and pastoral care",
        "rows": [
            ("Worship attendance (total)", N, GTE, 0),
            ("Online service views", N, GTE, 0),
            ("Pastoral visits and hospital calls", N, GTE, 0),
            ("Prayer requests followed up", PCT, GTE, 90),
            ("Baptisms / professions of faith", N, GTE, 0),
            ("Sermon preparation complete by Thursday", PCT, GTE, 100),
        ],
    },
    "church-children-youth": {
        "label": "Church - children and youth",
        "rows": [
            ("Children's ministry attendance", N, GTE, 0),
            ("Youth group attendance", N, GTE, 0),
            ("Cleared volunteers serving (children/youth)", N, GTE, 0),
            ("Families contacted this week", N, GTE, 0),
            ("First-time guest families followed up", PCT, GTE, 90),
            ("Classes with two or more cleared adults", PCT, GTE, 100),
        ],
    },
    "church-finance-admin": {
        "label": "Church - finance and administration",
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
