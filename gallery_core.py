#!/usr/bin/env python3
"""image-gallery 共享核心。

被两种入口复用：
- gallery_server.py : 独立 HTTP 服务（默认 127.0.0.1:8199）
- __init__.py       : ComfyUI 自定义节点（挂在 8188 的 /image-gallery）

职责：读配置、扫描 output、判已存/收藏、写标记、读 PNG 元数据归组、删除进回收站。
不依赖第三方库（Pillow 可有可无）。
"""

import hashlib
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import threading
import time
import zlib
from datetime import datetime

try:
    from PIL import Image
except Exception:  # pragma: no cover
    Image = None

APP_NAME = "image-gallery"
STATE_SCHEMA = "image-gallery-state-v1"
MARKS_SCHEMA = "gallery-wrong-marks-v1"

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")

DEFAULTS = {
    "title": "图片库",
    "host": "127.0.0.1",
    "port": 8199,
    "theme": "",           # "" = 跟随系统；dark / light
    "output_dir": "",      # 空 = 自动探测（插件用 ComfyUI output；独立服务查环境变量/相邻目录）
    "saved_dir": "",       # 收藏保存地址（copy/move 模式必填；favorites 模式可空）
    "save_mode": "favorites",  # favorites | copy | move
    "state_dir": "",       # 空 = 系统用户配置目录下的 image-gallery
    "group_by": "filename",    # filename | metadata
    "marks_file": "",      # 可选：把错误标记额外导出成 JSON 给外部工具读
    "engine_order": [],
    "workflow_labels": {},
    "setup_done": False,   # 首次打开是否已经问过「收藏保存地址」
}

_UP_TAG = re.compile(r"[-_]2944", re.I)
_COUNTER = re.compile(r"_\d{5}_?$")
_ENGINE_NUM = re.compile(r"(?:^|[_\-\s])(\d{2})(?:[_\-\s]|$)")
NEW_IDS = {
    "00": "L0", "13": "L1", "14": "L2",
    "26": "S1", "11": "L3", "01": "S2", "09": "S3",
}

_LOCK = threading.RLock()
_SIZE_CACHE = {}
_HASH_CACHE = {}
_META_CACHE = {}


class GalleryError(Exception):
    """给页面/接口看的人话错误。"""


# ---------------------------------------------------------------------------
# 路径 / 配置
# ---------------------------------------------------------------------------

def user_dir():
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
    elif sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, APP_NAME)


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _write_json_atomic(path, obj):
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    tmp = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


_WRITABLE_CACHE = {}


def _dir_writable(path):
    """目录能否建文件（某些受限环境里 AppData 不可写，需要兜底）。"""
    if not path:
        return False
    key = os.path.abspath(path)
    if key in _WRITABLE_CACHE:
        return _WRITABLE_CACHE[key]
    ok = False
    try:
        os.makedirs(key, exist_ok=True)
        probe = os.path.join(key, ".write-test-%d-%d" % (os.getpid(), threading.get_ident()))
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        try:
            os.remove(probe)
        except OSError:
            pass
        ok = True
    except OSError:
        ok = False
    _WRITABLE_CACHE[key] = ok
    return ok


def _data_dir(repo_dir=None):
    """可写的默认数据目录：用户配置目录优先，不可写时退到 <仓库>/data 或临时目录。"""
    ud = user_dir()
    if _dir_writable(ud):
        return ud
    if repo_dir:
        rd = os.path.join(repo_dir, "data")
        if _dir_writable(rd):
            return rd
    td = os.path.join(tempfile.gettempdir(), APP_NAME)
    _dir_writable(td)
    return td


_DETECT_CACHE = {}


def _fixed_drives():
    """Windows 固定磁盘根目录（跳过网络盘/光驱，避免卡顿）。"""
    if os.name != "nt":
        return []
    out = []
    try:
        import ctypes
        for c in "CDEFGHIJKLMNOPQRSTUVWXYZ":
            root = c + ":\\"
            try:
                if ctypes.windll.kernel32.GetDriveTypeW(root) == 3 and os.path.isdir(root):
                    out.append(root)
            except OSError:
                continue
    except Exception:
        return []
    return out


def _scan_common_drives():
    """在固定磁盘浅层目录找 ComfyUI 的 output（如 D:\\krea\\ComfyUI\\output）。"""
    skip = {
        "windows", "program files", "program files (x86)", "programdata", "users",
        "$recycle.bin", "system volume information", "perflogs", "msocache", "recovery",
        "documents and settings", "config.msi", "intel", "amd", "nvidia", "drivers",
        "tools", "node_modules", ".git",
    }
    for root in _fixed_drives():
        for p in (os.path.join(root, "ComfyUI", "output"),
                  os.path.join(root, "ComfyUI_windows_portable", "ComfyUI", "output")):
            if os.path.isdir(p):
                return os.path.abspath(p)
        try:
            names = os.listdir(root)
        except OSError:
            continue
        for name in sorted(names, key=str.lower):
            if name.startswith(".") or name.lower() in skip:
                continue
            top = os.path.join(root, name)
            if not os.path.isdir(top):
                continue
            for cand in (os.path.join(top, "ComfyUI", "output"),
                         os.path.join(top, "ComfyUI_windows_portable", "ComfyUI", "output")):
                if os.path.isdir(cand):
                    return os.path.abspath(cand)
    return ""


