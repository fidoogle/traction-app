from fastapi import APIRouter

from app.web.activity_routes import router as activity_routes
from app.web.auth_routes import router as auth_routes
from app.web.calendar_routes import router as calendar_routes
from app.web.chat_routes import router as chat_routes
from app.web.dashboard_routes import router as dashboard_routes
from app.web.issues_routes import router as issues_routes
from app.web.meetings_routes import router as meetings_routes
from app.web.password_routes import router as password_routes
from app.web.notifications_routes import router as notifications_routes
from app.web.people_analyzer_routes import router as people_analyzer_routes
from app.web.quick_add_routes import router as quick_add_routes
from app.web.rocks_routes import router as rocks_routes
from app.web.scorecard_routes import legacy_router as scorecard_legacy_routes
from app.web.scorecard_routes import router as scorecard_routes
from app.web.seats_routes import router as seats_routes
from app.web.settings_routes import router as settings_routes
from app.web.teams_routes import router as teams_routes
from app.web.todos_routes import router as todos_routes
from app.web.users_routes import router as users_routes
from app.web.vto_routes import router as vto_routes

web_router = APIRouter()
web_router.include_router(auth_routes)
web_router.include_router(password_routes)
web_router.include_router(dashboard_routes)
web_router.include_router(activity_routes)
web_router.include_router(rocks_routes)
web_router.include_router(issues_routes)
web_router.include_router(todos_routes)
web_router.include_router(quick_add_routes)
web_router.include_router(teams_routes)
web_router.include_router(users_routes)
web_router.include_router(settings_routes)
web_router.include_router(notifications_routes)
web_router.include_router(calendar_routes)
web_router.include_router(chat_routes)
web_router.include_router(scorecard_routes)
web_router.include_router(scorecard_legacy_routes)
web_router.include_router(meetings_routes)
web_router.include_router(seats_routes)
web_router.include_router(vto_routes)
web_router.include_router(people_analyzer_routes)
