"""多目标投递 / Dashboard API 无宿主回归测试。

运行： python3 test_multi_target.py
不依赖真实 ErisPulse / fastapi / Dashboard / 聊天平台。
"""

import asyncio
import json
import sys
import types


def _stub(name, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    sys.modules[name] = m
    return m


try:
    import ErisPulse  # noqa: F401
except ImportError:
    ep = _stub("ErisPulse")
    ep.sdk = _stub("ErisPulse.sdk")
    core = _stub("ErisPulse.Core")
    core.Bases = _stub("ErisPulse.Core.Bases", BaseModule=type("BaseModule", (), {}))
    core.Event = _stub("ErisPulse.Core.Event", command=lambda *a, **k: (lambda f: f))
    ep.Core = core

try:
    import fastapi  # noqa: F401
except ImportError:
    _stub("fastapi", Request=type("Request", (), {}))

from ErisPulse_GitHubWebhook import i18n  # noqa: E402
from ErisPulse_GitHubWebhook import state as state_mod  # noqa: E402
from ErisPulse_GitHubWebhook import api as api_mod  # noqa: E402
from ErisPulse_GitHubWebhook.utils import secret_hint  # noqa: E402
import ErisPulse_GitHubWebhook.Core as core_mod  # noqa: E402
from ErisPulse_GitHubWebhook import ui as ui_mod  # noqa: E402


failures = []


def check(name, cond, detail=""):
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" -> {detail}" if detail and not cond else ""))
    if not cond:
        failures.append(name)


# ---------------------------------------------------------------- fake 宿主


class FakeLogger:
    def get_child(self, name):
        return self

    def debug(self, *a, **k):
        pass

    def info(self, *a, **k):
        pass

    def warning(self, *a, **k):
        pass

    def error(self, *a, **k):
        pass


class FakeStorage:
    def __init__(self):
        self.d = {}

    def get(self, key, default=None):
        return self.d.get(key, default)

    def set(self, key, value):
        self.d[key] = value


class FakeConfig:
    def __init__(self, data):
        self.data = data

    def getConfig(self, name, default=None):
        return self.data.get(name, default)


class FakeSend:
    """adapter.Send 的替身；记录 Using / To / Text 调用链。"""

    def __init__(self, adapter, bot_id=None):
        self.adapter = adapter
        self.bot_id = bot_id
        self.calls = []

    def Using(self, bot_id):
        self.adapter.using_calls.append(bot_id)
        return FakeSend(self.adapter, bot_id)

    def To(self, target_type, target_id):
        return FakeTarget(self, target_type, target_id)


class FakeTarget:
    def __init__(self, send, target_type, target_id):
        self.send = send
        self.target_type = target_type
        self.target_id = target_id

    async def _record(self, method, payload):
        self.send.adapter.calls.append({
            "method": method,
            "target_type": self.target_type,
            "target_id": self.target_id,
            "bot_id": self.send.bot_id,
            "payload": payload,
        })
        if self.send.adapter.fail:
            raise RuntimeError("send failed")
        return True

    async def Text(self, text):
        return await self._record("Text", text)

    async def Html(self, text):
        return await self._record("Html", text)

    async def Markdown(self, text):
        return await self._record("Markdown", text)

    async def Image(self, data):
        return await self._record("Image", data)


class FakeAdapter:
    def __init__(self, platform, fail=False, sends=None, groups=None):
        self.platform = platform
        self.fail = fail
        self.calls = []
        self.using_calls = []
        self.sends = sends or ["Text"]
        self.groups = groups
        self.Send = FakeSend(self)
        if groups is not None:
            self.get_groups = lambda: self.groups

    def list_sends(self):
        return self.sends


class FakeAdapterManager:
    def __init__(self, adapters=None):
        self.adapters = adapters or {}

    def get(self, name):
        return self.adapters.get(name)

    def list_sends(self, name):
        adapter = self.adapters.get(name)
        return adapter.list_sends() if adapter else []


class FakeRouter:
    def __init__(self):
        self.routes = {}
        self.unregistered = []

    def register_http_route(self, module_name, path, handler, methods=None):
        for method in methods or []:
            self.routes[(path, method)] = handler

    def unregister_http_route(self, module_name, path):
        self.unregistered.append(path)
        for key in list(self.routes):
            if key[0] == path:
                del self.routes[key]


class FakeDashboard:
    def __init__(self):
        self.views = {}
        self.unregistered = []
        self.valid_tokens = {"good"}

    def register_view(self, **kwargs):
        self.views[kwargs["id"]] = kwargs

    def unregister_view(self, view_id):
        self.unregistered.append(view_id)
        self.views.pop(view_id, None)

    def verify_request(self, request):
        token = request.headers.get("Authorization", "").replace("Bearer ", "")
        return token in self.valid_tokens


class FakeSDK:
    def __init__(self, storage=None, dashboard=None, adapters=None, base_url="http://example.test",
                 transcript=None):
        self.logger = FakeLogger()
        self.storage = storage or FakeStorage()
        self.config = FakeConfig({
            "GitHubWebhook": {
                "base_url": base_url,
                "locale": "zh-CN",
                "history_ttl": 7,
                "state_ttl": 7 * 86400,
                "merge_window": 0,
                "error_ratelimit": 300,
                "max_history_records": 100,
                "render_card": False,
            }
        })
        self.adapter = FakeAdapterManager(adapters)
        self.router = FakeRouter()
        if dashboard is not None:
            self.Dashboard = dashboard
        if transcript is not None:
            self.transcript = transcript