def _detect_output_dir_raw(repo_dir=None, default_output=None):
    """按可靠程度猜 ComfyUI 的 output 目录。"""
    if default_output and os.path.isdir(default_output):
        return os.path.abspath(default_output)
    for env in ("IMAGE_GALLERY_OUTPUT_DIR", "COMFYUI_OUTPUT_DIR"):
        v = os.environ.get(env)
        if v:
            p = os.path.abspath(os.path.expanduser(v))
            if os.path.isdir(p):
                return p
    for env in ("COMFYUI_ROOT", "COMFYUI_PATH"):
        v = os.environ.get(env)
        if v:
            base = os.path.abspath(os.path.expanduser(v))
            for p in (base if os.path.basename(base).lower() == "output" else "",
                      os.path.join(base, "output"),
                      os.path.join(base, "ComfyUI", "output")):
                if p and os.path.isdir(p):
                    return os.path.abspath(p)
    try:
        import folder_paths  # type: ignore
        p = folder_paths.get_output_directory()
        if p and os.path.isdir(p):
            return os.path.abspath(p)
    except Exception:
        pass
    cands = []
    if repo_dir:
        cands += [
            os.path.join(repo_dir, "..", "..", "output"),          # ComfyUI/custom_nodes/image-gallery
            os.path.join(repo_dir, "..", "ComfyUI", "output"),
            os.path.join(repo_dir, "..", "..", "ComfyUI", "output"),
        ]
    cands += [
        os.path.join(os.getcwd(), "output"),
        os.path.join(os.getcwd(), "ComfyUI", "output"),
        os.path.expanduser("~/ComfyUI/output"),
    ]
    for c in cands:
        if c and os.path.isdir(c):
            return os.path.abspath(c)
    found = _scan_common_drives()
    if found:
        return found
    return ""


def detect_output_dir(repo_dir=None, default_output=None):
    """检测 output 目录（5 秒短期缓存，避免每次请求都扫盘）。"""
    key = (repo_dir or "", default_output or "")
    now = time.time()
    hit = _DETECT_CACHE.get(key)
    if hit and now - hit[0] < 5.0:
        return hit[1]
    res = _detect_output_dir_raw(repo_dir, default_output)
    _DETECT_CACHE[key] = (now, res)
    return res


def _norm_bool(v):
    return bool(v)


def load_settings(repo_dir=None, config_path=None, default_output=None, overrides=None):
    """读 config.json；没有就生成一份默认配置。返回 settings dict。"""
    repo_dir = os.path.abspath(repo_dir) if repo_dir else os.path.dirname(os.path.abspath(__file__))
    overrides = overrides or {}

    chosen = ""
    explicit = False
    if config_path:
        chosen = os.path.abspath(os.path.expanduser(config_path))
        explicit = True
    else:
        env = os.environ.get("IMAGE_GALLERY_CONFIG")
        if env:
            chosen = os.path.abspath(os.path.expanduser(env))
            explicit = True
        elif os.path.isfile(os.path.join(repo_dir, "config.json")):
            chosen = os.path.join(repo_dir, "config.json")
        elif os.path.isfile(os.path.join(repo_dir, "data", "config.json")):
            chosen = os.path.join(repo_dir, "data", "config.json")
        elif os.path.isfile(os.path.join(user_dir(), "config.json")):
            chosen = os.path.join(user_dir(), "config.json")
        else:
            chosen = os.path.join(_data_dir(repo_dir), "config.json")

    created = False
    raw = {}
    if os.path.isfile(chosen):
        loaded = _read_json(chosen)
        if not isinstance(loaded, dict):
            raise GalleryError("配置文件不是合法的 JSON：%s" % chosen)
        raw = loaded
    else:
        raw = dict(DEFAULTS)
        detected = detect_output_dir(repo_dir, default_output)
        if detected:
            raw["output_dir"] = detected
        try:
            _write_json_atomic(chosen, raw)
            created = True
        except OSError:
            if not explicit:
                alt = os.path.join(_data_dir(repo_dir), "config.json")
                if os.path.abspath(alt) != os.path.abspath(chosen):
                    try:
                        chosen = alt
                        _write_json_atomic(chosen, raw)
                        created = True
                    except OSError:
                        pass
            # 实在写不了也先用默认值继续跑

    cfg = dict(DEFAULTS)
    for k in DEFAULTS:
        if k in raw:
            cfg[k] = raw[k]
    if "save_mode" not in raw and raw.get("saved_dir"):
        cfg["save_mode"] = "copy"
    for k, v in overrides.items():
        if v is not None and k in DEFAULTS:
            cfg[k] = v

    def _s(v):
        return "" if v is None else str(v).strip()

    cfg["title"] = _s(cfg.get("title")) or DEFAULTS["title"]
    cfg["host"] = _s(cfg.get("host")) or DEFAULTS["host"]
    try:
        cfg["port"] = int(cfg.get("port") or DEFAULTS["port"])
    except (TypeError, ValueError):
        cfg["port"] = DEFAULTS["port"]
    mode = _s(cfg.get("save_mode")).lower() or "favorites"
    if mode not in ("favorites", "copy", "move"):
        mode = "favorites"
    cfg["save_mode"] = mode
    group_by = _s(cfg.get("group_by")).lower() or "filename"
    if group_by not in ("filename", "metadata"):
        group_by = "filename"
    cfg["group_by"] = group_by

    theme = _s(cfg.get("theme")).lower()
    if theme not in ("", "dark", "light"):
        theme = ""
    cfg["theme"] = theme
    cfg["setup_done"] = bool(cfg.get("setup_done"))

    output_dir = _s(cfg.get("output_dir"))
    if output_dir:
        output_dir = os.path.abspath(os.path.expanduser(output_dir))
    else:
        output_dir = detect_output_dir(repo_dir, default_output)
    cfg["output_dir"] = output_dir

    saved_dir = _s(cfg.get("saved_dir"))
    if saved_dir:
        saved_dir = os.path.abspath(os.path.expanduser(saved_dir))
    cfg["saved_dir"] = saved_dir

    state_dir = _s(cfg.get("state_dir"))
    if state_dir:
        cfg["state_dir"] = os.path.abspath(os.path.expanduser(state_dir))
    else:
        cdir = os.path.dirname(chosen)
        if os.path.basename(cdir) == "data" and os.path.basename(os.path.dirname(cdir)) == os.path.basename(repo_dir):
            cfg["state_dir"] = cdir
        else:
            cfg["state_dir"] = _data_dir(repo_dir)

    mf = _s(cfg.get("marks_file"))
    cfg["marks_file"] = os.path.abspath(os.path.expanduser(mf)) if mf else ""

    if not isinstance(cfg.get("engine_order"), list):
        cfg["engine_order"] = []
    cfg["engine_order"] = [str(x) for x in cfg["engine_order"] if str(x).strip()]
    if not isinstance(cfg.get("workflow_labels"), dict):
        cfg["workflow_labels"] = {}

    config_error = ""
    if mode in ("copy", "move"):
        if not saved_dir:
            config_error = "save_mode=%s 需要在 config.json 里设置 saved_dir（成品库目录）。" % mode
        elif output_dir:
            o = os.path.realpath(output_dir)
            s = os.path.realpath(saved_dir)
            if o == s or s.startswith(o + os.sep) or o.startswith(s + os.sep):
                config_error = "saved_dir 不能和 output_dir 相同，也不能互相包含（会重复扫描/自循环）。"

    cfg.update({
        "repo_dir": repo_dir,
        "config_path": chosen,
        "config_created": created,
        "default_output": default_output or "",
        "state_path": os.path.join(cfg["state_dir"], "state.json"),
        "config_error": config_error,
    })
    return cfg


