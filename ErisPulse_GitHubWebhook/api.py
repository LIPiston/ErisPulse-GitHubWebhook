"""Dashboard API：多目标配置的增删改查、secret 生成、历史与群列表。

所有 handler 必须通过 ``verify_request``（Dashboard 未加载时使用指南中的
防御性 token fallback）。响应中永远不包含 ``webhook_secret`` 明文。
"""

import inspect
import math
import re
import secrets

from .i18n import t
from .state import config_targets, history_key
from .utils import generate_uuid_short, secret_hint

try:  # 宿主有 fastapi 时使用真实响应类型
    from fastapi.responses import JSONResponse
except Exception:  # pragma: no cover - 无宿主测试替身

    class JSONResponse(dict):
        def __init__(self, content=None, status_code=200):
            super().__init__(content or {})
            self.status_code = status_code


_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_TARGET_TYPES = {"group", "user", "channel", "guild", "thread", "global"}
_GROUP_METHODS = ("get_groups", "get_group_list", "get_chat_list")
_DETAIL_TYPE_ALIASES = {
    "group": "group",
    "private": "user",
    "dm": "user",
    "user": "user",
    "channel": "channel",
    "guild": "guild",
    "thread": "thread",
}
_DEFAULT_SESSION_SECONDS = 7 * 86400
_MAX_SESSION_LIMIT = 200

API_PATHS = [
    "/api/configs",
    "/api/configs/{uuid}",
    "/api/configs/{uuid}/secret/generate",
    "/api/configs/{uuid}/history",
    "/api/groups",
    "/api/sessions",
]