class FakeTranscript:
    """sdk.transcript.recent 替身，记录调用参数。"""

    def __init__(self, records=None, error=None):
        self.records = records
        self.error = error
        self.calls = []

    def recent(self, seconds=None, limit=None, session_key=None):
        self.calls.append({"seconds": seconds, "limit": limit, "session_key": session_key})
        if self.error is not None:
            raise self.error
        return self.records


class FakeTranscriptPositional:
    """只接受位置参数的实现，用于验证 api 的 TypeError fallback。"""

    def __init__(self, records):
        self.records = records
        self.calls = []

    def recent(self, seconds, limit):
        self.calls.append({"seconds": seconds, "limit": limit})
        return self.records


class FakeReply:
    def __init__(self, text):
        self.text = text

    def get_text(self):
        return self.text


class FakeEvent:
    def __init__(self, replies, platform="qq", group_id="2002"):
        self.replies = list(replies)
        self.sent = []
        self.platform = platform
        self.group_id = group_id

    def is_group_message(self):
        return True

    def get_group_id(self):
        return self.group_id

    def get_user_id(self):
        return "user-1"

    def get_platform(self):
        return self.platform

    async def reply(self, message):
        self.sent.append(message)

    async def wait_reply(self, timeout=60):
        return FakeReply(self.replies.pop(0)) if self.replies else None


class FakeRequest:
    def __init__(self, headers=None, query=None, path=None, body=None):
        self.headers = headers or {}
        self.query_params = query or {}
        self.path_params = path or {}
        self._body = body

    async def json(self):
        return self._body


def make_main(storage=None, dashboard=None, adapters=None, transcript=None):
    sdk = FakeSDK(storage=storage, dashboard=dashboard, adapters=adapters,
                  transcript=transcript)
    core_mod.sdk = sdk
    i18n.set_locale("zh-CN")
    return core_mod.Main()


def auth_headers():
    return {"Authorization": "Bearer good"}


def body_of(resp):
    if isinstance(resp, dict):
        return resp
    return json.loads(getattr(resp, "body", b"{}").decode())


def status_of(resp):
    return getattr(resp, "status_code", 200)


def push_event():
    return {
        "ref": "refs/heads/main",
        "after": "a" * 40,
        "repository": {"full_name": "a/b"},
        "pusher": {"name": "alice"},
        "sender": {"login": "alice"},
        "commits": [{"id": "a" * 40, "message": "feat: x", "author": {"name": "alice"}}],
        "compare": "https://github.com/a/b/compare/a...b",
    }


V1_CONFIG = {
    "uuid": "ab12",
    "target_id": "1001",
    "target_type": "group",
    "platform": "qq",
    "repo": "a/b",
    "events": ["push"],
    "webhook_secret": "supersecret",
    "enabled": True,
    "created_at": 1,
}


# ---------------------------------------------------------------- 1. 迁移


def test_migration_idempotent():
    storage = FakeStorage()
    storage.set("github_webhook:configs", [json.loads(json.dumps(V1_CONFIG))])
    main = make_main(storage)

    asyncio.run(main._migrate_configs())
    config = storage.get("github_webhook:configs")[0]

    check("迁移: schema_version=2", config.get("schema_version") == 2)
    check("迁移: targets 来自旧三字段",
          config.get("targets") == [{
              "platform": "qq", "target_type": "group",
              "target_id": "1001", "bot_id": None,
          }], repr(config.get("targets")))
    check("迁移: 原 webhook 路径保持不变",
          config.get("webhook_path") == "/1001_ab12", config.get("webhook_path"))
    check("迁移: secret_hint 掩码",
          config.get("secret_hint") == "su…et", config.get("secret_hint"))
    check("迁移: 旧顶层字段保留",
          config.get("platform") == "qq" and config.get("target_id") == "1001"
          and config.get("target_type") == "group")

    snapshot = json.dumps(config, sort_keys=True)
    asyncio.run(main._migrate_configs())
    again = storage.get("github_webhook:configs")[0]
    check("迁移: 二次调用幂等", json.dumps(again, sort_keys=True) == snapshot)


# ---------------------------------------------------------------- 2. 旧命令


def test_add_command_writes_v2_structure():
    storage = FakeStorage()
    main = make_main(storage)
    event = FakeEvent(["a/b", "pr,workflow", "skip"])

    asyncio.run(main._handle_add_command(event))

    configs = storage.get("github_webhook:configs", [])
    check("旧命令: ghw_add 落库 1 条", len(configs) == 1, repr(configs))
    config = configs[0] if configs else {}
    check("旧命令: 事件别名归一",
          config.get("events") == ["pull_request", "workflow_run"], repr(config.get("events")))
    check("旧命令: 顶层字段仍可读",
          config.get("platform") == "qq" and config.get("target_id") == "2002"
          and config.get("target_type") == "group")
    check("旧命令: 写入 schema/targets/path",
          config.get("schema_version") == 2
          and isinstance(config.get("targets"), list) and len(config["targets"]) == 1
          and config.get("webhook_path", "").startswith("/2002_"))
    check("旧命令: 路由已注册",
          any(path == config.get("webhook_path") for path, _ in main.sdk.router.routes))