def client_config(settings):
    out = settings.get("output_dir") or ""
    detected = detect_output_dir(settings.get("repo_dir"), settings.get("default_output") or None)
    return {
        "title": settings["title"],
        "save_mode": settings["save_mode"],
        "group_by": settings["group_by"],
        "theme": settings.get("theme") or "",
        "setup_done": bool(settings.get("setup_done")),
        "output_ready": bool(out and os.path.isdir(out)),
        "detected_output_dir": detected,
        "engine_order": settings["engine_order"],
        "workflow_labels": settings["workflow_labels"],
    }


# ---------------------------------------------------------------------------
# 基础工具：图片大小 / 档位 / 文件名解析
# ---------------------------------------------------------------------------

def size_of(path, mtime=None):
    st = os.stat(path) if mtime is None else None
    mt = st.st_mtime if st is not None else mtime
    key = (path, mt)
    if key in _SIZE_CACHE:
        return _SIZE_CACHE[key]
    size = (0, 0)
    if Image is not None:
        try:
            with Image.open(path) as im:
                size = im.size
        except Exception:
            size = (0, 0)
    if size == (0, 0) and str(path).lower().endswith(".png"):
        try:
            with open(path, "rb") as fh:
                head = fh.read(24)
            if head[:8] == b"\x89PNG\r\n\x1a\n" and len(head) >= 24:
                size = struct.unpack(">II", head[16:24])
        except OSError:
            pass
    if len(_SIZE_CACHE) > 3000:
        _SIZE_CACHE.clear()
    _SIZE_CACHE[key] = size
    return size


def tier_of(w, h):
    L = max(w or 0, h or 0)
    if L <= 0:
        return ""
    if L < 2200:
        return "1k"
    if L < 3700:
        return "2k"
    if L < 7000:
        return "4k"
    return "8k"


def engine_of(name):
    """从文件名取工作流/引擎标号（新命名 L0_xxx / S1_xxx，或旧数字号走映射表）。"""
    stem = os.path.splitext(name)[0]
    m = re.match(r"^([LS]\d{1,2}b?)[-_]", stem, re.I)
    if m:
        return m.group(1).upper()
    stem = _UP_TAG.sub("", stem)
    stem = _COUNTER.sub("", stem).strip("_- ")
    m = _ENGINE_NUM.search(stem)
    if not m:
        return ""
    return NEW_IDS.get(m.group(1), m.group(1))


def base_of(name):
    stem = os.path.splitext(name)[0]
    stem = _UP_TAG.sub("", stem)
    stem = _COUNTER.sub("", stem)
    return stem.lower()


def resolve_output(settings, name, subfolder):
    root = settings.get("output_dir") or ""
    if not root or not name:
        return None
    name = str(name)
    sub = str(subfolder or "")
    if os.path.isabs(name) or os.path.isabs(sub):
        return None
    root_real = os.path.realpath(root)
    rel = os.path.join(sub.replace("/", os.sep), name)
    path = os.path.realpath(os.path.join(root_real, rel))
    if path != root_real and not path.startswith(root_real + os.sep):
        return None
    return path


def _now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# 状态：收藏 / 标记（state.json，按文件身份 name+subfolder+size+mtime 锁定）
# ---------------------------------------------------------------------------

def _empty_state():
    return {"schema": STATE_SCHEMA, "favorites": [], "marks": [], "updatedAt": ""}


def load_state(settings):
    data = _read_json(settings["state_path"])
    st = _empty_state()
    if isinstance(data, dict):
        if isinstance(data.get("favorites"), list):
            st["favorites"] = [x for x in data["favorites"] if isinstance(x, dict) and x.get("name")]
        if isinstance(data.get("marks"), list):
            st["marks"] = [x for x in data["marks"] if isinstance(x, dict) and x.get("name")]
    return st


