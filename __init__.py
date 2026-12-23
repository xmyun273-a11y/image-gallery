"""image-gallery：ComfyUI 自定义节点入口。

把本目录放进 ComfyUI/custom_nodes/image-gallery，重启 ComfyUI 后打开：
  http://127.0.0.1:8188/image-gallery
设置页：
  http://127.0.0.1:8188/image-gallery/settings

只挂路由，不加节点、不加载模型、不碰生成流程。
与独立服务 gallery_server.py 共用 gallery_core.py 和 web/ 下的页面。
"""

import asyncio
import json
import os
import sys

from aiohttp import web
from server import PromptServer

_REPO_DIR = os.path.dirname(os.path.abspath(__file__))
if _REPO_DIR not in sys.path:
    sys.path.insert(0, _REPO_DIR)

try:
    from . import gallery_core as core
except ImportError:  # pragma: no cover - 个别加载方式没有包上下文
    import gallery_core as core

try:
    import folder_paths
except Exception:  # pragma: no cover
    folder_paths = None

WEB_DIRECTORY = "./web"
NODE_CLASS_MAPPINGS = {}
NODE_DISPLAY_NAME_MAPPINGS = {}
__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]

NO_CACHE = {"Access-Control-Allow-Origin": "*", "Cache-Control": "no-store"}


def _default_output():
    if folder_paths is not None:
        try:
            p = folder_paths.get_output_directory()
            if p:
                return p
        except Exception:
            pass
    return None


def _fallback_settings(exc):
    st = dict(core.DEFAULTS)
    st.update({
        "output_dir": "",
        "saved_dir": "",
        "state_dir": core.user_dir(),
        "marks_file": "",
        "engine_order": [],
        "workflow_labels": {},
        "theme": "",
        "setup_done": True,
        "repo_dir": _REPO_DIR,
        "config_path": "",
        "config_created": False,
        "default_output": "",
        "state_path": os.path.join(core.user_dir(), "state.json"),
        "config_error": "配置加载失败：%s" % exc,
    })
    return st


def _settings():
    """每次请求重新读配置，设置页改完立即生效。"""
    try:
        return core.load_settings(repo_dir=_REPO_DIR, default_output=_default_output())
    except Exception as exc:  # 配置坏了也别拖垮节点
        return _fallback_settings(exc)


def _err(exc, status=400):
    return web.json_response({"ok": False, "error": str(exc)}, status=status, headers=NO_CACHE)


async def _read_body(request):
    raw = await request.text()
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _serve_page(name):
    path = os.path.join(_REPO_DIR, "web", name)
    if not os.path.isfile(path):
        return web.Response(text="%s 不存在" % name, status=404)
    with open(path, "rb") as fh:
        body = fh.read()
    return web.Response(body=body, content_type="text/html", charset="utf-8", headers=NO_CACHE)


@PromptServer.instance.routes.get("/image-gallery")
async def image_gallery_page(request):
    return _serve_page("gallery.html")


@PromptServer.instance.routes.get("/image-gallery/settings")
async def image_gallery_settings_page(request):
    return _serve_page("settings.html")


@PromptServer.instance.routes.get("/image-gallery/config")
async def image_gallery_config(request):
    return web.json_response(core.client_config(_settings()), headers=NO_CACHE)


@PromptServer.instance.routes.get("/image-gallery/settings/data")
async def image_gallery_settings_data(request):
    return web.json_response(core.settings_info(_settings()), headers=NO_CACHE)


@PromptServer.instance.routes.get("/image-gallery/browse")
async def image_gallery_browse(request):
    try:
        res = await asyncio.to_thread(core.browse_dirs, request.query.get("path", ""))
        return web.json_response(res, headers=NO_CACHE)
    except core.GalleryError as exc:
        return _err(exc, 400)
    except Exception as exc:  # noqa: BLE001
        return _err(exc, 500)