def test_list_command_uses_persisted_webhook_path():
    storage = FakeStorage()
    storage.set("github_webhook:configs", [{
        "uuid": "ab12", "schema_version": 2, "webhook_path": "/1001_ab12",
        "repo": "a/b", "events": ["push"], "webhook_secret": None,
        "enabled": True, "secret_hint": None,
        "platform": "qq", "target_type": "group", "target_id": "2002",
        "targets": [
            {"platform": "qq", "target_type": "group", "target_id": "2002", "bot_id": None},
        ],
    }])
    main = make_main(storage)
    event = FakeEvent([], group_id="2002")

    asyncio.run(main._handle_list_command(event))

    text = "\n".join(event.sent)
    check("旧命令: ghw_list 使用持久化 webhook_path",
          "/GitHubWebhook/1001_ab12" in text, text)
    check("旧命令: ghw_list 不用当前主目标重拼旧路径",
          "/GitHubWebhook/2002_ab12" not in text, text)

    storage.set("github_webhook:configs", [{
        "uuid": "old1", "target_id": "3003", "target_type": "group",
        "platform": "qq", "repo": "a/b", "events": ["push"],
        "webhook_secret": None, "enabled": True,
    }])
    main = make_main(storage)
    event = FakeEvent([], group_id="3003")

    asyncio.run(main._handle_list_command(event))

    text = "\n".join(event.sent)
    check("旧命令: ghw_list 兼容 v1 原路径格式",
          "/GitHubWebhook/3003_old1" in text, text)


# ---------------------------------------------------------------- 3. 多目标发送


def test_target_failure_isolation_and_bot():
    storage = FakeStorage()
    qq = FakeAdapter("qq", fail=True)
    tg = FakeAdapter("tg")
    main = make_main(storage, adapters={"qq": qq, "tg": tg})
    config = {
        "uuid": "cfg1", "schema_version": 2, "webhook_path": "/g1_cfg1",
        "repo": "a/b", "events": ["push"], "webhook_secret": None,
        "enabled": True, "secret_hint": None,
        "platform": "qq", "target_type": "group", "target_id": "g1",
        "targets": [
            {"platform": "qq", "target_type": "group", "target_id": "g1", "bot_id": "bot1"},
            {"platform": "tg", "target_type": "group", "target_id": "g2", "bot_id": None},
        ],
    }

    asyncio.run(main._send_single_event(config, "push", push_event(), "a/b"))

    check("多目标: 第一目标失败后第二目标仍收到",
          any(c["target_id"] == "g2" and c["method"] == "Text" for c in tg.calls),
          repr(tg.calls))
    check("多目标: 第一目标使用 bot_id",
          qq.using_calls and all(call == "bot1" for call in qq.using_calls),
          repr(qq.using_calls))
    check("多目标: 第二目标未误用 bot", tg.using_calls == [], repr(tg.using_calls))
    check("多目标: 失败目标尝试过发送", any(c["target_id"] == "g1" for c in qq.calls))
    check("多目标: 错误通知发往可用目标",
          any("处理失败" in str(c.get("payload", "")) or "Webhook" in str(c.get("payload", ""))
              for c in tg.calls if c["method"] == "Text"), repr(tg.calls))


def test_render_sends_image_with_core_signature():
    png = b"\x89PNG\r\n\x1a\nfake-card-bytes"
    adapter = FakeAdapter("qq", sends=["Html", "Markdown", "Text", "Image"])
    main = make_main(FakeStorage(), adapters={"qq": adapter})
    main.sdk.config.data["GitHubWebhook"]["render_card"] = True
    main.sdk.module = {
        "Takumi": types.SimpleNamespace(
            render_html=lambda document, **kwargs: png),
    }
    config = {
        "uuid": "render1", "schema_version": 2, "webhook_path": "/g1_render1",
        "repo": "a/b", "events": ["push"], "webhook_secret": None,
        "enabled": True, "secret_hint": None,
        "platform": "qq", "target_type": "group", "target_id": "g1",
        "targets": [
            {"platform": "qq", "target_type": "group", "target_id": "g1", "bot_id": None},
        ],
    }
    target = config["targets"][0]

    asyncio.run(main._send_to_target(config, target, "push", push_event(), "a/b"))

    images = [c for c in adapter.calls if c["method"] == "Image"]
    fallbacks = [c for c in adapter.calls if c["method"] in ("Html", "Markdown")]
    check("渲染: 卡片 PNG 按核心 Image(file) 签名发送",
          images and images[0]["payload"] == png, repr(adapter.calls))
    check("渲染: 发图成功不回退 Html/Markdown",
          not fallbacks, repr(fallbacks))


def _release_event(action, body, assets=None, release_id=4096):
    return {
        "action": action,
        "release": {
            "id": release_id,
            "tag_name": "v0.9.9",
            "body": body,
            "assets": assets or [],
        },
        "repository": {"full_name": "a/b"},
        "sender": {"login": "alice"},
    }


def _run_release_batch(events):
    async def runner():
        main = make_main(FakeStorage())
        calls = []

        async def capture(config, event_type, event_data, repo):
            calls.append({
                "event_type": event_type,
                "event_data": event_data,
                "repo": repo,
            })

        main._send_single_event = capture
        config = {"uuid": "rel1", "target_id": "g1", "repo": "a/b"}
        for event_data in events:
            await main._queue_event(config, "release", event_data, "a/b")
        await main._event_queue["rel1:a/b:release"]["task"]
        return calls

    return asyncio.run(runner())