def _sync_marks_file(settings, st, strict=False):
    mf = settings.get("marks_file") or ""
    if not mf:
        return
    payload = {
        "schema": MARKS_SCHEMA,
        "note": "由 image-gallery 自动维护的错误标记（config.json 的 marks_file 可改路径或留空关闭）。",
        "updatedAt": st.get("updatedAt") or _now_iso(),
        "marks": st.get("marks", []),
    }
    try:
        _write_json_atomic(mf, payload)
    except OSError as exc:
        if strict:
            raise GalleryError("marks_file 写入失败：%s" % exc)


def save_state(settings, st, strict_marks=False):
    st["schema"] = STATE_SCHEMA
    st["updatedAt"] = _now_iso()
    _write_json_atomic(settings["state_path"], st)
    _sync_marks_file(settings, st, strict=strict_marks)


def _entry_ident(e):
    return (
        str(e.get("name") or ""),
        str(e.get("subfolder") or ""),
        int(e.get("size") or 0),
        int(e.get("mtime") or 0),
    )


def _item_ident(name, sub, st):
    return (str(name), str(sub or ""), int(st.st_size), int(st.st_mtime))


def _stat_ident(path):
    if not path or not os.path.isfile(path):
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_size, int(st.st_mtime))


def prune_state(settings, st):
    """剔除已失效的收藏 / 标记（原图被删、改名或同名覆盖）。返回是否有改动。"""
    changed = False
    if not settings.get("output_dir") or not os.path.isdir(settings.get("output_dir") or ""):
        return False
    favs = []
    for fav in st.get("favorites", []):
        p = resolve_output(settings, fav.get("name"), fav.get("subfolder"))
        if _stat_ident(p) == (fav.get("size"), fav.get("mtime")):
            favs.append(fav)
        else:
            changed = True
    st["favorites"] = favs
    marks = []
    for m in st.get("marks", []):
        p = resolve_output(settings, m.get("name"), m.get("subfolder"))
        if _stat_ident(p) == (m.get("size"), m.get("mtime")):
            marks.append(m)
        else:
            changed = True
    st["marks"] = marks
    return changed


# ---------------------------------------------------------------------------
# 已存（copy/move 模式）：按内容判定，旧版改名/同名新图都不会串
# ---------------------------------------------------------------------------

def content_sig(path, st=None):
    if st is None:
        st = os.stat(path)
    key = (path, st.st_mtime_ns, st.st_size)
    sig = _HASH_CACHE.get(key)
    if sig is not None:
        return sig
    h = hashlib.sha1()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
    except OSError:
        return None
    sig = (st.st_size, h.hexdigest())
    if len(_HASH_CACHE) > 4000:
        _HASH_CACHE.clear()
    _HASH_CACHE[key] = sig
    return sig


def _saved_sigs(settings, out_sizes):
    sizes = set()
    sigs = set()
    root = settings.get("saved_dir") or ""
    if not root or not os.path.isdir(root):
        return sizes, sigs
    for dirpath, _dirs, files in os.walk(root):
        for fn in files:
            if not fn.lower().endswith(IMAGE_EXTS):
                continue
            path = os.path.join(dirpath, fn)
            try:
                st = os.stat(path)
            except OSError:
                continue
            sizes.add(st.st_size)
            if st.st_size in out_sizes:
                sig = content_sig(path, st)
                if sig:
                    sigs.add(sig)
    return sizes, sigs


# ---------------------------------------------------------------------------
# 元数据归组：读 ComfyUI 写进 PNG 的 prompt JSON
# ---------------------------------------------------------------------------

def _png_texts(path):
    out = {}
    try:
        with open(path, "rb") as fh:
            if fh.read(8) != b"\x89PNG\r\n\x1a\n":
                return out
            while True:
                head = fh.read(8)
                if len(head) < 8:
                    break
                length, ctype = struct.unpack(">I4s", head)
                if ctype == b"IDAT":
                    break  # ComfyUI 的 tEXt 在 IDAT 之前
                if length > 8 * 1024 * 1024:
                    break
                data = fh.read(length)
                fh.read(4)
                if ctype == b"tEXt":
                    k, sep, v = data.partition(b"\x00")
                    if sep:
                        out[k.decode("latin1", "replace")] = v.decode("utf-8", "replace")
                elif ctype == b"zTXt":
                    k, sep, rest = data.partition(b"\x00")
                    if sep and len(rest) > 1:
                        try:
                            out[k.decode("latin1", "replace")] = zlib.decompress(rest[1:]).decode("utf-8", "replace")
                        except Exception:
                            pass
    except OSError:
        pass
    return out


