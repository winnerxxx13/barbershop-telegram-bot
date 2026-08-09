from aiogram import Router

from app.handlers import admin, client, common, errors, history, reviews, waitlist


def build_root_router() -> Router:
    router = Router(name="root")
    router.include_router(common.router)
    router.include_router(admin.router)
    router.include_router(history.router)
    router.include_router(waitlist.router)
    router.include_router(reviews.router)
    router.include_router(client.router)
    router.include_router(errors.router)
    return router
