"""Dashboard 视窗注入内容（纯字符串，不依赖 Dashboard 也能导入）。"""

VIEW_ID = "GitHubWebhook"
LOADER = "loadGitHubWebhookView"

ICON_SVG = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
    'stroke-linecap="round" stroke-linejoin="round">'
    '<path d="M9 19c-5 1.5-5-2.5-7-3m14 6v-3.87a3.37 3.37 0 0 0-.94-2.61'
    'c3.14-.35 6.44-1.54 6.44-7A5.44 5.44 0 0 0 20 4.77 5.07 5.07 0 0 0 19.91 1'
    'S18.73.65 16 2.48a13.38 13.38 0 0 0-7 0C6.27.65 5.09 1 5.09 1A5.07 5.07 0 0 0 5 4.77'
    'a5.44 5.44 0 0 0-1.5 3.78c0 5.42 3.3 6.61 6.44 7A3.37 3.37 0 0 0 9 18.13V22"/>'
    '</svg>'
)

HTML = """
<h1 class="page-title">GitHub Webhook</h1>
<p class="ghw-sub">一条固定的 Webhook 链接接收 GitHub 事件，并独立投递到多个跨平台目标。单个目标失败不会阻断其他目标。</p>

<div class="card">
    <div class="card-header">
        <span>配置列表</span>
        <button class="btn btn-primary" onclick="ghwOpenCreate()">新建配置</button>
    </div>
    <div class="card-body">
        <div id="ghw-list" class="ghw-list">加载中...</div>
    </div>
</div>

<div class="card" id="ghw-form-card" style="display:none">
    <div class="card-header"><span id="ghw-form-title">新建配置</span></div>
    <div class="card-body">
        <div class="ghw-field">
            <label>仓库</label>
            <input id="ghw-repo" class="ghw-input" placeholder="owner/name">
        </div>
        <div class="ghw-field">
            <label>监听事件</label>
            <div id="ghw-events" class="ghw-events"></div>
        </div>
        <div class="ghw-field">
            <label>投递目标 <span class="ghw-muted">最近会话（可选）/ 手动输入</span></label>
            <div id="ghw-targets"></div>
            <button class="btn btn-secondary ghw-mt" onclick="ghwAddTargetRow()">+ 添加目标</button>
        </div>
        <div class="ghw-field">
            <label>Webhook Secret</label>
            <div class="ghw-row">
                <input id="ghw-secret" type="password" class="ghw-input" placeholder="留空保持不变 / 输入新值">
                <button class="btn btn-secondary" onclick="ghwGenerateSecret()">生成</button>
                <span id="ghw-secret-hint" class="ghw-muted"></span>
            </div>
            <div id="ghw-secret-once" class="ghw-secret-once" style="display:none"></div>
        </div>
        <div class="ghw-actions">
            <button class="btn btn-primary" onclick="ghwSave()">保存</button>
            <button class="btn btn-secondary" onclick="ghwCloseForm()">取消</button>
            <span id="ghw-form-msg" class="ghw-msg"></span>
        </div>
    </div>
</div>

<div class="card" id="ghw-history-card" style="display:none">
    <div class="card-header">
        <span id="ghw-history-title">接收历史</span>
        <button class="btn btn-secondary" onclick="ghwCloseHistory()">关闭</button>
    </div>
    <div class="card-body">
        <div class="ghw-row ghw-mb">
            <select id="ghw-history-target" class="ghw-input" onchange="ghwReloadHistory()"></select>
            <button class="btn btn-secondary" onclick="ghwReloadHistory()">刷新</button>
        </div>
        <div id="ghw-history-list" class="ghw-list"></div>
    </div>
</div>
"""