def _parse_prompt_graph(pr):
    def link_id(v):
        if isinstance(v, list) and v and isinstance(v[0], str) and v[0] in pr:
            return v[0]
        return None

    pos_roots, neg_roots = [], []
    for _nid, node in pr.items():
        if not isinstance(node, dict):
            continue
        inp = node.get("inputs") or {}
        t = link_id(inp.get("positive"))
        if t:
            pos_roots.append(t)
        t = link_id(inp.get("negative"))
        if t:
            neg_roots.append(t)

    def walk(roots, collect_text):
        seen, stack, texts = set(), list(roots), []
        while stack:
            nid = stack.pop()
            if nid in seen or nid not in pr:
                continue
            seen.add(nid)
            inp = (pr[nid] or {}).get("inputs") or {}
            for k, v in inp.items():
                if isinstance(v, list) and v and isinstance(v[0], str) and v[0] in pr:
                    stack.append(v[0])
                elif collect_text and k in ("text", "text_g", "text_l", "prompt", "positive_prompt") and isinstance(v, str) and v.strip():
                    texts.append(v.strip())
        return seen, texts

    _pos_seen, pos_texts = walk(pos_roots, True)
    neg_seen, _neg_texts = walk(neg_roots, False)
    prompt_text = ""
    if pos_texts:
        prompt_text = "\n".join(dict.fromkeys(pos_texts))
    else:
        cand = []
        for nid, node in pr.items():
            if nid in neg_seen or not isinstance(node, dict):
                continue
            inp = node.get("inputs") or {}
            for k in ("text", "text_g", "text_l"):
                v = inp.get(k)
                if isinstance(v, str) and v.strip():
                    cand.append(v.strip())
        if cand:
            prompt_text = max(cand, key=len)

    tokens, sampler_meta = [], []
    for _nid, node in pr.items():
        if not isinstance(node, dict):
            continue
        inp = node.get("inputs") or {}
        if isinstance(inp.get("lora_name"), str):
            w = inp.get("strength_model", inp.get("strength", 1.0))
            try:
                w = round(float(w), 2)
            except (TypeError, ValueError):
                w = 1.0
            tokens.append("lora:%s:%s" % (inp["lora_name"], w))
        for k in ("ckpt_name", "unet_name", "clip_name", "vae_name"):
            if isinstance(inp.get(k), str):
                tokens.append("%s:%s" % (k, inp[k]))
        if "positive" in inp and "negative" in inp:
            for k in ("sampler_name", "scheduler", "steps", "cfg"):
                if k in inp and isinstance(inp[k], (str, int, float)):
                    sampler_meta.append("%s:%s" % (k, inp[k]))
    sig_src = "|".join(sorted(set(tokens)) + sorted(set(sampler_meta)))
    workflow_id = ("W" + hashlib.sha1(sig_src.encode("utf-8")).hexdigest()[:4].upper()) if sig_src else ""

    out = {}
    if workflow_id:
        out["workflow_id"] = workflow_id
    text = re.sub(r"\s+", " ", prompt_text).strip()
    if text:
        tid = hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]
        short = text if len(text) <= 36 else text[:36].rstrip() + "… #" + tid[:4]
        out.update({"theme_id": tid, "theme": short})
    return out


def read_image_meta(path, st=None):
    """返回 {workflow_id, theme_id, theme}（拿不到就空 dict）。"""
    if not str(path).lower().endswith(".png"):
        return {}
    if st is None:
        try:
            st = os.stat(path)
        except OSError:
            return {}
    key = (path, st.st_mtime_ns, st.st_size)
    hit = _META_CACHE.get(key)
    if hit is not None:
        return dict(hit)
    meta = {}
    try:
        texts = _png_texts(path)
        raw = texts.get("prompt")
        if raw:
            pr = json.loads(raw)
            if isinstance(pr, dict):
                meta = _parse_prompt_graph(pr)
    except Exception:
        meta = {}
    if len(_META_CACHE) > 3000:
        _META_CACHE.clear()
    _META_CACHE[key] = meta
    return dict(meta)


# ---------------------------------------------------------------------------
# 列表 / 保存 / 取消收藏 / 标记 / 删除
# ---------------------------------------------------------------------------

def _require_ready(settings):
    err = settings.get("config_error")
    if err:
        raise GalleryError(err)
    root = settings.get("output_dir") or ""
    if not root:
        raise GalleryError("找不到 ComfyUI 的 output 目录：请在 config.json 设置 output_dir，或启动时加 --output <路径>。")
    if not os.path.isdir(root):
        raise GalleryError("output 目录不存在：%s（请检查 config.json 的 output_dir）" % root)


def list_payload(settings, limit=800):
    _require_ready(settings)
    root = settings["output_dir"]
    favorites_mode = settings["save_mode"] == "favorites"

    with _LOCK:
        st = load_state(settings)
        changed = prune_state(settings, st)
        if changed:
            save_state(settings, st)
        fav_idents = set(_entry_ident(x) for x in st["favorites"]) if favorites_mode else set()
        marks = [dict(m) for m in st["marks"]]

    raw = []
    out_sizes = set()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in filenames:
            if not fn.lower().endswith(IMAGE_EXTS):
                continue
            path = os.path.join(dirpath, fn)
            try:
                fst = os.stat(path)
            except OSError:
                continue
            sub = os.path.relpath(dirpath, root).replace("\\", "/")
            if sub == ".":
                sub = ""
            raw.append((fn, sub, path, fst))
            out_sizes.add(fst.st_size)

    sat_sizes, sat_sigs = (set(), set()) if favorites_mode else _saved_sigs(settings, out_sizes)

    meta_mode = settings.get("group_by") == "metadata"
    items = []
    for fn, sub, path, fst in raw:
        eng = engine_of(fn)
        if favorites_mode:
            saved = _item_ident(fn, sub, fst) in fav_idents
        else:
            sig = content_sig(path, fst) if fst.st_size in sat_sizes else None
            saved = sig in sat_sigs
        w, h = size_of(path, fst.st_mtime)
        item = {
            "name": fn,
            "subfolder": sub,
            "size": fst.st_size,
            "mtime": int(fst.st_mtime),
            "base": base_of(fn),
            "upscaled": bool(_UP_TAG.search(os.path.splitext(fn)[0])),
            "saved": saved,
            "w": w,
            "h": h,
            "tier": tier_of(w, h),
            "engine": eng,
        }
        if meta_mode:
            meta = read_image_meta(path, fst)
            if meta.get("workflow_id"):
                item["engine"] = meta["workflow_id"]
            if meta.get("theme_id"):
                item["theme_id"] = meta["theme_id"]
                item["theme"] = meta["theme"]
        items.append(item)

    items.sort(key=lambda x: x["mtime"], reverse=True)
    return {
        "ok": True,
        "files": items[:limit],
        "total": len(items),
        "output_dir": root,
        "saved_dir": settings.get("saved_dir") or "",
        "save_mode": settings["save_mode"],
        "marks": marks,
    }