@PromptServer.instance.routes.get("/image-gallery/list")
async def image_gallery_list(request):
    try:
        limit = int(request.query.get("limit", 800))
    except (TypeError, ValueError):
        limit = 800
    limit = max(1, min(limit, 5000))
    try:
        payload = await asyncio.to_thread(core.list_payload, _settings(), limit)
        return web.json_response(payload, headers=NO_CACHE)
    except core.GalleryError as exc:
        return _err(exc, 503)
    except Exception as exc:  # noqa: BLE001
        return _err(exc, 500)


@PromptServer.instance.routes.post("/image-gallery/copy")
async def image_gallery_copy(request):
    data = await _read_body(request)
    if data is None:
        return _err(core.GalleryError("bad json"), 400)
    try:
        res = await asyncio.to_thread(
            core.save_item, _settings(),
            str(data.get("name") or ""), str(data.get("subfolder") or ""),
        )
        return web.json_response(res, headers=NO_CACHE)
    except core.GalleryError as exc:
        return _err(exc, 400)
    except Exception as exc:  # noqa: BLE001
        return _err(exc, 500)


@PromptServer.instance.routes.post("/image-gallery/unsave")
async def image_gallery_unsave(request):
    data = await _read_body(request)
    if data is None:
        return _err(core.GalleryError("bad json"), 400)
    try:
        res = await asyncio.to_thread(
            core.unsave_item, _settings(),
            str(data.get("name") or ""), str(data.get("subfolder") or ""),
        )
        return web.json_response(res, headers=NO_CACHE)
    except core.GalleryError as exc:
        return _err(exc, 400)
    except Exception as exc:  # noqa: BLE001
        return _err(exc, 500)


@PromptServer.instance.routes.post("/image-gallery/delete")
async def image_gallery_delete(request):
    data = await _read_body(request)
    if data is None:
        return _err(core.GalleryError("bad json"), 400)
    try:
        res = await asyncio.to_thread(
            core.delete_output, _settings(),
            str(data.get("name") or ""), str(data.get("subfolder") or ""),
        )
        return web.json_response(res, headers=NO_CACHE)
    except core.GalleryError as exc:
        return _err(exc, 400)
    except Exception as exc:  # noqa: BLE001
        return _err(exc, 500)


@PromptServer.instance.routes.post("/image-gallery/mark")
async def image_gallery_mark(request):
    data = await _read_body(request)
    if data is None:
        return _err(core.GalleryError("bad json"), 400)
    try:
        res = await asyncio.to_thread(core.mark_item, _settings(), data)
        return web.json_response(res, headers=NO_CACHE)
    except core.GalleryError as exc:
        return _err(exc, 400)
    except Exception as exc:  # noqa: BLE001
        return _err(exc, 500)


@PromptServer.instance.routes.post("/image-gallery/settings")
async def image_gallery_settings_save(request):
    data = await _read_body(request)
    if data is None:
        return _err(core.GalleryError("bad json"), 400)
    try:
        res = await asyncio.to_thread(core.save_settings, _settings(), data)
        return web.json_response(res, headers=NO_CACHE)
    except core.GalleryError as exc:
        return _err(exc, 400)
    except Exception as exc:  # noqa: BLE001
        return _err(exc, 500)


@PromptServer.instance.routes.post("/image-gallery/settings/migrate")
async def image_gallery_settings_migrate(request):
    data = await _read_body(request)
    if data is None:
        return _err(core.GalleryError("bad json"), 400)
    try:
        res = await asyncio.to_thread(
            core.migrate_saved_dir, _settings(),
            str(data.get("from") or ""), str(data.get("to") or ""),
        )
        return web.json_response(res, headers=NO_CACHE)
    except core.GalleryError as exc:
        return _err(exc, 400)
    except Exception as exc:  # noqa: BLE001
        return _err(exc, 500)


@PromptServer.instance.routes.post("/image-gallery/setup")
async def image_gallery_setup(request):
    data = await _read_body(request)
    if data is None:
        return _err(core.GalleryError("bad json"), 400)
    try:
        res = await asyncio.to_thread(core.setup_first_run, _settings(), data)
        return web.json_response(res, headers=NO_CACHE)
    except core.GalleryError as exc:
        return _err(exc, 400)
    except Exception as exc:  # noqa: BLE001
        return _err(exc, 500)