JS = """
var GHW_EVENTS = [
    ["push", "Push"],
    ["issues", "Issues"],
    ["pull_request", "Pull Request"],
    ["release", "Release"],
    ["star", "Star"],
    ["fork", "Fork"],
    ["workflow_run", "Workflow"],
    ["issue_comment", "Comment"],
    ["pull_request_review", "Review"]
];
var GHW_TYPES = ["group", "user", "channel", "guild", "thread", "global"];
var ghwState = {
    adapters: [],
    configs: [],
    sessions: [],
    editing: null,
    eventPicker: null,
    eventSet: new Set(),
    historyConfig: null,
    historyOffset: 0
};

function ghwToken() {
    return localStorage.getItem('__ep_tk__') || '';
}

function ghwHeaders(json) {
    var headers = { 'Authorization': 'Bearer ' + ghwToken() };
    if (json) headers['Content-Type'] = 'application/json';
    return headers;
}

async function ghwApi(path, options) {
    options = options || {};
    options.headers = Object.assign({}, options.headers || {}, ghwHeaders(!!options.body));
    var resp = await fetch('/GitHubWebhook' + path, options);
    var text = await resp.text();
    var data = {};
    try { data = text ? JSON.parse(text) : {}; } catch (e) { data = { error: text }; }
    if (!resp.ok) throw new Error((data && data.error) || ('HTTP ' + resp.status));
    return data;
}

function ghwEsc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (ch) {
        return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
    });
}

async function loadGitHubWebhookView() {
    ghwResetForm();
    await ghwLoadAdapters();
    await ghwLoadSessions();
    await ghwLoadConfigs();
}

async function ghwLoadAdapters() {
    try {
        var resp = await fetch('/Dashboard/api/adapters', { headers: ghwHeaders(false) });
        var data = await resp.json();
        ghwState.adapters = (data && data.adapters) || [];
    } catch (e) {
        ghwState.adapters = [];
    }
}

async function ghwLoadSessions() {
    try {
        var data = await ghwApi('/api/sessions?target_type=group&limit=200');
        ghwState.sessions = (data && data.sessions) || [];
    } catch (e) {
        ghwState.sessions = [];
    }
}

async function ghwLoadConfigs() {
    var host = document.getElementById('ghw-list');
    if (!host) return;
    host.textContent = '加载中...';
    try {
        var data = await ghwApi('/api/configs');
        ghwState.configs = data.configs || [];
        if (!ghwState.configs.length) {
            host.innerHTML = '<div class="ghw-empty">还没有配置，点击右上角「新建配置」。</div>';
            return;
        }
        host.innerHTML = ghwState.configs.map(function (config) {
            var targets = (config.targets || []).map(function (target) {
                return '<span class="ghw-badge">' + ghwEsc(target.platform) + ':' +
                    ghwEsc(target.target_type) + ':' + ghwEsc(target.target_id) +
                    (target.bot_id ? ' · bot ' + ghwEsc(target.bot_id) : '') + '</span>';
            }).join(' ');
            var secret = config.secret_set ? ('已设置 ' + ghwEsc(config.secret_hint || '')) : '未设置';
            return '<div class="ghw-item">' +
                '<div class="ghw-item-main">' +
                '<div class="ghw-item-title">' + ghwEsc(config.repo) + '</div>' +
                '<div class="ghw-muted">' + ghwEsc((config.events || []).join(', ')) + ' · ' +
                (config.enabled ? '启用' : '禁用') + ' · secret ' + secret + '</div>' +
                '<div class="ghw-targets">' + targets + '</div>' +
                '<div class="ghw-url-row">' +
                '<span class="ghw-url">' + ghwEsc(config.webhook_url || '') + '</span>' +
                (config.webhook_url
                    ? '<button class="btn btn-secondary ghw-copy" data-url="' + ghwEsc(config.webhook_url) +
                      '" onclick="ghwCopyUrl(this)">复制</button>'
                    : '') +
                '</div>' +
                '</div>' +
                '<div class="ghw-item-actions">' +
                '<button class="btn btn-secondary" onclick="ghwOpenEdit(\\'' + ghwEsc(config.uuid) + '\\')">编辑</button>' +
                '<button class="btn btn-secondary" onclick="ghwShowHistory(\\'' + ghwEsc(config.uuid) + '\\')">历史</button>' +
                '<button class="btn btn-danger" onclick="ghwDelete(\\'' + ghwEsc(config.uuid) + '\\',\\'' + ghwEsc(config.repo) + '\\')">删除</button>' +
                '</div></div>';
        }).join('');
    } catch (e) {
        host.innerHTML = '<div class="ghw-error">加载失败: ' + ghwEsc(e.message) + '</div>';
    }
}

function ghwResetForm() {
    ghwState.editing = null;
    var card = document.getElementById('ghw-form-card');
    if (card) card.style.display = 'none';
    var repo = document.getElementById('ghw-repo');
    if (repo) repo.value = '';
    var secret = document.getElementById('ghw-secret');
    if (secret) secret.value = '';
    var hint = document.getElementById('ghw-secret-hint');
    if (hint) hint.textContent = '';
    var once = document.getElementById('ghw-secret-once');
    if (once) { once.style.display = 'none'; once.textContent = ''; }
    var msg = document.getElementById('ghw-form-msg');
    if (msg) msg.textContent = '';
    var targets = document.getElementById('ghw-targets');
    if (targets) targets.innerHTML = '';
    ghwInitEvents([]);
}

function ghwOpenCreate() {
    ghwResetForm();
    document.getElementById('ghw-form-title').textContent = '新建配置';
    document.getElementById('ghw-form-card').style.display = '';
    ghwAddTargetRow({ target_type: 'group' });
}

function ghwOpenEdit(uuid) {
    var config = null;
    ghwState.configs.forEach(function (item) { if (item.uuid === uuid) config = item; });
    if (!config) return;
    ghwResetForm();
    ghwState.editing = config;
    document.getElementById('ghw-form-title').textContent = '编辑 ' + config.repo;
    document.getElementById('ghw-form-card').style.display = '';
    document.getElementById('ghw-repo').value = config.repo || '';
    ghwInitEvents(config.events || []);
    (config.targets || []).forEach(function (target) { ghwAddTargetRow(target); });
    if (!(config.targets || []).length) ghwAddTargetRow({ target_type: 'group' });
    var hint = document.getElementById('ghw-secret-hint');
    if (hint) hint.textContent = config.secret_set ? ('当前: ' + (config.secret_hint || '已设置')) : '未设置';
}

function ghwCloseForm() {
    var card = document.getElementById('ghw-form-card');
    if (card) card.style.display = 'none';
}

function ghwInitEvents(selected) {
    ghwState.eventSet = new Set(selected || []);
    ghwState.eventPicker = null;
    var host = document.getElementById('ghw-events');
    if (!host) return;
    host.innerHTML = '';
    if (window.EP && typeof EP.createMultiSelect === 'function') {
        try {
            ghwState.eventPicker = EP.createMultiSelect({
                host: host,
                items: GHW_EVENTS.map(function (item) { return item[0]; }),
                selected: ghwState.eventSet,
                placeholder: '选择事件',
                searchPlaceholder: '搜索事件...',
                selectAll: '全选',
                clear: '清除',
                onChange: function () {}
            });
            return;
        } catch (e) {
            ghwState.eventPicker = null;
            host.innerHTML = '';
        }
    }
    GHW_EVENTS.forEach(function (item) {
        var label = document.createElement('label');
        label.className = 'ghw-check';
        var box = document.createElement('input');
        box.type = 'checkbox';
        box.value = item[0];
        box.checked = ghwState.eventSet.has(item[0]);
        box.onchange = function () {
            if (box.checked) ghwState.eventSet.add(item[0]);
            else ghwState.eventSet.delete(item[0]);
        };
        label.appendChild(box);
        label.appendChild(document.createTextNode(' ' + item[1]));
        host.appendChild(label);
    });
}

function ghwSelectedEvents() {
    if (ghwState.eventPicker && typeof ghwState.eventPicker.getSelected === 'function') {
        try { return Array.from(ghwState.eventPicker.getSelected()); } catch (e) {}
    }
    return Array.from(ghwState.eventSet);
}

function ghwPlatformOptions(selected) {
    var seen = {};
    var options = '<option value="">-- 平台 --</option>';
    ghwState.adapters.forEach(function (adapter) {
        seen[adapter.platform] = true;
        options += '<option value="' + ghwEsc(adapter.platform) + '"' +
            (adapter.platform === selected ? ' selected' : '') + '>' +
            ghwEsc(adapter.platform) + (adapter.running ? '' : ' (未运行)') + '</option>';
    });
    if (selected && !seen[selected]) {
        options += '<option value="' + ghwEsc(selected) + '" selected>' + ghwEsc(selected) + '</option>';
    }
    return options;
}

function ghwTypeOptions(selected) {
    return GHW_TYPES.map(function (type) {
        return '<option value="' + type + '"' + (type === selected ? ' selected' : '') + '>' + type + '</option>';
    }).join('');
}

function ghwBotOptions(platform, selected) {
    var options = '<option value="">默认 Bot</option>';
    var found = false;
    ghwState.adapters.forEach(function (adapter) {
        if (adapter.platform !== platform) return;
        (adapter.bots || []).forEach(function (bot) {
            var botId = bot.bot_id == null ? '' : String(bot.bot_id);
            if (!botId) return;
            if (botId === selected) found = true;
            options += '<option value="' + ghwEsc(botId) + '"' +
                (botId === selected ? ' selected' : '') + '>' + ghwEsc(botId) + '</option>';
        });
    });
    if (selected && !found) {
        options += '<option value="' + ghwEsc(selected) + '" selected>手填: ' + ghwEsc(selected) + '</option>';
    }
    return options;
}

function ghwAddTargetRow(target) {
    target = target || {};
    var host = document.getElementById('ghw-targets');
    if (!host) return;
    var row = document.createElement('div');
    row.className = 'ghw-target-row';
    row.innerHTML =
        '<select class="ghw-input ghw-t-platform" onchange="ghwOnTargetPlatform(this)">' +
        ghwPlatformOptions(target.platform || '') + '</select>' +
        '<select class="ghw-input ghw-t-type" onchange="ghwOnTargetType(this)">' +
        ghwTypeOptions(target.target_type || 'group') + '</select>' +
        '<select class="ghw-input ghw-t-session" title="最近会话（可选）" onchange="ghwOnSessionPick(this)">' +
        '<option value="">最近会话（可选）</option></select>' +
        '<input class="ghw-input ghw-t-id" placeholder="手动输入 群/用户 ID（可手填）" value="' + ghwEsc(target.target_id || '') + '">' +
        '<select class="ghw-input ghw-t-bot">' + ghwBotOptions(target.platform || '', target.bot_id || '') + '</select>' +
        '<button class="btn btn-danger" onclick="this.parentNode.remove()">移除</button>';
    host.appendChild(row);
    ghwRefreshSessions(row);
    if (target.target_id) ghwPreserveSession(row, target);
}

function ghwOnTargetPlatform(select) {
    var row = select.parentNode;
    var bot = row.querySelector('.ghw-t-bot');
    if (bot) bot.innerHTML = ghwBotOptions(select.value, '');
    ghwRefreshSessions(row);
}

function ghwOnTargetType(select) {
    ghwRefreshSessions(select.parentNode);
}

function ghwSessionValue(session) {
    return JSON.stringify([session.platform, session.target_type, session.target_id]);
}

function ghwRefreshSessions(row) {
    var select = row.querySelector('.ghw-t-session');
    if (!select) return;
    var platformEl = row.querySelector('.ghw-t-platform');
    var typeEl = row.querySelector('.ghw-t-type');
    var platform = platformEl ? platformEl.value : '';
    var type = typeEl ? typeEl.value : 'group';

    select.innerHTML = '';
    var placeholder = document.createElement('option');
    placeholder.value = '';
    placeholder.textContent = '最近会话（可选）';
    select.appendChild(placeholder);

    var count = 0;
    (ghwState.sessions || []).forEach(function (session) {
        if (platform && session.platform !== platform) return;
        if (type && session.target_type !== type) return;
        count++;
        var option = document.createElement('option');
        option.value = ghwSessionValue(session);
        var label = session.platform + ':' + session.target_type + ':' + session.target_id;
        if (session.message_count) label += ' (' + session.message_count + ' 条)';
        option.textContent = label;
        select.appendChild(option);
    });
    if (!count) placeholder.textContent = '最近会话（可选，无匹配，可手填）';
}

function ghwPreserveSession(row, target) {
    var select = row.querySelector('.ghw-t-session');
    if (!select || !target || !target.target_id) return;
    Array.prototype.forEach.call(select.options, function (option) {
        if (!option.value) return;
        try {
            var parts = JSON.parse(option.value);
            if (parts[0] === target.platform && parts[1] === target.target_type &&
                String(parts[2]) === String(target.target_id)) {
                select.value = option.value;
            }
        } catch (e) {}
    });
}

function ghwOnSessionPick(select) {
    if (!select.value) return;
    var row = select.parentNode;
    var parts;
    try { parts = JSON.parse(select.value); } catch (e) { return; }
    if (!Array.isArray(parts) || parts.length < 3) return;
    var platform = String(parts[0] || '');
    var targetType = String(parts[1] || 'group');
    var targetId = String(parts[2] || '');
    var platformEl = row.querySelector('.ghw-t-platform');
    var typeEl = row.querySelector('.ghw-t-type');
    var idEl = row.querySelector('.ghw-t-id');
    if (platformEl && platform) {
        var found = false;
        Array.prototype.forEach.call(platformEl.options, function (option) {
            if (option.value === platform) found = true;
        });
        if (!found) {
            var option = document.createElement('option');
            option.value = platform;
            option.textContent = platform;
            platformEl.appendChild(option);
        }
        platformEl.value = platform;
    }
    if (typeEl && targetType) typeEl.value = targetType;
    if (idEl) idEl.value = targetId;
    var bot = row.querySelector('.ghw-t-bot');
    if (bot) bot.innerHTML = ghwBotOptions(platform, '');
}

function ghwCollectTargets() {
    var result = [];
    document.querySelectorAll('#ghw-targets .ghw-target-row').forEach(function (row) {
        var platform = row.querySelector('.ghw-t-platform');
        var type = row.querySelector('.ghw-t-type');
        var targetId = row.querySelector('.ghw-t-id');
        var bot = row.querySelector('.ghw-t-bot');
        result.push({
            platform: platform ? platform.value : '',
            target_type: type ? type.value : 'group',
            target_id: targetId ? targetId.value.trim() : '',
            bot_id: bot && bot.value ? bot.value : null
        });
    });
    return result;
}

async function ghwSave() {
    var msg = document.getElementById('ghw-form-msg');
    var repo = document.getElementById('ghw-repo').value.trim();
    var events = ghwSelectedEvents();
    var targets = ghwCollectTargets();
    var secret = document.getElementById('ghw-secret').value || '';
    if (!repo || repo.indexOf('/') < 0) { if (msg) msg.textContent = '请输入 owner/name 格式的仓库'; return; }
    if (!events.length) { if (msg) msg.textContent = '请至少选择一个事件'; return; }
    if (!targets.length || targets.some(function (t) { return !t.platform || !t.target_id; })) {
        if (msg) msg.textContent = '请填写完整的目标平台与 ID';
        return;
    }
    var payload = { repo: repo, events: events, targets: targets };
    if (secret) payload.secret = secret;
    try {
        if (ghwState.editing) {
            await ghwApi('/api/configs/' + encodeURIComponent(ghwState.editing.uuid), {
                method: 'PUT', body: JSON.stringify(payload)
            });
        } else {
            await ghwApi('/api/configs', { method: 'POST', body: JSON.stringify(payload) });
        }
        ghwCloseForm();
        await ghwLoadConfigs();
    } catch (e) {
        if (msg) msg.textContent = '保存失败: ' + e.message;
    }
}

async function ghwGenerateSecret() {
    var box = document.getElementById('ghw-secret-once');
    if (ghwState.editing) {
        try {
            var data = await ghwApi('/api/configs/' + encodeURIComponent(ghwState.editing.uuid) + '/secret/generate', { method: 'POST' });
            var hint = document.getElementById('ghw-secret-hint');
            if (hint) hint.textContent = '已生成: ' + (data.secret_hint || '');
            if (box) {
                box.style.display = '';
                box.innerHTML = '新 Secret（只显示一次，请立即复制）: <code>' + ghwEsc(data.secret) + '</code> ' +
                    '<button class="btn btn-secondary" data-copy="' + ghwEsc(data.secret) +
                    '" onclick="ghwCopyData(this)">复制</button>';
            }
            await ghwLoadConfigs();
        } catch (e) {
            alert('生成失败: ' + e.message);
        }
        return;
    }
    var value = '';
    var bytes = new Uint8Array(32);
    if (window.crypto && crypto.getRandomValues) crypto.getRandomValues(bytes);
    else { for (var i = 0; i < 32; i++) bytes[i] = Math.floor(Math.random() * 256); }
    for (var j = 0; j < bytes.length; j++) value += ('0' + bytes[j].toString(16)).slice(-2);
    var input = document.getElementById('ghw-secret');
    if (input) input.value = value;
    if (box) {
        box.style.display = '';
        box.innerHTML = '新 Secret（保存后只显示掩码，请立即复制）: <code>' + ghwEsc(value) + '</code> ' +
            '<button class="btn btn-secondary" data-copy="' + ghwEsc(value) +
            '" onclick="ghwCopyData(this)">复制</button>';
    }
}

async function ghwCopyText(text, trigger) {
    text = String(text == null ? '' : text);
    var ok = false;
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
        try {
            await navigator.clipboard.writeText(text);
            ok = true;
        } catch (e) {
            ok = false;
        }
    }
    if (!ok) {
        try {
            var area = document.createElement('textarea');
            area.value = text;
            area.setAttribute('readonly', '');
            area.style.position = 'fixed';
            area.style.top = '-1000px';
            area.style.opacity = '0';
            document.body.appendChild(area);
            area.focus();
            area.select();
            try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
            document.body.removeChild(area);
        } catch (e) {
            ok = false;
        }
    }
    ghwCopyStatus(trigger, ok);
    if (!ok) alert(text);
    return ok;
}

function ghwCopyStatus(trigger, ok) {
    if (!trigger || typeof trigger.textContent === 'undefined') return;
    var original = trigger.getAttribute('data-ghw-label');
    if (original === null) {
        original = trigger.textContent;
        trigger.setAttribute('data-ghw-label', original);
    }
    trigger.textContent = ok ? '已复制' : '复制失败';
    setTimeout(function () {
        if (trigger.getAttribute('data-ghw-label') === original) {
            trigger.textContent = original;
        }
    }, 1500);
}

function ghwCopyUrl(button) {
    if (!button) return;
    ghwCopyText(button.getAttribute('data-url') || '', button);
}

function ghwCopyData(button) {
    if (!button) return;
    ghwCopyText(button.getAttribute('data-copy') || '', button);
}

async function ghwDelete(uuid, repo) {
    if (!confirm('确认删除 ' + repo + ' 的配置？（不会删除已有历史/状态数据）')) return;
    try {
        await ghwApi('/api/configs/' + encodeURIComponent(uuid), { method: 'DELETE' });
        await ghwLoadConfigs();
    } catch (e) {
        alert('删除失败: ' + e.message);
    }
}

async function ghwShowHistory(uuid) {
    var config = null;
    ghwState.configs.forEach(function (item) { if (item.uuid === uuid) config = item; });
    if (!config) return;
    ghwState.historyConfig = config;
    ghwState.historyOffset = 0;
    document.getElementById('ghw-history-card').style.display = '';
    document.getElementById('ghw-history-title').textContent = '接收历史 · ' + config.repo;
    var select = document.getElementById('ghw-history-target');
    select.innerHTML = (config.targets || []).map(function (target, index) {
        return '<option value="' + index + '">' + (index + 1) + '. ' +
            ghwEsc(target.platform + ':' + target.target_type + ':' + target.target_id) + '</option>';
    }).join('');
    await ghwLoadHistory();
}

function ghwCloseHistory() {
    var card = document.getElementById('ghw-history-card');
    if (card) card.style.display = 'none';
}

async function ghwReloadHistory() {
    ghwState.historyOffset = 0;
    await ghwLoadHistory();
}

async function ghwLoadHistory() {
    var config = ghwState.historyConfig;
    if (!config) return;
    var host = document.getElementById('ghw-history-list');
    host.textContent = '加载中...';
    var select = document.getElementById('ghw-history-target');
    var index = select ? select.value : '0';
    try {
        var data = await ghwApi('/api/configs/' + encodeURIComponent(config.uuid) +
            '/history?target=' + encodeURIComponent(index) +
            '&limit=20&offset=' + ghwState.historyOffset);
        if (!(data.records || []).length) {
            host.innerHTML = '<div class="ghw-empty">暂无历史记录</div>';
            return;
        }
        host.innerHTML = (data.records || []).map(function (record) {
            var time = record.timestamp ? new Date(record.timestamp * 1000).toLocaleString() : '';
            return '<div class="ghw-history-row"><span>' + ghwEsc(time) + '</span><span>' + ghwEsc(record.event_type) + '</span></div>';
        }).join('') + '<div class="ghw-muted ghw-mt">共 ' + data.total + ' 条</div>';
    } catch (e) {
        host.innerHTML = '<div class="ghw-error">加载失败: ' + ghwEsc(e.message) + '</div>';
    }
}
"""