def test_release_queue_preserves_published_over_edited():
    calls = _run_release_batch([
        _release_event("published", "published body", [{"name": "old.zip"}]),
        _release_event("released", "released body", [{"name": "released.zip"}]),
        _release_event("edited", "edited body", [{"name": "new.zip"}]),
    ])

    check("发布队列: 同一批只发送 1 次", len(calls) == 1, repr(calls))
    sent = calls[0] if calls else {}
    event_data = sent.get("event_data", {})
    release = event_data.get("release", {})
    check("发布队列: published 不被 edited 覆盖",
          sent.get("event_type") == "release"
          and event_data.get("action") == "published", repr(event_data))
    check("发布队列: release 数据取最新 edited",
          release.get("body") == "edited body"
          and release.get("assets") == [{"name": "new.zip"}], repr(release))


def test_release_queue_edited_only_keeps_latest():
    calls = _run_release_batch([
        _release_event("edited", "first edit", [{"name": "first.zip"}]),
        _release_event("edited", "second edit", [{"name": "second.zip"}]),
    ])

    check("发布队列: edited-only 只发送 1 次", len(calls) == 1, repr(calls))
    sent = calls[0] if calls else {}
    event_data = sent.get("event_data", {})
    release = event_data.get("release", {})
    check("发布队列: edited-only 保持最新 edited",
          event_data.get("action") == "edited"
          and release.get("body") == "second edit"
          and release.get("assets") == [{"name": "second.zip"}], repr(event_data))


def test_release_queue_does_not_promote_across_releases():
    calls = _run_release_batch([
        _release_event("published", "other release body",
                       [{"name": "other.zip"}], release_id=5000),
        _release_event("edited", "target release edit",
                       [{"name": "target.zip"}], release_id=4096),
    ])

    check("发布队列: 跨 release 只发送 1 次", len(calls) == 1, repr(calls))
    sent = calls[0] if calls else {}
    event_data = sent.get("event_data", {})
    release = event_data.get("release", {})
    check("发布队列: 其他 release 的 published 不提升当前 edited",
          event_data.get("action") == "edited", repr(event_data))
    check("发布队列: 当前 edited 的 release 数据保持",
          release.get("id") == 4096
          and release.get("body") == "target release edit"
          and release.get("assets") == [{"name": "target.zip"}], repr(release))


def test_secret_hint_short_secret_masked():
    for short in ("a", "ab", "abc", "abcd"):
        hint = secret_hint(short)
        check(f"掩码: 短 secret {short!r} 全量掩码",
              hint == "••••" and all(ch not in hint for ch in short), repr(hint))
    check("掩码: 长 secret 保留首尾 hint",
          secret_hint("supersecret") == "su…et", repr(secret_hint("supersecret")))


def test_state_keys_isolated_per_target():
    config = {
        "uuid": "cfg1", "repo": "a/b",
        "platform": "qq", "target_id": "g1", "target_type": "group",
        "targets": [
            {"platform": "qq", "target_type": "group", "target_id": "g1", "bot_id": None},
            {"platform": "tg", "target_type": "group", "target_id": "g2", "bot_id": None},
        ],
    }
    primary = state_mod.primary_target(config)
    extra = config["targets"][1]
    k1 = state_mod.state_key(config, primary)
    k2 = state_mod.state_key(config, extra)

    check("状态: 主目标沿用旧 key", k1 == "github_webhook:state:g1:a/b", k1)
    check("状态: 附加目标按 config 隔离",
          k2 == "github_webhook:state:cfg1:tg:group:g2:a/b", k2)

    storage = FakeStorage()
    s1 = state_mod.ObjectState(storage, key=k1)
    s2 = state_mod.ObjectState(storage, key=k2)
    s1.doc_mark("pr:1", "hash-1")
    check("状态: 主目标去重命中", s1.doc_seen("pr:1", "hash-1"))
    check("状态: 附加目标去重互不影响", not s2.doc_seen("pr:1", "hash-1"))


# ---------------------------------------------------------------- 4. Dashboard API


def _make_config(main, storage, targets=None):
    storage.set("github_webhook:configs", [])
    payload = {
        "repo": "a/b",
        "events": ["push"],
        "targets": targets or [
            {"platform": "qq", "target_type": "group", "target_id": "1001", "bot_id": None},
            {"platform": "tg", "target_type": "group", "target_id": "2002", "bot_id": "bot2"},
        ],
        "secret": "secret-value",
    }
    resp = asyncio.run(main.api.create_config(
        FakeRequest(headers=auth_headers(), body=payload)))
    return resp, storage.get("github_webhook:configs", [])