class DashboardAPI:
    def __init__(self, module):
        self._m = module

    # ------------------------------------------------------------ 基础工具

    def _verify(self, request):
        """校验配置 API 请求，返回 None 表示通过，否则返回错误响应。

        Dashboard 存在时必须调用 ``Dashboard.verify_request`` 严格校验；
        Dashboard 不存在时配置 API 不可用，直接返回 503，绝不能用
        “任意非空 Authorization 即放行”的 fallback。
        """
        dashboard = getattr(self._m.sdk, "Dashboard", None)
        if dashboard is None:
            return self._json(
                {"error": "Dashboard 未加载，配置 API 不可用"},
                status=503,
            )
        try:
            allowed = bool(dashboard.verify_request(request))
        except Exception:
            allowed = False
        if not allowed:
            return self._unauthorized()
        return None

    def _json(self, data, status=200):
        return JSONResponse(data, status_code=status)

    def _error(self, status, key, **kwargs):
        return self._json({"error": t(key, **kwargs)}, status=status)

    def _unauthorized(self):
        return self._error(401, "api.unauthorized")

    async def _payload(self, request):
        try:
            body = request.json()
            if inspect.isawaitable(body):
                body = await body
            return body if isinstance(body, dict) else None
        except Exception:
            return None

    def _param(self, request, key, default=None):
        params = getattr(request, "query_params", None)
        if params is None:
            return default
        try:
            return params.get(key, default)
        except Exception:
            return default

    # ------------------------------------------------------------ 路由注册

    def register_routes(self, router):
        routes = [
            ("/api/configs", ["GET"], self.list_configs),
            ("/api/configs", ["POST"], self.create_config),
            ("/api/configs/{uuid}", ["PUT"], self.update_config),
            ("/api/configs/{uuid}", ["DELETE"], self.delete_config),
            ("/api/configs/{uuid}/secret/generate", ["POST"], self.generate_secret),
            ("/api/configs/{uuid}/history", ["GET"], self.get_history),
            ("/api/groups", ["GET"], self.get_groups),
            ("/api/sessions", ["GET"], self.get_sessions),
        ]
        for path, methods, handler in routes:
            router.register_http_route(
                module_name="GitHubWebhook",
                path=path,
                handler=handler,
                methods=methods,
            )

    def unregister_routes(self, router):
        for path in API_PATHS:
            try:
                router.unregister_http_route("GitHubWebhook", path)
            except Exception:
                pass

    # ------------------------------------------------------------ 序列化

    def _public_config(self, config):
        base_url = (self._m.config.get("base_url") or "").rstrip("/")
        path = self._m.webhook_path_for(config)
        return {
            "uuid": config.get("uuid"),
            "repo": config.get("repo", ""),
            "events": list(config.get("events") or []),
            "enabled": bool(config.get("enabled", True)),
            "created_at": config.get("created_at"),
            "targets": config_targets(config),
            "schema_version": 2,
            "webhook_path": path,
            "webhook_url": f"{base_url}/GitHubWebhook{path}" if path else "",
            "secret_set": bool(config.get("webhook_secret")),
            "secret_hint": config.get("secret_hint"),
        }

    def _find(self, configs, uuid):
        for index, config in enumerate(configs):
            if config.get("uuid") == uuid:
                return index, config
        return None, None

    # ------------------------------------------------------------ 校验

    def _normalize_events(self, events):
        if isinstance(events, str):
            events = [part.strip() for part in events.split(",")]
        if not isinstance(events, list) or not events:
            return None
        result = []
        for event in events:
            name = str(event).strip().lower()
            canonical = self._m.EVENT_ALIASES.get(name)
            if canonical is None:
                return None
            if canonical not in result:
                result.append(canonical)
        return result or None

    def _normalize_targets(self, targets):
        if not isinstance(targets, list) or not targets:
            return None
        result = []
        for target in targets:
            if not isinstance(target, dict):
                return None
            platform = str(target.get("platform") or "").strip()
            target_id = str(target.get("target_id") or "").strip()
            target_type = str(target.get("target_type") or "group").strip() or "group"
            bot_id = target.get("bot_id")
            bot_id = str(bot_id).strip() if bot_id not in (None, "") else None
            if not platform or not target_id or target_type not in _TARGET_TYPES:
                return None
            result.append({
                "platform": platform,
                "target_type": target_type,
                "target_id": target_id,
                "bot_id": bot_id,
            })
        return result

    def _mirror(self, config):
        primary = config_targets(config)[0]
        config["platform"] = primary.get("platform")
        config["target_type"] = primary.get("target_type")
        config["target_id"] = primary.get("target_id")

    # ------------------------------------------------------------ handlers

    async def list_configs(self, request):
        denied = self._verify(request)
        if denied is not None:
            return denied
        configs = self._m.storage.get("github_webhook:configs", []) or []
        return self._json({"configs": [self._public_config(c) for c in configs]})

    async def create_config(self, request):
        denied = self._verify(request)
        if denied is not None:
            return denied
        payload = await self._payload(request)
        if payload is None:
            return self._error(400, "api.bad_json")

        repo = str(payload.get("repo") or "").strip()
        if not _REPO_RE.match(repo):
            return self._error(400, "api.bad_repo")
        events = self._normalize_events(payload.get("events"))
        if events is None:
            return self._error(400, "api.bad_events")
        targets = self._normalize_targets(payload.get("targets"))
        if targets is None:
            return self._error(400, "api.bad_targets")

        secret = payload.get("secret")
        secret = str(secret) if secret not in (None, "") else None

        async with self._m._configs_lock:
            configs = self._m.storage.get("github_webhook:configs", []) or []
            uuid_short = generate_uuid_short(4)
            while any(c.get("uuid") == uuid_short for c in configs):
                uuid_short = generate_uuid_short(4)
            primary = targets[0]
            config = {
                "schema_version": 2,
                "uuid": uuid_short,
                "webhook_path": f"/{primary['target_id']}_{uuid_short}",
                "repo": repo,
                "events": events,
                "webhook_secret": secret,
                "secret_hint": secret_hint(secret),
                "enabled": True,
                "created_at": _now(),
                "targets": targets,
                "platform": primary["platform"],
                "target_type": primary["target_type"],
                "target_id": primary["target_id"],
                "render": None,
                "notify": {},
                "bot_allow": [],
            }
            configs.append(config)
            self._m.storage.set("github_webhook:configs", configs)

        await self._m._register_route(config)
        return self._json({"config": self._public_config(config)}, status=201)

    async def update_config(self, request):
        denied = self._verify(request)
        if denied is not None:
            return denied
        uuid = (getattr(request, "path_params", {}) or {}).get("uuid")
        payload = await self._payload(request)
        if payload is None:
            return self._error(400, "api.bad_json")

        async with self._m._configs_lock:
            configs = self._m.storage.get("github_webhook:configs", []) or []
            index, config = self._find(configs, uuid)
            if config is None:
                return self._error(404, "api.not_found")

            repo = events = targets = None
            if "repo" in payload:
                repo = str(payload.get("repo") or "").strip()
                if not _REPO_RE.match(repo):
                    return self._error(400, "api.bad_repo")
            if "events" in payload:
                events = self._normalize_events(payload.get("events"))
                if events is None:
                    return self._error(400, "api.bad_events")
            if "targets" in payload:
                targets = self._normalize_targets(payload.get("targets"))
                if targets is None:
                    return self._error(400, "api.bad_targets")

            # 全部校验通过后再整体应用，避免任一字段非法时留下部分更新。
            updated = dict(config)
            if repo is not None:
                updated["repo"] = repo
            if events is not None:
                updated["events"] = events
            if targets is not None:
                updated["targets"] = targets
            if "enabled" in payload:
                updated["enabled"] = bool(payload.get("enabled"))

            # secret：省略/空串=不变；"__clear__"=清除；其他=覆盖
            if "secret" in payload:
                secret = payload.get("secret")
                if secret == "__clear__":
                    updated["webhook_secret"] = None
                elif secret not in (None, ""):
                    updated["webhook_secret"] = str(secret)
            updated["secret_hint"] = secret_hint(updated.get("webhook_secret"))
            updated["schema_version"] = 2
            updated.setdefault("webhook_path", self._m.webhook_path_for(updated))
            self._mirror(updated)
            configs[index] = updated
            config = updated
            self._m.storage.set("github_webhook:configs", configs)

        path = self._m.webhook_path_for(config)
        if config.get("enabled"):
            await self._m._register_route(config)
        else:
            self._m._unregister_route(path)
        return self._json({"config": self._public_config(config)})

    async def delete_config(self, request):
        denied = self._verify(request)
        if denied is not None:
            return denied
        uuid = (getattr(request, "path_params", {}) or {}).get("uuid")

        async with self._m._configs_lock:
            configs = self._m.storage.get("github_webhook:configs", []) or []
            index, config = self._find(configs, uuid)
            if config is None:
                return self._error(404, "api.not_found")
            path = self._m.webhook_path_for(config)
            configs.pop(index)
            self._m.storage.set("github_webhook:configs", configs)

        # 仅移除配置/活动路由；按需求保留 history / state 数据，便于审计与回滚。
        self._m._unregister_route(path)
        return self._json({"success": True})

    async def generate_secret(self, request):
        denied = self._verify(request)
        if denied is not None:
            return denied
        uuid = (getattr(request, "path_params", {}) or {}).get("uuid")
        secret = secrets.token_urlsafe(32)

        async with self._m._configs_lock:
            configs = self._m.storage.get("github_webhook:configs", []) or []
            index, config = self._find(configs, uuid)
            if config is None:
                return self._error(404, "api.not_found")
            config["webhook_secret"] = secret
            config["secret_hint"] = secret_hint(secret)
            configs[index] = config
            self._m.storage.set("github_webhook:configs", configs)

        # 明文仅在此响应中出现一次，前端应提示用户立即复制。
        return self._json({"secret": secret, "secret_hint": config["secret_hint"]})

    async def get_history(self, request):
        denied = self._verify(request)
        if denied is not None:
            return denied
        uuid = (getattr(request, "path_params", {}) or {}).get("uuid")
        configs = self._m.storage.get("github_webhook:configs", []) or []
        _, config = self._find(configs, uuid)
        if config is None:
            return self._error(404, "api.not_found")

        targets = config_targets(config)
        try:
            target_index = int(self._param(request, "target", 0) or 0)
            limit = int(self._param(request, "limit", 20) or 20)
            offset = int(self._param(request, "offset", 0) or 0)
        except (TypeError, ValueError):
            return self._error(400, "api.bad_paging")
        if target_index < 0 or target_index >= len(targets):
            return self._error(400, "api.bad_target")
        limit = max(1, min(limit, 100))
        offset = max(0, offset)

        key = history_key(config, targets[target_index])
        all_history = self._m.storage.get(key, {}) or {}
        records = list(all_history.get(config.get("repo", ""), []) or [])
        records.reverse()
        page = records[offset:offset + limit]
        return self._json({
            "records": [
                {
                    "event_type": record.get("event_type", "unknown"),
                    "timestamp": record.get("timestamp", 0),
                }
                for record in page
            ],
            "total": len(records),
            "offset": offset,
            "limit": limit,
            "target": target_index,
        })

    async def get_groups(self, request):
        denied = self._verify(request)
        if denied is not None:
            return denied
        platform = self._param(request, "platform", "") or ""
        groups = await self._query_groups(str(platform))
        if groups is None:
            # 平台/宿主不提供群列表 API：best-effort 失败，前端退回手动输入。
            return self._json({"groups": [], "supported": False})
        return self._json({"groups": groups, "supported": True})

    async def get_sessions(self, request):
        """返回最近消息中的去重会话，供 Dashboard 目标行快速选择。

        仅返回 platform/target_type/target_id/last_ts/message_count，绝不返回
        消息正文或 meta。transcript API 缺失/异常/返回非 list 时返回 200 +
        supported=false，让前端继续使用手动填写。
        """
        denied = self._verify(request)
        if denied is not None:
            return denied

        target_type = str(self._param(request, "target_type", "group") or "group").strip().lower()
        platform = str(self._param(request, "platform", "") or "").strip()
        try:
            seconds = int(self._param(request, "seconds", _DEFAULT_SESSION_SECONDS)
                          or _DEFAULT_SESSION_SECONDS)
        except (TypeError, ValueError):
            seconds = _DEFAULT_SESSION_SECONDS
        seconds = max(60, min(seconds, 90 * 86400))
        try:
            limit = int(self._param(request, "limit", _MAX_SESSION_LIMIT) or _MAX_SESSION_LIMIT)
        except (TypeError, ValueError):
            limit = _MAX_SESSION_LIMIT
        limit = max(1, min(limit, _MAX_SESSION_LIMIT))

        records = await self._recent_messages(seconds, limit)
        if records is None:
            return self._json({"sessions": [], "supported": False})

        try:
            sessions = _normalize_sessions(records)
        except Exception:
            # 单条畸形记录不应让整个最近会话 API 变成 500。
            return self._json({"sessions": [], "supported": False})
        if target_type and target_type != "all":
            sessions = [item for item in sessions if item["target_type"] == target_type]
        if platform:
            sessions = [item for item in sessions if item["platform"] == platform]
        sessions.sort(key=lambda item: item.get("last_ts") or 0, reverse=True)
        return self._json({"sessions": sessions, "supported": True})

    async def _recent_messages(self, seconds, limit):
        """防御性调用 sdk.transcript.recent，失败统一返回 None。"""
        transcript = getattr(self._m.sdk, "transcript", None)
        recent = getattr(transcript, "recent", None)
        if not callable(recent):
            return None
        try:
            result = recent(seconds=seconds, limit=limit)
        except TypeError:
            # 兼容不接受关键字参数的真实/旧版实现。
            try:
                result = recent(seconds, limit)
            except Exception:
                return None
        except Exception:
            return None
        try:
            if inspect.isawaitable(result):
                result = await result
        except Exception:
            return None
        if not isinstance(result, list):
            return None
        return result

    async def _query_groups(self, platform):
        if not platform:
            return None
        try:
            adapter = self._m.sdk.adapter.get(platform)
        except Exception:
            return None
        if adapter is None:
            return None
        for name in _GROUP_METHODS:
            method = getattr(adapter, name, None)
            if not callable(method):
                continue
            try:
                result = method()
                if inspect.isawaitable(result):
                    result = await result
                return _normalize_groups(result)
            except Exception:
                continue
        return None