CSS = """
.ghw-sub { color: var(--tx-s); margin: -6px 0 18px; font-size: 14px; line-height: 1.7; }
.ghw-field { margin-bottom: 16px; }
.ghw-field > label { display: block; color: var(--tx-s); font-size: 13px; margin-bottom: 8px; }
.ghw-input {
    background: var(--bg-s); color: var(--tx-p); border: 1px solid var(--bd);
    border-radius: 8px; padding: 8px 10px; font-size: 13px; min-width: 0;
}
.ghw-input:focus { outline: none; border-color: var(--accent); }
.ghw-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.ghw-mt { margin-top: 10px; }
.ghw-mb { margin-bottom: 12px; }
.ghw-muted { color: var(--tx-t); font-size: 12px; }
.ghw-msg { color: var(--er-c); font-size: 12px; }
.ghw-error { color: var(--er-c); font-size: 13px; }
.ghw-empty { color: var(--tx-t); font-size: 13px; padding: 18px 0; text-align: center; }
.ghw-list { display: flex; flex-direction: column; }
.ghw-item { display: flex; gap: 14px; justify-content: space-between; padding: 14px 0; border-bottom: 1px solid var(--bd); }
.ghw-item:last-child { border-bottom: none; }
.ghw-item-main { min-width: 0; flex: 1; }
.ghw-item-title { font-weight: 600; color: var(--tx-p); margin-bottom: 4px; }
.ghw-item-actions { display: flex; gap: 8px; align-items: flex-start; flex-wrap: wrap; }
.ghw-targets { margin-top: 8px; display: flex; flex-wrap: wrap; gap: 6px; }
.ghw-badge { background: var(--bg-s); border: 1px solid var(--bd); border-radius: 999px; padding: 2px 9px; font-size: 12px; color: var(--tx-s); }
.ghw-url { margin-top: 8px; color: var(--tx-t); font-family: monospace; font-size: 12px; word-break: break-all; }
.ghw-url-row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; margin-top: 8px; }
.ghw-url-row .ghw-url { margin-top: 0; flex: 1; min-width: 160px; }
.ghw-url-row .ghw-copy { flex: none; }
.ghw-target-row { display: flex; gap: 8px; align-items: center; margin-bottom: 8px; flex-wrap: wrap; }
.ghw-target-row .ghw-t-platform { width: 130px; }
.ghw-target-row .ghw-t-type { width: 100px; }
.ghw-target-row .ghw-t-id { flex: 1; min-width: 130px; }
.ghw-target-row .ghw-t-session { width: 190px; }
.ghw-target-row .ghw-t-bot { width: 130px; }
.ghw-actions { display: flex; gap: 8px; align-items: center; margin-top: 18px; }
.ghw-events { display: flex; flex-wrap: wrap; gap: 10px; }
.ghw-check { display: inline-flex; gap: 5px; align-items: center; font-size: 13px; color: var(--tx-s); cursor: pointer; }
.ghw-secret-once { margin-top: 8px; padding: 10px 12px; border: 1px dashed var(--wr-c); border-radius: 8px; font-size: 13px; color: var(--tx-s); word-break: break-all; }
.ghw-history-row { display: flex; justify-content: space-between; gap: 12px; padding: 7px 0; border-bottom: 1px solid var(--bd); font-size: 13px; color: var(--tx-s); }
"""