def test_api_auth_and_secret_masking():
    storage = FakeStorage()
    main = make_main(storage, dashboard=FakeDashboard())
    resp, configs = _make_config(main, storage)
    check("API: 创建返回 201", status_of(resp) == 201, repr(body_of(resp)))
    check("API: 创建落库带 schema/targets",
          configs and configs[0].get("schema_version") == 2
          and len(configs[0].get("targets", [])) == 2)
    config = configs[0]
    uuid = config["uuid"]

    unauth = asyncio.run(main.api.list_configs(FakeRequest(headers={})))
    check("API: 无 token 401", status_of(unauth) == 401, repr(body_of(unauth)))

    listed = asyncio.run(main.api.list_configs(FakeRequest(headers=auth_headers())))
    data = body_of(listed)
    public = (data.get("configs") or [{}])[0]
    check("API: 列表不带 webhook_secret",
          "webhook_secret" not in public and "webhook_secret" not in json.dumps(data))
    check("API: 列表展示掩码",
          public.get("secret_set") is True and public.get("secret_hint") == "se…ue",
          repr(public.get("secret_hint")))
    check("API: 列表包含 webhook_url",
          public.get("webhook_url", "").startswith("http://example.test/GitHubWebhook/"),
          public.get("webhook_url"))

    # 空串 = 保持不变
    upd = asyncio.run(main.api.update_config(FakeRequest(
        headers=auth_headers(), path={"uuid": uuid}, body={"secret": ""})))
    check("API: secret 空串保持不变", status_of(upd) == 200
          and configs[0]["webhook_secret"] == "secret-value")

    # generate 一次性返回明文，列表仍不含明文
    gen = asyncio.run(main.api.generate_secret(FakeRequest(
        headers=auth_headers(), path={"uuid": uuid})))
    gen_data = body_of(gen)
    check("API: secret 生成返回 43 字符",
          isinstance(gen_data.get("secret"), str) and len(gen_data["secret"]) == 43,
          repr(gen_data.get("secret")))
    check("API: secret 生成更新 hint",
          configs[0].get("secret_hint") == gen_data.get("secret_hint"))
    listed2 = body_of(asyncio.run(main.api.list_configs(FakeRequest(headers=auth_headers()))))
    check("API: 生成后列表仍无明文",
          gen_data["secret"] not in json.dumps(listed2))

    # __clear__ = 清除
    clr = asyncio.run(main.api.update_config(FakeRequest(
        headers=auth_headers(), path={"uuid": uuid}, body={"secret": "__clear__"})))
    check("API: __clear__ 清除 secret", status_of(clr) == 200
          and configs[0].get("webhook_secret") is None
          and configs[0].get("secret_hint") is None)


def test_api_update_is_atomic():
    storage = FakeStorage()
    main = make_main(storage, dashboard=FakeDashboard())
    _, configs = _make_config(main, storage)
    uuid = configs[0]["uuid"]

    def snapshot():
        return json.dumps(storage.get("github_webhook:configs"), sort_keys=True)

    pristine = json.loads(snapshot())

    invalid_cases = [
        ("repo 合法 + events 非法",
         {"repo": "c/d", "events": ["no-such-event"]}),
        ("repo 合法 + targets 非法",
         {"repo": "c/d", "targets": [{"platform": "qq"}]}),
        ("repo/events 合法 + targets 非法",
         {"repo": "c/d", "events": ["issues"], "targets": [{"platform": "qq"}]}),
    ]
    for label, payload in invalid_cases:
        storage.set("github_webhook:configs", json.loads(json.dumps(pristine)))
        before = snapshot()
        resp = asyncio.run(main.api.update_config(FakeRequest(
            headers=auth_headers(), path={"uuid": uuid}, body=payload)))
        check(f"API 原子更新: {label} 返回 400", status_of(resp) == 400,
              repr(body_of(resp)))
        check(f"API 原子更新: {label} 配置完全不变", snapshot() == before)

    storage.set("github_webhook:configs", json.loads(json.dumps(pristine)))
    expected_targets = [{
        "platform": "tg", "target_type": "group",
        "target_id": "3003", "bot_id": "bot3",
    }]
    ok = asyncio.run(main.api.update_config(FakeRequest(
        headers=auth_headers(), path={"uuid": uuid}, body={
            "repo": "c/d",
            "events": ["issues"],
            "targets": expected_targets,
        })))
    check("API 原子更新: 合法更新返回 200", status_of(ok) == 200, repr(body_of(ok)))
    stored = storage.get("github_webhook:configs", [])[0]
    check("API 原子更新: 合法更新写入 repo/events/targets",
          stored.get("repo") == "c/d" and stored.get("events") == ["issues"]
          and stored.get("targets") == expected_targets, repr(stored))
    check("API 原子更新: 顶层镜像同步主目标",
          stored.get("platform") == "tg" and stored.get("target_type") == "group"
          and stored.get("target_id") == "3003", repr(stored))
    check("API 原子更新: 响应返回新 targets",
          body_of(ok).get("config", {}).get("targets") == expected_targets,
          repr(body_of(ok)))
    check("API 原子更新: 合法更新后路由仍注册",
          any(path == stored.get("webhook_path")
              for path, _ in main.sdk.router.routes), repr(main.sdk.router.routes))


def test_api_dashboard_verify_used():
    storage = FakeStorage()
    dashboard = FakeDashboard()
    main = make_main(storage, dashboard=dashboard)
    bad = asyncio.run(main.api.list_configs(FakeRequest(
        headers={"Authorization": "Bearer bad"})))
    good = asyncio.run(main.api.list_configs(FakeRequest(
        headers={"Authorization": "Bearer good"})))
    check("API: Dashboard.verify_request 拒绝无效 token", status_of(bad) == 401)
    check("API: Dashboard.verify_request 接受有效 token", status_of(good) == 200)


def test_api_without_dashboard_rejected():
    storage = FakeStorage()
    main = make_main(storage)
    headers = {"Authorization": "Bearer any-non-empty-token"}

    listed = asyncio.run(main.api.list_configs(FakeRequest(headers=headers)))
    check("API: 无 Dashboard 配置 API 返回 503",
          status_of(listed) == 503, repr(body_of(listed)))
    check("API: 无 Dashboard 拒绝任意非空 token", status_of(listed) != 200)

    created = asyncio.run(main.api.create_config(FakeRequest(
        headers=headers,
        body={
            "repo": "a/b",
            "events": ["push"],
            "targets": [{"platform": "qq", "target_type": "group", "target_id": "1001"}],
        })))
    check("API: 无 Dashboard 写操作同样 503",
          status_of(created) == 503, repr(body_of(created)))
    check("API: 无 Dashboard 拒绝时不落库",
          storage.get("github_webhook:configs", []) == [])


