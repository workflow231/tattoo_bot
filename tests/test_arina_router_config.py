from bot import main
from bot.handlers.admin_sketches import router as admin_sketches_router
from bot.handlers.sketch_catalog_handler import router as sketch_catalog_router


class FakeDispatcher:
    def __init__(self):
        self.routers = []

    def include_router(self, router):
        self.routers.append(router)


def test_arina_bot_does_not_include_catalog_or_admin_sketch_routers() -> None:
    dispatcher = FakeDispatcher()

    main._include_routers(dispatcher)

    assert sketch_catalog_router not in dispatcher.routers
    assert admin_sketches_router not in dispatcher.routers