def _normalize_groups(result):
    if isinstance(result, dict):
        for key in ("groups", "data", "list", "items"):
            if isinstance(result.get(key), list):
                result = result[key]
                break
        else:
            return []
    if not isinstance(result, list):
        return []
    groups = []
    for item in result:
        if isinstance(item, dict):
            gid = item.get("id", item.get("group_id", item.get("chat_id")))
            if gid is None:
                continue
            name = item.get("name") or item.get("title") or str(gid)
            groups.append({"id": str(gid), "name": str(name)})
        elif item is not None:
            groups.append({"id": str(item), "name": str(item)})
    return groups


def _normalize_timestamp(value):
    """把任意来源的时间戳归一化为有限的 int/float，无法解析时回退 0。"""
    try:
        timestamp = float(value)
    except Exception:
        return 0
    if not math.isfinite(timestamp):
        return 0
    if timestamp.is_integer():
        return int(timestamp)
    return timestamp


def _normalize_sessions(records):
    """把 transcript 记录按 session_key 聚合为去重会话，忽略正文与 meta。"""
    sessions = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        key = record.get("session_key")
        if not isinstance(key, str):
            continue
        parts = key.split(":", 2)
        if len(parts) != 3:
            continue
        platform, detail_type, target_id = (part.strip() for part in parts)
        if not platform or not target_id:
            continue
        detail_type = detail_type.lower()
        target_type = _DETAIL_TYPE_ALIASES.get(detail_type, detail_type)
        if not target_type:
            continue

        timestamp = _normalize_timestamp(record.get("ts", record.get("timestamp", 0)))

        ident = (platform, target_type, target_id)
        session = sessions.get(ident)
        if session is None:
            sessions[ident] = {
                "platform": platform,
                "target_type": target_type,
                "target_id": target_id,
                "last_ts": timestamp,
                "message_count": 1,
            }
        else:
            session["message_count"] += 1
            if timestamp > session["last_ts"]:
                session["last_ts"] = timestamp
    return list(sessions.values())


def _now():
    import time

    return int(time.time())