def test_api_history_and_delete_keeps_data():
    storage = FakeStorage()
    main = make_main(storage, dashboard=FakeDashboard())
    resp, configs = _make_config(main, storage)
    config = configs[0]
    uuid = config["uuid"]

    # 直接写两份历史：主目标旧 key + 附加目标新 key
    storage.set("github_webhook:history:1001", {"a/b": [
        {"event_type": "push", "timestamp": 100, "data": {"x": 1}},
    ]})
    storage.set("github_webhook:history:tg:group:2002", {"a/b": [
        {"event_type": "issues", "timestamp": 200, "data": {"y": 2}},
    ]})

    h0 = body_of(asyncio.run(main.api.get_history(FakeRequest(
        headers=auth_headers(), path={"uuid": uuid}, query={"target": "0"}))))
    h1 = body_of(asyncio.run(main.api.get_history(FakeRequest(
        headers=auth_headers(), path={"uuid": uuid}, query={"target": "1"}))))
    check("API: 历史按目标隔离（主目标）",
          [r["event_type"] for r in h0.get("records", [])] == ["push"])
    check("API: 历史按目标隔离（附加目标）",
          [r["event_type"] for r in h1.get("records", [])] == ["issues"])
    check("API: 历史不返回 data",
          all("data" not in r for r in h0.get("records", []) + h1.get("records", [])))

    deleted = asyncio.run(main.api.delete_config(FakeRequest(
        headers=auth_headers(), path={"uuid": uuid})))
    check("API: 删除成功", status_of(deleted) == 200)
    check("API: 删除只移除配置", storage.get("github_webhook:configs") == [])
    check("API: 删除保留 history",
          "github_webhook:history:1001" in storage.d
          and "github_webhook:history:tg:group:2002" in storage.d)
    check("API: 删除注销 webhook 路由",
          config["webhook_path"] in main.sdk.router.unregistered,
          repr(main.sdk.router.unregistered))


def test_groups_best_effort():
    storage = FakeStorage()
    main = make_main(storage, dashboard=FakeDashboard(),
                     adapters={"qq": FakeAdapter("qq")})
    fallback = body_of(asyncio.run(main.api.get_groups(FakeRequest(
        headers=auth_headers(), query={"platform": "qq"}))))
    check("群列表: 无 API 时 supported=false 且 200",
          fallback.get("supported") is False and fallback.get("groups") == [])

    with_groups = FakeAdapter("qq", groups=[{"id": "g1", "name": "Group One"}])
    main2 = make_main(storage, dashboard=FakeDashboard(),
                      adapters={"qq": with_groups})
    data = body_of(asyncio.run(main2.api.get_groups(FakeRequest(
        headers=auth_headers(), query={"platform": "qq"}))))
    check("群列表: 有 API 时返回群",
          data.get("supported") is True
          and data.get("groups") == [{"id": "g1", "name": "Group One"}], repr(data))

    missing = body_of(asyncio.run(main.api.get_groups(FakeRequest(
        headers=auth_headers(), query={"platform": "nope"}))))
    check("群列表: 未知平台不 500", missing.get("supported") is False)


def test_sessions_api_auth_and_unsupported():
    storage = FakeStorage()
    dashboard = FakeDashboard()

    no_dashboard = make_main(storage)
    denied = asyncio.run(no_dashboard.api.get_sessions(FakeRequest(headers=auth_headers())))
    check("最近会话: 无 Dashboard 返回 503", status_of(denied) == 503, repr(body_of(denied)))

    main = make_main(storage, dashboard=dashboard)
    unauth = asyncio.run(main.api.get_sessions(FakeRequest(headers={})))
    check("最近会话: 无 token 401", status_of(unauth) == 401, repr(body_of(unauth)))
    bad_token = asyncio.run(main.api.get_sessions(FakeRequest(
        headers={"Authorization": "Bearer bad"})))
    check("最近会话: 无效 token 401", status_of(bad_token) == 401)

    missing = asyncio.run(main.api.get_sessions(FakeRequest(headers=auth_headers())))
    missing_data = body_of(missing)
    check("最近会话: transcript 缺失 supported=false 且 200",
          status_of(missing) == 200 and missing_data.get("supported") is False
          and missing_data.get("sessions") == [], repr(missing_data))

    broken = make_main(storage, dashboard=dashboard,
                       transcript=FakeTranscript(error=RuntimeError("boom")))
    broken_resp = asyncio.run(broken.api.get_sessions(FakeRequest(headers=auth_headers())))
    broken_data = body_of(broken_resp)
    check("最近会话: transcript 异常 supported=false 且 200",
          status_of(broken_resp) == 200 and broken_data.get("supported") is False
          and broken_data.get("sessions") == [], repr(broken_data))

    not_list = make_main(storage, dashboard=dashboard,
                         transcript=FakeTranscript(records={"unexpected": True}))
    not_list_resp = asyncio.run(not_list.api.get_sessions(FakeRequest(headers=auth_headers())))
    not_list_data = body_of(not_list_resp)
    check("最近会话: transcript 非 list supported=false 且 200",
          status_of(not_list_resp) == 200 and not_list_data.get("supported") is False
          and not_list_data.get("sessions") == [], repr(not_list_data))