def _resolve_existing(settings, name, subfolder):
    src = resolve_output(settings, name, subfolder)
    if not src or not os.path.isfile(src):
        raise GalleryError("找不到这张图：%s" % (name or ""))
    return src


def save_item(settings, name, subfolder=""):
    _require_ready(settings)
    name = str(name or "")
    sub = str(subfolder or "")
    mode = settings["save_mode"]
    with _LOCK:
        if mode == "favorites":
            src = _resolve_existing(settings, name, sub)
            st = load_state(settings)
            prune_state(settings, st)
            fst = os.stat(src)
            ident = _item_ident(name, sub, fst)
            if any(_entry_ident(x) == ident for x in st["favorites"]):
                return {"ok": True, "mode": mode, "already": True}
            st["favorites"].append({
                "name": name, "subfolder": sub,
                "size": fst.st_size, "mtime": int(fst.st_mtime),
                "favoritedAt": _now_iso(),
            })
            save_state(settings, st)
            return {"ok": True, "mode": mode}

        src = _resolve_existing(settings, name, sub)
        dst_dir = settings["saved_dir"]
        os.makedirs(dst_dir, exist_ok=True)
        stem, ext = os.path.splitext(os.path.basename(src))
        dst = os.path.join(dst_dir, stem + ext)
        n = 1
        while os.path.exists(dst):
            dst = os.path.join(dst_dir, "%s_%d%s" % (stem, n, ext))
            n += 1
        if mode == "move":
            shutil.move(src, dst)
        else:
            shutil.copy2(src, dst)
        return {"ok": True, "mode": mode, "to": dst}


def unsave_item(settings, name, subfolder=""):
    _require_ready(settings)
    name = str(name or "")
    sub = str(subfolder or "")
    mode = settings["save_mode"]
    if mode == "favorites":
        with _LOCK:
            st = load_state(settings)
            prune_state(settings, st)
            before = len(st["favorites"])
            st["favorites"] = [x for x in st["favorites"] if not (
                str(x.get("name") or "") == name and str(x.get("subfolder") or "") == sub
            )]
            removed = before - len(st["favorites"])
            if removed:
                save_state(settings, st)
            return {"ok": True, "removed": removed}

    if mode == "move":
        raise GalleryError("move 模式保存后原图已移走；如需取消收藏请直接到收藏保存地址里处理文件。")

    # copy 模式：把收藏目录里同内容的副本移到回收站（可还原）
    src = _resolve_existing(settings, name, sub)
    target = content_sig(src)
    saved_root = settings.get("saved_dir") or ""
    matches = []
    if saved_root and os.path.isdir(saved_root) and target:
        for dirpath, dirnames, filenames in os.walk(saved_root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for fn in filenames:
                if not fn.lower().endswith(IMAGE_EXTS):
                    continue
                p = os.path.join(dirpath, fn)
                try:
                    fst = os.stat(p)
                    if fst.st_size != target[0]:
                        continue
                    if content_sig(p, fst) == target:
                        matches.append(p)
                except OSError:
                    continue
    if not matches:
        raise GalleryError("收藏保存地址里没有找到这张图的副本")
    removed = 0
    last_how = ""
    for p in matches:
        try:
            last_how = _move_to_trash(settings, p)
            removed += 1
        except OSError:
            continue
    return {"ok": True, "removed": removed, "trash": last_how}


def mark_item(settings, data):
    _require_ready(settings)
    action = str(data.get("action") or "add").lower()
    with _LOCK:
        st = load_state(settings)
        prune_state(settings, st)
        marks = st["marks"]
        if action == "remove":
            key = str(data.get("key") or "")
            name = str(data.get("name") or "")
            sub = str(data.get("subfolder") or "")
            before = len(marks)
            if key:
                marks = [m for m in marks if m.get("key") != key]
            else:
                marks = [m for m in marks if not (m.get("name") == name and str(m.get("subfolder") or "") == sub)]
            st["marks"] = marks
            if len(marks) != before:
                save_state(settings, st, strict_marks=True)
            elif settings.get("marks_file"):
                _sync_marks_file(settings, st, strict=True)
            return {"ok": True, "removed": before - len(marks), "marks": marks}

        name = str(data.get("name") or "")
        sub = str(data.get("subfolder") or "")
        src = _resolve_existing(settings, name, sub)
        reason = str(data.get("reason") or "").strip()[:60]
        if not reason:
            raise GalleryError("请填写错误原因")
        fst = os.stat(src)
        key = str(data.get("key") or "")
        mark = {
            "key": key,
            "theme": str(data.get("theme") or ""),
            "engine": str(data.get("engine") or ""),
            "name": name,
            "subfolder": sub,
            "size": fst.st_size,
            "mtime": int(fst.st_mtime),
            "reason": reason,
            "markedAt": _now_iso(),
        }
        ident = _item_ident(name, sub, fst)
        marks = [m for m in marks if not ((key and m.get("key") == key) or _entry_ident(m) == ident)]
        marks.append(mark)
        st["marks"] = marks
        save_state(settings, st, strict_marks=True)
        return {"ok": True, "mark": mark, "marks": marks}


def _move_to_trash(settings, path):
    """删除进回收站：Windows 走资源管理器回收站，其它系统移到 state_dir/trash/。"""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class SHFILEOPSTRUCTW(ctypes.Structure):
                _fields_ = [
                    ("hwnd", wintypes.HWND),
                    ("wFunc", wintypes.UINT),
                    ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR),
                    ("fFlags", ctypes.c_uint16),
                    ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p),
                    ("lpszProgressTitle", wintypes.LPCWSTR),
                ]

            op = SHFILEOPSTRUCTW()
            op.wFunc = 3  # FO_DELETE
            op.pFrom = path + "\0\0"
            op.fFlags = 0x0040 | 0x0010 | 0x0004  # ALLOWUNDO | NOCONFIRMATION | SILENT
            res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
            if res == 0:
                return "recyclebin"
        except Exception:
            pass
    trash_dir = os.path.join(settings["state_dir"], "trash")
    os.makedirs(trash_dir, exist_ok=True)
    base = os.path.basename(path)
    dst = os.path.join(trash_dir, "%s_%s" % (time.strftime("%Y%m%d_%H%M%S"), base))
    n = 1
    while os.path.exists(dst):
        stem, ext = os.path.splitext(base)
        dst = os.path.join(trash_dir, "%s_%s_%d%s" % (time.strftime("%Y%m%d_%H%M%S"), stem, n, ext))
        n += 1
    shutil.move(path, dst)
    return "trash_dir"


