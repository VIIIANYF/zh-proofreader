(function () {
    "use strict";

    var core = window.ZhProofCore || {};
    var wps = window.ZhProofWps || {};

    var PANEL_VERSION = "0.4.1";
    var DEFAULT_SERVICE_URL = "http://127.0.0.1:8765";
    var DEFAULT_PROMPT_ID = "journal_full_context";
    var CHECK_KEYS = [
        "typo", "grammar", "punctuation", "logic_consistency",
        "terminology", "numbering", "space", "enter"
    ];
    var SCIENCE_GROUP_ORDER = ["数据与科学性", "统计与方法", "逻辑与论证", "结构与内容", "文字与体例"];
    var CN_NUM = ["一", "二", "三", "四", "五", "六", "七", "八", "九", "十", "十一", "十二"];

    var state = {
        serviceUrl: DEFAULT_SERVICE_URL,
        token: "",
        connected: false,
        health: null,
        providers: [],
        activeProvider: "",
        prompts: [],
        activePromptId: DEFAULT_PROMPT_ID,
        kbs: [],
        kbSelected: {},
        embedding: {},
        embeddingResolved: null,
        review: { nursing_skill_dir: "" },
        skill: null,
        docInfo: null,
        blocks: [],
        tables: [],
        items: [],
        undoOps: [],
        undoSnapshot: null,
        previewRanges: [],
        filter: "all",
        scanning: false,
        scanAbort: null,
        scanFinished: false,
        science: {
            comments: [],
            markdown: "",
            statsResults: [],
            searchResults: [],
            warnings: [],
            sourceMode: "",
            skillSource: "",
            reasoning: "",
            exportPath: ""
        },
        scienceBusy: false,
        scienceAbort: null,
        toastTimer: null
    };

    // ------------------------------------------------------------------
    // 基础工具
    // ------------------------------------------------------------------

    function $(id) {
        return document.getElementById(id);
    }

    function on(id, eventName, handler) {
        var el = $(id);
        if (el) {
            el.addEventListener(eventName, handler);
        }
    }

    function makeDiv(className, text) {
        var div = document.createElement("div");
        if (className) {
            div.className = className;
        }
        if (text !== undefined && text !== null) {
            div.textContent = text;
        }
        return div;
    }

    function makeSpan(className, text) {
        var span = document.createElement("span");
        if (className) {
            span.className = className;
        }
        if (text !== undefined && text !== null) {
            span.textContent = text;
        }
        return span;
    }

    function countOf(value) {
        if (Array.isArray(value)) {
            return value.length;
        }
        if (typeof value === "number") {
            return value;
        }
        return Number(value) || 0;
    }

    function setSelectValue(select, value) {
        if (!select) {
            return;
        }
        var text = value === undefined || value === null ? "" : String(value);
        var found = false;
        for (var i = 0; i < select.options.length; i += 1) {
            if (select.options[i].value === text) {
                found = true;
                break;
            }
        }
        if (!found) {
            var option = document.createElement("option");
            option.value = text;
            option.textContent = text || "（未设置）";
            select.appendChild(option);
        }
        select.value = text;
    }

    function isAbortError(error) {
        return Boolean(error) && (
            error.name === "AbortError" ||
            /abort/i.test(String(error.message || error))
        );
    }

    function errorMessage(error) {
        if (!error) {
            return "未知错误";
        }
        return String(error.message || error);
    }

    function setStatus(message, kind) {
        var bar = $("statusBar");
        if (bar) {
            bar.textContent = message || "";
            bar.className = kind || "";
        }
    }

    function setConnection(connected, text) {
        state.connected = Boolean(connected);
        var el = $("status");
        if (!el) {
            return;
        }
        el.textContent = text || (connected ? "已连接本地服务" : "未连接本地服务");
        el.className = "status " + (connected ? "success" : "error");
    }

    function toast(message, kind) {
        var el = $("toast");
        if (!el) {
            return;
        }
        el.textContent = message || "";
        el.className = "toast" + (kind ? " " + kind : "") + (message ? "" : " hidden");
        if (state.toastTimer) {
            clearTimeout(state.toastTimer);
        }
        if (message) {
            state.toastTimer = setTimeout(function () {
                el.className = "toast hidden";
            }, 2800);
        }
    }

    function showWarnings(elId, lines) {
        var el = $(elId);
        if (!el) {
            return;
        }
        var list = (lines || []).filter(Boolean).map(function (line) {
            if (typeof line === "string") {
                return line;
            }
            try {
                return JSON.stringify(line);
            } catch (error) {
                return String(line);
            }
        });
        var text = list.join("\n");
        el.textContent = text;
        el.classList.toggle("hidden", !text);
    }

    // ------------------------------------------------------------------
    // 本地设置 & 偏好开关
    // ------------------------------------------------------------------

    function readBoolPref(key, fallback) {
        try {
            var raw = localStorage.getItem(key);
            if (raw === null || raw === undefined || raw === "") {
                return fallback;
            }
            return raw !== "false" && raw !== "0";
        } catch (error) {
            return fallback;
        }
    }

    function writeBoolPref(key, value) {
        try {
            localStorage.setItem(key, value ? "true" : "false");
        } catch (error) {
            // localStorage 不可用时仅本次会话生效。
        }
    }

    function loadSettings() {
        try {
            state.serviceUrl = localStorage.getItem("zhproof.serviceUrl") || state.serviceUrl;
            state.token = localStorage.getItem("zhproof.token") || "";
        } catch (error) {
            // 使用默认值。
        }
        if ($("serviceUrl")) {
            $("serviceUrl").value = state.serviceUrl;
        }
        if ($("serviceToken")) {
            $("serviceToken").value = state.token;
        }
        try {
            var rawKb = localStorage.getItem("zhproof.kbSelected");
            var ids = rawKb ? JSON.parse(rawKb) : [];
            state.kbSelected = {};
            (Array.isArray(ids) ? ids : []).forEach(function (id) {
                state.kbSelected[String(id)] = true;
            });
        } catch (error) {
            state.kbSelected = {};
        }
        // 两个工作流开关默认都勾选（localStorage 无记录时为 true）。
        if ($("modeRevision")) {
            $("modeRevision").checked = readBoolPref("zhproof.modeRevision", true);
        }
        if ($("autoAddComments")) {
            $("autoAddComments").checked = readBoolPref("zhproof.autoAddComments", true);
        }
    }

    function saveSettings() {
        state.serviceUrl = (($("serviceUrl") && $("serviceUrl").value) || "").trim().replace(/\/+$/, "") || DEFAULT_SERVICE_URL;
        state.token = (($("serviceToken") && $("serviceToken").value) || "").trim();
        try {
            localStorage.setItem("zhproof.serviceUrl", state.serviceUrl);
            localStorage.setItem("zhproof.token", state.token);
        } catch (error) {
            // 忽略。
        }
    }

    function saveKbSelection() {
        try {
            var ids = [];
            state.kbs.forEach(function (kb) {
                if (state.kbSelected[kb.id]) {
                    ids.push(kb.id);
                }
            });
            localStorage.setItem("zhproof.kbSelected", JSON.stringify(ids));
        } catch (error) {
            // 忽略。
        }
    }

    // ------------------------------------------------------------------
    // HTTP / SSE 封装
    // ------------------------------------------------------------------

    function authHeaders(extra) {
        var headers = { "Content-Type": "application/json" };
        if (state.token) {
            headers["X-ZhProof-Token"] = state.token;
        }
        if (extra) {
            Object.keys(extra).forEach(function (key) {
                headers[key] = extra[key];
            });
        }
        return headers;
    }

    function apiRequest(path, options) {
        options = options || {};
        var url = state.serviceUrl.replace(/\/+$/, "") + path;
        var fetchOptions = {
            method: options.method || "GET",
            headers: authHeaders(),
            cache: "no-store"
        };
        if (options.signal) {
            fetchOptions.signal = options.signal;
        }
        if (options.body !== undefined) {
            fetchOptions.body = JSON.stringify(options.body);
        }
        return fetch(url, fetchOptions).then(function (response) {
            return response.text().then(function (text) {
                var data = {};
                try {
                    data = text ? JSON.parse(text) : {};
                } catch (error) {
                    data = { error: text || ("本地服务返回 HTTP " + response.status) };
                }
                if (!response.ok || data.ok === false) {
                    var err = new Error(data.error || data.message || ("本地服务返回 HTTP " + response.status));
                    err.status = response.status;
                    err.data = data;
                    throw err;
                }
                return data;
            });
        });
    }

    /**
     * POST + SSE 流式读取。
     * SSE 帧为 event: <name> / data: <json>，空行分隔；兼容 \r\n 与多 data 行。
     */
    function apiStream(path, body, handlers, abortSignal) {
        handlers = handlers || {};
        var url = state.serviceUrl.replace(/\/+$/, "") + path;
        var fetchOptions = {
            method: "POST",
            headers: authHeaders({ "Accept": "text/event-stream" }),
            body: JSON.stringify(body || {}),
            cache: "no-store"
        };
        if (abortSignal) {
            fetchOptions.signal = abortSignal;
        }
        return fetch(url, fetchOptions).then(function (response) {
            if (!response.ok) {
                return response.text().then(function (text) {
                    var message = text || ("HTTP " + response.status);
                    try {
                        var parsed = JSON.parse(text);
                        message = parsed.error || parsed.message || message;
                    } catch (error) {
                        // 非 JSON 错误体直接显示文本。
                    }
                    throw new Error("本地服务返回 HTTP " + response.status + "：" + message);
                });
            }
            if (!response.body || typeof response.body.getReader !== "function") {
                throw new Error("当前 WPS 环境不支持流式读取（ReadableStream 不可用），请升级 WPS 或改用非流式接口。");
            }
            var reader = response.body.getReader();
            var decoder = new TextDecoder("utf-8");
            var buffer = "";
            var eventName = "";
            var dataLines = [];

            function dispatch() {
                if (!dataLines.length) {
                    eventName = "";
                    return;
                }
                var raw = dataLines.join("\n");
                var payload = raw;
                try {
                    payload = raw ? JSON.parse(raw) : {};
                } catch (error) {
                    payload = { text: raw };
                }
                var name = eventName || "message";
                eventName = "";
                dataLines = [];
                try {
                    if (typeof handlers[name] === "function") {
                        handlers[name](payload, name);
                    }
                    if (typeof handlers.onEvent === "function") {
                        handlers.onEvent(name, payload);
                    }
                } catch (handlerError) {
                    if (typeof handlers.onError === "function") {
                        handlers.onError(handlerError, name);
                    }
                }
            }

            function processLine(line) {
                if (line === "") {
                    dispatch();
                    return;
                }
                if (line.charAt(0) === ":") {
                    return; // SSE 注释 / keep-alive
                }
                var idx = line.indexOf(":");
                var field = idx === -1 ? line : line.slice(0, idx);
                var value = idx === -1 ? "" : line.slice(idx + 1);
                if (value.charAt(0) === " ") {
                    value = value.slice(1);
                }
                if (field === "event") {
                    eventName = value.trim();
                } else if (field === "data") {
                    dataLines.push(value);
                }
            }

            function pump() {
                return reader.read().then(function (result) {
                    if (result.done) {
                        buffer += decoder.decode();
                        if (buffer.length) {
                            var tail = buffer.split(/\r?\n/);
                            for (var i = 0; i < tail.length; i += 1) {
                                processLine(tail[i]);
                            }
                        }
                        dispatch();
                        return;
                    }
                    buffer += decoder.decode(result.value, { stream: true });
                    var lines = buffer.split(/\r?\n/);
                    buffer = lines.pop() || "";
                    for (var j = 0; j < lines.length; j += 1) {
                        processLine(lines[j]);
                    }
                    return pump();
                });
            }

            return pump();
        });
    }

    function soft(promise) {
        return promise.catch(function () {
            return null;
        });
    }

    // ------------------------------------------------------------------
    // 连接 / 健康检查
    // ------------------------------------------------------------------

    function applyHealth(health) {
        state.health = health || {};
        state.connected = true;
        var active = health.active_provider;
        if (active && typeof active === "object") {
            active = active.id || active.provider_id || "";
        }
        setConnection(
            true,
            "已连接 · " + (active || "未选择供应商") + " · 服务 " + (health.version || "?")
        );
        if (health.warnings && health.warnings.length) {
            showWarnings("warnings", health.warnings);
        }
    }

    function connectService() {
        saveSettings();
        var el = $("status");
        if (el) {
            el.textContent = "正在连接本地服务…";
            el.className = "status";
        }
        setStatus("正在连接 " + state.serviceUrl + " …");
        return apiRequest("/health").then(function (health) {
            applyHealth(health);
            setStatus("已连接本地服务（服务 " + (health.version || "?") + "，面板 " + PANEL_VERSION + "）。", "success");
            return Promise.all([
                soft(loadProviders()),
                soft(loadPrompts()),
                soft(loadKbs()),
                soft(loadEmbeddingConfig()),
                soft(loadReviewConfig())
            ]).then(function () {
                refreshDocumentInfo();
                return health;
            });
        }).catch(function (error) {
            state.connected = false;
            setConnection(false, "未连接本地服务");
            setStatus("连接失败：" + errorMessage(error) + "。请先启动 python -X utf8 -m zhproof.server", "error");
            toast("连接本地服务失败", "error");
            throw error;
        });
    }

    // ------------------------------------------------------------------
    // Tab 切换
    // ------------------------------------------------------------------

    function switchTab(name) {
        var target = $( "tab-" + name) ? name : "proof";
        var tabs = document.querySelectorAll("#tabBar .tab");
        for (var i = 0; i < tabs.length; i += 1) {
            tabs[i].classList.toggle("active", tabs[i].getAttribute("data-tab") === target);
        }
        var panels = document.querySelectorAll(".tab-panel");
        for (var j = 0; j < panels.length; j += 1) {
            panels[j].classList.toggle("active", panels[j].id === "tab-" + target);
        }
        if (target === "science") {
            refreshDocumentInfo();
        } else if (target === "prompts" && !state.prompts.length) {
            soft(loadPrompts());
            soft(loadKbs());
        }
    }

    // ------------------------------------------------------------------
    // 供应商（设置页）
    // ------------------------------------------------------------------

    function eligibleProviders() {
        return state.providers.filter(function (provider) {
            return provider && provider.id;
        });
    }

    function selectedProvider() {
        var select = $("providerSelect");
        var id = select ? select.value : "";
        var list = eligibleProviders();
        for (var i = 0; i < list.length; i += 1) {
            if (list[i].id === id) {
                return list[i];
            }
        }
        return null;
    }

    function providerIdForCheck() {
        var select = $("providerSelect");
        if (select && select.value) {
            return select.value;
        }
        return state.activeProvider || "";
    }

    function renderProviderSelect() {
        var select = $("providerSelect");
        if (!select) {
            return;
        }
        select.innerHTML = "";
        eligibleProviders().forEach(function (provider) {
            var option = document.createElement("option");
            option.value = provider.id;
            option.textContent = (provider.display_name || provider.id) + " (" + (provider.type || "?") + ")";
            select.appendChild(option);
        });
        if (!state.providers.length) {
            var empty = document.createElement("option");
            empty.value = "";
            empty.textContent = "（无可用供应商）";
            select.appendChild(empty);
        } else if (state.activeProvider) {
            setSelectValue(select, state.activeProvider);
            if (select.value !== state.activeProvider) {
                select.selectedIndex = 0;
            }
        }
        fillProviderForm(selectedProvider());
    }

    function fillProviderForm(provider) {
        if (!$("providerJson")) {
            return;
        }
        $("providerJson").value = provider ? JSON.stringify(provider, null, 2) : "";
        fillProviderQuickFields(provider || {});
    }

    function fillProviderQuickFields(provider) {
        if (!$("provBaseUrl")) {
            return;
        }
        $("provBaseUrl").value = provider.base_url || "";
        $("provModel").value = provider.model || "";
        $("provApiKey").value = provider.api_key || "";
        $("provApiKeyEnv").value = provider.api_key_env || "";
        setSelectValue($("provThinkingMode"), provider.thinking_mode || "default");
        setSelectValue($("provReasoningEffort"), provider.reasoning_effort || "medium");
        setSelectValue($("provThinkingDialect"), provider.thinking_dialect || "auto");
        var timeout = provider.timeout_seconds;
        $("provTimeout").value = timeout === undefined || timeout === null ? "" : String(timeout);
    }

    function parseProviderJson() {
        var text = ($("providerJson").value || "").trim();
        if (!text) {
            return null;
        }
        try {
            var parsed = JSON.parse(text);
            return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : null;
        } catch (error) {
            return null;
        }
    }

    function providerFromQuickFields() {
        var obj = parseProviderJson();
        if (!obj) {
            var base = selectedProvider();
            obj = base ? JSON.parse(JSON.stringify(base)) : { id: "custom-" + Date.now(), type: "openai_compatible" };
        }
        var baseUrl = ($("provBaseUrl").value || "").trim();
        if (baseUrl) {
            obj.base_url = baseUrl;
        } else {
            delete obj.base_url;
        }
        var model = ($("provModel").value || "").trim();
        if (model) {
            obj.model = model;
        } else {
            delete obj.model;
        }
        var apiKey = ($("provApiKey").value || "").trim();
        if (apiKey) {
            obj.api_key = apiKey;
        } else {
            delete obj.api_key;
        }
        var keyEnv = ($("provApiKeyEnv").value || "").trim();
        if (keyEnv) {
            obj.api_key_env = keyEnv;
        } else {
            delete obj.api_key_env;
        }
        obj.thinking_mode = $("provThinkingMode").value || "default";
        obj.reasoning_effort = $("provReasoningEffort").value || "medium";
        obj.thinking_dialect = $("provThinkingDialect").value || "auto";
        var timeout = parseInt($("provTimeout").value, 10);
        if (!isNaN(timeout) && timeout > 0) {
            obj.timeout_seconds = timeout;
        }
        return obj;
    }

    function syncProviderJsonFromForm() {
        if (!$("providerJson")) {
            return;
        }
        try {
            $("providerJson").value = JSON.stringify(providerFromQuickFields(), null, 2);
        } catch (error) {
            // 保留原 JSON。
        }
    }

    function syncProviderFormFromJson() {
        var obj = parseProviderJson();
        if (obj) {
            fillProviderQuickFields(obj);
        }
    }

    function loadProviders() {
        return apiRequest("/providers").then(function (data) {
            state.providers = data.providers || [];
            state.activeProvider = data.active_provider || data.active_id || data.active || "";
            if (state.activeProvider && typeof state.activeProvider === "object") {
                state.activeProvider = state.activeProvider.id || "";
            }
            renderProviderSelect();
            if (data.warnings && data.warnings.length) {
                showWarnings("warnings", data.warnings);
            }
            return data;
        });
    }

    function saveProvider() {
        var provider = parseProviderJson();
        if (!provider) {
            setStatus("供应商 JSON 不合法，无法保存。", "error");
            toast("供应商 JSON 不合法", "error");
            return;
        }
        if (!provider.id) {
            provider.id = "custom-" + Date.now();
            $("providerJson").value = JSON.stringify(provider, null, 2);
        }
        setStatus("正在保存并启用供应商…");
        apiRequest("/providers/save", {
            method: "POST",
            body: { provider: provider, set_active: true }
        }).then(function (data) {
            state.activeProvider = data.active_provider || data.active_id || provider.id;
            return loadProviders().then(function () {
                setStatus("供应商已保存并启用：" + (state.activeProvider || provider.id), "success");
                toast("供应商已保存并启用", "success");
                if (data.warnings && data.warnings.length) {
                    showWarnings("warnings", data.warnings);
                }
                refreshDocumentInfo();
            });
        }).catch(function (error) {
            setStatus("保存供应商失败：" + errorMessage(error), "error");
            toast("保存供应商失败", "error");
        });
    }

    function testProvider() {
        var provider = parseProviderJson();
        if (!provider) {
            setStatus("供应商 JSON 不合法，无法测试。", "error");
            toast("供应商 JSON 不合法", "error");
            return;
        }
        setStatus("正在测试供应商…");
        apiRequest("/providers/test", {
            method: "POST",
            body: { provider: provider }
        }).then(function (data) {
            var message = data.message || data.reply || data.model || "";
            setStatus(
                "供应商测试成功" + (message ? "：" + message : "") +
                    (data.latency_ms !== undefined ? "（" + data.latency_ms + "ms）" : ""),
                "success"
            );
            toast("供应商测试成功", "success");
        }).catch(function (error) {
            setStatus("供应商测试失败：" + errorMessage(error), "error");
            toast("供应商测试失败", "error");
        });
    }

    // ------------------------------------------------------------------
    // Embedding 配置
    // ------------------------------------------------------------------

    function fillEmbeddingForm(cfg) {
        cfg = cfg || {};
        $("embBaseUrl").value = cfg.base_url || "";
        $("embModel").value = cfg.model || "";
        $("embApiKey").value = cfg.api_key || "";
        $("embApiKeyEnv").value = cfg.api_key_env || "";
        $("embDimensions").value = cfg.dimensions === undefined || cfg.dimensions === null || cfg.dimensions === ""
            ? "" : String(cfg.dimensions);
        $("embReuseAuth").checked = Boolean(cfg.use_active_provider_auth);
        renderEmbeddingStatus();
    }

    function renderEmbeddingStatus() {
        var el = $("embStatus");
        if (!el) {
            return;
        }
        var resolved = state.embeddingResolved;
        if (!resolved || typeof resolved !== "object") {
            el.textContent = "";
            return;
        }
        var parts = [];
        if (resolved.base_url) {
            parts.push("生效地址：" + resolved.base_url);
        }
        if (resolved.model) {
            parts.push("模型：" + resolved.model);
        }
        if (resolved.dimensions) {
            parts.push("维度：" + resolved.dimensions);
        }
        if (resolved.api_key_env) {
            parts.push("密钥环境变量：" + resolved.api_key_env);
        }
        if (resolved.use_active_provider_auth) {
            parts.push("复用当前供应商鉴权");
        }
        var warning = resolved.warning || resolved.error || "";
        el.textContent = parts.join(" · ") + (warning ? (parts.length ? "；" : "") + "⚠ " + warning : "");
    }

    function loadEmbeddingConfig() {
        return apiRequest("/embedding/config").then(function (data) {
            state.embedding = data.embedding || {};
            state.embeddingResolved = data.resolved || null;
            fillEmbeddingForm(state.embedding);
            return data;
        });
    }

    function embeddingFromForm() {
        var merged = {};
        Object.keys(state.embedding || {}).forEach(function (key) {
            merged[key] = state.embedding[key];
        });
        merged.base_url = ($("embBaseUrl").value || "").trim();
        merged.model = ($("embModel").value || "").trim();
        merged.api_key = ($("embApiKey").value || "").trim();
        merged.api_key_env = ($("embApiKeyEnv").value || "").trim();
        var dimText = ($("embDimensions").value || "").trim();
        if (dimText) {
            var dim = parseInt(dimText, 10);
            merged.dimensions = isNaN(dim) || dim <= 0 ? null : dim;
        } else {
            merged.dimensions = null;
        }
        merged.use_active_provider_auth = Boolean($("embReuseAuth").checked);
        return merged;
    }

    function saveEmbedding() {
        var embedding = embeddingFromForm();
        setStatus("正在保存 Embedding 配置…");
        apiRequest("/embedding/save", {
            method: "POST",
            body: { embedding: embedding }
        }).then(function (data) {
            state.embedding = data.embedding || embedding;
            state.embeddingResolved = data.resolved || null;
            fillEmbeddingForm(state.embedding);
            setStatus("Embedding 配置已保存。", "success");
            toast("Embedding 配置已保存", "success");
        }).catch(function (error) {
            setStatus("保存 Embedding 配置失败：" + errorMessage(error), "error");
            toast("保存 Embedding 配置失败", "error");
        });
    }

    function testEmbedding() {
        var embedding = embeddingFromForm();
        setStatus("正在测试 Embedding…");
        apiRequest("/embedding/test", {
            method: "POST",
            body: { embedding: embedding }
        }).then(function (data) {
            var message = "Embedding 测试成功：模型 " + (data.model || embedding.model || "?") +
                (data.dimensions !== undefined ? "，维度 " + data.dimensions : "") +
                (data.latency_ms !== undefined ? "，耗时 " + data.latency_ms + "ms" : "");
            setStatus(message, "success");
            toast(message, "success");
        }).catch(function (error) {
            setStatus("Embedding 测试失败：" + errorMessage(error), "error");
            toast("Embedding 测试失败", "error");
        });
    }

    // ------------------------------------------------------------------
    // 护理审校配置
    // ------------------------------------------------------------------

    function renderSkillStatus() {
        var el = $("skillStatus");
        if (!el) {
            return;
        }
        var skill = state.skill;
        if (!skill) {
            el.className = "pill muted";
            el.textContent = "未检测";
            return;
        }
        if (skill.found) {
            el.className = "pill ok";
            el.textContent = "已检测到技能 · " + (skill.source || "local") + (skill.path ? " · " + skill.path : "");
        } else {
            el.className = "pill warn";
            el.textContent = "未找到本地技能目录，将使用内置精简规则" + (skill.source ? "（" + skill.source + "）" : "");
        }
    }

    function loadReviewConfig() {
        return apiRequest("/review/config").then(function (data) {
            state.review = data.review || { nursing_skill_dir: "" };
            state.skill = data.skill || null;
            $("nursingSkillDir").value = state.review.nursing_skill_dir || "";
            renderSkillStatus();
            return data;
        });
    }

    function saveReviewConfig() {
        var dir = ($("nursingSkillDir").value || "").trim();
        setStatus("正在保存审校技能目录…");
        apiRequest("/review/config", {
            method: "POST",
            body: { nursing_skill_dir: dir }
        }).then(function (data) {
            state.review = data.review || { nursing_skill_dir: dir };
            state.skill = data.skill || null;
            renderSkillStatus();
            setStatus("护理审校技能目录已保存。", "success");
            toast("审校技能目录已保存", "success");
        }).catch(function (error) {
            setStatus("保存审校技能目录失败：" + errorMessage(error), "error");
            toast("保存失败", "error");
        });
    }

    // ------------------------------------------------------------------
    // 提示词预设
    // ------------------------------------------------------------------

    function findPreset(id) {
        for (var i = 0; i < state.prompts.length; i += 1) {
            if (state.prompts[i].id === id) {
                return state.prompts[i];
            }
        }
        return null;
    }

    function applyPromptsResponse(data, preferredId) {
        state.prompts = data.presets || [];
        state.activePromptId = data.active_id || data.active_preset || state.activePromptId || DEFAULT_PROMPT_ID;
        if (!findPreset(state.activePromptId)) {
            if (findPreset(DEFAULT_PROMPT_ID)) {
                state.activePromptId = DEFAULT_PROMPT_ID;
            } else if (state.prompts.length) {
                state.activePromptId = state.prompts[0].id;
            }
        }
        renderPromptSelect();
        renderPromptEditorSelect(preferredId);
    }

    function loadPrompts() {
        return apiRequest("/prompts").then(function (data) {
            applyPromptsResponse(data);
            return data;
        });
    }

    function renderPromptSelect() {
        var select = $("promptSelect");
        if (!select) {
            return;
        }
        var previous = select.value;
        select.innerHTML = "";
        state.prompts.forEach(function (preset) {
            var option = document.createElement("option");
            option.value = preset.id;
            option.textContent = preset.name || preset.id;
            select.appendChild(option);
        });
        // 优先跟随服务端当前生效预设；否则保留用户在本页手动选择的预设。
        var wanted = state.activePromptId && findPreset(state.activePromptId)
            ? state.activePromptId
            : (previous && findPreset(previous) ? previous : "");
        if (wanted && findPreset(wanted)) {
            select.value = wanted;
        } else if (state.prompts.length) {
            select.selectedIndex = 0;
        }
        updateKbSummary();
    }

    function renderPromptEditorSelect(selectId) {
        var select = $("presetEditorSelect");
        if (!select) {
            return;
        }
        select.innerHTML = "";
        state.prompts.forEach(function (preset) {
            var option = document.createElement("option");
            option.value = preset.id;
            option.textContent = (preset.name || preset.id) + (preset.builtin ? (preset.overridden ? "（内置·已覆盖）" : "（内置）") : "");
            select.appendChild(option);
        });
        var draft = document.createElement("option");
        draft.value = "__new__";
        draft.textContent = "＋ 新建预设（未保存）";
        select.appendChild(draft);
        var wanted = selectId || state.activePromptId;
        if (wanted === "__new__") {
            select.value = "__new__";
            return;
        }
        if (wanted && findPreset(wanted)) {
            select.value = wanted;
        } else if (state.prompts.length) {
            select.selectedIndex = 0;
        }
        renderPromptEditor(select.value === "__new__" ? null : findPreset(select.value));
    }

    function renderPromptEditor(preset) {
        var select = $("presetEditorSelect");
        if (!select) {
            return;
        }
        $("presetName").value = preset ? (preset.name || "") : "";
        $("presetMode").value = preset && preset.mode === "custom" ? "custom" : "options";
        var options = (preset && preset.check_options) || {};
        CHECK_KEYS.forEach(function (key) {
            var box = $("opt_" + key);
            if (box) {
                box.checked = Boolean(options[key]);
            }
        });
        $("presetCustomPrompt").value = preset ? (preset.custom_prompt || "") : "";

        var meta = $("presetMeta");
        if (meta) {
            if (!preset) {
                meta.textContent = "新预设（未保存）";
                meta.className = "pill warn";
            } else if (preset.builtin) {
                meta.textContent = preset.overridden ? "内置 · 已被覆盖" : "内置预设";
                meta.className = "pill";
            } else {
                meta.textContent = "自定义预设";
                meta.className = "pill ok";
            }
        }
        var deleteBtn = $("btnPresetDelete");
        if (deleteBtn) {
            var locked = !preset || (preset.builtin && !preset.overridden);
            deleteBtn.disabled = locked;
            deleteBtn.title = locked ? "内置预设不可删除（修改保存后可删除覆盖版本）" : "删除当前预设";
        }
    }

    function newPromptDraft() {
        var select = $("presetEditorSelect");
        if (!select) {
            return;
        }
        select.value = "__new__";
        $("presetName").value = "新预设";
        $("presetMode").value = "options";
        CHECK_KEYS.forEach(function (key) {
            var box = $("opt_" + key);
            if (box) {
                box.checked = true;
            }
        });
        $("presetCustomPrompt").value = "";
        var meta = $("presetMeta");
        if (meta) {
            meta.textContent = "新预设（未保存）";
            meta.className = "pill warn";
        }
        var deleteBtn = $("btnPresetDelete");
        if (deleteBtn) {
            deleteBtn.disabled = true;
        }
    }

    function savePromptPreset() {
        var select = $("presetEditorSelect");
        var editingId = select ? select.value : "";
        var existing = editingId && editingId !== "__new__" ? findPreset(editingId) : null;
        var name = ($("presetName").value || "").trim();
        if (!name) {
            setStatus("请填写提示词预设名称。", "error");
            toast("请填写预设名称", "error");
            return;
        }
        var preset = {
            id: existing ? existing.id : "",
            name: name,
            mode: $("presetMode").value === "custom" ? "custom" : "options",
            custom_prompt: $("presetCustomPrompt").value || "",
            check_options: {}
        };
        CHECK_KEYS.forEach(function (key) {
            preset.check_options[key] = Boolean($("opt_" + key).checked);
        });
        if (existing && existing.builtin) {
            preset.builtin = true;
        }
        setStatus("正在保存提示词预设…");
        apiRequest("/prompts/save", {
            method: "POST",
            body: { preset: preset, set_active: true }
        }).then(function (data) {
            var savedId = data.active_id || data.active_preset || preset.id || "";
            applyPromptsResponse(data, savedId);
            setStatus("提示词预设已保存并设为当前：" + name, "success");
            toast("提示词预设已保存", "success");
        }).catch(function (error) {
            setStatus("保存提示词预设失败：" + errorMessage(error), "error");
            toast("保存提示词预设失败", "error");
        });
    }

    function deletePromptPreset() {
        var select = $("presetEditorSelect");
        var id = select ? select.value : "";
        if (!id || id === "__new__") {
            setStatus("当前是未保存的新预设，无需删除。", "warning");
            return;
        }
        var preset = findPreset(id);
        if (!preset) {
            return;
        }
        if (preset.builtin && !preset.overridden) {
            setStatus("内置预设不可删除；修改并保存后，可删除该覆盖版本以恢复默认。", "warning");
            toast("内置预设不可删除", "warning");
            return;
        }
        apiRequest("/prompts/delete", {
            method: "POST",
            body: { preset_id: id }
        }).then(function (data) {
            state.prompts = data.presets || [];
            state.activePromptId = data.active_id || data.active_preset || state.activePromptId;
            renderPromptSelect();
            var fallback = data.active_id || (state.prompts.length ? state.prompts[0].id : "");
            if (fallback === id) {
                fallback = state.prompts.length ? state.prompts[0].id : "";
            }
            state.activePromptId = fallback || state.activePromptId;
            renderPromptEditorSelect(state.activePromptId);
            setStatus("提示词预设已删除。", "success");
            toast("提示词预设已删除", "success");
        }).catch(function (error) {
            setStatus("删除提示词预设失败：" + errorMessage(error), "error");
            toast("删除提示词预设失败", "error");
        });
    }

    // ------------------------------------------------------------------
    // 知识库
    // ------------------------------------------------------------------

    function selectedKbIds() {
        var ids = [];
        state.kbs.forEach(function (kb) {
            if (state.kbSelected[kb.id]) {
                ids.push(kb.id);
            }
        });
        return ids;
    }

    function updateKbSummary() {
        var el = $("kbSummary");
        if (!el) {
            return;
        }
        var ids = selectedKbIds();
        el.textContent = ids.length ? "已选 " + ids.length + " 个" : "未启用";
        el.className = "pill " + (ids.length ? "ok" : "muted");
    }

    function setKbSelected(id, checked) {
        if (checked) {
            state.kbSelected[id] = true;
        } else {
            delete state.kbSelected[id];
        }
        saveKbSelection();
        updateKbSummary();
    }

    function renderKbChecks() {
        var box = $("kbChecks");
        if (!box) {
            return;
        }
        box.innerHTML = "";
        if (!state.kbs.length) {
            box.appendChild(makeDiv("hint", "暂无知识库。请到“提示词与知识库”页新建并导入资料。"));
            updateKbSummary();
            return;
        }
        state.kbs.forEach(function (kb) {
            var label = document.createElement("label");
            label.className = "check";
            var input = document.createElement("input");
            input.type = "checkbox";
            input.checked = Boolean(state.kbSelected[kb.id]);
            input.addEventListener("change", function () {
                setKbSelected(kb.id, input.checked);
            });
            label.appendChild(input);
            label.appendChild(makeSpan("", (kb.name || kb.id) + "（" + (Number(kb.doc_count) || 0) + " 文档 / " + (Number(kb.chunk_count) || 0) + " 块）"));
            box.appendChild(label);
        });
        updateKbSummary();
    }

    function renderKbManager() {
        var list = $("kbManagerList");
        if (!list) {
            return;
        }
        list.innerHTML = "";
        if (!state.kbs.length) {
            list.appendChild(makeDiv("hint", "还没有知识库。展开下方“新建知识库”创建第一个。"));
        }
        state.kbs.forEach(function (kb) {
            var row = makeDiv("kb-row", "");
            var head = makeDiv("kb-head", "");
            head.appendChild(makeSpan("kb-name", kb.name || kb.id));
            head.appendChild(makeSpan("pill muted", (kb.doc_count || 0) + " 文档 · " + (kb.chunk_count || 0) + " 块"));
            if (kb.embedding_model) {
                head.appendChild(makeSpan("pill", kb.embedding_model + (kb.embedding_dim ? " · " + kb.embedding_dim + "d" : "")));
            }
            if (kb.has_vectors === false) {
                head.appendChild(makeSpan("pill warn", "无向量"));
            }
            row.appendChild(head);
            if (kb.description) {
                row.appendChild(makeDiv("kb-desc", kb.description));
            }
            row.appendChild(makeDiv("kb-stats", "ID " + kb.id + (kb.embedding_model ? " · 向量 " + kb.embedding_model : " · 仅词法检索")));
            var actions = makeDiv("kb-actions", "");
            var reindexBtn = document.createElement("button");
            reindexBtn.type = "button";
            reindexBtn.className = "mini ghost";
            reindexBtn.textContent = "重建索引";
            reindexBtn.addEventListener("click", function () {
                reindexKb(kb);
            });
            actions.appendChild(reindexBtn);
            var deleteBtn = document.createElement("button");
            deleteBtn.type = "button";
            deleteBtn.className = "mini ghost danger-text";
            deleteBtn.textContent = "删除";
            deleteBtn.addEventListener("click", function () {
                deleteKb(kb);
            });
            actions.appendChild(deleteBtn);
            row.appendChild(actions);
            list.appendChild(row);
        });
        renderKbTargets();
        renderKbChecks();
    }

    function renderKbTargets() {
        ["kbImportTarget", "kbQueryTarget"].forEach(function (id) {
            var select = $(id);
            if (!select) {
                return;
            }
            var previous = [];
            for (var i = 0; i < select.options.length; i += 1) {
                if (select.options[i].selected) {
                    previous.push(select.options[i].value);
                }
            }
            select.innerHTML = "";
            state.kbs.forEach(function (kb) {
                var option = document.createElement("option");
                option.value = kb.id;
                option.textContent = (kb.name || kb.id) + "（" + (kb.doc_count || 0) + " 文档）";
                select.appendChild(option);
            });
            if (id === "kbQueryTarget") {
                var anySelected = false;
                for (var j = 0; j < select.options.length; j += 1) {
                    if (previous.indexOf(select.options[j].value) !== -1 || state.kbSelected[select.options[j].value]) {
                        select.options[j].selected = true;
                        anySelected = true;
                    }
                }
                // 默认选中第一个知识库，避免“检索测试”因未选择而无法使用。
                if (!anySelected && select.options.length) {
                    select.options[0].selected = true;
                }
            }
        });
    }

    function loadKbs() {
        return apiRequest("/kb").then(function (data) {
            state.kbs = data.kbs || [];
            var valid = {};
            state.kbs.forEach(function (kb) {
                if (state.kbSelected[kb.id]) {
                    valid[kb.id] = true;
                }
            });
            state.kbSelected = valid;
            saveKbSelection();
            renderKbManager();
            return data;
        });
    }

    function createKb() {
        var name = ($("kbName").value || "").trim();
        if (!name) {
            setStatus("请填写知识库名称。", "error");
            toast("请填写知识库名称", "error");
            return;
        }
        var description = ($("kbDesc").value || "").trim();
        setStatus("正在创建知识库…");
        apiRequest("/kb/create", {
            method: "POST",
            body: { name: name, description: description }
        }).then(function (data) {
            $("kbName").value = "";
            $("kbDesc").value = "";
            return loadKbs().then(function () {
                var kb = data.kb || {};
                if (kb.id) {
                    state.kbSelected[kb.id] = true;
                    saveKbSelection();
                    renderKbManager();
                }
                setStatus("知识库已创建：" + (kb.name || name), "success");
                toast("知识库已创建", "success");
            });
        }).catch(function (error) {
            setStatus("创建知识库失败：" + errorMessage(error), "error");
            toast("创建知识库失败", "error");
        });
    }

    function deleteKb(kb) {
        if (!kb || !kb.id) {
            return;
        }
        setStatus("正在删除知识库 “" + (kb.name || kb.id) + "” …");
        apiRequest("/kb/delete", {
            method: "POST",
            body: { kb_id: kb.id }
        }).then(function (data) {
            delete state.kbSelected[kb.id];
            saveKbSelection();
            return loadKbs().then(function () {
                setStatus("知识库已删除：" + (kb.name || kb.id) + (data.deleted === false ? "（服务端未找到）" : ""), "success");
                toast("知识库已删除", "success");
            });
        }).catch(function (error) {
            setStatus("删除知识库失败：" + errorMessage(error), "error");
            toast("删除知识库失败", "error");
        });
    }

    function reindexKb(kb) {
        if (!kb || !kb.id) {
            return;
        }
        setStatus("正在重建 “" + (kb.name || kb.id) + "” 的索引，可能需要一些时间…");
        apiRequest("/kb/reindex", {
            method: "POST",
            body: { kb_id: kb.id }
        }).then(function (data) {
            var result = data.result;
            var detail = "";
            if (result && typeof result === "object") {
                detail = Object.keys(result).filter(function (key) {
                    var value = result[key];
                    return value !== null && typeof value !== "object";
                }).map(function (key) {
                    return key + "=" + result[key];
                }).join("，");
            }
            setStatus("索引重建完成" + (detail ? "：" + detail : "") + "。", "success");
            toast("索引重建完成", "success");
            return soft(loadKbs());
        }).catch(function (error) {
            setStatus("重建索引失败：" + errorMessage(error), "error");
            toast("重建索引失败", "error");
        });
    }

    function importKbPath() {
        var kbId = ($("kbImportTarget") && $("kbImportTarget").value) || "";
        if (!kbId) {
            setStatus("请先选择目标知识库（没有知识库时请先创建）。", "error");
            return;
        }
        var filePath = ($("kbImportPath").value || "").trim();
        if (!filePath) {
            setStatus("请填写要导入的本地文件绝对路径。", "error");
            toast("请填写文件路径", "error");
            return;
        }
        if (!/\.(docx|pdf|txt|md|markdown)$/i.test(filePath)) {
            setStatus("仅支持 .docx / .pdf / .txt / .md 文件。", "error");
            toast("不支持的文件类型", "error");
            return;
        }
        setStatus("正在导入文件并建立索引…");
        apiRequest("/kb/import", {
            method: "POST",
            body: { kb_id: kbId, paths: [filePath] }
        }).then(function (data) {
            var imported = data.imported;
            var detail = Array.isArray(imported)
                ? (imported.length + " 个文件/分块结果")
                : (countOf(imported) + " 个文件");
            var warnings = data.warnings || [];
            setStatus("导入完成：" + detail + (warnings.length ? "；" + warnings.join("；") : ""), warnings.length ? "warning" : "success");
            toast("导入完成：" + detail, warnings.length ? "warning" : "success");
            if (warnings.length) {
                showWarnings("warnings", warnings);
            }
            $("kbImportPath").value = "";
            return soft(loadKbs());
        }).catch(function (error) {
            setStatus("导入文件失败：" + errorMessage(error), "error");
            toast("导入文件失败", "error");
        });
    }

    function importKbText() {
        var kbId = ($("kbImportTarget") && $("kbImportTarget").value) || "";
        if (!kbId) {
            setStatus("请先选择目标知识库（没有知识库时请先创建）。", "error");
            return;
        }
        var text = ($("kbImportText").value || "").trim();
        if (!text) {
            setStatus("请粘贴要导入的文本。", "error");
            toast("请粘贴文本", "error");
            return;
        }
        var sourceName = ($("kbSourceName").value || "").trim() || ("粘贴文本-" + new Date().toLocaleString());
        setStatus("正在导入文本并建立索引…");
        apiRequest("/kb/import", {
            method: "POST",
            body: { kb_id: kbId, source_name: sourceName, text: text }
        }).then(function (data) {
            var warnings = data.warnings || [];
            setStatus("文本已导入：" + sourceName + (warnings.length ? "；" + warnings.join("；") : ""), warnings.length ? "warning" : "success");
            toast("文本已导入", warnings.length ? "warning" : "success");
            if (warnings.length) {
                showWarnings("warnings", warnings);
            }
            $("kbImportText").value = "";
            return soft(loadKbs());
        }).catch(function (error) {
            setStatus("导入文本失败：" + errorMessage(error), "error");
            toast("导入文本失败", "error");
        });
    }

    function queryKb() {
        var select = $("kbQueryTarget");
        var ids = [];
        if (select) {
            for (var i = 0; i < select.options.length; i += 1) {
                if (select.options[i].selected) {
                    ids.push(select.options[i].value);
                }
            }
        }
        var query = ($("kbQueryText").value || "").trim();
        if (!ids.length) {
            setStatus("请在“知识库”多选框中至少选择一个知识库。", "error");
            toast("请选择知识库", "error");
            return;
        }
        if (!query) {
            setStatus("请输入检索词。", "error");
            toast("请输入检索词", "error");
            return;
        }
        setStatus("正在检索知识库…");
        apiRequest("/kb/query", {
            method: "POST",
            body: { kb_ids: ids, query: query, top_k: 5 }
        }).then(function (data) {
            renderKbQueryResults(data.results || []);
            setStatus("检索完成：命中 " + (data.results || []).length + " 条。", "success");
        }).catch(function (error) {
            setStatus("检索失败：" + errorMessage(error), "error");
            toast("检索失败", "error");
        });
    }

    function renderKbQueryResults(results) {
        var box = $("kbQueryResults");
        if (!box) {
            return;
        }
        box.innerHTML = "";
        if (!results.length) {
            box.appendChild(makeDiv("hint", "没有命中结果。"));
            return;
        }
        results.forEach(function (hit, index) {
            var card = makeDiv("kb-query-hit", "");
            var headText = "#" + (index + 1) + " " +
                (hit.kb_name || "") +
                (hit.source_name ? " · " + hit.source_name : "") +
                (hit.heading ? " › " + hit.heading : "") +
                (hit.score !== undefined ? " · score " + Number(hit.score).toFixed(3) : "");
            card.appendChild(makeDiv("hit-head", headText.trim()));
            card.appendChild(makeDiv("", hit.content || hit.text || hit.snippet || ""));
            box.appendChild(card);
        });
    }

    // ------------------------------------------------------------------
    // 文档信息 & 修订徽标
    // ------------------------------------------------------------------

    function refreshRevisionBadge() {
        var badge = $("revisionBadge");
        if (!badge) {
            return;
        }
        var count = null;
        try {
            if (typeof wps.getRevisionCount === "function") {
                count = wps.getRevisionCount();
            }
        } catch (error) {
            count = null;
        }
        if (count === null || count === undefined || isNaN(Number(count))) {
            if (state.docInfo && (state.docInfo.name || state.docInfo.full_name)) {
                badge.textContent = "修订留痕 · " + (Number(state.docInfo.revision_count) || 0) + " 处";
                badge.classList.remove("hidden");
            } else {
                badge.classList.add("hidden");
            }
            return;
        }
        badge.textContent = "修订留痕 · " + Number(count) + " 处";
        badge.classList.remove("hidden");
    }

    function refreshDocumentInfo() {
        var info = null;
        try {
            if (typeof wps.getDocumentInfo === "function") {
                info = wps.getDocumentInfo();
            }
        } catch (error) {
            info = null;
        }
        state.docInfo = info || null;
        renderDocumentInfo();
        refreshRevisionBadge();
    }

    function renderDocumentInfo() {
        var box = $("docInfo");
        if (!box) {
            return;
        }
        var info = state.docInfo;
        box.innerHTML = "";
        var warn = $("docWarning");
        if (!info || (!info.name && !info.full_name)) {
            box.appendChild(makeDiv("doc-name", "未检测到 WPS 文档会话"));
            box.appendChild(makeDiv("doc-path", "请在 WPS 文字中打开文档后点击“刷新”。"));
            if (warn) {
                warn.textContent = "";
                warn.classList.add("hidden");
            }
            return;
        }
        box.appendChild(makeDiv("doc-name", info.name || "未命名文档"));
        if (info.full_name) {
            box.appendChild(makeDiv("doc-path", info.full_name));
        }
        var meta = makeDiv("doc-meta", "");
        meta.appendChild(makeSpan("pill " + (info.saved ? "ok" : "warn"), info.saved ? "已保存" : "未保存"));
        meta.appendChild(makeSpan("pill muted", "修订 " + (Number(info.revision_count) || 0) + " 处"));
        meta.appendChild(makeSpan("pill muted", "批注 " + (Number(info.comment_count) || 0) + " 条"));
        if (info.track_revisions) {
            meta.appendChild(makeSpan("pill", "修订模式开启中"));
        }
        box.appendChild(meta);
        if (warn) {
            if (!info.saved) {
                warn.textContent = "⚠ 文档尚未保存：当前仅能用实时文本块审校，脚注、合并单元格等完整 OOXML 结构可能无法提取。建议先在 WPS 中按 Ctrl+S 保存为 .docx，再点击“刷新”开始科学性审校。";
                warn.classList.remove("hidden");
            } else {
                warn.textContent = "";
                warn.classList.add("hidden");
            }
        }
    }

    // ------------------------------------------------------------------
    // 文字校对：数据构造与渲染
    // ------------------------------------------------------------------

    function blocksPayload(blocks) {
        return (blocks || []).map(function (block) {
            return {
                index: block.index,
                text: block.text,
                kind: block.kind,
                table_index: block.table_index,
                row: block.row,
                col: block.col,
                has_objects: Boolean(block.has_objects),
                object_labels: block.object_labels || []
            };
        });
    }

    function blockFor(item) {
        for (var i = 0; i < state.blocks.length; i += 1) {
            if (state.blocks[i].index === item.paragraph_index) {
                return state.blocks[i];
            }
        }
        return null;
    }

    function isObjectItem(item) {
        var block = blockFor(item);
        return Boolean(item && (item.has_objects || (block && block.has_objects)));
    }

    function itemLocation(item) {
        var block = blockFor(item);
        if (block && block.kind === "table_cell" && block.table_index) {
            if (block.row && block.col) {
                return "表 " + block.table_index + " · " + block.row + "行" + block.col + "列";
            }
            return "表 " + block.table_index + " · " + (block.col ? "第" + block.col + "列" : "单元格");
        }
        if (block && block.paragraph_number) {
            return "第 " + block.paragraph_number + " 段";
        }
        return "段落 " + ((Number(item.paragraph_index) || 0) + 1);
    }

    function itemCategoryName(item) {
        return String((item && item.category) || "").trim();
    }

    function itemCategoryKey(item) {
        var c = itemCategoryName(item).toLowerCase();
        if (/错别|别字|错字|typo/.test(c)) {
            return "typo";
        }
        if (/标点|格式|空格|缩进|换行|punct|style/.test(c)) {
            return "punct";
        }
        if (/逻辑|术语|搭配|语法|冗余|重复|用词|一致|编号|序号|logic|grammar|terminology|collocation|redundancy/.test(c)) {
            return "logic";
        }
        return "other";
    }

    function matchFilter(item, filter) {
        if (filter === "all") {
            return true;
        }
        if (filter === "object") {
            return isObjectItem(item);
        }
        return itemCategoryKey(item) === filter;
    }

    function isSelectableItem(item) {
        return Boolean(item) && !isObjectItem(item) && item.fixable !== false;
    }

    function updateFilterCounts() {
        var counts = { all: state.items.length, typo: 0, logic: 0, punct: 0, object: 0 };
        state.items.forEach(function (item) {
            if (isObjectItem(item)) {
                counts.object += 1;
            }
            var key = itemCategoryKey(item);
            if (key === "typo" || key === "logic" || key === "punct") {
                counts[key] += 1;
            }
        });
        Object.keys(counts).forEach(function (key) {
            var el = $("filterCount-" + key);
            if (el) {
                el.textContent = String(counts[key]);
            }
        });
    }

    function renderSummary() {
        var el = $("summary");
        if (!el) {
            return;
        }
        if (!state.items.length) {
            el.textContent = state.scanFinished ? "当前没有待处理的校对建议。" : "";
            return;
        }
        var summary = core.summarize ? core.summarize(state.items) : { total: state.items.length, ai: 0, rule: 0, fixable: 0, selected: 0 };
        var text = "共 " + state.items.length + " 项（AI " + summary.ai + " / 规则 " + summary.rule +
            "），可应用 " + summary.fixable + " 项，已勾选 " + summary.selected + " 项";
        if (state.filter !== "all") {
            text += " · 当前筛选 " + state.items.filter(function (item) {
                return matchFilter(item, state.filter);
            }).length + " 项";
        }
        el.textContent = text;
    }

    function updateBatchUI() {
        var selectable = state.items.filter(isSelectableItem);
        var selectedCount = selectable.filter(function (item) {
            return item._selected !== false;
        }).length;
        var selectAllBtn = $("btnSelectAll");
        if (selectAllBtn) {
            var allSelected = selectable.length > 0 && selectedCount === selectable.length;
            selectAllBtn.textContent = allSelected ? "取消全选" : "全选";
            selectAllBtn.disabled = !selectable.length;
        }
        var applyBtn = $("btnApply");
        if (applyBtn) {
            applyBtn.disabled = state.scanning || !selectedCount;
        }
        var filterRow = $("filterRow");
        var batchRow = $("batchRow");
        if (filterRow) {
            filterRow.classList.toggle("hidden", !state.items.length && !state.scanFinished);
        }
        if (batchRow) {
            batchRow.classList.toggle("hidden", !state.items.length && !state.scanFinished);
        }
    }

    function updateSummaryAndCounts() {
        renderSummary();
        updateFilterCounts();
        updateBatchUI();
    }

    function renderItems() {
        var container = $("results");
        if (!container) {
            return;
        }
        container.innerHTML = "";
        if (!state.items.length) {
            if (state.scanFinished) {
                container.appendChild(makeDiv("hint", "未发现问题，或所有建议已处理。可重新校对全文，或在 WPS 中查看修订/批注。"));
            }
            return;
        }
        var visible = state.items.filter(function (item) {
            return matchFilter(item, state.filter);
        });
        if (!visible.length) {
            container.appendChild(makeDiv("hint", "当前筛选条件下没有建议，换个筛选试试。"));
            return;
        }
        visible.forEach(function (item) {
            container.appendChild(renderItemCard(item));
        });
    }

    function renderItemCard(item) {
        var objectItem = isObjectItem(item);
        var fixable = item.fixable !== false;
        var card = makeDiv("item" + (objectItem ? " object-item" : ""), "");

        var head = makeDiv("item-head", "");
        var checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.checked = item._selected !== false && fixable && !objectItem;
        checkbox.disabled = !fixable || objectItem;
        checkbox.title = checkbox.disabled ? "该条不可自动应用" : "勾选后可批量应用";
        checkbox.addEventListener("change", function () {
            item._selected = checkbox.checked;
            updateSummaryAndCounts();
        });
        head.appendChild(checkbox);
        head.appendChild(makeSpan("loc", itemLocation(item)));

        var category = itemCategoryName(item);
        if (category) {
            head.appendChild(makeSpan("badge cat", category));
        }
        head.appendChild(makeSpan(
            "badge " + (item.source === "rule" ? "rule" : "src"),
            item.source === "rule" ? "规则" : (item.source === "ai" ? "AI" : (item.source || "AI"))
        ));
        if (objectItem) {
            head.appendChild(makeSpan("badge nonfix", "含对象·仅提示"));
        } else if (!fixable) {
            head.appendChild(makeSpan("badge nonfix", "仅提示"));
        }
        card.appendChild(head);

        var body = makeDiv("item-body", "");
        body.title = "点击定位到 WPS 文档";
        body.appendChild(makeSpan("original", item.type === "insert" ? "（插入）" : (item.original || "（空）")));
        body.appendChild(makeSpan("arrow", "→"));
        body.appendChild(makeSpan("revised", item.type === "delete" ? "（删除）" : (item.revised || "（无建议）")));
        body.addEventListener("click", function () {
            locateProofItem(item);
        });
        card.appendChild(body);

        if (item.reason) {
            card.appendChild(makeDiv("reason", item.reason));
        }
        if (item.note) {
            card.appendChild(makeDiv("reason note", item.note));
        }

        var actions = makeDiv("item-actions", "");
        var locateBtn = document.createElement("button");
        locateBtn.type = "button";
        locateBtn.className = "mini ghost";
        locateBtn.textContent = "定位";
        locateBtn.addEventListener("click", function () {
            locateProofItem(item);
        });
        actions.appendChild(locateBtn);
        actions.appendChild(makeSpan("spacer", ""));

        var ignoreBtn = document.createElement("button");
        ignoreBtn.type = "button";
        ignoreBtn.className = "mini ghost";
        ignoreBtn.textContent = "忽略";
        ignoreBtn.addEventListener("click", function () {
            ignoreProofItem(item);
        });
        actions.appendChild(ignoreBtn);

        var applyBtn = document.createElement("button");
        applyBtn.type = "button";
        applyBtn.className = "mini";
        applyBtn.textContent = "应用";
        applyBtn.disabled = objectItem || !fixable;
        applyBtn.title = applyBtn.disabled ? "含对象或仅提示的条目不可自动应用" : "以当前处理方式写入 WPS";
        applyBtn.addEventListener("click", function () {
            applySingleProofItem(item);
        });
        actions.appendChild(applyBtn);

        card.appendChild(actions);
        return card;
    }

    function locateProofItem(item) {
        try {
            if (typeof wps.locateItem === "function") {
                wps.locateItem(state.blocks, item);
                setStatus("已定位：" + itemLocation(item), "success");
            }
        } catch (error) {
            setStatus("定位失败：" + errorMessage(error), "error");
        }
    }

    // ------------------------------------------------------------------
    // 文字校对：状态与渲染辅助
    // ------------------------------------------------------------------

    function clearPreviewRanges() {
        if (state.previewRanges.length) {
            try {
                if (typeof wps.clearHighlights === "function") {
                    wps.clearHighlights(state.previewRanges);
                }
            } catch (error) {
                // 忽略失效 Range。
            }
        }
        state.previewRanges = [];
    }

    function setProofProgress(percent) {
        var bar = $("progressBar");
        if (bar) {
            var p = Math.max(0, Math.min(100, Math.round(percent)));
            bar.style.width = p + "%";
        }
    }

    function setProgressText(text) {
        var el = $("progressText");
        if (el) {
            el.textContent = text || "";
        }
    }

    function resetThinking() {
        if ($("thinkingText")) {
            $("thinkingText").textContent = "";
        }
        if ($("thinkingMeta")) {
            $("thinkingMeta").textContent = "0 字";
        }
        if ($("thinkingBox")) {
            $("thinkingBox").classList.add("hidden");
            $("thinkingBox").open = false;
        }
        if ($("thinkingText")) {
            $("thinkingText").textContent = "";
        }
        state._thinkingLength = 0;
    }

    function appendThinking(text) {
        if (!text) {
            return;
        }
        var box = $("thinkingBox");
        var pre = $("thinkingText");
        if (box) {
            box.classList.remove("hidden");
        }
        if (pre) {
            pre.textContent += text;
            pre.scrollTop = pre.scrollHeight;
        }
        state._thinkingLength = (state._thinkingLength || 0) + String(text).length;
        var meta = $("thinkingMeta");
        if (meta) {
            meta.textContent = state._thinkingLength + " 字";
        }
    }

    function resetRagRefs() {
        if ($("ragRefsList")) {
            $("ragRefsList").innerHTML = "";
        }
        if ($("ragRefsCount")) {
            $("ragRefsCount").textContent = "0 条";
        }
        if ($("ragRefsBox")) {
            $("ragRefsBox").classList.add("hidden");
            $("ragRefsBox").open = false;
        }
        state._ragSeen = {};
        state._ragCount = 0;
    }

    function ragRefText(ref) {
        if (ref === null || ref === undefined) {
            return "";
        }
        if (typeof ref === "string") {
            return ref;
        }
        if (typeof ref !== "object") {
            return String(ref);
        }
        var source = ref.kb_name || ref.source_name || ref.source || ref.file || ref.doc || "";
        var heading = ref.heading || ref.title || ref.section || "";
        var snippet = ref.content || ref.text || ref.snippet || "";
        var score = ref.score !== undefined && ref.score !== null && !isNaN(Number(ref.score))
            ? "（score " + Number(ref.score).toFixed(3) + "）" : "";
        var head = [source, heading].filter(Boolean).join(" › ");
        var body = String(snippet).replace(/\s+/g, " ").trim();
        if (body.length > 240) {
            body = body.slice(0, 240) + "…";
        }
        return (head ? head + "：" : "") + body + score;
    }

    function addRagRefs(refs, count) {
        var list = $("ragRefsList");
        if (!list) {
            return;
        }
        var arr = Array.isArray(refs) ? refs : (refs ? [refs] : []);
        if (!state._ragSeen) {
            state._ragSeen = {};
        }
        arr.forEach(function (ref) {
            var text = ragRefText(ref);
            if (!text) {
                return;
            }
            // 去重：优先按 来源名+标题(+正文摘要) 识别；result.rag_refs 往往只有来源和标题，
            // 与 rag 事件里的完整参考指向同一片段，不应重复展示。
            var identity = "";
            var headKey = "";
            var content = "";
            if (ref && typeof ref === "object") {
                var source = ref.source_name || ref.file || "";
                var heading = ref.heading || ref.title || "";
                content = String(ref.content || ref.text || ref.snippet || "");
                if (source || heading) {
                    headKey = "sh|" + source + "|" + heading;
                    identity = headKey + "|" + content.slice(0, 80);
                } else {
                    identity = "t|" + text.slice(0, 200);
                }
            } else {
                identity = "s|" + text.slice(0, 200);
            }
            if (state._ragSeen[identity]) {
                return;
            }
            if (headKey && !content && state._ragSeen[headKey]) {
                return;
            }
            state._ragSeen[identity] = true;
            if (headKey) {
                state._ragSeen[headKey] = true;
            }
            state._ragCount = (state._ragCount || 0) + 1;
            var item = makeDiv("rag-ref", text);
            list.appendChild(item);
        });
        var total = (state._ragCount || 0);
        if (count !== undefined && Number(count) > total) {
            total = Number(count);
        }
        if ($("ragRefsCount")) {
            $("ragRefsCount").textContent = total + " 条";
        }
        if ((state._ragCount || 0) > 0 && $("ragRefsBox")) {
            $("ragRefsBox").classList.remove("hidden");
        }
    }

    // ------------------------------------------------------------------
    // 文字校对：扫描（SSE）
    // ------------------------------------------------------------------

    function setProofBusy(flag) {
        state.scanning = Boolean(flag);
        ["btnScanSelection", "btnScanFull", "btnAddComments"].forEach(function (id) {
            var btn = $(id);
            if (btn) {
                btn.disabled = flag;
            }
        });
        var stop = $("btnStop");
        if (stop) {
            stop.disabled = !flag;
        }
        updateBatchUI();
    }

    function selectedRequirements() {
        return ($("requirements") && $("requirements").value) || "";
    }

    function startScan(scope) {
        if (state.scanning) {
            return;
        }
        if (!state.connected) {
            setStatus("请先在“设置”中连接本地服务。", "error");
            toast("请先连接本地服务", "error");
            switchTab("settings");
            return;
        }
        var providerId = providerIdForCheck();
        if (!providerId) {
            setStatus("请先在“设置”中选择 AI 供应商。", "error");
            toast("请先选择 AI 供应商", "error");
            switchTab("settings");
            return;
        }
        if (!wps.collectBlocks) {
            setStatus("当前页面未加载 WPS 接口（请从 WPS 任务窗格打开）。", "error");
            return;
        }
        var collected = null;
        try {
            collected = wps.collectBlocks(scope === "selection" ? "selection" : "full");
        } catch (error) {
            setStatus(errorMessage(error), "error");
            toast(errorMessage(error), "error");
            return;
        }
        var blocks = (collected && collected.blocks) || [];
        var tables = (collected && collected.tables) || [];
        if (!blocks.length) {
            setStatus("未获取到可校对的正文内容。", "error");
            toast("未获取到正文内容", "error");
            return;
        }
        state.blocks = blocks;
        state.tables = tables;
        state.items = [];
        state.undoOps = [];
        state.undoSnapshot = null;
        state.scanFinished = false;
        state.filter = "all";
        updateFilterPills();
        updateUndoButton();
        clearPreviewRanges();
        resetThinking();
        resetRagRefs();
        showWarnings("warnings", []);
        setProgressText("准备校对…");
        setProofProgress(2);
        if ($("progressWrap")) {
            $("progressWrap").classList.remove("hidden");
        }
        renderItems();
        updateSummaryAndCounts();

        var kbIds = selectedKbIds();
        var body = {
            provider_id: providerId,
            blocks: blocksPayload(blocks),
            table_list: tables,
            prompt_preset_id: (($("promptSelect") && $("promptSelect").value) || state.activePromptId || DEFAULT_PROMPT_ID),
            kb_ids: kbIds,
            options: {
                requirements: selectedRequirements(),
                thinking_mode: ($("thinkingMode") && $("thinkingMode").value) || "default",
                reasoning_effort: ($("reasoningEffort") && $("reasoningEffort").value) || "medium",
                enable_evaluator: Boolean($("enableEvaluator") && $("enableEvaluator").checked),
                max_chars: 24000,
                max_blocks: 400,
                kb_ids: kbIds
            }
        };

        setProofBusy(true);
        setStatus(
            "正在校对 " + blocks.length + " 个段落/单元格" +
                (tables.length ? "（含 " + tables.length + " 个表格）" : "") + "…"
        );
        state.scanAbort = new AbortController();
        var streamError = "";

        apiStream("/check/stream", body, {
            status: function (data) {
                var text = (data && (data.message || data.stage)) || "";
                if (text) {
                    setProgressText(text);
                    setStatus("校对进行中：" + text);
                }
            },
            rag: function (data) {
                data = data || {};
                addRagRefs(data.refs || [], data.count);
                if (data.count !== undefined) {
                    setProgressText("知识库命中 " + data.count + " 条参考");
                }
            },
            thinking: function (data) {
                data = data || {};
                appendThinking(data.text || "");
            },
            chunk_progress: function (data) {
                data = data || {};
                var total = Number(data.total) || 0;
                var current = Number(data.current) || 0;
                if (total > 0) {
                    var percent = 10 + Math.round((Math.min(current, total) / total) * 75);
                    setProofProgress(percent);
                    setProgressText("AI 校对进度：" + current + " / " + total + " 块");
                }
            },
            evaluator: function (data) {
                data = data || {};
                setProgressText("二次复核：检查 " + (data.checked || 0) + " 条，保留 " + (data.kept || 0) + " 条，剔除 " + (data.dropped || 0) + " 条");
            },
            result: function (data) {
                data = data || {};
                state.scanFinished = true;
                state.items = (data.items || []).map(function (item) {
                    item._selected = !isObjectItem(item) && item.fixable !== false;
                    return item;
                });
                state.lastResult = data;
                refreshDocumentInfo();
                if (data.rag_refs) {
                    addRagRefs(data.rag_refs, Array.isArray(data.rag_refs) ? data.rag_refs.length : undefined);
                }
                if (data.reasoning && !(state._thinkingLength > 0)) {
                    appendThinking(typeof data.reasoning === "string" ? data.reasoning : JSON.stringify(data.reasoning));
                }
                var warnLines = [];
                if (data.warnings) {
                    (Array.isArray(data.warnings) ? data.warnings : [data.warnings]).forEach(function (line) {
                        if (line) {
                            warnLines.push(String(line));
                        }
                    });
                }
                if (data.ai_error) {
                    warnLines.unshift("AI 调用异常：" + data.ai_error);
                }
                showWarnings("warnings", warnLines);
                setProofProgress(100);
                renderItems();
                updateSummaryAndCounts();
                var objectCount = state.items.filter(isObjectItem).length;
                if (!state.items.length) {
                    setProgressText("校对完成，未发现问题");
                    setStatus(
                        "校对完成，未发现问题。扫描 " + blocks.length + " 块，表格 " + tables.length + " 个。" +
                            (warnLines.length ? " 见上方提示。" : ""),
                        warnLines.length ? "warning" : "success"
                    );
                } else {
                    setProgressText("校对完成：共 " + state.items.length + " 项建议");
                    setStatus(
                        "校对完成：共 " + state.items.length + " 项" +
                            (objectCount ? "（其中 " + objectCount + " 项含对象，仅提示）" : "") +
                            (warnLines.length ? "；有提示见上方。" : "。"),
                        warnLines.length ? "warning" : "success"
                    );
                }
            },
            error: function (data) {
                streamError = (data && (data.error || data.message)) || "校对流返回错误";
                setStatus("校对失败：" + streamError, "error");
                showWarnings("warnings", [streamError]);
                toast("校对失败", "error");
            }
        }, state.scanAbort.signal).then(function () {
            if (!streamError) {
                setProofProgress(100);
            }
            // 校对完成后按开关自动以 WPS 批注呈现（不改动正文）。
            if (!streamError && state.items.length && $("autoAddComments") && $("autoAddComments").checked) {
                addCommentsForAll(true);
            }
        }).catch(function (error) {
            if (isAbortError(error)) {
                setStatus("已停止校对。", "warning");
                setProgressText("已停止");
                toast("已停止校对", "warning");
            } else {
                setStatus("校对失败：" + errorMessage(error), "error");
                showWarnings("warnings", [errorMessage(error)]);
                toast("校对失败", "error");
            }
        }).then(function () {
            state.scanAbort = null;
            setProofBusy(false);
            refreshRevisionBadge();
        });
    }

    function stopScan() {
        if (state.scanAbort) {
            try {
                state.scanAbort.abort();
            } catch (error) {
                // 忽略。
            }
        }
    }

    // ------------------------------------------------------------------
    // 文字校对：批注 / 应用 / 撤销 / 筛选
    // ------------------------------------------------------------------

    function addCommentsForAll(auto) {
        if (!state.items.length) {
            if (!auto) {
                setStatus("没有可加批注的建议，请先校对。", "error");
            }
            return;
        }
        try {
            var result = wps.addCommentsForItems(state.blocks, state.items) || {};
            var added = countOf(result.added);
            var skipped = countOf(result.skipped);
            var failed = countOf(result.failed);
            var summary = "已添加批注 " + added + " 条" +
                (skipped ? "，跳过 " + skipped + " 条" : "") +
                (failed ? "，失败 " + failed + " 条" : "");
            if (auto) {
                summary = "校对完成并自动以批注呈现：" + summary;
            }
            setStatus(summary + "。", failed ? "warning" : "success");
            toast("已添加批注 " + added + " 条", failed ? "warning" : "success");
            refreshDocumentInfo();
            refreshRevisionBadge();
        } catch (error) {
            setStatus("添加批注失败：" + errorMessage(error), "warning");
            if (!auto) {
                toast("添加批注失败", "error");
            }
        }
    }

    function clearProofComments() {
        try {
            var result = wps.clearProofComments() || {};
            setStatus("已清除校对批注 " + (Number(result.deleted) || 0) + " 条。", "success");
            toast("已清除校对批注", "success");
            refreshDocumentInfo();
        } catch (error) {
            setStatus("清除校对批注失败：" + errorMessage(error), "error");
            toast("清除校对批注失败", "error");
        }
    }

    function preview() {
        if (!state.blocks.length || !state.items.length) {
            setStatus("请先执行一次校对。", "error");
            return;
        }
        clearPreviewRanges();
        var items = core.selectedFixable ? core.selectedFixable(state.items) : state.items.filter(isSelectableItem);
        if (!items.length) {
            setStatus("没有可预览的修改项（请勾选可应用条目）。", "error");
            return;
        }
        try {
            state.previewRanges = wps.highlightPreview(state.blocks, items) || [];
            setStatus("已高亮 " + state.previewRanges.length + " 处，可点击“应用勾选项”写入文档。", "success");
        } catch (error) {
            setStatus("预览失败：" + errorMessage(error), "error");
        }
    }

    function clearPreview() {
        clearPreviewRanges();
        setStatus("已清除预览高亮。", "success");
    }

    function applySingleProofItem(item) {
        if (!item || isObjectItem(item) || item.fixable === false) {
            setStatus("该条含对象或仅提示，不可自动应用。", "error");
            return;
        }
        if (!wps.applySingleItem) {
            setStatus("当前 WPS 接口不支持单条应用。", "error");
            return;
        }
        var mode = $("modeRevision") && $("modeRevision").checked ? "revision" : "suggest";
        state.undoSnapshot = { blocks: state.blocks, items: state.items, tables: state.tables };
        try {
            clearPreviewRanges();
            var result = wps.applySingleItem(state.blocks, item, mode) || {};
            if (!result.applied) {
                state.undoSnapshot = null;
                var reason = (result.skipped && result.skipped[0] && result.skipped[0].reason) ||
                    "所在段落/单元格已失效或原文已变更";
                setStatus("该条未能写入：" + reason, "error");
                toast("应用失败", "error");
                return;
            }
            // 与旧版保持一致：撤销只针对最近一次应用，快照与 undoOps 成对更新。
            state.undoOps = result.undoOps || [];
            updateUndoButton();
            // 不整体清空：更新被编辑 block 的文本，并重映射其余项的偏移。
            var remapped = core.remapAfterApply
                ? core.remapAfterApply(state.blocks, state.items, item, mode === "revision")
                : { blocks: state.blocks, items: state.items.filter(function (it) { return it !== item; }) };
            state.blocks = remapped.blocks;
            state.items = remapped.items;
            if (state.filter !== "all" && state.filter !== "object") {
                var remainingInFilter = state.items.filter(function (it) { return matchFilter(it, state.filter); });
                if (!remainingInFilter.length) {
                    state.filter = "all";
                    updateFilterPills();
                }
            }
            renderItems();
            updateSummaryAndCounts();
            refreshRevisionBadge();
            setStatus(
                "已" + (mode === "revision" ? "以修订形式" : "直接") + "应用当前条" +
                    (result.via === "comment_scope" ? "（批注范围）" : "") +
                    "，剩余 " + state.items.length + " 项可继续处理。",
                "success"
            );
            toast("已应用当前条", "success");
        } catch (error) {
            setStatus("应用当前条失败：" + errorMessage(error), "error");
            toast("应用当前条失败", "error");
        }
    }

    function ignoreProofItem(item) {
        var removedComment = false;
        try {
            if (typeof wps.removeCommentForItem === "function") {
                removedComment = Boolean(wps.removeCommentForItem(item));
            }
        } catch (error) {
            removedComment = false;
        }
        var idx = state.items.indexOf(item);
        if (idx !== -1) {
            state.items.splice(idx, 1);
        }
        item._selected = false;
        renderItems();
        updateSummaryAndCounts();
        refreshDocumentInfo();
        setStatus(
            "已忽略该条" + (removedComment ? "并移除对应批注" : "") + "，剩余 " + state.items.length + " 项。",
            "success"
        );
    }

    function applySelected() {
        if (state.scanning) {
            return;
        }
        if (!state.blocks.length || !state.items.length) {
            setStatus("请先执行一次校对。", "error");
            return;
        }
        var selected = core.selectedFixable ? core.selectedFixable(state.items) : state.items.filter(function (item) {
            return item._selected !== false && isSelectableItem(item);
        });
        var blocked = selected.filter(isObjectItem);
        var items = selected.filter(function (item) {
            return !isObjectItem(item);
        });
        if (!items.length) {
            setStatus("没有可应用的修改项；含图片/链接等对象的段落只能人工处理。", "error");
            return;
        }
        var mode = $("modeRevision") && $("modeRevision").checked ? "revision" : "suggest";
        state.undoSnapshot = { blocks: state.blocks, items: state.items, tables: state.tables };
        try {
            clearPreviewRanges();
            var result = wps.applyItems(state.blocks, items, mode) || {};
            state.undoOps = result.undoOps || [];
            updateUndoButton();
            state.blocks = [];
            state.tables = [];
            state.items = [];
            state.scanFinished = false;
            state.filter = "all";
            updateFilterPills();
            renderItems();
            updateSummaryAndCounts();
            refreshDocumentInfo();
            refreshRevisionBadge();
            var skippedCount = countOf(result.skipped);
            var message =
                (mode === "revision"
                    ? "已写入 " + (Number(result.applied) || 0) + " 处修订；可在 WPS“审阅”中接受/拒绝，或使用本面板按钮。"
                    : "已应用 " + (Number(result.applied) || 0) + " 处修改。建议重新校对以刷新位置。") +
                (blocked.length ? " 已跳过 " + blocked.length + " 处含对象的修改。" : "") +
                (skippedCount ? " 另有 " + skippedCount + " 处未写入（原文已变更或定位失败）。" : "");
            setStatus(message, skippedCount ? "warning" : "success");
            toast("已应用 " + (Number(result.applied) || 0) + " 处", skippedCount ? "warning" : "success");
        } catch (error) {
            setStatus("应用失败：" + errorMessage(error), "error");
            toast("应用失败", "error");
        }
    }

    function updateUndoButton() {
        var button = $("btnUndo");
        if (button) {
            button.disabled = !state.undoOps || !state.undoOps.length;
        }
    }

    function undoLastApply() {
        if (!state.undoOps || !state.undoOps.length) {
            setStatus("没有可撤销的本次应用。", "error");
            return;
        }
        try {
            var result = wps.undoItems(state.undoOps) || {};
            state.undoOps = [];
            updateUndoButton();
            if (state.undoSnapshot) {
                state.blocks = state.undoSnapshot.blocks;
                state.items = state.undoSnapshot.items;
                state.tables = state.undoSnapshot.tables;
                state.undoSnapshot = null;
                state.scanFinished = true;
                renderItems();
                updateSummaryAndCounts();
            }
            refreshDocumentInfo();
            refreshRevisionBadge();
            var undoFailed = countOf(result.skipped);
            setStatus(
                "已撤销本次应用的 " + (Number(result.applied) || 0) + " 处修改。" +
                    (undoFailed ? " 有 " + undoFailed + " 处未能撤销。" : ""),
                undoFailed ? "warning" : "success"
            );
        } catch (error) {
            setStatus("撤销失败：" + errorMessage(error), "error");
            toast("撤销失败", "error");
        }
    }

    function acceptRevisions() {
        try {
            wps.acceptAllRevisions();
            setStatus("已接受文档中的全部修订。", "success");
            toast("已接受全部修订", "success");
            refreshDocumentInfo();
            refreshRevisionBadge();
        } catch (error) {
            setStatus("接受修订失败：" + errorMessage(error), "error");
        }
    }

    function rejectRevisions() {
        try {
            wps.rejectAllRevisions();
            setStatus("已拒绝文档中的全部修订。", "success");
            toast("已拒绝全部修订", "success");
            refreshDocumentInfo();
            refreshRevisionBadge();
        } catch (error) {
            setStatus("拒绝修订失败：" + errorMessage(error), "error");
        }
    }

    function toggleSelectAll() {
        var selectable = state.items.filter(isSelectableItem);
        var allSelected = selectable.length > 0 && selectable.every(function (item) {
            return item._selected !== false;
        });
        state.items.forEach(function (item) {
            if (isSelectableItem(item)) {
                item._selected = !allSelected;
            }
        });
        renderItems();
        updateSummaryAndCounts();
    }

    function updateFilterPills() {
        var pills = document.querySelectorAll("#filterRow .pill-btn");
        for (var i = 0; i < pills.length; i += 1) {
            pills[i].classList.toggle("active", pills[i].getAttribute("data-filter") === state.filter);
        }
    }

    function setFilter(filter) {
        state.filter = filter || "all";
        updateFilterPills();
        renderItems();
        updateSummaryAndCounts();
    }

    // ------------------------------------------------------------------
    // 科学性审校
    // ------------------------------------------------------------------

    function appendScienceThinking(text) {
        if (!text) {
            return;
        }
        var box = $("scienceThinkingBox");
        var pre = $("scienceThinkingText");
        if (box) {
            box.classList.remove("hidden");
        }
        if (pre) {
            pre.textContent += text;
            pre.scrollTop = pre.scrollHeight;
        }
        state.science._thinkingLength = (state.science._thinkingLength || 0) + String(text).length;
        if ($("scienceThinkingMeta")) {
            $("scienceThinkingMeta").textContent = state.science._thinkingLength + " 字";
        }
    }

    function prettyScienceEntry(entry) {
        if (entry === null || entry === undefined) {
            return "";
        }
        if (typeof entry === "string") {
            return entry;
        }
        if (typeof entry !== "object") {
            return String(entry);
        }
        var label = entry.label || entry.title || entry.name || entry.id || entry.test || entry.method ||
            entry.query || entry.kind || entry.status || "";
        var detail = entry.detail || entry.summary || entry.message || entry.conclusion || entry.result ||
            entry.description || entry.note || "";
        if (label || detail) {
            var detailText = detail && typeof detail === "object" ? safeJson(detail) : String(detail || "");
            return [label, detailText].filter(Boolean).join("：");
        }
        return safeJson(entry);
    }

    function safeJson(value) {
        try {
            return JSON.stringify(value);
        } catch (error) {
            return String(value);
        }
    }

    function renderScienceVerify() {
        var list = $("scienceVerifyList");
        if (!list) {
            return;
        }
        list.innerHTML = "";
        var stats = state.science.statsResults || [];
        var search = state.science.searchResults || [];
        var total = 0;
        stats.forEach(function (entry) {
            total += 1;
            var row = makeDiv("verify-entry", "");
            row.appendChild(makeSpan("verify-kind", "统计复算"));
            row.appendChild(document.createTextNode(prettyScienceEntry(entry)));
            list.appendChild(row);
        });
        search.forEach(function (entry) {
            total += 1;
            var row = makeDiv("verify-entry", "");
            row.appendChild(makeSpan("verify-kind", "全文检索"));
            row.appendChild(document.createTextNode(prettyScienceEntry(entry)));
            list.appendChild(row);
        });
        if (!total) {
            list.appendChild(makeDiv("hint", "暂无复算/检索日志。"));
        }
        if ($("scienceVerifyMeta")) {
            $("scienceVerifyMeta").textContent = total + " 条";
        }
        if (total && $("scienceVerifyBox")) {
            $("scienceVerifyBox").classList.remove("hidden");
        }
        var box = $("scienceVerifyBox");
        if (box && total) {
            box.classList.remove("hidden");
        }
    }

    function setScienceStage(text, kind) {
        var el = $("scienceStage");
        if (!el) {
            return;
        }
        el.textContent = text || "";
        el.className = "stage-line" + (kind ? " " + kind : "");
    }

    function scienceGroupRank(category) {
        var idx = SCIENCE_GROUP_ORDER.indexOf(category);
        return idx === -1 ? 99 : idx;
    }

    function renderScienceSummary() {
        var el = $("scienceSummary");
        if (!el) {
            return;
        }
        var parts = [];
        if (state.science.comments.length) {
            var categories = {};
            state.science.comments.forEach(function (c) {
                var cat = String(c.category || "未分类");
                categories[cat] = true;
            });
            parts.push("共 " + state.science.comments.length + " 条修改意见，涉及 " + Object.keys(categories).length + " 个类别（仅批注，不改动正文）");
        }
        if (state.science.sourceMode) {
            parts.push("提取来源：" + (state.science.sourceMode === "docx_accepted" ? "已保存 docx（接受修订后视图）" : state.science.sourceMode));
        }
        if (state.science.skillSource) {
            parts.push("技能来源：" + state.science.skillSource);
        }
        if (state.science.exportPath) {
            parts.push("已导出：" + state.science.exportPath);
        }
        el.textContent = parts.join(" · ");
    }

    function renderScience() {
        var container = $("scienceResults");
        if (!container) {
            return;
        }
        container.innerHTML = "";
        renderScienceSummary();
        var comments = state.science.comments || [];
        if (!comments.length) {
            if (state.scienceFinished) {
                container.appendChild(makeDiv("hint", "本次审校未输出修改意见。可查看 WPS 批注或“修改意见”Markdown。"));
            }
            return;
        }
        var groups = [];
        var map = {};
        comments.forEach(function (comment) {
            var cat = String((comment && comment.category) || "未分类").trim() || "未分类";
            if (!map[cat]) {
                map[cat] = [];
                groups.push(cat);
            }
            map[cat].push(comment);
        });
        groups.sort(function (a, b) {
            var ra = scienceGroupRank(a);
            var rb = scienceGroupRank(b);
            return ra === rb ? 0 : (ra < rb ? -1 : 1);
        });
        groups.forEach(function (cat, gi) {
            var head = makeDiv("group-head", (CN_NUM[gi] || String(gi + 1)) + "、" + cat);
            container.appendChild(head);
            map[cat].forEach(function (comment) {
                container.appendChild(renderScienceCard(comment));
            });
        });
    }

    function renderScienceCard(comment) {
        var card = makeDiv("item science-item", "");
        var head = makeDiv("item-head", "");
        if (comment.category) {
            head.appendChild(makeSpan("badge cat", comment.category));
        }
        if (comment.target_id) {
            head.appendChild(makeSpan("target", String(comment.target_id)));
        }
        head.appendChild(makeSpan("spacer", ""));
        if (comment.id) {
            head.appendChild(makeSpan("badge src", String(comment.id)));
        }
        if (comment._commentAdded) {
            head.appendChild(makeSpan("badge", "已写入批注"));
        }
        card.appendChild(head);

        if (comment.anchor_text) {
            card.appendChild(makeDiv("anchor", "原文：" + comment.anchor_text));
        }
        card.appendChild(makeDiv("comment-text", comment.comment || comment.text || ""));

        var actions = makeDiv("item-actions", "");
        actions.appendChild(makeSpan("spacer", ""));
        var locateBtn = document.createElement("button");
        locateBtn.type = "button";
        locateBtn.className = "mini ghost";
        locateBtn.textContent = "定位";
        locateBtn.addEventListener("click", function () {
            try {
                var ok = false;
                if (typeof wps.locateReviewComment === "function") {
                    ok = Boolean(wps.locateReviewComment(comment, state.scienceBlocks || state.blocks));
                }
                setStatus(ok ? "已定位到意见对应位置。" : "已尽量定位（未精确匹配到锚定文本，已选中附近段落）。", ok ? "success" : "warning");
            } catch (error) {
                setStatus("定位失败：" + errorMessage(error), "error");
            }
        });
        actions.appendChild(locateBtn);

        var writeBtn = document.createElement("button");
        writeBtn.type = "button";
        writeBtn.className = "mini";
        writeBtn.textContent = comment._commentAdded ? "已写入" : "写入批注";
        writeBtn.disabled = Boolean(comment._commentAdded);
        writeBtn.addEventListener("click", function () {
            try {
                var result = wps.addReviewComments([comment], state.scienceBlocks || state.blocks) || {};
                var added = countOf(result.added);
                var failed = countOf(result.failed);
                var fallbacks = countOf(result.fallbacks);
                if (added > 0) {
                    comment._commentAdded = true;
                    writeBtn.textContent = "已写入";
                    writeBtn.disabled = true;
                }
                setStatus(
                    "批注写入：" + added + " 条成功" +
                        (failed ? "，" + failed + " 条失败" : "") +
                        (fallbacks ? "（" + fallbacks + " 条锚定回退）" : ""),
                    failed ? "warning" : "success"
                );
                refreshDocumentInfo();
            } catch (error) {
                setStatus("写入批注失败：" + errorMessage(error), "error");
                toast("写入批注失败", "error");
            }
        });
        actions.appendChild(writeBtn);
        card.appendChild(actions);
        return card;
    }

    function setScienceBusy(flag) {
        state.scienceBusy = Boolean(flag);
        var start = $("btnScienceStart");
        var stop = $("btnScienceStop");
        if (start) {
            start.disabled = flag;
        }
        if (stop) {
            stop.disabled = !flag;
        }
        var prog = $("scienceProgressWrap");
        if (prog) {
            prog.classList.toggle("hidden", !flag);
        }
    }

    function startScience() {
        if (state.scienceBusy) {
            return;
        }
        if (!state.connected) {
            setStatus("请先在“设置”中连接本地服务。", "error");
            toast("请先连接本地服务", "error");
            switchTab("settings");
            return;
        }
        var providerId = providerIdForCheck();
        if (!providerId) {
            setStatus("请先在“设置”中选择 AI 供应商。", "error");
            toast("请先选择 AI 供应商", "error");
            switchTab("settings");
            return;
        }
        refreshDocumentInfo();
        var info = state.docInfo || {};
        var docxPath = info.saved && info.full_name && /\.docx$/i.test(info.full_name) ? info.full_name : "";
        var collected = null;
        try {
            collected = wps.collectBlocks ? wps.collectBlocks("full") : null;
        } catch (error) {
            collected = null;
        }
        if (collected) {
            state.blocks = collected.blocks || [];
            state.tables = collected.tables || [];
        } else {
            state.blocks = [];
            state.tables = [];
        }
        if (!docxPath && !state.blocks.length) {
            setStatus("科学性审校需要已保存的 .docx（优先）或当前 WPS 文档中的文本块；请在 WPS 中打开文档后重试。", "error");
            toast("未获取到审校内容", "error");
            return;
        }
        state.scienceBlocks = state.blocks.slice();
        state.science = {
            comments: [],
            markdown: "",
            statsResults: [],
            searchResults: [],
            warnings: [],
            sourceMode: "",
            skillSource: "",
            reasoning: "",
            exportPath: "",
            _thinkingLength: 0
        };
        state.scienceFinished = false;
        // 重置界面
        if ($("scienceResults")) {
            $("scienceResults").innerHTML = "";
        }
        if ($("scienceThinkingText")) {
            $("scienceThinkingText").textContent = "";
        }
        if ($("scienceThinkingMeta")) {
            $("scienceThinkingMeta").textContent = "0 字";
        }
        if ($("scienceThinkingBox")) {
            $("scienceThinkingBox").classList.add("hidden");
            $("scienceThinkingBox").open = false;
        }
        if ($("scienceVerifyList")) {
            $("scienceVerifyList").innerHTML = "";
        }
        if ($("scienceVerifyMeta")) {
            $("scienceVerifyMeta").textContent = "0 条";
        }
        if ($("scienceVerifyBox")) {
            $("scienceVerifyBox").classList.add("hidden");
            $("scienceVerifyBox").open = false;
        }
        if ($("scienceActionBar")) {
            $("scienceActionBar").classList.add("hidden");
        }
        showWarnings("scienceWarnings", []);
        if ($("scienceSummary")) {
            $("scienceSummary").textContent = "";
        }
        setScienceBusy(true);
        setScienceStage("正在启动科学性审校…", "active");

        var payload = {
            provider_id: providerId,
            options: {
                thinking_mode: ($("scienceThinkingMode") && $("scienceThinkingMode").value) || "default",
                reasoning_effort: ($("scienceReasoningEffort") && $("scienceReasoningEffort").value) || "medium"
            }
        };
        if (docxPath) {
            payload.docx_path = docxPath;
        }
        if (state.blocks.length) {
            payload.blocks = blocksPayload(state.blocks);
            payload.table_list = state.tables;
        }
        var skillDir = (state.review && state.review.nursing_skill_dir) || "";
        if (skillDir) {
            payload.skill_dir = skillDir;
        }

        state.scienceAbort = new AbortController();
        var streamError = "";

        apiStream("/review/nursing/stream", payload, {
            status: function (data) {
                data = data || {};
                var msg = data.message || data.stage || "";
                if (msg) {
                    setScienceStage(msg, "active");
                    setStatus("科学性审校：" + msg);
                }
            },
            extract: function (data) {
                data = data || {};
                var mode = data.source_mode || data.sourceMode || "";
                if (mode) {
                    state.science.sourceMode = mode;
                }
                if (data.revisions !== undefined) {
                    state.science.revisions = data.revisions;
                }
                setScienceStage("文本提取完成" + (mode ? "（" + (mode === "docx_accepted" ? "已保存 docx · 接受修订后视图" : mode) + "）" : "") + "，正在生成核验清单…", "active");
            },
            thinking: function (data) {
                data = data || {};
                appendScienceThinking(data.text || "");
            },
            verify_stats: function (data) {
                data = data || {};
                var results = Array.isArray(data.results) ? data.results : (data.results ? [data.results] : []);
                state.science.statsResults = (state.science.statsResults || []).concat(results);
                renderScienceVerify();
                setScienceStage("统计学复算完成：" + (data.count !== undefined ? data.count : results.length) + " 项，正在继续…", "active");
            },
            verify_search: function (data) {
                data = data || {};
                var results = Array.isArray(data.results) ? data.results : (data.results ? [data.results] : []);
                var queries = Array.isArray(data.queries) ? data.queries : [];
                if (queries.length) {
                    results = results.concat(["检索词：" + queries.join("、")]);
                }
                state.science.searchResults = (state.science.searchResults || []).concat(results);
                renderScienceVerify();
                setScienceStage("全文检索完成：" + results.length + " 条记录，正在汇总结论…", "active");
            },
            result: function (data) {
                data = data || {};
                state.scienceFinished = true;
                state.science.comments = (Array.isArray(data.comments) ? data.comments : []).map(function (comment) {
                    return comment || {};
                });
                state.science.markdown = data.markdown || "";
                if (Array.isArray(data.stats_results)) {
                    state.science.statsResults = data.stats_results;
                }
                if (Array.isArray(data.search_results)) {
                    state.science.searchResults = data.search_results;
                }
                state.science.warnings = Array.isArray(data.warnings)
                    ? data.warnings
                    : (data.warnings ? [String(data.warnings)] : []);
                state.science.sourceMode = data.source_mode || state.science.sourceMode;
                state.science.skillSource = data.skill_source || "";
                state.science.revisions = data.revisions;
                if (data.reasoning && !(state.science._thinkingLength > 0)) {
                    appendScienceThinking(typeof data.reasoning === "string" ? data.reasoning : safeJson(data.reasoning));
                }
                renderScienceVerify();
                renderScience();
                showWarnings("scienceWarnings", state.science.warnings);
                if ($("scienceActionBar")) {
                    $("scienceActionBar").classList.remove("hidden");
                }
                setScienceStage(
                    "审校完成：共 " + state.science.comments.length + " 条修改意见（仅批注，不改动正文）。",
                    "success"
                );
                setStatus(
                    "科学性审校完成：共 " + state.science.comments.length + " 条意见" +
                        (state.science.warnings.length ? "，另有 " + state.science.warnings.length + " 条提示。" : "。"),
                    state.science.warnings.length ? "warning" : "success"
                );
                toast("科学性审校完成：共 " + state.science.comments.length + " 条意见", "success");
            },
            error: function (data) {
                streamError = (data && (data.error || data.message)) || "审校流返回错误";
                setScienceStage("审校失败：" + streamError, "error");
                setStatus("科学性审校失败：" + streamError, "error");
                showWarnings("scienceWarnings", [streamError]);
                toast("科学性审校失败", "error");
            }
        }, state.scienceAbort.signal).then(function () {
            if (!streamError && !state.scienceFinished) {
                setScienceStage("审校流已结束，但未收到最终结果；请查看服务日志。", "warning");
            }
        }).catch(function (error) {
            if (isAbortError(error)) {
                setScienceStage("已停止审校。", "warning");
                setStatus("已停止科学性审校。", "warning");
                toast("已停止科学性审校", "warning");
            } else {
                setScienceStage("审校失败：" + errorMessage(error), "error");
                setStatus("科学性审校失败：" + errorMessage(error), "error");
                showWarnings("scienceWarnings", [errorMessage(error)]);
                toast("科学性审校失败", "error");
            }
        }).then(function () {
            state.scienceAbort = null;
            setScienceBusy(false);
            refreshRevisionBadge();
        });
    }

    function stopScience() {
        if (state.scienceAbort) {
            try {
                state.scienceAbort.abort();
            } catch (error) {
                // 忽略。
            }
        }
    }

    function scienceBlocksForAnchor() {
        return state.scienceBlocks || state.blocks || [];
    }

    function writeAllScienceComments() {
        if (!state.science.comments.length) {
            setStatus("没有可写入的修改意见，请先完成科学性审校。", "error");
            return;
        }
        try {
            var result = wps.addReviewComments(state.science.comments, scienceBlocksForAnchor()) || {};
            var added = countOf(result.added);
            var failed = countOf(result.failed);
            var fallbacks = countOf(result.fallbacks);
            if (added > 0 && !failed) {
                state.science.comments.forEach(function (comment) {
                    comment._commentAdded = true;
                });
                renderScience();
            }
            setStatus(
                "写入 WPS 批注：成功 " + added + " 条" +
                    (failed ? "，失败 " + failed + " 条" : "") +
                    (fallbacks ? "（" + fallbacks + " 条锚定回退到段落开头/首段）" : "") + "。",
                failed ? "warning" : "success"
            );
            toast("批注写入完成：成功 " + added + " 条", failed ? "warning" : "success");
            refreshDocumentInfo();
        } catch (error) {
            setStatus("写入批注失败：" + errorMessage(error), "error");
            toast("写入批注失败", "error");
        }
    }

    function exportScienceComments() {
        if (!state.science.comments.length) {
            setStatus("没有可导出的修改意见，请先完成科学性审校。", "error");
            return;
        }
        refreshDocumentInfo();
        var info = state.docInfo || {};
        if (!info.full_name || !/\.docx$/i.test(info.full_name)) {
            setStatus("导出 _批注版.docx 需要当前文档已保存为 .docx；请先按 Ctrl+S 保存后重试。", "error");
            toast("请先保存为 .docx", "error");
            return;
        }
        if (!info.saved) {
            setStatus("当前文档有未保存修改，请先按 Ctrl+S 保存为 .docx 再导出。", "error");
            toast("请先保存文档", "error");
            return;
        }
        setStatus("正在导出 _批注版.docx…");
        apiRequest("/review/nursing/export-comments", {
            method: "POST",
            body: {
                docx_path: info.full_name,
                comments: state.science.comments.map(function (comment) {
                    return {
                        id: comment.id,
                        category: comment.category,
                        target_id: comment.target_id,
                        anchor_text: comment.anchor_text,
                        comment: comment.comment,
                        author: comment.author,
                        initials: comment.initials
                    };
                }),
                force_overwrite: false
            }
        }).then(function (data) {
            state.science.exportPath = data.output_path || "";
            renderScienceSummary();
            setStatus(
                "已导出批注版：" + (data.output_path || "?") +
                    "（共 " + (data.total !== undefined ? data.total : state.science.comments.length) + " 条，锚定 " +
                    (data.anchored !== undefined ? data.anchored : "?") + "，回退 " +
                    (data.fallbacks !== undefined ? data.fallbacks : 0) + "）。",
                "success"
            );
            toast("已导出 _批注版.docx", "success");
        }).catch(function (error) {
            setStatus("导出批注版失败：" + errorMessage(error), "error");
            toast("导出批注版失败", "error");
        });
    }

    function fallbackCopyText(text) {
        try {
            var ta = document.createElement("textarea");
            ta.value = text;
            ta.setAttribute("readonly", "readonly");
            ta.style.position = "fixed";
            ta.style.top = "0";
            ta.style.left = "-9999px";
            ta.style.opacity = "0";
            document.body.appendChild(ta);
            ta.focus();
            ta.select();
            if (typeof ta.setSelectionRange === "function") {
                ta.setSelectionRange(0, ta.value.length);
            }
            var ok = false;
            try {
                ok = document.execCommand("copy");
            } catch (error) {
                ok = false;
            }
            document.body.removeChild(ta);
            return ok;
        } catch (error) {
            return false;
        }
    }

    function copyText(text) {
        if (!text) {
            return Promise.resolve(false);
        }
        if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
            return navigator.clipboard.writeText(text).then(function () {
                return true;
            }).catch(function () {
                return fallbackCopyText(text);
            });
        }
        return Promise.resolve(fallbackCopyText(text));
    }

    function copyScienceMarkdown() {
        var text = state.science.markdown || "";
        if (!text.trim()) {
            setStatus("当前没有可复制的修改意见。", "error");
            return;
        }
        copyText(text).then(function (ok) {
            if (ok) {
                setStatus("已复制修改意见（" + text.length + " 字）到剪贴板。", "success");
                toast("已复制修改意见", "success");
            } else {
                setStatus("复制失败：当前环境不允许访问剪贴板，请手动从审校日志/导出文件中复制。", "error");
                toast("复制失败", "error");
            }
        });
    }

    // ------------------------------------------------------------------
    // 按钮与面板事件
    // ------------------------------------------------------------------

    function bindEvents() {
        // Tabs
        var tabs = document.querySelectorAll("#tabBar .tab");
        for (var i = 0; i < tabs.length; i += 1) {
            (function (btn) {
                btn.addEventListener("click", function () {
                    switchTab(btn.getAttribute("data-tab"));
                });
            })(tabs[i]);
        }

        // 文字校对
        on("modeRevision", "change", function () {
            writeBoolPref("zhproof.modeRevision", $("modeRevision").checked);
        });
        on("autoAddComments", "change", function () {
            writeBoolPref("zhproof.autoAddComments", $("autoAddComments").checked);
        });
        on("btnScanFull", "click", function () { startScan("full"); });
        on("btnScanSelection", "click", function () { startScan("selection"); });
        on("btnStop", "click", stopScan);
        on("btnAddComments", "click", function () { addCommentsForAll(false); });
        on("btnClearComments", "click", clearProofComments);
        on("btnPreview", "click", preview);
        on("btnClearPreview", "click", clearPreview);
        on("btnUndo", "click", undoLastApply);
        on("btnSelectAll", "click", toggleSelectAll);
        on("btnApply", "click", applySelected);
        on("btnAcceptRevisions", "click", acceptRevisions);
        on("btnRejectRevisions", "click", rejectRevisions);
        on("btnReloadKb", "click", function () {
            loadKbs().then(function () {
                toast("知识库列表已刷新", "success");
            }).catch(function (error) {
                setStatus("刷新知识库失败：" + errorMessage(error), "error");
            });
        });
        var filterPills = document.querySelectorAll("#filterRow .pill-btn");
        for (var f = 0; f < filterPills.length; f += 1) {
            (function (pill) {
                pill.addEventListener("click", function () {
                    setFilter(pill.getAttribute("data-filter"));
                });
            })(filterPills[f]);
        }

        // 科学性审校
        on("btnScienceRefreshDoc", "click", function () {
            refreshDocumentInfo();
            toast("文档信息已刷新", "success");
        });
        on("btnScienceStart", "click", startScience);
        on("btnScienceStop", "click", stopScience);
        on("btnScienceWriteAll", "click", writeAllScienceComments);
        on("btnScienceExport", "click", exportScienceComments);
        on("btnScienceCopy", "click", copyScienceMarkdown);

        // 提示词与知识库
        on("presetEditorSelect", "change", function () {
            var value = $("presetEditorSelect").value;
            renderPromptEditor(value === "__new__" ? null : findPreset(value));
        });
        on("btnPresetNew", "click", newPromptDraft);
        on("btnPresetDelete", "click", deletePromptPreset);
        on("btnPresetSave", "click", savePromptPreset);
        on("btnKbRefresh", "click", function () {
            loadKbs().then(function () {
                toast("知识库列表已刷新", "success");
            }).catch(function (error) {
                setStatus("刷新知识库失败：" + errorMessage(error), "error");
            });
        });
        on("btnKbCreate", "click", createKb);
        on("btnKbImportPath", "click", importKbPath);
        on("btnKbImportText", "click", importKbText);
        on("btnKbQuery", "click", queryKb);

        // 设置
        on("btnConnect", "click", function () {
            connectService().catch(function () {});
        });
        on("btnReloadProviders", "click", function () {
            loadProviders().then(function () {
                toast("供应商列表已刷新", "success");
            }).catch(function (error) {
                setStatus("刷新供应商失败：" + errorMessage(error), "error");
            });
        });
        on("providerSelect", "change", function () {
            fillProviderForm(selectedProvider());
        });
        var quickIds = [
            "provBaseUrl", "provModel", "provApiKey", "provApiKeyEnv",
            "provThinkingMode", "provReasoningEffort", "provThinkingDialect", "provTimeout"
        ];
        quickIds.forEach(function (id) {
            on(id, "input", syncProviderJsonFromForm);
            on(id, "change", syncProviderJsonFromForm);
        });
        on("providerJson", "input", syncProviderFormFromJson);
        on("btnSaveProvider", "click", saveProvider);
        on("btnTestProvider", "click", testProvider);
        on("btnSaveEmbedding", "click", saveEmbedding);
        on("btnTestEmbedding", "click", testEmbedding);
        on("btnSaveReviewConfig", "click", saveReviewConfig);
    }

    // ------------------------------------------------------------------
    // 功能区（Ribbon）待办命令轮询
    // ------------------------------------------------------------------

    function pollPendingCommand() {
        if (!state.connected) {
            return;
        }
        var pending = "";
        try {
            if (window.Application && window.Application.PluginStorage) {
                pending = window.Application.PluginStorage.getItem("zhproof_pending") || "";
                if (pending) {
                    window.Application.PluginStorage.setItem("zhproof_pending", "");
                }
            }
        } catch (error) {
            return;
        }
        if (pending === "selection" || pending === "full") {
            // Ribbon 按钮“校对选中 / 校对全文”：切回文字校对页并立即开始。
            switchTab("proof");
            startScan(pending);
        }
    }

    function init() {
        loadSettings();
        bindEvents();
        var initial = (location.hash || "").replace(/^#/, "");
        switchTab(initial || "proof");
        connectService().catch(function () {});
        setInterval(pollPendingCommand, 700);
        setInterval(function () {
            if (!document.hidden) {
                refreshRevisionBadge();
            }
        }, 3500);
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }
})();