def test_sessions_api_dedup_filter_and_privacy():
    records = [
        {"session_key": "qq:group:g1", "ts": 100, "text": "secret message", "meta": {"a": 1}},
        {"session_key": "qq:group:g1", "ts": 150, "text": "another secret", "meta": {"b": 2}},
        {"session_key": "tg:group:g2", "ts": 120, "text": "hi", "meta": {}},
        {"session_key": "qq:private:u1", "ts": 130, "text": "private text", "meta": {}},
        {"session_key": "malformed", "ts": 140, "text": "ignored", "meta": {}},
        {"session_key": "qq:group:", "ts": 145, "text": "ignored too", "meta": {}},
    ]
    transcript = FakeTranscript(records=records)
    main = make_main(FakeStorage(), dashboard=FakeDashboard(), transcript=transcript)

    resp = asyncio.run(main.api.get_sessions(FakeRequest(headers=auth_headers())))
    data = body_of(resp)
    sessions = data.get("sessions") or []
    by_id = {item.get("target_id"): item for item in sessions}

    check("最近会话: 默认只返回 group", status_of(resp) == 200
          and data.get("supported") is True and set(by_id) == {"g1", "g2"}, repr(data))
    check("最近会话: 按 session_key 去重并计数",
          by_id.get("g1", {}).get("message_count") == 2
          and by_id.get("g1", {}).get("last_ts") == 150, repr(by_id.get("g1")))
    check("最近会话: 字段仅 platform/type/id/last_ts/count",
          all(set(item) == {"platform", "target_type", "target_id", "last_ts", "message_count"}
              for item in sessions), repr(sessions))

    dumped = json.dumps(data)
    check("最近会话: 不泄露 text/meta/正文",
          '"text"' not in dumped and '"meta"' not in dumped
          and "secret message" not in dumped and "private text" not in dumped,
          dumped)

    check("最近会话: 防御性调用默认窗口与上限",
          transcript.calls and transcript.calls[0]["seconds"] == 7 * 86400
          and transcript.calls[0]["limit"] == 200, repr(transcript.calls))

    filtered = body_of(asyncio.run(main.api.get_sessions(FakeRequest(
        headers=auth_headers(), query={"platform": "qq"}))))
    check("最近会话: platform 过滤",
          [item["target_id"] for item in filtered.get("sessions", [])] == ["g1"],
          repr(filtered))

    users = body_of(asyncio.run(main.api.get_sessions(FakeRequest(
        headers=auth_headers(), query={"target_type": "user"}))))
    check("最近会话: target_type 过滤并归一 private->user",
          [item["target_id"] for item in users.get("sessions", [])] == ["u1"],
          repr(users))

    every = body_of(asyncio.run(main.api.get_sessions(FakeRequest(
        headers=auth_headers(), query={"target_type": "all"}))))
    check("最近会话: target_type=all 返回所有类型",
          {item["target_id"] for item in every.get("sessions", [])} == {"g1", "g2", "u1"},
          repr(every))


def test_sessions_api_malformed_timestamps():
    class BadFloat:
        def __float__(self):
            raise RuntimeError("boom")

    records = [
        {"session_key": "qq:group:g-int", "ts": 100},
        {"session_key": "qq:group:g-str", "ts": "160"},
        {"session_key": "qq:group:g-float", "ts": 150.5},
        {"session_key": "qq:group:g-none", "ts": None},
        {"session_key": "qq:group:g-text", "ts": "not-a-number"},
        {"session_key": "qq:group:g-huge", "ts": 10 ** 400},
        {"session_key": "qq:group:g-nan", "ts": float("nan")},
        {"session_key": "qq:group:g-inf", "ts": float("inf")},
        {"session_key": "qq:group:g-obj", "ts": BadFloat()},
        {"session_key": "qq:group:g-missing"},
    ]
    main = make_main(FakeStorage(), dashboard=FakeDashboard(),
                     transcript=FakeTranscript(records=records))
    resp = asyncio.run(main.api.get_sessions(FakeRequest(headers=auth_headers())))
    data = body_of(resp)
    sessions = data.get("sessions") or []
    by_id = {item.get("target_id"): item for item in sessions}

    check("最近会话: 畸形 timestamp 不导致 500",
          status_of(resp) == 200 and data.get("supported") is True
          and set(by_id) == {
              "g-int", "g-str", "g-float", "g-none", "g-text",
              "g-huge", "g-nan", "g-inf", "g-obj", "g-missing",
          }, repr(data))
    check("最近会话: 畸形 timestamp 回退安全值 0",
          all(by_id.get(target, {}).get("last_ts") == 0 for target in (
              "g-none", "g-text", "g-huge", "g-nan", "g-inf", "g-obj", "g-missing",
          )), repr(by_id))
    check("最近会话: 正常 int/float/字符串 timestamp 保持兼容",
          by_id.get("g-int", {}).get("last_ts") == 100
          and by_id.get("g-str", {}).get("last_ts") == 160
          and by_id.get("g-float", {}).get("last_ts") == 150.5, repr(by_id))
    try:
        json.dumps(data, allow_nan=False)
        finite = True
    except ValueError:
        finite = False
    check("最近会话: 响应 JSON 不含 NaN/Infinity", finite, repr(data))


def test_sessions_api_normalize_failure_returns_200():
    main = make_main(FakeStorage(), dashboard=FakeDashboard(),
                     transcript=FakeTranscript(records=[{"session_key": "qq:group:g1"}]))
    original = api_mod._normalize_sessions

    def boom(records):
        raise RuntimeError("normalize boom")

    api_mod._normalize_sessions = boom
    try:
        resp = asyncio.run(main.api.get_sessions(FakeRequest(headers=auth_headers())))
    finally:
        api_mod._normalize_sessions = original
    data = body_of(resp)
    check("最近会话: 归一化异常时仍返回 200 + 空列表",
          status_of(resp) == 200 and data.get("supported") is False
          and data.get("sessions") == [], repr(data))


