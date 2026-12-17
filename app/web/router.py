"""Register HTTP handlers in matching order. Shared view state lives in views.py."""

from fastapi import APIRouter

from app.web import (
    accounts,
    ai_settings,
    dashboard,
    episode_views,
    feed_settings,
    feeds,
    library,
    queue_views,
    system_settings,
    users,
)
from app.web.podcast_import import router as podcast_import_router
from app.web.podcast_operations import router as podcast_operations_router
from app.web.setup import router as setup_router
from app.web.storage import router as storage_router
from app.web.timeline_rules import router as timeline_rules_router
from app.web.views import get_global_settings as get_global_settings
from app.web.views import sub_repo as sub_repo
from app.web.views import templates as templates

router = APIRouter()
router.include_router(timeline_rules_router)
router.include_router(setup_router)
router.include_router(podcast_import_router)
router.include_router(storage_router)
router.include_router(podcast_operations_router)
router.include_router(accounts.router)
router.include_router(system_settings.router)
router.include_router(ai_settings.router)
router.include_router(queue_views.router)
router.include_router(users.router)
router.include_router(dashboard.router)
router.include_router(feed_settings.router)
router.include_router(library.router)
router.include_router(episode_views.router)
router.include_router(feeds.router)
