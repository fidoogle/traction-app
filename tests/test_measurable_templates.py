"""Starter measurable templates for new scorecards."""

from html import unescape

from sqlalchemy import select

from app.core.measurable_templates import PREFIX, TEMPLATES, team_key
from app.db import SessionLocal
from app.models import GoalDirection, Measurable, MeasurableUnit, Scorecard

_UNITS = {u.value for u in MeasurableUnit}
_DIRECTIONS = {d.value for d in GoalDirection}


def test_every_template_row_is_valid():
    assert TEMPLATES
    for key, entry in TEMPLATES.items():
        assert entry["label"] and entry["rows"], key
        names = [name for name, *_ in entry["rows"]]
        assert len(names) == len(set(names)), key
        for name, unit, direction, goal in entry["rows"]:
            assert 0 < len(name) <= 255
            assert unit in _UNITS and direction in _DIRECTIONS
            assert isinstance(goal, (int, float))


def test_drawer_offers_starter_templates(world, login):
    form = login("admin").get("/quick-add").text
    for key, entry in TEMPLATES.items():
        assert f'value="{PREFIX}{key}"' in form
        assert entry["label"] in unescape(form)


CHURCH_TEAMS = [
    "Athletics", "Connect Team", "Escuela Dominical", "Finance", "Food Ministry",
    "Home Bible Study", "Leadership Team", "Men's Ministry", "Next Generation",
    "Special Events", "Women's Ministry", "Worship Team", "Young Adults",
    "Young Couples", "Youth",
]


def test_every_church_team_has_a_suggested_template():
    suggested = {team_key(t) for e in TEMPLATES.values() for t in e["teams"]}
    for team in CHURCH_TEAMS:
        assert team_key(team) in suggested, team


def test_drawer_tags_templates_with_their_teams(world, login):
    form = login("admin").get("/quick-add").text
    assert 'data-suggest-templates="#qa-sc-copy"' in form
    assert 'data-suggest-for="worship team"' in form
    assert 'data-team-key="' in form


def test_create_scorecard_from_a_template(world, login):
    key = "church-staff"
    resp = login("admin").post(
        "/scorecards",
        data={
            "name": "Staff Q1",
            "start_date": "2026-10-05",
            "team_id": str(world["team_alpha"]),
            "copy_from": f"{PREFIX}{key}",
        },
    )
    assert resp.status_code == 200
    with SessionLocal() as db:
        card = db.scalar(select(Scorecard).where(Scorecard.name == "Staff Q1"))
        rows = db.scalars(
            select(Measurable).where(Measurable.scorecard_id == card.id).order_by(Measurable.position)
        ).all()
        expected = TEMPLATES[key]["rows"]
        assert [m.name for m in rows] == [r[0] for r in expected]
        assert all(m.owner_id is None for m in rows)
        assert [(m.unit, m.goal_direction, m.goal_value) for m in rows] == [
            (r[1], r[2], r[3]) for r in expected
        ]


def test_unknown_template_is_rejected(world, login):
    resp = login("admin").post(
        "/scorecards",
        data={
            "name": "Nope",
            "start_date": "2026-10-05",
            "team_id": str(world["team_alpha"]),
            "copy_from": f"{PREFIX}no-such-template",
        },
    )
    assert resp.status_code == 422