def test_sessions_api_positional_fallback():
    transcript = FakeTranscriptPositional([
        {"session_key": "qq:group:g9", "ts": 10, "text": "x", "meta": {}},
    ])
    main = make_main(FakeStorage(), dashboard=FakeDashboard(), transcript=transcript)
    resp = asyncio.run(main.api.get_sessions(FakeRequest(headers=auth_headers())))
    data = body_of(resp)
    check("最近会话: 关键字参数 TypeError 时回退位置参数",
          data.get("supported") is True
          and [item["target_id"] for item in data.get("sessions", [])] == ["g9"],
          repr(data))
    check("最近会话: 回退调用仍传 default 窗口/limit",
          transcript.calls == [{"seconds": 7 * 86400, "limit": 200}],
          repr(transcript.calls))


def test_ui_sessions_and_copy_controls():
    js = ui_mod.JS
    check("UI: 请求插件自己的 sessions API", "/api/sessions" in js)
    check("UI: 加载最近会话函数", "ghwLoadSessions" in js and "ghwState.sessions" in js)
    check("UI: 目标行含最近会话下拉",
          "ghw-t-session" in js and "ghwOnSessionPick" in js
          and "ghwSessionValue" in js)
    check("UI: 手动 ID 输入保留",
          "ghw-t-id" in js and "手动输入" in js and "ghwCollectTargets" in js)
    check("UI: 不再生成旧群聊选择下拉",
          "ghw-t-group" not in js and "选择群聊" not in js
          and "ghwLoadGroups" not in js and "ghwOnGroupPick" not in js
          and "/api/groups" not in js)
    check("UI: 最近会话仍走 /api/sessions",
          "ghwLoadSessions" in js and "/api/sessions" in js)
    check("UI: 编辑旧目标时回填并匹配会话",
          "ghwPreserveSession" in js and "target.target_id" in js)
    check("UI: 列表 URL 复制按钮使用 data-url",
          "ghwCopyUrl" in js and 'data-url="' in js
          and "ghwEsc(config.webhook_url)" in js)
    check("UI: 复制 fallback 使用 textarea + execCommand",
          "document.execCommand('copy')" in js and "createElement('textarea')" in js)
    check("UI: 复制成功显示短暂状态",
          "ghwCopyStatus" in js and "已复制" in js)
    check("UI: secret 一次性复制仍可用",
          "data-copy=" in js and "ghwCopyData(this)" in js
          and "ghwCopyData" in js and "getAttribute('data-copy')" in js)




def test_lifecycle_routes_and_view():
    storage = FakeStorage()
    storage.set("github_webhook:configs", [json.loads(json.dumps(V1_CONFIG))])
    dashboard = FakeDashboard()
    main = make_main(storage, dashboard=dashboard)

    asyncio.run(main.on_load(None))
    check("生命周期: 迁移后注册旧路径路由",
          ("/1001_ab12", "POST") in main.sdk.router.routes,
          repr(list(main.sdk.router.routes)))
    check("生命周期: 注册 Dashboard 视窗",
          "GitHubWebhook" in dashboard.views)
    check("生命周期: 注册 Dashboard API",
          any(path == "/api/configs" for path, _ in main.sdk.router.routes))
    check("生命周期: 注册 sessions API",
          ("/api/sessions", "GET") in main.sdk.router.routes)

    asyncio.run(main.on_unload(None))
    check("生命周期: 注销 webhook 路由", "/1001_ab12" in main.sdk.router.unregistered)
    check("生命周期: 注销 API 路由", "/api/configs" in main.sdk.router.unregistered)
    check("生命周期: 注销 sessions API", "/api/sessions" in main.sdk.router.unregistered)
    check("生命周期: 注销 view", "GitHubWebhook" in dashboard.unregistered)


def test_load_without_dashboard():
    storage = FakeStorage()
    main = make_main(storage)
    asyncio.run(main.on_load(None))
    check("无 Dashboard: 模块仍能加载", main.sdk is not None)
    asyncio.run(main.on_unload(None))
    check("无 Dashboard: 卸载不崩", True)


# ---------------------------------------------------------------- 执行

for test in [
    test_migration_idempotent,
    test_add_command_writes_v2_structure,
    test_list_command_uses_persisted_webhook_path,
    test_target_failure_isolation_and_bot,
    test_render_sends_image_with_core_signature,
    test_release_queue_preserves_published_over_edited,
    test_release_queue_edited_only_keeps_latest,
    test_release_queue_does_not_promote_across_releases,
    test_state_keys_isolated_per_target,
    test_secret_hint_short_secret_masked,
    test_api_auth_and_secret_masking,
    test_api_update_is_atomic,
    test_api_dashboard_verify_used,
    test_api_without_dashboard_rejected,
    test_api_history_and_delete_keeps_data,
    test_groups_best_effort,
    test_sessions_api_auth_and_unsupported,
    test_sessions_api_dedup_filter_and_privacy,
    test_sessions_api_malformed_timestamps,
    test_sessions_api_normalize_failure_returns_200,
    test_sessions_api_positional_fallback,
    test_ui_sessions_and_copy_controls,
    test_lifecycle_routes_and_view,
    test_load_without_dashboard,
]:
    try:
        test()
    except Exception as exc:
        print(f"[ERROR] {test.__name__}: {exc!r}")
        failures.append(test.__name__)

print()
if failures:
    print(f"共 {len(failures)} 项失败: {failures}")
    sys.exit(1)
print("全部通过")
