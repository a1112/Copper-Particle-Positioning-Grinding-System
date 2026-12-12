from fastapi import FastAPI, APIRouter

from app.server.api.api.api_monitor import router as grinding_monitor_router
from app.server.httpbridge.routes import bridge_router

app = FastAPI(title="CopperSystem API")


@app.get("/", include_in_schema=False)
async def api_index() -> dict[str, str | None]:
    return {"docs": app.docs_url, "openapi": app.openapi_url}


image_router = APIRouter(tags=["images"])
test_router = APIRouter(tags=["tests"])
motion_router = APIRouter(tags=["motion"])
status_router = APIRouter(tags=["status"])
ws_router = APIRouter(tags=["websockets"])
control_router = APIRouter(tags=["control"])
config_router = APIRouter(tags=["config"])
settings_router = APIRouter(tags=["settings"], prefix="/settings")
path_router = APIRouter(tags=["path"])
cutting_router = APIRouter(tags=["cutting"])
tool_router = APIRouter(tags=["tool"])
vision_router = APIRouter(tags=["vision"])
data_router = APIRouter(tags=["data"])


def include_router():
    app.include_router(bridge_router)
    app.include_router(grinding_monitor_router)
    app.include_router(image_router)
    app.include_router(test_router)
    app.include_router(motion_router)
    app.include_router(ws_router)
    app.include_router(status_router)
    app.include_router(control_router)
    app.include_router(config_router)
    app.include_router(settings_router)
    app.include_router(cutting_router)
    app.include_router(path_router)
    app.include_router(tool_router)
    app.include_router(vision_router)
    app.include_router(data_router)