def delete_output(settings, name, subfolder=""):
    _require_ready(settings)
    src = _resolve_existing(settings, name, subfolder)
    how = _move_to_trash(settings, src)
    with _LOCK:
        st = load_state(settings)
        if prune_state(settings, st):
            save_state(settings, st)
    return {"ok": True, "trash": how}


# ---------------------------------------------------------------------------
# 设置页 / 首次初始化 / 目录浏览 / 收藏地址迁移
# ---------------------------------------------------------------------------

def count_images(folder):
    n = 0
    if folder and os.path.isdir(folder):
        for dirpath, dirnames, filenames in os.walk(folder):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for fn in filenames:
                if fn.lower().endswith(IMAGE_EXTS):
                    n += 1
    return n


def settings_info(settings):
    out = settings.get("output_dir") or ""
    sv = settings.get("saved_dir") or ""
    detected = detect_output_dir(settings.get("repo_dir"), settings.get("default_output") or None)
    return {
        "ok": True,
        "title": settings["title"],
        "theme": settings.get("theme") or "",
        "output_dir": out,
        "saved_dir": sv,
        "save_mode": settings["save_mode"],
        "setup_done": bool(settings.get("setup_done")),
        "config_path": settings.get("config_path") or "",
        "state_dir": settings.get("state_dir") or "",
        "detected_output_dir": detected,
        "output_exists": bool(out and os.path.isdir(out)),
        "saved_exists": bool(sv and os.path.isdir(sv)),
        "saved_count": count_images(sv),
        "config_error": settings.get("config_error") or "",
        "group_by": settings.get("group_by") or "filename",
    }


def update_config(settings, updates):
    """把改动写回 config.json（保留其它字段），返回重新加载后的 settings。"""
    path = settings.get("config_path") or ""
    if not path:
        raise GalleryError("找不到配置文件路径")
    raw = _read_json(path)
    if not isinstance(raw, dict):
        raw = {}
    for k in DEFAULTS:
        if k not in raw and k in settings:
            raw[k] = settings[k]
    for k, v in updates.items():
        if k in DEFAULTS:
            raw[k] = v
    _write_json_atomic(path, raw)
    return load_settings(
        repo_dir=settings.get("repo_dir"),
        config_path=path,
        default_output=settings.get("default_output") or None,
    )


def save_settings(settings, data):
    """设置页保存。返回 {ok, need_migrate, old_saved_dir, new_saved_dir, old_count, settings}。"""
    old_saved = settings.get("saved_dir") or ""
    old_real = os.path.realpath(old_saved) if old_saved else ""

    mode = str(data.get("save_mode", settings.get("save_mode") or "favorites")).lower()
    if mode not in ("favorites", "copy", "move"):
        mode = "favorites"

    theme = str(data.get("theme", settings.get("theme") or "")).strip().lower()
    if theme not in ("", "dark", "light"):
        theme = ""

    title = settings.get("title") or DEFAULTS["title"]
    if data.get("title") is not None:
        title = str(data.get("title") or "").strip()[:40] or DEFAULTS["title"]

    if data.get("output_dir") is None:
        out_dir = settings.get("output_dir") or ""
    else:
        out_dir = str(data.get("output_dir") or "").strip()
        if out_dir:
            out_dir = os.path.abspath(os.path.expanduser(out_dir))
            if not os.path.isdir(out_dir):
                raise GalleryError("图片库路径不存在：%s" % out_dir)
        else:
            out_dir = detect_output_dir(settings.get("repo_dir"), settings.get("default_output") or None)

    if data.get("saved_dir") is None:
        saved_dir = old_saved
    else:
        saved_dir = str(data.get("saved_dir") or "").strip()
        if saved_dir:
            saved_dir = os.path.abspath(os.path.expanduser(saved_dir))

    if mode in ("copy", "move"):
        if not saved_dir:
            raise GalleryError("复制/移动到收藏地址需要先选择文件夹。")
        try:
            os.makedirs(saved_dir, exist_ok=True)
        except OSError as exc:
            raise GalleryError("创建收藏保存地址失败：%s" % exc)

    if mode in ("copy", "move") and out_dir and saved_dir:
        o = os.path.realpath(out_dir)
        s = os.path.realpath(saved_dir)
        if o == s or s.startswith(o + os.sep) or o.startswith(s + os.sep):
            raise GalleryError("收藏保存地址不能和图片库路径相同或互相包含。")

    new_saved = saved_dir
    new_real = os.path.realpath(new_saved) if new_saved else ""
    old_count = count_images(old_saved) if (old_real and new_real and old_real != new_real) else 0
    need_migrate = bool(old_count > 0 and old_real != new_real)

    fresh = update_config(settings, {
        "title": title,
        "theme": theme,
        "output_dir": out_dir or "",
        "saved_dir": new_saved,
        "save_mode": mode,
        "setup_done": True,
    })
    if fresh.get("config_error"):
        # 理论上前面校验过，兜底把错误抛给页面（配置已写入，会在设置页看到提示）
        pass
    return {
        "ok": True,
        "need_migrate": need_migrate,
        "old_saved_dir": old_saved if need_migrate else "",
        "new_saved_dir": new_saved,
        "old_count": old_count,
        "settings": settings_info(fresh),
    }


def setup_first_run(settings, data):
    """首次打开弹窗：可同时设置图片库路径 + 选收藏保存地址（copy）或跳过（favorites）。"""
    updates = {}
    out_raw = data.get("output_dir")
    if out_raw is not None and str(out_raw).strip():
        out_path = os.path.abspath(os.path.expanduser(str(out_raw).strip()))
        if not os.path.isdir(out_path):
            raise GalleryError("图片库路径不存在：%s" % out_path)
        updates["output_dir"] = out_path
    if data.get("skip"):
        updates.update({"save_mode": "favorites", "setup_done": True})
        fresh = update_config(settings, updates)
        return {"ok": True, "skipped": True, "settings": settings_info(fresh)}
    saved_dir = str(data.get("saved_dir") or "").strip()
    if not saved_dir:
        raise GalleryError("请先选择一个收藏保存地址。")
    payload = {"saved_dir": saved_dir, "save_mode": "copy"}
    if "output_dir" in updates:
        payload["output_dir"] = updates["output_dir"]
    res = save_settings(settings, payload)
    return {"ok": True, "skipped": False, "need_migrate": False, "settings": res["settings"]}


def migrate_saved_dir(settings, old_dir, new_dir):
    """把旧收藏地址里的图片迁移到新的收藏地址（保留子目录，重名用 _N 防覆盖）。"""
    old = os.path.abspath(os.path.expanduser(str(old_dir or "").strip()))
    new = os.path.abspath(os.path.expanduser(str(new_dir or "").strip()))
    if not old or not new or old == new:
        raise GalleryError("旧地址和新地址相同或为空。")
    cur = settings.get("saved_dir") or ""
    if not cur or os.path.realpath(new) != os.path.realpath(cur):
        raise GalleryError("新地址不是当前收藏保存地址。")
    if not os.path.isdir(old):
        raise GalleryError("旧地址不存在：%s" % old)
    os.makedirs(new, exist_ok=True)
    moved = skipped = failed = 0
    errors = []
    for dirpath, dirnames, filenames in os.walk(old):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        rel = os.path.relpath(dirpath, old)
        dst_dir = new if rel == "." else os.path.join(new, rel)
        for fn in filenames:
            if not fn.lower().endswith(IMAGE_EXTS):
                continue
            src = os.path.join(dirpath, fn)
            try:
                os.makedirs(dst_dir, exist_ok=True)
                dst = os.path.join(dst_dir, fn)
                if os.path.exists(dst):
                    try:
                        if content_sig(src) == content_sig(dst):
                            skipped += 1
                            continue
                    except OSError:
                        pass
                    stem, ext = os.path.splitext(fn)
                    n = 1
                    while os.path.exists(dst):
                        dst = os.path.join(dst_dir, "%s_%d%s" % (stem, n, ext))
                        n += 1
                shutil.move(src, dst)
                moved += 1
            except OSError as exc:
                failed += 1
                errors.append("%s: %s" % (fn, exc))
    return {"ok": True, "moved": moved, "skipped": skipped, "failed": failed, "errors": errors[:5]}


def browse_dirs(path=None):
    """设置页/首次弹窗的网页目录选择器：列出某个目录下的子文件夹。"""
    home = os.path.expanduser("~")
    p = str(path or "").strip()
    if not p:
        p = home
    p = os.path.abspath(os.path.expanduser(p))
    if not os.path.isdir(p):
        cur = p
        while cur and not os.path.isdir(cur):
            parent = os.path.dirname(cur)
            if parent == cur:
                break
            cur = parent
        p = cur if os.path.isdir(cur) else home
    dirs = []
    try:
        for name in os.listdir(p):
            if name.startswith("."):
                continue
            fp = os.path.join(p, name)
            try:
                if os.path.isdir(fp):
                    dirs.append({"name": name, "path": fp})
            except OSError:
                continue
    except OSError as exc:
        raise GalleryError("读不了这个目录：%s" % exc)
    dirs.sort(key=lambda x: x["name"].lower())
    parent = os.path.dirname(p)
    if parent == p:
        parent = ""
    drives = []
    if os.name == "nt":
        for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            d = c + ":\\"
            try:
                if os.path.isdir(d):
                    drives.append(d)
            except OSError:
                continue
    return {"ok": True, "path": p, "parent": parent, "dirs": dirs, "drives": drives, "sep": os.sep}
