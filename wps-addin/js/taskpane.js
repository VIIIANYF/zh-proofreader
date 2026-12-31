(function () {
    "use strict";

    var core = window.ZhProofCore || {};
    var wps = window.ZhProofWps || {};
    var icons = window.ZhProofIcons || {};

    var PANEL_VERSION = "0.5.5-beta3";
    var IS_STUDIO = Boolean(document.body && document.body.getAttribute("data-page") === "studio");
    var SYNC_REV_KEY = "zhproof.sync_rev";
    var STUDIO_SECTIONS = ["dictionaries", "prompts", "kb", "providers", "embedding", "service", "review"];
    var DEFAULT_SERVICE_URL = "http://127.0.0.1:8765";
    var DEFAULT_PROMPT_ID = "journal_full_context";
    var CHECK_KEYS = [
        "typo", "grammar", "punctuation", "logic_consistency",
        "terminology", "numbering", "space", "enter"
    ];
    var GENERAL_SCIENCE_GROUP_ORDER = ["逻辑严密性", "论点与论据一致性", "数据与事实表述准确性", "前后矛盾", "通用学术规范"];
    var SCIENCE_GROUP_ORDER = GENERAL_SCIENCE_GROUP_ORDER;
    var SEVERITY_META = {
        high: { label: "严重", rank: 0, cls: "sev-high" },
        medium: { label: "中等", rank: 1, cls: "sev-medium" },
        low: { label: "建议", rank: 2, cls: "sev-low" }
    };
    var SCIENCE_DOC_TYPE_PREF_KEY = "zhproof.scienceDocType";
    var SCIENCE_DOC_TYPES = ["academic_paper", "research_report", "technical_doc", "thesis_review"];
    var CN_NUM = ["一", "二", "三", "四", "五", "六", "七", "八", "九", "十", "十一", "十二"];

    var state = {
        serviceUrl: DEFAULT_SERVICE_URL,
        token: "",
        connected: false,
        health: null,
        providers: [],
        activeProvider: "",
        presets: [],
        envStatus: {},
        providerMode: "preset",
        providerDraft: null,
        isNewProviderDraft: false,
        selectedPresetId: "deepseek",
        fetchedModels: [],
        fetchedEndpoint: "",
        fetchedSelection: {},
        modelFetchSeq: 0,
        fetchingModels: false,
        testingProvider: false,
        prompts: [],
        activePromptId: DEFAULT_PROMPT_ID,
        kbs: [],
        kbSelected: {},
        kbEnabled: false,
        embedding: {},
        embeddingResolved: null,
        docInfo: null,
        blocks: [],
        tables: [],
        items: [],
        ignoredItems: [],
        undoOps: [],
        undoSnapshot: null,
        undoMode: "",
        filter: "all",
        scanning: false,
        scanAbort: null,
        scanFinished: false,
        scienceDocType: "academic_paper",
        science: null,
        scienceFinished: false,
        scienceBlocks: [],
        scienceBusy: false,
        scienceAbort: null,
        review: { custom_rules_path: "" },
        customRules: null,
        reviewConfigLoaded: false,
        dictEntries: [],
        dictCounts: { whitelist: 0, wrong: 0, sensitive: 0, term: 0, person_title: 0, total: 0 },
        dictKind: "whitelist",
        dictSearch: "",
        dictSelected: {},
        dictEditing: null,
        dictUserFile: "",
        dictionariesLoaded: false,
        wpsBusy: false,
        _lastRevisionBadgeCount: null,
        _lastSyncRev: "",
        toastTimer: null
    };

    state._lastSyncRev = readSyncRev();

    state.scienceDocType = readScienceDocTypePref();
    state.science = createEmptyScienceState();
    state.scienceFinished = state.science.finished;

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

    function statusIconFor(kind, fallback) {
        if (kind === "success" || kind === "ok") {
            return "check-circle";
        }
        if (kind === "error" || kind === "err") {
            return "alert-circle";
        }
        if (kind === "warning" || kind === "warn") {
            return "alert-triangle";
        }
        if (kind === "loading" || kind === "active") {
            return "loader-2";
        }
        return fallback || "info";
    }

    function renderIconText(el, iconName, text, opts) {
        if (!el) {
            return;
        }
        opts = opts || {};
        el.innerHTML = "";
        if (iconName && typeof icons.el === "function") {
            el.appendChild(icons.el(iconName, opts.size || "xs", opts.spin ? "zp-spin" : ""));
        }
        var span = makeSpan(opts.textClass || "", text === undefined || text === null ? "" : String(text));
        el.appendChild(span);
    }

    function setBtn(btn, iconName, label, opts) {
        if (!btn) {
            return;
        }
        if (typeof icons.setButton === "function") {
            icons.setButton(btn, iconName, label, opts);
        } else {
            btn.textContent = label || "";
        }
    }

    function togglePasswordInput(inputId, btnId) {
        var input = $(inputId);
        var btn = $(btnId);
        if (!input) {
            return;
        }
        var show = input.type === "password";
        input.type = show ? "text" : "password";
        if (btn) {
            setBtn(btn, show ? "eye-off" : "eye", "", { size: "sm" });
            btn.title = show ? "隐藏密钥" : "显示密钥";
        }
    }

    function setStatus(message, kind) {
        var bar = $("statusBar");
        if (bar) {
            bar.className = kind || "";
            renderIconText(bar, statusIconFor(kind, "info"), message || "", {
                size: "xs",
                spin: kind === "loading"
            });
        }
    }

    function setConnection(connected, text) {
        state.connected = Boolean(connected);
        var el = $("status");
        if (el) {
            el.className = "status " + (connected ? "success" : "error");
            renderIconText(
                el,
                connected ? "check-circle" : "alert-circle",
                text || (connected ? "已连接本地服务" : "未连接本地服务"),
                { size: "xs", textClass: "status-text" }
            );
        }
        var pill = $("serviceConnPill");
        if (pill) {
            pill.className = "pill " + (connected ? "ok" : "err");
            renderIconText(pill, connected ? "check-circle" : "x-circle", connected ? "已连接" : "未连接", {
                size: "xs"
            });
        }
    }

    function toast(message, kind) {
        var el = $("toast");
        if (!el) {
            return;
        }
        el.className = "toast" + (kind ? " " + kind : "") + (message ? "" : " hidden");
        if (message) {
            renderIconText(el, statusIconFor(kind, "info"), message, {
                size: "xs",
                spin: kind === "loading"
            });
        } else {
            el.innerHTML = "";
        }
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
        if (text) {
            el.classList.add("with-icon");
            renderIconText(el, "alert-triangle", text, { size: "xs" });
            el.classList.remove("hidden");
        } else {
            el.innerHTML = "";
            el.classList.add("hidden");
            el.classList.remove("with-icon");
        }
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
        try {
            var rawKbEnabled = localStorage.getItem("zhproof.kbEnabled");
            if (rawKbEnabled === "1" || rawKbEnabled === "true") {
                state.kbEnabled = true;
            } else if (rawKbEnabled === "0" || rawKbEnabled === "false") {
                state.kbEnabled = false;
            } else {
                // 首次升级无显式开关记录时，延续用户此前是否选有知识库的状态。
                state.kbEnabled = Object.keys(state.kbSelected).length > 0;
            }
        } catch (error) {
            state.kbEnabled = Object.keys(state.kbSelected).length > 0;
        }
        if ($("kbEnabled")) {
            $("kbEnabled").checked = Boolean(state.kbEnabled);
        }
        // 两个工作流开关默认都勾选（localStorage 无记录时为 true）。
        if ($("modeRevision")) {
            $("modeRevision").checked = readBoolPref("zhproof.modeRevision", true);
        }
        if ($("autoAddComments")) {
            $("autoAddComments").checked = readBoolPref("zhproof.autoAddComments", true);
        }
    }

    function readSyncRev() {
        var ps = "";
        var ls = "";
        try {
            if (window.Application && window.Application.PluginStorage) {
                ps = window.Application.PluginStorage.getItem("zhproof_sync_rev") || "";
            }
        } catch (error) {
            ps = "";
        }
        try {
            ls = localStorage.getItem(SYNC_REV_KEY) || "";
        } catch (error) {
            ls = "";
        }
        return ps + "|" + ls;
    }

    function notifyConfigChanged(scope) {
        var stamp = String(Date.now()) + ":" + String(scope || "all");
        try {
            localStorage.setItem(SYNC_REV_KEY, stamp);
        } catch (error) {
            // localStorage 不可用时仅依赖 PluginStorage。
        }
        try {
            if (window.Application && window.Application.PluginStorage) {
                window.Application.PluginStorage.setItem("zhproof_sync_rev", stamp);
            }
        } catch (error) {
            // 非 WPS 环境下忽略。
        }
        state._lastSyncRev = readSyncRev();
    }

    function saveSettings() {
        if ($("serviceUrl")) {
            state.serviceUrl = ($("serviceUrl").value || "").trim().replace(/\/+$/, "") || DEFAULT_SERVICE_URL;
            try {
                localStorage.setItem("zhproof.serviceUrl", state.serviceUrl);
            } catch (error) {
                // 忽略。
            }
        }
        if ($("serviceToken")) {
            state.token = ($("serviceToken").value || "").trim();
            try {
                localStorage.setItem("zhproof.token", state.token);
            } catch (error) {
                // 忽略。
            }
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

    function saveKbEnabled() {
        try {
            localStorage.setItem("zhproof.kbEnabled", state.kbEnabled ? "1" : "0");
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
            el.className = "status";
            renderIconText(el, "loader-2", "正在连接本地服务…", {
                size: "xs",
                spin: true,
                textClass: "status-text"
            });
        }
        var connPill = $("serviceConnPill");
        if (connPill) {
            connPill.className = "pill muted";
            renderIconText(connPill, "loader-2", "连接中", { size: "xs", spin: true });
        }
        setStatus("正在连接 " + state.serviceUrl + " …", "loading");
        return apiRequest("/health").then(function (health) {
            applyHealth(health);
            setStatus("已连接本地服务（服务 " + (health.version || "?") + "，面板 " + PANEL_VERSION + "）。", "success");
            var loaders = [
                soft(loadProviders()),
                soft(loadPrompts()),
                soft(loadKbs()),
                soft(loadReviewConfig())
            ];
            if (IS_STUDIO) {
                loaders.push(soft(loadEmbeddingConfig()));
                loaders.push(soft(loadDictionaries()));
            }
            return Promise.all(loaders).then(function () {
                if (!IS_STUDIO) {
                    refreshDocumentInfo();
                }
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

    function resolveInitialStudioSection() {
        var candidate = "";
        try {
            if (typeof URLSearchParams === "function") {
                var params = new URLSearchParams(location.search || "");
                candidate = params.get("section") || "";
            } else {
                var match = /[?&]section=([^&]+)/.exec(location.search || "");
                if (match && match[1]) {
                    candidate = decodeURIComponent(match[1]);
                }
            }
        } catch (error) {
            candidate = "";
        }
        if (!candidate) {
            candidate = (location.hash || "").replace(/^#/, "");
        }
        if (!candidate) {
            try {
                if (window.Application && window.Application.PluginStorage) {
                    candidate = window.Application.PluginStorage.getItem("zhproof_studio_section") || "";
                }
            } catch (error) {
                candidate = "";
            }
        }
        return candidate && $("studio-" + candidate) ? candidate : "providers";
    }

    function switchStudioSection(section) {
        var target = section && $("studio-" + section) ? section : "providers";
        var navItems = document.querySelectorAll("#studioNav .studio-nav-item");
        for (var i = 0; i < navItems.length; i += 1) {
            var isActive = navItems[i].getAttribute("data-studio-section") === target;
            navItems[i].classList.toggle("active", isActive);
            navItems[i].setAttribute("aria-selected", isActive ? "true" : "false");
        }
        var sections = document.querySelectorAll(".studio-section");
        for (var j = 0; j < sections.length; j += 1) {
            sections[j].classList.toggle("active", sections[j].id === "studio-" + target);
        }
        try {
            if (window.Application && window.Application.PluginStorage) {
                window.Application.PluginStorage.setItem("zhproof_studio_section", target);
            }
        } catch (error) {
            // 忽略。
        }
        if (target === "dictionaries" && !state.dictionariesLoaded) {
            soft(loadDictionaries());
        } else if (target === "prompts" && !state.prompts.length) {
            soft(loadPrompts());
        } else if (target === "kb" && !state.kbs.length) {
            soft(loadKbs());
        } else if (target === "embedding" && !state.embeddingResolved) {
            soft(loadEmbeddingConfig());
        } else if (target === "review" && !state.reviewConfigLoaded) {
            soft(loadReviewConfig());
        }
    }

    function openStudio(section) {
        var target = String(section || "providers").trim();
        if (STUDIO_SECTIONS.indexOf(target) === -1) {
            target = "providers";
        }
        if (IS_STUDIO) {
            switchStudioSection(target);
            return true;
        }
        var app = window.Application;
        try {
            if (app && app.PluginStorage) {
                app.PluginStorage.setItem("zhproof_studio_section", target);
            }
        } catch (error) {
            // 忽略。
        }
        var url = "";
        try {
            var resolved = new URL("studio.html", location.href);
            resolved.searchParams.set("v", PANEL_VERSION);
            resolved.searchParams.set("section", target);
            resolved.hash = target;
            url = resolved.toString();
        } catch (error) {
            url = "studio.html?v=" + encodeURIComponent(PANEL_VERSION) +
                "&section=" + encodeURIComponent(target) + "#" + encodeURIComponent(target);
        }
        var dpr = Number(window.devicePixelRatio || 1);
        if (!dpr || isNaN(dpr) || dpr < 1) {
            dpr = 1;
        }
        var availW = (window.screen && window.screen.availWidth) || 1280;
        var availH = (window.screen && window.screen.availHeight) || 800;
        var width = Math.round(Math.min(860, Math.max(700, Math.round(availW * 0.66))) * dpr);
        var height = Math.round(Math.min(640, Math.max(520, Math.round(availH * 0.76))) * dpr);
        if (app && typeof app.ShowDialog === "function") {
            app.ShowDialog(url, "zhproof 配置中心", width, height, false);
            return true;
        }
        try {
            window.open(url, "zhproof_studio", "width=820,height=600,resizable=yes,scrollbars=yes");
            return true;
        } catch (error) {
            setStatus("无法打开配置中心弹窗：" + errorMessage(error), "error");
            return false;
        }
    }

    function syncFromStudio() {
        var nextRev = readSyncRev();
        if (nextRev === state._lastSyncRev) {
            return;
        }
        state._lastSyncRev = nextRev;
        loadSettings();
        soft(apiRequest("/health").then(function (health) {
            applyHealth(health);
        }));
        soft(loadProviders());
        soft(loadPrompts());
        soft(loadKbs());
        soft(loadReviewConfig());
    }

    function switchTab(name) {
        var target = $("tab-" + name) ? name : "proof";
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
        }
    }

    // ------------------------------------------------------------------
    // 供应商（设置页 · C 端预设导入 + 自定义 API + 在线获取模型）
    // ------------------------------------------------------------------

    var PRESET_CATEGORIES = [
        { key: "china", label: "国内常用" },
        { key: "global", label: "国际常用" },
        { key: "local", label: "本地与网关" }
    ];

    var PRESET_HOST_MATCHERS = [
        ["api.deepseek.com", "deepseek"],
        ["dashscope.aliyuncs.com", "dashscope"],
        ["api.openai.com", "openai"],
        ["api.moonshot.cn", "moonshot"],
        ["open.bigmodel.cn", "zhipu"],
        ["ark.cn-beijing.volces.com", "volcengine"],
        ["volces.com", "volcengine"],
        ["api.siliconflow.cn", "siliconflow"],
        ["openrouter.ai", "openrouter"],
        ["generativelanguage.googleapis.com", "gemini"],
        [":11434", "ollama"]
    ];

    function cloneObj(value) {
        if (!value || typeof value !== "object") {
            return {};
        }
        try {
            return JSON.parse(JSON.stringify(value));
        } catch (error) {
            return {};
        }
    }

    function normalizeModelList(raw) {
        if (!Array.isArray(raw)) {
            return [];
        }
        var out = [];
        var seen = {};
        raw.forEach(function (entry) {
            var name = String(entry || "").trim();
            if (name && !seen[name]) {
                seen[name] = true;
                out.push(name);
            }
        });
        return out;
    }

    function eligibleProviders() {
        return state.providers.filter(function (provider) {
            return provider && provider.id;
        });
    }

    function findSavedProvider(id) {
        var list = eligibleProviders();
        for (var i = 0; i < list.length; i += 1) {
            if (list[i].id === id) {
                return list[i];
            }
        }
        return null;
    }

    function findProviderPreset(presetId) {
        var key = String(presetId || "").trim().toLowerCase();
        var list = state.presets || [];
        for (var i = 0; i < list.length; i += 1) {
            if (String(list[i].id || "").toLowerCase() === key) {
                return list[i];
            }
        }
        return null;
    }

    function inferPresetIdFromProvider(provider) {
        if (!provider || typeof provider !== "object") {
            return "";
        }
        var type = String(provider.type || "openai_compatible").toLowerCase();
        if (type !== "openai_compatible") {
            return "";
        }
        var explicit = String(provider.preset_id || "").trim().toLowerCase();
        if (explicit && findProviderPreset(explicit)) {
            return explicit;
        }
        var id = String(provider.id || "").trim().toLowerCase();
        if (id && findProviderPreset(id)) {
            return id;
        }
        var baseUrl = String(provider.base_url || "").trim().toLowerCase();
        if (baseUrl) {
            for (var i = 0; i < PRESET_HOST_MATCHERS.length; i += 1) {
                if (baseUrl.indexOf(PRESET_HOST_MATCHERS[i][0]) !== -1) {
                    return PRESET_HOST_MATCHERS[i][1];
                }
            }
        }
        return "";
    }

    function buildDraftFromPreset(preset) {
        if (!preset) {
            return {
                id: "custom-" + Date.now(),
                type: "openai_compatible",
                display_name: "自定义 OpenAI 兼容服务",
                base_url: "",
                chat_path: "/chat/completions",
                models_path: "/models",
                model: "",
                models: [],
                temperature: 0.0,
                max_tokens: null,
                timeout_seconds: 180,
                thinking_mode: "default",
                reasoning_effort: "medium",
                thinking_dialect: "auto",
                extra_body: {}
            };
        }
        return {
            id: preset.id,
            preset_id: preset.id,
            type: preset.type || "openai_compatible",
            display_name: preset.display_name || preset.id,
            base_url: preset.base_url || "",
            chat_path: preset.chat_path || "/chat/completions",
            models_path: preset.models_path || "/models",
            api_key_env: preset.api_key_env || "",
            model: preset.default_model || "",
            models: [],
            temperature: 0.0,
            max_tokens: preset.max_tokens === undefined ? null : preset.max_tokens,
            timeout_seconds: preset.timeout_seconds || 180,
            thinking_mode: preset.thinking_mode || "default",
            reasoning_effort: preset.reasoning_effort || "medium",
            thinking_dialect: preset.thinking_dialect || "auto",
            extra_body: {}
        };
    }

    function selectedProvider() {
        var select = $("providerSelect");
        var id = select ? select.value : "";
        return findSavedProvider(id);
    }

    function providerIdForCheck() {
        var select = $("providerSelect");
        if (select && select.value && select.value !== "__new__") {
            return select.value;
        }
        return state.activeProvider || "";
    }

    function setInlineFeedback(elId, kind, text, iconOverride) {
        var el = $(elId);
        if (!el) {
            return;
        }
        if (!text) {
            el.innerHTML = "";
            el.className = "inline-feedback hidden";
            return;
        }
        el.className = "inline-feedback " + (kind || "info");
        var iconName = iconOverride || statusIconFor(kind, "info");
        renderIconText(el, iconName, text, {
            size: "xs",
            spin: kind === "loading"
        });
    }

    function updateVendorBadge(elId, vendorKey, size) {
        var el = $(elId);
        if (!el || typeof icons.vendorEl !== "function") {
            return;
        }
        var badge = icons.vendorEl(vendorKey || "custom", size || "md");
        el.className = badge.className;
        el.style.cssText = badge.style.cssText;
        el.innerHTML = badge.innerHTML;
        el.setAttribute("aria-hidden", "true");
    }

    function resetTransientProviderFeedback() {
        state.modelFetchSeq += 1;
        state.fetchingModels = false;
        state.fetchedModels = [];
        state.fetchedEndpoint = "";
        state.fetchedSelection = {};
        setInlineFeedback("modelFetchStatus", "", "");
        setInlineFeedback("providerTestFeedback", "", "");
        if ($("modelPickerDrawer")) {
            $("modelPickerDrawer").classList.add("hidden");
        }
        if ($("modelSearchInput")) {
            $("modelSearchInput").value = "";
        }
        if ($("addModelRow")) {
            $("addModelRow").classList.add("hidden");
        }
        if ($("btnFetchModels")) {
            $("btnFetchModels").disabled = false;
            setBtn($("btnFetchModels"), "cloud-download", "获取可用模型", { size: "xs" });
        }
    }

    function renderProviderSelect() {
        var select = $("providerSelect");
        if (!select) {
            return;
        }
        var prev = select.value;
        select.innerHTML = "";
        eligibleProviders().forEach(function (provider) {
            var option = document.createElement("option");
            option.value = provider.id;
            var activeTag = provider.id === state.activeProvider ? " · 当前启用" : "";
            option.textContent = (provider.display_name || provider.id) + activeTag;
            select.appendChild(option);
        });
        if (!state.providers.length) {
            var empty = document.createElement("option");
            empty.value = "";
            empty.textContent = "（无可用供应商）";
            select.appendChild(empty);
        } else if (state.isNewProviderDraft) {
            var draftOpt = document.createElement("option");
            draftOpt.value = "__new__";
            draftOpt.textContent = "＋ 新建供应商（未保存）";
            select.appendChild(draftOpt);
            select.value = "__new__";
        } else if (state.activeProvider && findSavedProvider(state.activeProvider)) {
            setSelectValue(select, state.activeProvider);
        } else if (prev && findSavedProvider(prev)) {
            setSelectValue(select, prev);
        } else {
            select.selectedIndex = 0;
        }
        updateDeleteProviderButton();
    }

    function updateDeleteProviderButton() {
        var btn = $("btnDeleteProvider");
        if (!btn) {
            return;
        }
        var sel = selectedProvider();
        var locked = state.isNewProviderDraft || !sel || sel.id === "mock" || eligibleProviders().length <= 1;
        btn.disabled = locked;
        btn.title = locked
            ? (sel && sel.id === "mock" ? "内置本地演示供应商不可删除" : "当前不可删除")
            : "删除供应商：" + (sel.display_name || sel.id);
    }

    function renderPresetQuickRow() {
        var row = $("presetQuickRow");
        if (!row) {
            return;
        }
        row.innerHTML = "";
        var popular = (state.presets || []).filter(function (preset) {
            return Boolean(preset && preset.popular);
        });
        popular.forEach(function (preset) {
            var chip = document.createElement("button");
            chip.type = "button";
            chip.className = "preset-chip" + (state.selectedPresetId === preset.id ? " active" : "");
            chip.title = preset.display_name || preset.id;
            if (typeof icons.vendorEl === "function") {
                chip.appendChild(icons.vendorEl(preset.icon || preset.id, "sm"));
            }
            chip.appendChild(makeSpan("", preset.short_name || preset.display_name || preset.id));
            chip.addEventListener("click", function () {
                applyPresetSelection(preset.id);
            });
            row.appendChild(chip);
        });
    }

    function renderPresetSelect() {
        var select = $("providerPresetSelect");
        if (!select) {
            return;
        }
        select.innerHTML = "";
        var presets = state.presets || [];
        if (!presets.length) {
            var empty = document.createElement("option");
            empty.value = "";
            empty.textContent = "（预设目录暂不可用）";
            select.appendChild(empty);
            return;
        }
        PRESET_CATEGORIES.forEach(function (cat) {
            var groupItems = presets.filter(function (preset) {
                return preset.category === cat.key;
            });
            if (!groupItems.length) {
                return;
            }
            var optgroup = document.createElement("optgroup");
            optgroup.label = cat.label;
            groupItems.forEach(function (preset) {
                var option = document.createElement("option");
                option.value = preset.id;
                option.textContent = preset.display_name || preset.id;
                optgroup.appendChild(option);
            });
            select.appendChild(optgroup);
        });
        if (state.selectedPresetId && findProviderPreset(state.selectedPresetId)) {
            select.value = state.selectedPresetId;
        } else if (presets.length) {
            state.selectedPresetId = presets[0].id;
            select.value = state.selectedPresetId;
        }
        renderPresetQuickRow();
        renderPresetInfoCard();
    }

    function renderPresetInfoCard() {
        var preset = findProviderPreset(state.selectedPresetId);
        var card = $("presetInfoCard");
        var localWrap = $("presetBaseUrlWrap");
        var localInput = $("provPresetBaseUrl");
        updateVendorBadge("presetVendorIcon", preset ? (preset.icon || preset.id) : "custom", "md");
        if (localWrap) {
            localWrap.classList.toggle("hidden", !(preset && preset.editable_base_url));
        }
        if (localInput && preset && preset.editable_base_url) {
            localInput.value = ($("provBaseUrl") && $("provBaseUrl").value) || preset.base_url || "";
            localInput.placeholder = preset.base_url || "http://127.0.0.1:8000/v1";
        }
        if (!card) {
            return;
        }
        card.innerHTML = "";
        if (!preset) {
            card.classList.add("hidden");
            return;
        }
        card.classList.remove("hidden");
        var top = makeDiv("preset-info-top", "");
        var saved = findSavedProvider(preset.id);
        var currentUrl = (state.providerDraft && state.providerDraft.base_url) || preset.base_url || "";
        if (currentUrl) {
            var ep = makeSpan("endpoint-pill", currentUrl);
            ep.title = currentUrl;
            top.appendChild(ep);
        }
        var statusPill = makeSpan("pill " + (saved ? "ok" : "muted"), saved ? "已配置" : "待填写");
        top.appendChild(statusPill);
        card.appendChild(top);
        if (preset.description) {
            card.appendChild(makeDiv("", preset.description));
        }
    }

    function updateProviderModeUI() {
        var mode = state.providerMode === "custom" ? "custom" : "preset";
        var tabs = document.querySelectorAll("#providerModeTabs .seg-tab");
        for (var i = 0; i < tabs.length; i += 1) {
            var isActive = tabs[i].getAttribute("data-provider-mode") === mode;
            tabs[i].classList.toggle("active", isActive);
            tabs[i].setAttribute("aria-selected", isActive ? "true" : "false");
        }
        if ($("providerPresetPane")) {
            $("providerPresetPane").classList.toggle("hidden", mode !== "preset");
        }
        if ($("providerCustomPane")) {
            $("providerCustomPane").classList.toggle("hidden", mode !== "custom");
        }
        if ($("provAdvBaseUrlWrap")) {
            $("provAdvBaseUrlWrap").classList.toggle("hidden", mode !== "preset");
        }

        var draft = state.providerDraft || {};
        var type = String(draft.type || "openai_compatible");
        if (mode === "preset") {
            type = "openai_compatible";
        }
        if ($("provCustomBaseUrlWrap")) {
            $("provCustomBaseUrlWrap").classList.toggle("hidden", type !== "openai_compatible");
        }
        if ($("provAcpFields")) {
            $("provAcpFields").classList.toggle("hidden", type !== "acp_stdio");
        }
        if ($("providerAuthSection")) {
            $("providerAuthSection").classList.toggle("hidden", type !== "openai_compatible");
        }
        if ($("providerModelsSection")) {
            $("providerModelsSection").classList.toggle("hidden", type === "mock");
        }
        var vendorKey = mode === "preset" && state.selectedPresetId
            ? state.selectedPresetId
            : (typeof icons.inferVendorKey === "function" ? icons.inferVendorKey(draft) : "custom");
        updateVendorBadge("activeVendorBadge", vendorKey, "md");
        updateDeleteProviderButton();
    }

    function switchProviderMode(mode) {
        var next = mode === "custom" ? "custom" : "preset";
        if (state.providerMode === next) {
            return;
        }
        state.providerMode = next;
        if (next === "preset") {
            var inferred = inferPresetIdFromProvider(state.providerDraft || {});
            var targetPresetId = inferred || state.selectedPresetId || (state.presets[0] && state.presets[0].id) || "deepseek";
            applyPresetSelection(targetPresetId, true);
        } else {
            if (!state.providerDraft) {
                state.providerDraft = buildDraftFromPreset(null);
            }
            delete state.providerDraft.preset_id;
            updateProviderModeUI();
            fillProviderQuickFields(state.providerDraft);
            renderProviderKeyHint();
            renderProviderModels();
            syncProviderJsonFromForm();
        }
    }

    function selectSavedProvider(provider) {
        resetTransientProviderFeedback();
        state.isNewProviderDraft = false;
        state.providerDraft = provider ? cloneObj(provider) : buildDraftFromPreset(findProviderPreset("deepseek"));
        if (!state.providerDraft.type) {
            state.providerDraft.type = "openai_compatible";
        }
        var inferred = inferPresetIdFromProvider(state.providerDraft);
        if (inferred && state.providerDraft.type === "openai_compatible") {
            state.providerMode = "preset";
            state.selectedPresetId = inferred;
        } else {
            state.providerMode = "custom";
            if (inferred) {
                state.selectedPresetId = inferred;
            }
        }
        renderProviderSelect();
        renderPresetSelect();
        fillProviderForm(state.providerDraft);
        updateProviderModeUI();
    }

    function startNewProviderDraft() {
        resetTransientProviderFeedback();
        state.isNewProviderDraft = true;
        var presets = state.presets || [];
        var pick = null;
        for (var i = 0; i < presets.length; i += 1) {
            if (presets[i].popular && !findSavedProvider(presets[i].id)) {
                pick = presets[i];
                break;
            }
        }
        if (!pick) {
            pick = findProviderPreset("deepseek") || presets[0] || null;
        }
        state.providerMode = "preset";
        state.selectedPresetId = pick ? pick.id : "";
        state.providerDraft = buildDraftFromPreset(pick);
        renderProviderSelect();
        renderPresetSelect();
        fillProviderForm(state.providerDraft);
        updateProviderModeUI();
        setStatus("已新建供应商草稿，填入 API 密钥并点击“保存并启用”。");
    }

    function applyPresetSelection(presetId, preserveDraft) {
        var preset = findProviderPreset(presetId);
        if (!preset) {
            return;
        }
        resetTransientProviderFeedback();
        state.providerMode = "preset";
        state.selectedPresetId = preset.id;
        var saved = !preserveDraft ? findSavedProvider(preset.id) : null;
        if (saved) {
            state.isNewProviderDraft = false;
            var merged = cloneObj(saved);
            merged.preset_id = preset.id;
            if (!merged.base_url) {
                merged.base_url = preset.base_url || "";
            }
            if (!merged.api_key_env && preset.api_key_env) {
                merged.api_key_env = preset.api_key_env;
            }
            state.providerDraft = merged;
        } else if (preserveDraft && state.providerDraft && state.providerDraft.type === "openai_compatible") {
            state.providerDraft.preset_id = preset.id;
            if (!state.providerDraft.base_url) {
                state.providerDraft.base_url = preset.base_url || "";
            }
            if (!state.providerDraft.api_key_env && preset.api_key_env) {
                state.providerDraft.api_key_env = preset.api_key_env;
            }
        } else {
            state.isNewProviderDraft = true;
            state.providerDraft = buildDraftFromPreset(preset);
        }
        renderProviderSelect();
        renderPresetSelect();
        fillProviderForm(state.providerDraft);
        updateProviderModeUI();
    }

    function fillProviderForm(provider) {
        var obj = provider || {};
        if ($("providerJson")) {
            $("providerJson").value = Object.keys(obj).length ? JSON.stringify(obj, null, 2) : "";
        }
        fillProviderQuickFields(obj);
        renderPresetInfoCard();
        renderProviderKeyHint();
        renderProviderModels();
    }

    function fillProviderQuickFields(provider) {
        var p = provider || {};
        if ($("provId")) {
            $("provId").value = p.id || "";
        }
        if ($("provType")) {
            setSelectValue($("provType"), p.type || "openai_compatible");
        }
        if ($("provDisplayName")) {
            $("provDisplayName").value = p.display_name || "";
        }
        if ($("provBaseUrl")) {
            $("provBaseUrl").value = p.base_url || "";
        }
        if ($("provAdvBaseUrl")) {
            $("provAdvBaseUrl").value = p.base_url || "";
        }
        if ($("provPresetBaseUrl")) {
            $("provPresetBaseUrl").value = p.base_url || "";
        }
        if ($("provChatPath")) {
            $("provChatPath").value = p.chat_path || "/chat/completions";
        }
        if ($("provModelsPath")) {
            $("provModelsPath").value = p.models_path || "/models";
        }
        if ($("provModel")) {
            $("provModel").value = p.model || "";
        }
        if ($("provApiKey")) {
            $("provApiKey").value = p.api_key || "";
        }
        if ($("provApiKeyEnv")) {
            $("provApiKeyEnv").value = p.api_key_env || "";
        }
        if ($("provAcpCommand")) {
            $("provAcpCommand").value = p.command || "";
        }
        if ($("provAcpArgs")) {
            $("provAcpArgs").value = Array.isArray(p.args) ? p.args.join(" ") : (p.args || "");
        }
        if ($("provAcpCwd")) {
            $("provAcpCwd").value = p.cwd || "";
        }
        setSelectValue($("provThinkingMode"), p.thinking_mode || "default");
        setSelectValue($("provReasoningEffort"), p.reasoning_effort || "medium");
        setSelectValue($("provThinkingDialect"), p.thinking_dialect || "auto");
        if ($("provTimeout")) {
            var timeout = p.timeout_seconds;
            $("provTimeout").value = timeout === undefined || timeout === null ? "" : String(timeout);
        }
        if ($("provMaxTokens")) {
            var maxTokens = p.max_tokens;
            var mtNum = maxTokens === undefined || maxTokens === null || maxTokens === "" ? NaN : Number(maxTokens);
            $("provMaxTokens").value = !isNaN(mtNum) && mtNum > 0 ? String(Math.floor(mtNum)) : "";
        }
    }

    function parseProviderJson() {
        var text = ($("providerJson") && $("providerJson").value || "").trim();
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
            obj = state.providerDraft ? cloneObj(state.providerDraft) : buildDraftFromPreset(findProviderPreset(state.selectedPresetId));
        }
        var provId = ($("provId") && $("provId").value || "").trim();
        if (provId) {
            obj.id = provId;
        } else if (state.providerMode === "preset" && state.selectedPresetId) {
            obj.id = state.selectedPresetId;
        } else if (!obj.id) {
            obj.id = "custom-" + Date.now();
        }
        var type = state.providerMode === "preset"
            ? "openai_compatible"
            : (($("provType") && $("provType").value) || obj.type || "openai_compatible");
        obj.type = type;

        if (state.providerMode === "preset" && state.selectedPresetId) {
            obj.preset_id = state.selectedPresetId;
            var preset = findProviderPreset(state.selectedPresetId);
            if (!obj.display_name && preset) {
                obj.display_name = preset.display_name || preset.id;
            }
        } else if (state.providerMode === "custom") {
            var displayName = ($("provDisplayName") && $("provDisplayName").value || "").trim();
            if (displayName) {
                obj.display_name = displayName;
            } else if (!obj.display_name) {
                obj.display_name = obj.id;
            }
            delete obj.preset_id;
        }

        if (type === "openai_compatible") {
            var baseUrl = ($("provBaseUrl") && $("provBaseUrl").value || "").trim();
            if (baseUrl) {
                obj.base_url = baseUrl;
            } else {
                delete obj.base_url;
            }
            var chatPath = ($("provChatPath") && $("provChatPath").value || "").trim();
            obj.chat_path = chatPath || "/chat/completions";
            var modelsPath = ($("provModelsPath") && $("provModelsPath").value || "").trim();
            obj.models_path = modelsPath || "/models";
            var apiKey = ($("provApiKey") && $("provApiKey").value || "").trim();
            if (apiKey) {
                obj.api_key = apiKey;
            } else {
                delete obj.api_key;
            }
            var keyEnv = ($("provApiKeyEnv") && $("provApiKeyEnv").value || "").trim();
            if (keyEnv) {
                obj.api_key_env = keyEnv;
            } else {
                delete obj.api_key_env;
            }
            obj.thinking_mode = ($("provThinkingMode") && $("provThinkingMode").value) || "default";
            obj.reasoning_effort = ($("provReasoningEffort") && $("provReasoningEffort").value) || "medium";
            obj.thinking_dialect = ($("provThinkingDialect") && $("provThinkingDialect").value) || "auto";
            if ($("provMaxTokens")) {
                var maxTokensText = ($("provMaxTokens").value || "").trim();
                var maxTokensVal = maxTokensText ? parseInt(maxTokensText, 10) : NaN;
                obj.max_tokens = !isNaN(maxTokensVal) && maxTokensVal > 0 ? maxTokensVal : null;
            }
        } else if (type === "acp_stdio") {
            obj.command = ($("provAcpCommand") && $("provAcpCommand").value || "").trim();
            var argsRaw = ($("provAcpArgs") && $("provAcpArgs").value || "").trim();
            obj.args = argsRaw ? argsRaw.split(/\s+/).filter(Boolean) : [];
            obj.cwd = ($("provAcpCwd") && $("provAcpCwd").value || "").trim();
            obj.permission_mode = obj.permission_mode || "deny";
            delete obj.base_url;
            delete obj.api_key;
            delete obj.api_key_env;
        } else {
            delete obj.base_url;
            delete obj.api_key;
            delete obj.api_key_env;
        }

        var model = ($("provModel") && $("provModel").value || "").trim();
        if (model) {
            obj.model = model;
        } else {
            delete obj.model;
        }

        if (state.providerDraft && Array.isArray(state.providerDraft.models)) {
            obj.models = normalizeModelList(state.providerDraft.models);
        } else if (Array.isArray(obj.models)) {
            obj.models = normalizeModelList(obj.models);
        }

        var timeout = $("provTimeout") ? parseInt($("provTimeout").value, 10) : NaN;
        if (!isNaN(timeout) && timeout > 0) {
            obj.timeout_seconds = timeout;
        }
        state.providerDraft = cloneObj(obj);
        return obj;
    }

    function syncProviderJsonFromForm() {
        if (!$("providerJson")) {
            return;
        }
        try {
            var updated = providerFromQuickFields();
            $("providerJson").value = JSON.stringify(updated, null, 2);
            renderPresetInfoCard();
            renderProviderKeyHint();
            updateActiveModelPill();
            updateProviderModeUI();
        } catch (error) {
            // 保留原 JSON。
        }
    }

    function syncProviderFormFromJson() {
        var obj = parseProviderJson();
        if (obj) {
            state.providerDraft = cloneObj(obj);
            var inferred = inferPresetIdFromProvider(obj);
            if (inferred) {
                state.selectedPresetId = inferred;
            }
            fillProviderQuickFields(obj);
            renderPresetInfoCard();
            renderProviderKeyHint();
            renderProviderModels();
            updateProviderModeUI();
        }
    }

    function renderProviderKeyHint() {
        var el = $("provKeyHint");
        if (!el) {
            return;
        }
        var apiKey = ($("provApiKey") && $("provApiKey").value || "").trim();
        var envName = ($("provApiKeyEnv") && $("provApiKeyEnv").value || "").trim();
        var preset = state.providerMode === "preset" ? findProviderPreset(state.selectedPresetId) : null;
        if (!envName && preset && preset.api_key_env) {
            envName = preset.api_key_env;
        }
        var envMap = state.envStatus || {};
        var envDetected = Boolean(envName && (envMap[envName] || (preset && preset.api_key_env === envName && preset.env_detected)));

        if (apiKey) {
            var isPlaceholder = /^\$\{[A-Za-z_][A-Za-z0-9_]*\}$/.test(apiKey);
            el.className = "key-hint ok";
            renderIconText(
                el,
                "check-circle",
                isPlaceholder ? ("将读取环境变量引用 " + apiKey) : "已填写 API 密钥（仅保存在本机配置文件）。",
                { size: "xs" }
            );
            return;
        }
        if (envName && envDetected) {
            el.className = "key-hint ok";
            renderIconText(el, "check-circle", "已检测到环境变量 " + envName + "，留空即可直接使用。", { size: "xs" });
            return;
        }
        if (preset && preset.requires_api_key === false) {
            el.className = "key-hint muted";
            renderIconText(
                el,
                "info",
                envName
                    ? ("本地/兼容网关通常可留空密钥；如需鉴权请填写密钥或设置环境变量 " + envName + "。")
                    : "当前供应商默认无需 API 密钥。",
                { size: "xs" }
            );
            return;
        }
        if (envName) {
            el.className = "key-hint warn";
            renderIconText(el, "alert-triangle", "未检测到环境变量。请填写 API 密钥，或设置环境变量 " + envName + "。", { size: "xs" });
            return;
        }
        el.className = "key-hint muted";
        renderIconText(el, "key-round", "请填写 API 密钥；若网关无需鉴权可留空。", { size: "xs" });
    }

    function updateActiveModelPill() {
        var pill = $("activeModelPill");
        if (!pill) {
            return;
        }
        var active = ($("provModel") && $("provModel").value || "").trim();
        if (active) {
            pill.textContent = active;
            pill.title = "当前启用模型：" + active;
            pill.className = "pill";
            pill.classList.remove("hidden");
        } else {
            pill.textContent = "";
            pill.className = "pill muted hidden";
        }
    }

    function setActiveModel(modelId) {
        var name = String(modelId || "").trim();
        if (!name) {
            return;
        }
        if ($("provModel")) {
            $("provModel").value = name;
        }
        if (!state.providerDraft) {
            state.providerDraft = providerFromQuickFields();
        }
        state.providerDraft.model = name;
        syncProviderJsonFromForm();
        renderProviderModels();
    }

    function removeImportedModel(modelId) {
        if (!state.providerDraft) {
            return;
        }
        var list = normalizeModelList(state.providerDraft.models || []);
        var next = list.filter(function (item) {
            return item !== modelId;
        });
        state.providerDraft.models = next;
        if (($("provModel") && $("provModel").value || "").trim() === modelId) {
            var fallback = next.length ? next[0] : "";
            if ($("provModel")) {
                $("provModel").value = fallback;
            }
            state.providerDraft.model = fallback;
        }
        syncProviderJsonFromForm();
        renderProviderModels();
    }

    function renderProviderModels() {
        var box = $("providerModelBox");
        updateActiveModelPill();
        if (!box) {
            return;
        }
        box.innerHTML = "";
        var draft = state.providerDraft || {};
        var imported = normalizeModelList(draft.models || []);
        var activeModel = ($("provModel") && $("provModel").value || draft.model || "").trim();
        var preset = state.providerMode === "preset" ? findProviderPreset(state.selectedPresetId) : null;
        var recommended = preset && Array.isArray(preset.recommended_models) ? preset.recommended_models : [];
        var extraRec = recommended.filter(function (name) {
            return imported.indexOf(name) === -1;
        });

        if (!imported.length && !extraRec.length) {
            box.className = "model-box empty";
            box.appendChild(makeDiv("model-empty-text", "点击右上角“获取可用模型”在线拉取并导入，或点击下方“添加模型”手动输入。"));
            return;
        }

        box.className = "model-box" + (!imported.length ? " empty" : "");
        if (imported.length) {
            box.appendChild(makeDiv("model-group-label", "已导入模型（" + imported.length + "，点击设为当前启用）"));
            var chips = makeDiv("model-chips", "");
            imported.forEach(function (name) {
                var isActive = name === activeModel;
                var chip = makeDiv("model-chip" + (isActive ? " active" : ""), "");
                chip.title = isActive ? ("当前启用：" + name) : ("点击启用：" + name);
                if (isActive && typeof icons.el === "function") {
                    chip.appendChild(icons.el("check", "xs"));
                }
                chip.appendChild(makeSpan("model-chip-text", name));
                var rm = document.createElement("button");
                rm.type = "button";
                rm.className = "model-chip-remove";
                rm.title = "从列表移除 " + name;
                rm.setAttribute("aria-label", "移除模型 " + name);
                if (typeof icons.el === "function") {
                    rm.appendChild(icons.el("x", "xs"));
                } else {
                    rm.textContent = "×";
                }
                rm.addEventListener("click", function (ev) {
                    ev.stopPropagation();
                    removeImportedModel(name);
                });
                chip.appendChild(rm);
                chip.addEventListener("click", function () {
                    setActiveModel(name);
                });
                chips.appendChild(chip);
            });
            box.appendChild(chips);
        } else {
            box.appendChild(makeDiv("model-empty-text", "尚未导入模型；可点击“获取可用模型”在线选择，或点选下方推荐模型。"));
        }

        if (extraRec.length) {
            var recWrap = makeDiv("model-rec-section", "");
            recWrap.appendChild(makeDiv("model-group-label", "常用推荐（点击一键填入）"));
            var recChips = makeDiv("model-chips", "");
            extraRec.forEach(function (name) {
                var isActive = name === activeModel;
                var chip = makeDiv("model-chip recommended" + (isActive ? " active" : ""), "");
                chip.title = "点击使用推荐模型：" + name;
                if (isActive && typeof icons.el === "function") {
                    chip.appendChild(icons.el("check", "xs"));
                }
                chip.appendChild(makeSpan("model-chip-text", name));
                chip.addEventListener("click", function () {
                    setActiveModel(name);
                });
                recChips.appendChild(chip);
            });
            recWrap.appendChild(recChips);
            box.appendChild(recWrap);
        }
    }

    function filteredFetchedModels() {
        var keyword = ($("modelSearchInput") && $("modelSearchInput").value || "").trim().toLowerCase();
        var list = state.fetchedModels || [];
        if (!keyword) {
            return list;
        }
        return list.filter(function (item) {
            var id = String(item.id || "").toLowerCase();
            var owner = String(item.owned_by || "").toLowerCase();
            var display = String(item.display_name || "").toLowerCase();
            return id.indexOf(keyword) !== -1 || owner.indexOf(keyword) !== -1 || display.indexOf(keyword) !== -1;
        });
    }

    function updateModelSelectedSummary() {
        var el = $("modelSelectedSummary");
        var importBtn = $("btnImportModels");
        var count = Object.keys(state.fetchedSelection || {}).filter(function (key) {
            return Boolean(state.fetchedSelection[key]);
        }).length;
        if (el) {
            el.textContent = "已选 " + count + " 个模型";
        }
        if (importBtn) {
            importBtn.disabled = count === 0;
        }
    }

    function renderModelPicker() {
        var drawer = $("modelPickerDrawer");
        var listEl = $("modelPickerList");
        var metaEl = $("modelPickerMeta");
        if (!drawer || !listEl) {
            return;
        }
        var total = (state.fetchedModels || []).length;
        var visible = filteredFetchedModels();
        if (metaEl) {
            metaEl.textContent = visible.length === total ? (total + " 个") : (visible.length + "/" + total);
        }
        listEl.innerHTML = "";
        if (!visible.length) {
            listEl.appendChild(makeDiv("model-empty-text", total ? "没有匹配的模型，换个关键词试试。" : "上游未返回模型。"));
            updateModelSelectedSummary();
            return;
        }
        var activeModel = ($("provModel") && $("provModel").value || "").trim();
        visible.forEach(function (item) {
            var id = String(item.id || "");
            var row = makeDiv("model-option-row", "");
            var cb = document.createElement("input");
            cb.type = "checkbox";
            cb.checked = Boolean(state.fetchedSelection[id]);
            cb.addEventListener("change", function () {
                if (cb.checked) {
                    state.fetchedSelection[id] = true;
                } else {
                    delete state.fetchedSelection[id];
                }
                updateModelSelectedSummary();
            });
            row.appendChild(cb);

            var main = makeDiv("model-option-main", "");
            main.appendChild(makeSpan("model-option-id", id));
            var subParts = [];
            if (item.display_name && item.display_name !== id) {
                subParts.push(item.display_name);
            }
            if (item.owned_by) {
                subParts.push(item.owned_by);
            }
            if (subParts.length) {
                main.appendChild(makeSpan("model-option-owner", subParts.join(" · ")));
            }
            row.appendChild(main);

            var useBtn = document.createElement("button");
            useBtn.type = "button";
            useBtn.className = "mini ghost model-use-btn";
            setBtn(useBtn, id === activeModel ? "check" : "", id === activeModel ? "当前" : "选用", { size: "xs" });
            useBtn.addEventListener("click", function (ev) {
                ev.stopPropagation();
                if (!state.providerDraft) {
                    state.providerDraft = providerFromQuickFields();
                }
                var existing = normalizeModelList(state.providerDraft.models || []);
                if (existing.indexOf(id) === -1) {
                    existing.push(id);
                }
                state.providerDraft.models = existing;
                state.fetchedSelection[id] = true;
                setActiveModel(id);
                renderModelPicker();
                setInlineFeedback("modelFetchStatus", "success", "已选用模型：" + id, "check-circle");
            });
            row.appendChild(useBtn);

            row.addEventListener("click", function (ev) {
                if (ev.target === cb || ev.target === useBtn) {
                    return;
                }
                cb.checked = !cb.checked;
                if (cb.checked) {
                    state.fetchedSelection[id] = true;
                } else {
                    delete state.fetchedSelection[id];
                }
                updateModelSelectedSummary();
            });
            listEl.appendChild(row);
        });
        updateModelSelectedSummary();
    }

    function importSelectedModels() {
        var picked = Object.keys(state.fetchedSelection || {}).filter(function (key) {
            return Boolean(state.fetchedSelection[key]);
        });
        if (!picked.length) {
            toast("请先勾选要导入的模型", "warning");
            return;
        }
        if (!state.providerDraft) {
            state.providerDraft = providerFromQuickFields();
        }
        var current = normalizeModelList(state.providerDraft.models || []);
        var merged = normalizeModelList(current.concat(picked));
        state.providerDraft.models = merged;
        var currentModel = ($("provModel") && $("provModel").value || "").trim();
        if (!currentModel && merged.length) {
            $("provModel").value = merged[0];
            state.providerDraft.model = merged[0];
        }
        syncProviderJsonFromForm();
        renderProviderModels();
        if ($("modelPickerDrawer")) {
            $("modelPickerDrawer").classList.add("hidden");
        }
        setInlineFeedback("modelFetchStatus", "success", "已导入 " + picked.length + " 个模型（当前共 " + merged.length + " 个），请记得点击“保存并启用”。", "check-circle");
        setStatus("已导入 " + picked.length + " 个模型到当前供应商配置。", "success");
        toast("已导入 " + picked.length + " 个模型", "success");
    }

    function openAddModelRow(open) {
        var row = $("addModelRow");
        var input = $("newModelInput");
        if (!row) {
            return;
        }
        row.classList.toggle("hidden", !open);
        if (open && input) {
            input.value = "";
            input.focus();
        }
    }

    function addManualModel() {
        var input = $("newModelInput");
        var name = (input && input.value || "").trim();
        if (!name) {
            toast("请输入模型 ID", "warning");
            return;
        }
        if (!state.providerDraft) {
            state.providerDraft = providerFromQuickFields();
        }
        var existing = normalizeModelList(state.providerDraft.models || []);
        if (existing.indexOf(name) === -1) {
            existing.push(name);
        }
        state.providerDraft.models = existing;
        setActiveModel(name);
        openAddModelRow(false);
        setStatus("已添加并启用模型：" + name, "success");
        toast("已添加模型：" + name, "success");
    }

    function describeModelFetchError(data, fallbackMsg) {
        var code = String((data && data.error_code) || "").trim();
        var msg = String((data && data.error) || fallbackMsg || "获取可用模型失败").trim();
        if (code === "auth_error") {
            return { text: msg, icon: "key-round" };
        }
        if (code === "invalid_config") {
            return { text: msg, icon: "alert-triangle" };
        }
        if (code === "not_found" || code === "parse_error") {
            return { text: msg, icon: "alert-triangle" };
        }
        if (code === "timeout" || code === "network_error" || code === "server_error" || code === "rate_limit") {
            return { text: msg, icon: "alert-circle" };
        }
        return { text: msg, icon: "alert-circle" };
    }

    function fetchAvailableModels() {
        if (!state.connected) {
            setInlineFeedback("modelFetchStatus", "error", "未连接本地服务，请先点击上方“连接”。", "alert-circle");
            setStatus("请先连接本地服务后再获取模型。", "error");
            toast("请先连接本地服务", "error");
            return;
        }
        var draft = providerFromQuickFields();
        var type = String(draft.type || "openai_compatible");
        if (type !== "openai_compatible") {
            setInlineFeedback("modelFetchStatus", "warning", "当前供应商类型不支持远程拉取模型列表，请直接在下方填写模型名称。", "alert-triangle");
            return;
        }
        var baseUrl = String(draft.base_url || "").trim();
        if (!/^https?:\/\/[^/\s]+/i.test(baseUrl)) {
            setInlineFeedback("modelFetchStatus", "error", "配置错误：请填写有效的 Base URL（需以 http:// 或 https:// 开头）。", "alert-triangle");
            setStatus("Base URL 无效，无法获取可用模型。", "error");
            toast("请填写有效的 Base URL", "error");
            return;
        }
        var seq = state.modelFetchSeq + 1;
        state.modelFetchSeq = seq;
        state.fetchingModels = true;
        var fetchBtn = $("btnFetchModels");
        if (fetchBtn) {
            fetchBtn.disabled = true;
            setBtn(fetchBtn, "loader-2", "获取中…", { size: "xs", spin: true });
        }
        var host = baseUrl.replace(/^https?:\/\//i, "").split("/")[0];
        setInlineFeedback("modelFetchStatus", "loading", "正在从 " + host + " 获取可用模型…");
        setStatus("正在从 " + host + " 获取可用模型…", "loading");

        apiRequest("/providers/models", {
            method: "POST",
            body: { provider: draft }
        }).then(function (data) {
            if (seq !== state.modelFetchSeq) {
                return;
            }
            state.fetchingModels = false;
            if (fetchBtn) {
                fetchBtn.disabled = false;
                setBtn(fetchBtn, "cloud-download", "获取可用模型", { size: "xs" });
            }
            var models = Array.isArray(data.models) ? data.models : [];
            state.fetchedModels = models;
            state.fetchedEndpoint = data.endpoint || "";
            var preselected = {};
            normalizeModelList(draft.models || []).forEach(function (id) {
                preselected[id] = true;
            });
            if (draft.model) {
                preselected[draft.model] = true;
            }
            state.fetchedSelection = {};
            models.forEach(function (item) {
                if (item && preselected[item.id]) {
                    state.fetchedSelection[item.id] = true;
                }
            });
            if (!models.length) {
                setInlineFeedback("modelFetchStatus", "warning", "接口连接成功，但未返回任何模型，您可点击下方“添加模型”手动输入。", "alert-triangle");
                if ($("modelPickerDrawer")) {
                    $("modelPickerDrawer").classList.add("hidden");
                }
                setStatus("未获取到可用模型，可手动添加。", "warning");
                return;
            }
            var latency = data.latency_ms !== undefined ? (" · " + data.latency_ms + "ms") : "";
            setInlineFeedback(
                "modelFetchStatus",
                "success",
                "成功获取 " + models.length + " 个可用模型" + latency + "，请勾选后点击“导入已选模型”。",
                "check-circle"
            );
            if ($("modelPickerDrawer")) {
                $("modelPickerDrawer").classList.remove("hidden");
            }
            renderModelPicker();
            setStatus("已获取 " + models.length + " 个可用模型。", "success");
            toast("已获取 " + models.length + " 个可用模型", "success");
        }).catch(function (error) {
            if (seq !== state.modelFetchSeq) {
                return;
            }
            state.fetchingModels = false;
            if (fetchBtn) {
                fetchBtn.disabled = false;
                setBtn(fetchBtn, "cloud-download", "获取可用模型", { size: "xs" });
            }
            var errData = (error && error.data) || {};
            var detail = describeModelFetchError(errData, errorMessage(error));
            setInlineFeedback("modelFetchStatus", "error", detail.text, detail.icon);
            setStatus("获取可用模型失败：" + detail.text, "error");
            toast("获取可用模型失败", "error");
        });
    }

    function loadProviders(preferredId) {
        return apiRequest("/providers").then(function (data) {
            state.providers = data.providers || [];
            state.activeProvider = data.active_provider || data.active_id || data.active || "";
            if (state.activeProvider && typeof state.activeProvider === "object") {
                state.activeProvider = state.activeProvider.id || "";
            }
            if (Array.isArray(data.presets)) {
                state.presets = data.presets;
            }
            if (data.env_status && typeof data.env_status === "object") {
                state.envStatus = data.env_status;
            }
            var ensurePresets = state.presets.length
                ? Promise.resolve(data)
                : soft(apiRequest("/providers/presets").then(function (presetData) {
                    if (presetData && Array.isArray(presetData.presets)) {
                        state.presets = presetData.presets;
                    }
                    if (presetData && presetData.env_status && typeof presetData.env_status === "object") {
                        state.envStatus = presetData.env_status;
                    }
                })).then(function () { return data; });

            return ensurePresets.then(function () {
                var target = (preferredId && findSavedProvider(preferredId))
                    || (state.activeProvider && findSavedProvider(state.activeProvider))
                    || eligibleProviders()[0]
                    || null;
                if (target) {
                    selectSavedProvider(target);
                } else {
                    renderProviderSelect();
                    renderPresetSelect();
                    startNewProviderDraft();
                }
                if (data.warnings && data.warnings.length) {
                    showWarnings("warnings", data.warnings);
                }
                return data;
            });
        });
    }

    function saveProvider() {
        var provider = providerFromQuickFields();
        if (!provider || typeof provider !== "object") {
            setStatus("供应商配置不合法，无法保存。", "error");
            toast("供应商配置不合法", "error");
            return;
        }
        if (provider.type === "openai_compatible") {
            var url = String(provider.base_url || "").trim();
            if (!url || !/^https?:\/\/[^/\s]+/i.test(url)) {
                setInlineFeedback("providerTestFeedback", "error", "请填写有效的 Base URL（需以 http:// 或 https:// 开头）。", "alert-triangle");
                setStatus("请填写有效的 Base URL。", "error");
                toast("请填写有效的 Base URL", "error");
                return;
            }
            if (!provider.model && Array.isArray(provider.models) && provider.models.length) {
                provider.model = provider.models[0];
                if ($("provModel")) {
                    $("provModel").value = provider.model;
                }
            }
            if (!provider.model) {
                setInlineFeedback("providerTestFeedback", "warning", "请先选择、拉取或填写一个当前启用模型。", "alert-triangle");
                setStatus("请先填写或导入至少一个模型。", "warning");
                toast("请先选择或填写模型", "warning");
                return;
            }
        } else if (provider.type === "acp_stdio" && !String(provider.command || "").trim()) {
            setInlineFeedback("providerTestFeedback", "error", "ACP 代理类型需要填写启动命令（command）。", "alert-triangle");
            toast("请填写 ACP 启动命令", "error");
            return;
        }
        if (!provider.id) {
            provider.id = (state.providerMode === "preset" && state.selectedPresetId) || ("custom-" + Date.now());
        }
        if ($("providerJson")) {
            $("providerJson").value = JSON.stringify(provider, null, 2);
        }
        setStatus("正在保存并启用供应商…", "loading");
        setInlineFeedback("providerTestFeedback", "loading", "正在保存并启用供应商…");
        apiRequest("/providers/save", {
            method: "POST",
            body: { provider: provider, set_active: true }
        }).then(function (data) {
            var savedId = data.active_provider || data.active_id || provider.id;
            state.activeProvider = savedId;
            state.isNewProviderDraft = false;
            if (Array.isArray(data.presets)) {
                state.presets = data.presets;
            }
            if (data.env_status && typeof data.env_status === "object") {
                state.envStatus = data.env_status;
            }
            return loadProviders(savedId).then(function () {
                setInlineFeedback("providerTestFeedback", "success", "已保存并启用：" + (provider.display_name || savedId), "check-circle");
                setStatus("供应商已保存并启用：" + savedId, "success");
                toast("供应商已保存并启用", "success");
                if (state.health) {
                    state.health.active_provider = savedId;
                    applyHealth(state.health);
                }
                if (data.warnings && data.warnings.length) {
                    showWarnings("warnings", data.warnings);
                }
                notifyConfigChanged("providers");
                if (!IS_STUDIO) {
                    refreshDocumentInfo();
                }
            });
        }).catch(function (error) {
            var msg = errorMessage(error);
            setInlineFeedback("providerTestFeedback", "error", "保存失败：" + msg, "alert-circle");
            setStatus("保存供应商失败：" + msg, "error");
            toast("保存供应商失败", "error");
        });
    }

    function deleteCurrentProvider() {
        var target = selectedProvider();
        if (!target || !target.id || state.isNewProviderDraft) {
            return;
        }
        if (target.id === "mock") {
            toast("内置本地演示供应商不可删除", "warning");
            return;
        }
        setStatus("正在删除供应商 " + (target.display_name || target.id) + " …", "loading");
        apiRequest("/providers/delete", {
            method: "POST",
            body: { provider_id: target.id }
        }).then(function (data) {
            if (Array.isArray(data.presets)) {
                state.presets = data.presets;
            }
            if (data.env_status && typeof data.env_status === "object") {
                state.envStatus = data.env_status;
            }
            state.activeProvider = data.active_provider || state.activeProvider;
            return loadProviders(state.activeProvider).then(function () {
                notifyConfigChanged("providers");
                setStatus("已删除供应商：" + (target.display_name || target.id), "success");
                toast("已删除供应商", "success");
            });
        }).catch(function (error) {
            setStatus("删除供应商失败：" + errorMessage(error), "error");
            toast("删除供应商失败", "error");
        });
    }

    function testProvider() {
        if (state.testingProvider) {
            return;
        }
        var provider = providerFromQuickFields();
        if (!provider) {
            setStatus("供应商配置不合法，无法测试。", "error");
            toast("供应商配置不合法", "error");
            return;
        }
        state.testingProvider = true;
        var testBtn = $("btnTestProvider");
        if (testBtn) {
            testBtn.disabled = true;
            setBtn(testBtn, "loader-2", "测试中…", { size: "xs", spin: true });
        }
        setInlineFeedback("providerTestFeedback", "loading", "正在发送测试请求，验证连通性与鉴权…");
        setStatus("正在测试供应商…", "loading");
        apiRequest("/providers/test", {
            method: "POST",
            body: { provider: provider }
        }).then(function (data) {
            state.testingProvider = false;
            if (testBtn) {
                testBtn.disabled = false;
                setBtn(testBtn, "plug", "测试连接", { size: "xs" });
            }
            var message = data.message || data.reply || data.model || "";
            var latency = data.latency_ms !== undefined ? ("（" + data.latency_ms + "ms）") : "";
            var text = "连接正常" + (message ? "：" + message : "") + latency;
            setInlineFeedback("providerTestFeedback", "success", text, "check-circle");
            setStatus("供应商测试成功" + (message ? "：" + message : "") + latency, "success");
            toast("供应商测试成功", "success");
        }).catch(function (error) {
            state.testingProvider = false;
            if (testBtn) {
                testBtn.disabled = false;
                setBtn(testBtn, "plug", "测试连接", { size: "xs" });
            }
            var msg = errorMessage(error);
            setInlineFeedback("providerTestFeedback", "error", "测试失败：" + msg, "alert-circle");
            setStatus("供应商测试失败：" + msg, "error");
            toast("供应商测试失败", "error");
        });
    }

    // ------------------------------------------------------------------
    // Embedding 配置
    // ------------------------------------------------------------------

    function fillEmbeddingForm(cfg) {
        if (!$("embBaseUrl")) {
            return;
        }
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
        var text = parts.join(" · ") + (warning ? (parts.length ? "；" : "") + warning : "");
        if (warning) {
            el.className = "hint inline-icon";
            renderIconText(el, "alert-triangle", text, { size: "xs" });
        } else {
            el.className = "hint";
            el.textContent = text;
        }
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
            notifyConfigChanged("embedding");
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
            notifyConfigChanged("prompts");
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
            notifyConfigChanged("prompts");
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

    function selectedKbObjects() {
        var list = [];
        state.kbs.forEach(function (kb) {
            if (state.kbSelected[kb.id]) {
                list.push(kb);
            }
        });
        return list;
    }

    function selectedKbIds() {
        if (!state.kbEnabled) {
            return [];
        }
        return selectedKbObjects().map(function (kb) {
            return kb.id;
        });
    }

    function updateKbSummary() {
        var toggle = $("kbEnabled");
        if (toggle) {
            toggle.checked = Boolean(state.kbEnabled);
        }
        var el = $("kbSummary");
        if (!el) {
            return;
        }
        var selected = selectedKbObjects();
        if (!state.kbEnabled) {
            el.textContent = "已关闭";
            el.className = "pill muted";
            el.title = selected.length
                ? "已关闭知识库检索（开启后恢复：" + selected.map(function (kb) { return kb.name || kb.id; }).join("、") + "）"
                : "已关闭知识库检索";
            return;
        }
        if (!selected.length) {
            el.textContent = "已开启 · 未选库";
            el.className = "pill warn";
            el.title = "请展开下方「选择与切换知识库」勾选至少一个知识库";
            return;
        }
        if (selected.length === 1) {
            var singleName = selected[0].name || selected[0].id;
            el.textContent = "已启用：" + singleName;
            el.className = "pill ok";
            el.title = singleName;
            return;
        }
        var names = selected.map(function (kb) { return kb.name || kb.id; });
        el.textContent = "已启用 " + selected.length + " 个：" + names[0] + " 等";
        el.className = "pill ok";
        el.title = names.join("、");
    }

    function setKbEnabled(enabled, silent) {
        state.kbEnabled = Boolean(enabled);
        saveKbEnabled();
        updateKbSummary();
        if (!silent) {
            var msg = state.kbEnabled
                ? (selectedKbObjects().length ? "已开启知识库增强。" : "已开启知识库增强，请在下方选择知识库。")
                : "已关闭知识库增强（本次校对不检索知识库）。";
            setStatus(msg, state.kbEnabled && !selectedKbObjects().length ? "warning" : "info");
            toast(state.kbEnabled ? "已开启知识库" : "已关闭知识库", "info");
        }
    }

    function setKbSelected(id, checked) {
        if (checked) {
            state.kbSelected[id] = true;
            if (!state.kbEnabled) {
                state.kbEnabled = true;
                saveKbEnabled();
            }
        } else {
            delete state.kbSelected[id];
        }
        saveKbSelection();
        updateKbSummary();
    }

    function selectOnlyKb(kb) {
        if (!kb || !kb.id) {
            return;
        }
        state.kbSelected = {};
        state.kbSelected[kb.id] = true;
        state.kbEnabled = true;
        saveKbSelection();
        saveKbEnabled();
        renderKbChecks();
        var label = kb.name || kb.id;
        setStatus("已切换为知识库：" + label, "success");
        toast("已切换至 " + label, "success");
    }

    function clearKbSelection() {
        state.kbSelected = {};
        saveKbSelection();
        renderKbChecks();
        setStatus("已清空知识库选择。", "info");
        toast("已清空选择", "info");
    }

    function renderKbChecks() {
        var box = $("kbChecks");
        if (!box) {
            updateKbSummary();
            return;
        }
        box.innerHTML = "";
        if (!state.kbs.length) {
            box.appendChild(makeDiv("hint", "暂无知识库。请到“提示词与知识库”页新建并导入资料。"));
            updateKbSummary();
            return;
        }
        state.kbs.forEach(function (kb) {
            var row = makeDiv("kb-check-row", "");
            var label = document.createElement("label");
            label.className = "check kb-check-label";
            var input = document.createElement("input");
            input.type = "checkbox";
            input.checked = Boolean(state.kbSelected[kb.id]);
            input.addEventListener("change", function () {
                setKbSelected(kb.id, input.checked);
            });
            label.appendChild(input);
            label.appendChild(makeSpan("", (kb.name || kb.id) + "（" + (Number(kb.doc_count) || 0) + " 文档 / " + (Number(kb.chunk_count) || 0) + " 块）"));
            row.appendChild(label);

            var onlyBtn = document.createElement("button");
            onlyBtn.type = "button";
            onlyBtn.className = "mini ghost kb-only-btn";
            onlyBtn.textContent = "仅用此库";
            onlyBtn.title = "仅启用「" + (kb.name || kb.id) + "」并开启知识库增强";
            onlyBtn.addEventListener("click", function () {
                selectOnlyKb(kb);
            });
            row.appendChild(onlyBtn);
            box.appendChild(row);
        });
        updateKbSummary();
    }

    function renderAllKbViews() {
        renderKbManager();
        renderKbTargets();
        renderKbChecks();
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
            setBtn(reindexBtn, "refresh-cw", "重建索引", { size: "xs" });
            reindexBtn.addEventListener("click", function () {
                reindexKb(kb);
            });
            actions.appendChild(reindexBtn);
            var deleteBtn = document.createElement("button");
            deleteBtn.type = "button";
            deleteBtn.className = "mini ghost danger-text";
            setBtn(deleteBtn, "trash-2", "删除", { size: "xs" });
            deleteBtn.addEventListener("click", function () {
                deleteKb(kb);
            });
            actions.appendChild(deleteBtn);
            row.appendChild(actions);
            list.appendChild(row);
        });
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
            renderAllKbViews();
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
                setStatus("知识库已创建：" + (kb.name || name), "success");
                notifyConfigChanged("kb");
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
                notifyConfigChanged("kb");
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
            notifyConfigChanged("kb");
            toast("索引重建完成", "success");
            return soft(loadKbs());
        }).catch(function (error) {
            setStatus("重建索引失败：" + errorMessage(error), "error");
            toast("重建索引失败", "error");
        });
    }

    function pickLocalPath(options) {
        return apiRequest("/system/pick-path", {
            method: "POST",
            body: options || { mode: "file" }
        }).then(function (data) {
            return {
                canceled: Boolean(data && data.canceled),
                path: String((data && data.path) || ""),
                paths: Array.isArray(data && data.paths) ? data.paths.filter(Boolean) : []
            };
        });
    }

    function parsePathLines(raw) {
        return String(raw || "")
            .split(/\r?\n/)
            .map(function (line) {
                return line.trim().replace(/^"(.*)"$/, "$1").trim();
            })
            .filter(Boolean);
    }

    function browseKbFiles() {
        pickLocalPath({
            mode: "files",
            title: "选择要导入知识库的文件",
            filters: [
                ["知识库文档 (*.docx;*.pdf;*.txt;*.md)", "*.docx;*.pdf;*.txt;*.md;*.markdown"],
                ["Word 文档 (*.docx)", "*.docx"],
                ["PDF 文档 (*.pdf)", "*.pdf"],
                ["Markdown / 文本 (*.md;*.txt)", "*.md;*.markdown;*.txt"],
                ["所有文件 (*.*)", "*.*"]
            ]
        }).then(function (result) {
            if (result.canceled || !result.paths.length) {
                return;
            }
            var input = $("kbImportPath");
            if (input) {
                input.value = result.paths.join("\n");
            }
            var count = result.paths.length;
            setStatus("已选择 " + count + " 个文件，请点击「导入文件」确认导入。", "info");
            toast("已填入 " + count + " 个文件", "info");
        }).catch(function (error) {
            setStatus("打开文件选择器失败：" + errorMessage(error), "error");
            toast("无法打开文件选择器", "error");
        });
    }

    function importKbPath() {
        var kbId = ($("kbImportTarget") && $("kbImportTarget").value) || "";
        if (!kbId) {
            setStatus("请先选择目标知识库（没有知识库时请先创建）。", "error");
            return;
        }
        var filePaths = parsePathLines($("kbImportPath") && $("kbImportPath").value);
        if (!filePaths.length) {
            setStatus("请先浏览选择或填写要导入的本地文件绝对路径。", "error");
            toast("请选择或填写文件路径", "error");
            return;
        }
        for (var i = 0; i < filePaths.length; i += 1) {
            if (!/\.(docx|pdf|txt|md|markdown)$/i.test(filePaths[i])) {
                setStatus("仅支持 .docx / .pdf / .txt / .md 文件：" + filePaths[i], "error");
                toast("包含不支持的文件类型", "error");
                return;
            }
        }
        setStatus("正在导入 " + filePaths.length + " 个文件并建立索引…");
        apiRequest("/kb/import", {
            method: "POST",
            body: { kb_id: kbId, paths: filePaths }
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
            if ($("kbImportPath")) {
                $("kbImportPath").value = "";
            }
            notifyConfigChanged("kb");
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
            notifyConfigChanged("kb");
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

    function updateRevisionBadge(count) {
        var badge = $("revisionBadge");
        if (!badge) {
            return;
        }
        if (count === null || count === undefined || isNaN(Number(count))) {
            if (state.docInfo && (state.docInfo.name || state.docInfo.full_name)) {
                var fallbackCount = Number(state.docInfo.revision_count) || 0;
                if (state._lastRevisionBadgeCount !== fallbackCount || badge.classList.contains("hidden")) {
                    state._lastRevisionBadgeCount = fallbackCount;
                    renderIconText(badge, "git-compare", "修订留痕 · " + fallbackCount + " 处", { size: "xs" });
                    badge.classList.remove("hidden");
                }
            } else if (!badge.classList.contains("hidden")) {
                state._lastRevisionBadgeCount = null;
                badge.classList.add("hidden");
            }
            return;
        }
        var num = Number(count);
        if (state._lastRevisionBadgeCount === num && !badge.classList.contains("hidden")) {
            return;
        }
        state._lastRevisionBadgeCount = num;
        renderIconText(badge, "git-compare", "修订留痕 · " + num + " 处", { size: "xs" });
        badge.classList.remove("hidden");
    }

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
        updateRevisionBadge(count);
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
        if (info && info.revision_count !== undefined && info.revision_count !== null) {
            updateRevisionBadge(info.revision_count);
        } else {
            updateRevisionBadge(null);
        }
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
                warn.classList.add("with-icon");
                renderIconText(
                    warn,
                    "alert-triangle",
                    "文档尚未保存：当前仅能用实时文本块审校，脚注、合并单元格等完整 OOXML 结构可能无法提取。建议先在 WPS 中按 Ctrl+S 保存为 .docx，再点击“刷新”开始科学性审校。",
                    { size: "xs" }
                );
                warn.classList.remove("hidden");
            } else {
                warn.innerHTML = "";
                warn.classList.add("hidden");
                warn.classList.remove("with-icon");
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
        if (/错别|别字|错字|用字|漏字|多字|异形|typo/.test(c)) {
            return "typo";
        }
        if (/标点|格式|空格|缩进|换行|符号|体例|排版|全半角|数字|单位|序号|编号|punct|format|style|space|numbering/.test(c)) {
            return "punct";
        }
        if (/逻辑|术语|搭配|语法|语病|句式|表达|冗余|重复|用词|一致|敏感|人名|职务|规范|事实|logic|grammar|terminology|collocation|redundancy|sensitive/.test(c)) {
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
        if (filter === "ignored") {
            return false;
        }
        return itemCategoryKey(item) === filter;
    }

    function isAutoFixableItem(item) {
        return Boolean(item) && !isObjectItem(item) && item.fixable !== false && typeof item.revised === "string";
    }

    function isItemChecked(item) {
        return Boolean(item && item._selected === true);
    }

    function isIgnoredChecked(item) {
        return Boolean(item && item._ignoredSelected === true);
    }

    function getVisibleItems() {
        if (state.filter === "ignored") {
            return state.ignoredItems.slice();
        }
        return state.items.filter(function (item) {
            return matchFilter(item, state.filter);
        });
    }

    function sortItemsByOrder(list) {
        list.sort(function (a, b) {
            var oa = a && typeof a._order === "number" ? a._order : Infinity;
            var ob = b && typeof b._order === "number" ? b._order : Infinity;
            if (oa !== ob) {
                return oa - ob;
            }
            var pa = Number(a && a.paragraph_index) || 0;
            var pb = Number(b && b.paragraph_index) || 0;
            if (pa !== pb) {
                return pa - pb;
            }
            return (Number(a && a.start) || 0) - (Number(b && b.start) || 0);
        });
    }

    function updateFilterCounts() {
        var counts = {
            all: state.items.length,
            typo: 0,
            logic: 0,
            punct: 0,
            other: 0,
            object: 0,
            ignored: state.ignoredItems.length
        };
        state.items.forEach(function (item) {
            if (isObjectItem(item)) {
                counts.object += 1;
            }
            var key = itemCategoryKey(item);
            if (key === "typo" || key === "logic" || key === "punct" || key === "other") {
                counts[key] += 1;
            }
        });
        Object.keys(counts).forEach(function (key) {
            var el = $("filterCount-" + key);
            if (el) {
                el.textContent = String(counts[key]);
            }
        });
        var otherBtn = $("filterBtn-other");
        if (otherBtn) {
            otherBtn.classList.toggle("hidden", counts.other === 0 && state.filter !== "other");
        }
        var ignoredBtn = $("filterBtn-ignored");
        if (ignoredBtn) {
            ignoredBtn.classList.toggle("hidden", counts.ignored === 0 && state.filter !== "ignored");
        }
    }

    function renderSummary() {
        var el = $("summary");
        if (!el) {
            return;
        }
        if (!state.items.length && !state.ignoredItems.length) {
            el.textContent = state.scanFinished ? "当前没有待处理的校对建议。" : "";
            return;
        }
        var aiCount = 0;
        var ruleCount = 0;
        var fixableCount = 0;
        var checkedCount = 0;
        state.items.forEach(function (item) {
            if (item.source === "ai") {
                aiCount += 1;
            } else if (item.source === "rule") {
                ruleCount += 1;
            }
            if (isAutoFixableItem(item)) {
                fixableCount += 1;
            }
            if (isItemChecked(item)) {
                checkedCount += 1;
            }
        });
        var text = "共 " + state.items.length + " 项（AI " + aiCount + " / 规则 " + ruleCount +
            "），可应用 " + fixableCount + " 项，已勾选 " + checkedCount + " 项";
        if (state.ignoredItems.length > 0) {
            text += "，已忽略 " + state.ignoredItems.length + " 项";
        }
        if (state.filter === "ignored") {
            var ignoredChecked = state.ignoredItems.filter(isIgnoredChecked).length;
            text += " · 当前查看已忽略 " + state.ignoredItems.length + " 项（已勾选 " + ignoredChecked + " 项）";
        } else if (state.filter !== "all") {
            var visible = getVisibleItems();
            var visibleChecked = visible.filter(isItemChecked).length;
            text += " · 当前筛选 " + visible.length + " 项（已勾选 " + visibleChecked + " 项）";
        }
        el.textContent = text;
    }

    function updateBatchUI() {
        var isIgnoredView = state.filter === "ignored";
        var selectAllBtn = $("btnSelectAll");
        var applyBtn = $("btnApply");
        var ignoreBtn = $("btnIgnoreSelected");
        var restoreBtn = $("btnRestoreIgnored");
        var visible = getVisibleItems();

        if (isIgnoredView) {
            var ignoredChecked = visible.filter(isIgnoredChecked).length;
            if (applyBtn) {
                applyBtn.classList.add("hidden");
            }
            if (ignoreBtn) {
                ignoreBtn.classList.add("hidden");
            }
            if (restoreBtn) {
                restoreBtn.classList.remove("hidden");
                restoreBtn.disabled = state.scanning || state.wpsBusy || !ignoredChecked;
                setBtn(restoreBtn, "undo-2", ignoredChecked ? ("恢复所选项 (" + ignoredChecked + ")") : "恢复所选项", { size: "xs" });
            }
            if (selectAllBtn) {
                var allIgnoredSelected = visible.length > 0 && ignoredChecked === visible.length;
                setBtn(selectAllBtn, allIgnoredSelected ? "x-circle" : "check-square", allIgnoredSelected ? "取消全选" : "全选", { size: "xs" });
                selectAllBtn.disabled = !visible.length;
            }
        } else {
            var checkedVisible = visible.filter(isItemChecked);
            var fixableCheckedVisible = checkedVisible.filter(isAutoFixableItem);
            if (restoreBtn) {
                restoreBtn.classList.add("hidden");
            }
            if (applyBtn) {
                applyBtn.classList.remove("hidden");
                applyBtn.disabled = state.scanning || state.wpsBusy || !fixableCheckedVisible.length;
                setBtn(applyBtn, "check-check", fixableCheckedVisible.length ? ("应用勾选项 (" + fixableCheckedVisible.length + ")") : "应用勾选项", { size: "xs" });
            }
            if (ignoreBtn) {
                ignoreBtn.classList.remove("hidden");
                ignoreBtn.disabled = state.scanning || state.wpsBusy || !checkedVisible.length;
                setBtn(ignoreBtn, "eye-off", checkedVisible.length ? ("忽略所选项 (" + checkedVisible.length + ")") : "忽略所选项", { size: "xs" });
            }
            if (selectAllBtn) {
                var allSelected = visible.length > 0 && checkedVisible.length === visible.length;
                setBtn(selectAllBtn, allSelected ? "x-circle" : "check-square", allSelected ? "取消全选" : "全选", { size: "xs" });
                selectAllBtn.disabled = !visible.length;
            }
        }
        var filterRow = $("filterRow");
        var batchRow = $("batchRow");
        var hasUndo = Boolean(state.undoOps && state.undoOps.length);
        var showBars = Boolean(state.items.length || state.ignoredItems.length || state.scanFinished || hasUndo);
        if (filterRow) {
            filterRow.classList.toggle("hidden", !showBars);
        }
        if (batchRow) {
            batchRow.classList.toggle("hidden", !showBars);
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
        if (!state.items.length && !state.ignoredItems.length) {
            if (state.scanFinished) {
                container.appendChild(makeDiv("hint", "未发现问题，或所有建议已处理。可重新校对全文，或在 WPS 中查看修订/批注。"));
            }
            return;
        }
        var isIgnoredView = state.filter === "ignored";
        var visible = getVisibleItems();
        if (!visible.length) {
            container.appendChild(makeDiv(
                "hint",
                isIgnoredView
                    ? "当前没有已忽略的建议。"
                    : (!state.items.length && state.ignoredItems.length
                        ? "当前没有待处理的建议，可在“已忽略”中查看或恢复。"
                        : "当前筛选条件下没有建议，换个筛选试试。")
            ));
            return;
        }
        visible.forEach(function (item) {
            container.appendChild(renderItemCard(item, isIgnoredView));
        });
    }

    function renderItemCard(item, isIgnoredView) {
        var objectItem = isObjectItem(item);
        var fixable = isAutoFixableItem(item);
        var card = makeDiv("item" + (objectItem ? " object-item" : "") + (isIgnoredView ? " ignored" : ""), "");
        item._cardEl = card;

        var head = makeDiv("item-head", "");
        var checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        if (isIgnoredView) {
            checkbox.checked = isIgnoredChecked(item);
            checkbox.disabled = false;
            checkbox.title = "勾选后可批量恢复到待处理列表";
            checkbox.addEventListener("change", function () {
                item._ignoredSelected = checkbox.checked;
                updateSummaryAndCounts();
            });
        } else {
            checkbox.checked = isItemChecked(item);
            checkbox.disabled = false;
            checkbox.title = fixable
                ? "勾选后可批量应用或批量忽略"
                : "该条不可自动应用，勾选后仅可用于批量忽略";
            checkbox.addEventListener("change", function () {
                item._selected = checkbox.checked;
                updateSummaryAndCounts();
            });
        }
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
        } else if (item.fixable === false) {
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
        setBtn(locateBtn, "crosshair", "定位", { size: "xs" });
        locateBtn.addEventListener("click", function () {
            locateProofItem(item);
        });
        actions.appendChild(locateBtn);
        actions.appendChild(makeSpan("spacer", ""));

        if (isIgnoredView) {
            var restoreBtn = document.createElement("button");
            restoreBtn.type = "button";
            restoreBtn.className = "mini";
            setBtn(restoreBtn, "undo-2", "恢复", { size: "xs" });
            restoreBtn.title = "恢复到待处理列表";
            restoreBtn.addEventListener("click", function () {
                restoreIgnoredItems([item]);
            });
            actions.appendChild(restoreBtn);
        } else {
            var ignoreBtn = document.createElement("button");
            ignoreBtn.type = "button";
            ignoreBtn.className = "mini ghost";
            setBtn(ignoreBtn, "eye-off", "忽略", { size: "xs" });
            ignoreBtn.addEventListener("click", function () {
                ignoreProofItem(item);
            });
            actions.appendChild(ignoreBtn);

            if ((item.original || "").trim()) {
                var whiteBtn = document.createElement("button");
                whiteBtn.type = "button";
                whiteBtn.className = "mini ghost";
                whiteBtn.title = "将「" + (item.original || "").trim() + "」加入正词库并忽略本次提示";
                setBtn(whiteBtn, "bookmark", "加正词", { size: "xs" });
                whiteBtn.addEventListener("click", function () {
                    addItemToWhitelist(item);
                });
                actions.appendChild(whiteBtn);
            }

            var applyBtn = document.createElement("button");
            applyBtn.type = "button";
            applyBtn.className = "mini";
            setBtn(applyBtn, "check", "应用", { size: "xs" });
            applyBtn.disabled = !fixable;
            applyBtn.title = applyBtn.disabled ? "含对象或仅提示的条目不可自动应用" : "以当前处理方式写入 WPS";
            applyBtn.addEventListener("click", function () {
                applySingleProofItem(item, applyBtn);
            });
            actions.appendChild(applyBtn);
        }

        card.appendChild(actions);
        return card;
    }

    function locateProofItem(item) {
        function reportLocateResult(located) {
            if (located === false) {
                setStatus("原文位置已变化，已定位到所在段落（建议重新校对）", "warning");
                return;
            }
            setStatus("已定位：" + itemLocation(item), "success");
        }
        try {
            if (typeof wps.locateItem === "function") {
                var located = wps.locateItem(state.blocks, item);
                // 兼容同步返回布尔值与异步 Promise 两种接口实现。
                if (located && typeof located.then === "function") {
                    located.then(function (resolved) {
                        reportLocateResult(resolved);
                    }, function (error) {
                        setStatus("定位失败：" + errorMessage(error), "error");
                    });
                    return;
                }
                reportLocateResult(located);
            }
        } catch (error) {
            setStatus("定位失败：" + errorMessage(error), "error");
        }
    }

    // ------------------------------------------------------------------
    // 文字校对：状态与渲染辅助
    // ------------------------------------------------------------------

    function nextPaint(fn) {
        if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
            window.requestAnimationFrame(function () {
                setTimeout(fn, 0);
            });
        } else {
            setTimeout(fn, 16);
        }
    }

    function createThinkingWriter(boxId, preId) {
        var pending = [];
        var hasContent = false;
        var flushTimer = null;

        function flush() {
            if (flushTimer) {
                clearTimeout(flushTimer);
                flushTimer = null;
            }
            if (!pending.length) {
                return;
            }
            var box = $(boxId);
            var pre = $(preId);
            if (!pre || (box && !box.open)) {
                return;
            }
            var batch = pending.join("");
            pending = [];
            var nearBottom = (pre.scrollHeight - pre.scrollTop - pre.clientHeight) < 48;
            pre.appendChild(document.createTextNode(batch));
            if (nearBottom) {
                pre.scrollTop = pre.scrollHeight;
            }
        }

        function scheduleFlush() {
            if (flushTimer) {
                return;
            }
            flushTimer = setTimeout(function () {
                flushTimer = null;
                if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
                    window.requestAnimationFrame(flush);
                } else {
                    flush();
                }
            }, 120);
        }

        return {
            reset: function () {
                if (flushTimer) {
                    clearTimeout(flushTimer);
                    flushTimer = null;
                }
                pending = [];
                hasContent = false;
                var pre = $(preId);
                if (pre) {
                    pre.textContent = "";
                }
                var box = $(boxId);
                if (box) {
                    box.classList.add("hidden");
                    box.open = false;
                }
            },
            append: function (text) {
                if (!text) {
                    return;
                }
                pending.push(String(text));
                var box = $(boxId);
                if (!hasContent) {
                    hasContent = true;
                    if (box) {
                        box.classList.remove("hidden");
                    }
                }
                // 折叠时不执行任何 DOM 文本写入或滚动计算，展开时再一次性刷新。
                if (!box || box.open) {
                    scheduleFlush();
                }
            },
            flush: flush,
            hasContent: function () {
                return hasContent;
            }
        };
    }

    function createProgressController(opts) {
        var wrapId = opts.wrapId;
        var barId = opts.barId;
        var pctId = opts.pctId;
        var textId = opts.textId;
        var value = 0;
        var ceiling = 0;
        var tauMs = 18000;
        var timer = null;
        var lastTick = 0;
        var kind = "idle";

        function stopTimer() {
            if (timer) {
                clearInterval(timer);
                timer = null;
            }
        }

        function render(label) {
            var bar = $(barId);
            var pct = $(pctId);
            var textEl = $(textId);
            var rounded = Math.max(0, Math.min(100, Math.round(value)));
            if (bar) {
                bar.style.width = value.toFixed(1) + "%";
                bar.className = "progress-bar" + (kind && kind !== "idle" ? " " + kind : "");
            }
            if (pct) {
                pct.textContent = rounded + "%";
                pct.className = "progress-pct" + (kind && kind !== "idle" && kind !== "active" ? " " + kind : "");
            }
            if (textEl && label !== undefined && label !== null) {
                textEl.textContent = String(label);
            }
        }

        function startTimer() {
            stopTimer();
            lastTick = Date.now();
            timer = setInterval(function () {
                if (kind !== "active") {
                    stopTimer();
                    return;
                }
                var now = Date.now();
                var dt = Math.max(16, Math.min(1000, now - lastTick));
                lastTick = now;
                var cap = Math.max(value, ceiling - 0.3);
                if (cap > value + 0.02) {
                    var step = (cap - value) * (1 - Math.exp(-dt / Math.max(1200, tauMs)));
                    value = Math.min(cap, value + Math.max(0.02, step));
                    render();
                }
            }, 160);
        }

        return {
            start: function (initialPct, nextCeiling, label, nextTauMs) {
                var wrap = $(wrapId);
                if (wrap) {
                    wrap.classList.remove("hidden");
                }
                kind = "active";
                value = Math.max(0, Math.min(99, Number(initialPct) || 0));
                ceiling = Math.max(value, Math.min(99, Number(nextCeiling) || (value + 10)));
                tauMs = Number(nextTauMs) || 18000;
                render(label || "");
                startTimer();
            },
            advance: function (minPct, nextCeiling, label, nextTauMs) {
                var wrap = $(wrapId);
                if (wrap) {
                    wrap.classList.remove("hidden");
                }
                if (kind !== "active") {
                    kind = "active";
                    startTimer();
                }
                if (minPct !== undefined && minPct !== null) {
                    value = Math.max(value, Math.min(99.5, Number(minPct) || 0));
                }
                if (nextCeiling !== undefined && nextCeiling !== null) {
                    ceiling = Math.max(ceiling, Math.min(99.5, Number(nextCeiling) || value));
                }
                if (nextTauMs) {
                    tauMs = Number(nextTauMs);
                }
                render(label);
            },
            complete: function (label) {
                stopTimer();
                kind = "done";
                value = 100;
                ceiling = 100;
                var wrap = $(wrapId);
                if (wrap) {
                    wrap.classList.remove("hidden");
                }
                render(label || "完成");
            },
            stop: function (label) {
                stopTimer();
                kind = "stopped";
                render(label || "已停止");
            },
            fail: function (label) {
                stopTimer();
                kind = "error";
                render(label || "失败");
            },
            hide: function () {
                stopTimer();
                kind = "idle";
                value = 0;
                ceiling = 0;
                var wrap = $(wrapId);
                if (wrap) {
                    wrap.classList.add("hidden");
                }
            },
            getValue: function () {
                return value;
            }
        };
    }

    var proofThinking = createThinkingWriter("thinkingBox", "thinkingText");
    var scienceThinking = createThinkingWriter("scienceThinkingBox", "scienceThinkingText");
    var proofProgress = createProgressController({
        wrapId: "progressWrap",
        barId: "progressBar",
        pctId: "progressPct",
        textId: "progressText"
    });
    var scienceProgress = createProgressController({
        wrapId: "scienceProgressWrap",
        barId: "scienceProgressBar",
        pctId: "scienceProgressPct",
        textId: "scienceProgressLabel"
    });

    function setProofProgress(percent) {
        proofProgress.advance(percent, Math.max(percent, 0));
    }

    function setProgressText(text) {
        var el = $("progressText");
        if (el) {
            el.textContent = text || "";
        }
    }

    function resetThinking() {
        proofThinking.reset();
    }

    function appendThinking(text) {
        proofThinking.append(text);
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
        ["btnScanSelection", "btnScanFull"].forEach(function (id) {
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
            openStudio("service");
            return;
        }
        var providerId = providerIdForCheck();
        if (!providerId) {
            setStatus("请先在“设置”中选择 AI 供应商。", "error");
            toast("请先选择 AI 供应商", "error");
            openStudio("providers");
            return;
        }
        if (!wps.collectBlocks) {
            setStatus("当前页面未加载 WPS 接口（请从 WPS 任务窗格打开）。", "error");
            return;
        }
        state.blocks = [];
        state.tables = [];
        state.items = [];
        state.ignoredItems = [];
        state.undoOps = [];
        state.undoSnapshot = null;
        state.undoMode = "";
        state.scanFinished = false;
        state.filter = "all";
        updateFilterPills();
        updateUndoButton();
        resetThinking();
        resetRagRefs();
        showWarnings("warnings", []);
        renderItems();
        updateSummaryAndCounts();
        setProofBusy(true);
        proofProgress.start(4, 10, "正在读取文档内容…", 4000);
        setStatus("正在读取文档内容…", "loading");

        nextPaint(function () {
            var collected = null;
            try {
                collected = wps.collectBlocks(scope === "selection" ? "selection" : "full");
            } catch (error) {
                proofProgress.hide();
                setProofBusy(false);
                setStatus(errorMessage(error), "error");
                toast(errorMessage(error), "error");
                return;
            }
            var blocks = (collected && collected.blocks) || [];
            var tables = (collected && collected.tables) || [];
            if (!blocks.length) {
                proofProgress.hide();
                setProofBusy(false);
                setStatus("未获取到可校对的正文内容。", "error");
                toast("未获取到正文内容", "error");
                return;
            }
            state.blocks = blocks;
            state.tables = tables;

            var kbIds = selectedKbIds();
            var proofThinkingMode = ($("thinkingMode") && $("thinkingMode").value) || "default";
            var enableEvaluator = Boolean($("enableEvaluator") && $("enableEvaluator").checked);
            var proofOptions = {
                requirements: selectedRequirements(),
                reasoning_effort: ($("reasoningEffort") && $("reasoningEffort").value) || "medium",
                enable_evaluator: enableEvaluator,
                max_chars: 24000,
                max_blocks: 400,
                kb_ids: kbIds
            };
            if (proofThinkingMode === "enabled" || proofThinkingMode === "disabled") {
                proofOptions.thinking_mode = proofThinkingMode;
            }
            var body = {
                provider_id: providerId,
                blocks: blocksPayload(blocks),
                table_list: tables,
                prompt_preset_id: (($("promptSelect") && $("promptSelect").value) || state.activePromptId || DEFAULT_PROMPT_ID),
                kb_ids: kbIds,
                options: proofOptions
            };

            var totalChunks = 1;
            var currentChunk = 0;
            var bandStart = 12;
            var bandEnd = enableEvaluator ? 86 : 94;

            function chunkSpan() {
                return (bandEnd - bandStart) / Math.max(1, totalChunks);
            }

            function chunkPrefix(idx) {
                return totalChunks > 1 ? ("[" + (Math.min(idx, totalChunks - 1) + 1) + "/" + totalChunks + "] ") : "";
            }

            proofProgress.advance(10, 16, "正在连接 AI 校对服务…", 8000);
            setStatus(
                "正在校对 " + blocks.length + " 个段落/单元格" +
                    (tables.length ? "（含 " + tables.length + " 个表格）" : "") + "…",
                "loading"
            );
            state.scanAbort = new AbortController();
            var streamError = "";
            var willAutoComment = false;

            apiStream("/check/stream", body, {
                status: function (data) {
                    data = data || {};
                    if (data.stage === "start") {
                        totalChunks = Math.max(1, Number(data.chunk_total) || 1);
                        var s0 = chunkSpan();
                        proofProgress.advance(bandStart, bandStart + s0 * 0.12, "规则预检中…", 6000);
                        return;
                    }
                    var text = data.message || "";
                    if (text) {
                        proofProgress.advance(undefined, undefined, text);
                        setStatus("校对进行中：" + text);
                    }
                },
                rag: function (data) {
                    data = data || {};
                    addRagRefs(data.refs || [], data.count);
                    if (data.count !== undefined) {
                        var sRag = chunkSpan();
                        var idxRag = Number(data.chunk_index) || 0;
                        var baseRag = bandStart + idxRag * sRag;
                        proofProgress.advance(
                            baseRag + sRag * 0.08,
                            baseRag + sRag * 0.22,
                            chunkPrefix(idxRag) + "知识库命中 " + data.count + " 条参考",
                            8000
                        );
                    }
                },
                stream_progress: function (data) {
                    data = data || {};
                    if (Number(data.chunk_total) > 0) {
                        totalChunks = Math.max(1, Number(data.chunk_total));
                    }
                    var idx = Math.max(0, Number(data.chunk_index) || 0);
                    currentChunk = idx;
                    var span = chunkSpan();
                    var base = bandStart + idx * span;
                    var prefix = chunkPrefix(idx);
                    var phase = String(data.phase || "");
                    if (phase === "rules_done") {
                        proofProgress.advance(bandStart + span * 0.06, bandStart + span * 0.18, "规则预检完成，开始 AI 校对…", 12000);
                    } else if (phase === "chunk_start") {
                        proofProgress.advance(base + span * 0.06, base + span * 0.55, prefix + "AI 分析中…", 22000);
                    } else if (phase === "thinking") {
                        proofProgress.advance(base + span * 0.1, base + span * 0.58, prefix + "AI 深度思考中…", 26000);
                    } else if (phase === "generating") {
                        var ratio = Math.max(0, Math.min(1, Number(data.ratio) || 0));
                        var targetPct = base + span * (0.55 + ratio * 0.41);
                        proofProgress.advance(targetPct, base + span * 0.98, prefix + "正在生成校对结果…", 10000);
                    } else if (phase === "evaluating") {
                        proofProgress.advance(86, 95, "正在二次复核候选修改…", 10000);
                    }
                },
                thinking: function (data) {
                    data = data || {};
                    appendThinking(data.text || "");
                    var idx = data.chunk_index !== undefined ? Math.max(0, Number(data.chunk_index) || 0) : currentChunk;
                    var span = chunkSpan();
                    var base = bandStart + idx * span;
                    proofProgress.advance(base + span * 0.1, base + span * 0.58, chunkPrefix(idx) + "AI 深度思考中…", 26000);
                },
                chunk_progress: function (data) {
                    data = data || {};
                    var total = Number(data.total || data.chunk_total) || totalChunks;
                    var current = data.done != null ? Number(data.done) : (Number(data.current) || 0);
                    if (total > 0) {
                        totalChunks = Math.max(1, total);
                        var donePct = bandStart + (Math.min(current, totalChunks) / totalChunks) * (bandEnd - bandStart);
                        proofProgress.advance(
                            donePct,
                            Math.min(bandEnd + 2, donePct + (current < totalChunks ? chunkSpan() * 0.2 : 2)),
                            totalChunks > 1
                                ? ("已完成 " + current + " / " + totalChunks + " 块")
                                : "AI 校对完成，正在整理结果…"
                        );
                    }
                },
                evaluator: function (data) {
                    data = data || {};
                    proofProgress.advance(
                        95,
                        97,
                        "二次复核：保留 " + (data.kept || 0) + " 条，剔除 " + (data.dropped || 0) + " 条",
                        4000
                    );
                },
                result: function (data) {
                    data = data || {};
                    state.scanFinished = true;
                    state.items = (data.items || []).map(function (item, idx) {
                        item._order = idx;
                        item._selected = isAutoFixableItem(item);
                        item._ignoredSelected = false;
                        return item;
                    });
                    state.lastResult = data;
                    if (data.rag_refs) {
                        addRagRefs(data.rag_refs, Array.isArray(data.rag_refs) ? data.rag_refs.length : undefined);
                    }
                    if (data.reasoning && !proofThinking.hasContent()) {
                        appendThinking(typeof data.reasoning === "string" ? data.reasoning : JSON.stringify(data.reasoning));
                    }
                    proofThinking.flush();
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
                    renderItems();
                    updateSummaryAndCounts();
                    willAutoComment = Boolean(state.items.length && $("autoAddComments") && $("autoAddComments").checked);
                    var objectCount = state.items.filter(isObjectItem).length;
                    if (willAutoComment) {
                        proofProgress.advance(97, 99, "正在写入校对批注…", 5000);
                    } else if (!state.items.length) {
                        proofProgress.complete("校对完成，未发现问题");
                        setStatus(
                            "校对完成，未发现问题。扫描 " + blocks.length + " 块，表格 " + tables.length + " 个。" +
                                (warnLines.length ? " 见上方提示。" : ""),
                            warnLines.length ? "warning" : "success"
                        );
                    } else {
                        proofProgress.complete("校对完成：共 " + state.items.length + " 项建议");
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
                    proofProgress.fail("校对失败");
                    setStatus("校对失败：" + streamError, "error");
                    showWarnings("warnings", [streamError]);
                    toast("校对失败", "error");
                }
            }, state.scanAbort.signal).then(function () {
                if (!streamError && willAutoComment) {
                    return new Promise(function (resolve) {
                        nextPaint(function () {
                            addCommentsForAll(true);
                            proofProgress.complete("校对完成：共 " + state.items.length + " 项建议");
                            resolve();
                        });
                    });
                }
                if (!streamError && state.scanFinished) {
                    proofProgress.complete(
                        state.items.length
                            ? ("校对完成：共 " + state.items.length + " 项建议")
                            : "校对完成，未发现问题"
                    );
                }
                return null;
            }).catch(function (error) {
                if (isAbortError(error)) {
                    proofProgress.stop("已停止");
                    setStatus("已停止校对。", "warning");
                    toast("已停止校对", "warning");
                } else {
                    proofProgress.fail("校对失败");
                    setStatus("校对失败：" + errorMessage(error), "error");
                    showWarnings("warnings", [errorMessage(error)]);
                    toast("校对失败", "error");
                }
            }).then(function () {
                state.scanAbort = null;
                setProofBusy(false);
                refreshDocumentInfo();
            });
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
        function run() {
            state.wpsBusy = true;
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
            } catch (error) {
                setStatus("添加批注失败：" + errorMessage(error), "warning");
                if (!auto) {
                    toast("添加批注失败", "error");
                }
            } finally {
                state.wpsBusy = false;
            }
        }
        if (auto) {
            run();
            return;
        }
        setStatus("正在写入批注…", "loading");
        nextPaint(run);
    }

    function clearProofComments() {
        var btn = $("btnClearComments");
        if (btn) {
            btn.disabled = true;
        }
        setStatus("正在清除校对批注…", "loading");
        nextPaint(function () {
            state.wpsBusy = true;
            try {
                var result = wps.clearProofComments() || {};
                state.items.concat(state.ignoredItems).forEach(function (item) {
                    if (item) {
                        item._commentRef = null;
                        item._commentTag = "";
                    }
                });
                setStatus("已清除校对批注 " + (Number(result.deleted) || 0) + " 条。", "success");
                toast("已清除校对批注", "success");
                refreshDocumentInfo();
            } catch (error) {
                setStatus("清除校对批注失败：" + errorMessage(error), "error");
                toast("清除校对批注失败", "error");
            } finally {
                state.wpsBusy = false;
                if (btn) {
                    btn.disabled = false;
                }
            }
        });
    }

    function removeItemCardIncremental(item) {
        var card = item && item._cardEl;
        if (card && card.parentNode) {
            card.parentNode.removeChild(card);
        }
        if (item) {
            item._cardEl = null;
        }
        if (!state.items.length) {
            renderItems();
            return;
        }
        if (state.filter !== "all" && state.filter !== "ignored") {
            var remainingInFilter = getVisibleItems();
            if (!remainingInFilter.length) {
                state.filter = "all";
                updateFilterPills();
                renderItems();
            }
        }
    }

    var remapKeySeq = 0;

    function snapshotItemFields(item) {
        var fields = {};
        Object.keys(item).forEach(function (key) {
            fields[key] = item[key];
        });
        return fields;
    }

    function captureUndoSnapshot() {
        var allLive = state.items.concat(state.ignoredItems);
        return {
            blocks: state.blocks.map(function (block) {
                return Object.assign({}, block);
            }),
            items: state.items.slice(),
            ignoredItems: state.ignoredItems.slice(),
            // remapAfterApply 会就地更新仍存活 live item 的偏移，撤销时必须逐个还原。
            itemFields: allLive.map(function (item) {
                return { item: item, fields: snapshotItemFields(item) };
            }),
            tables: state.tables.slice(),
            undoMode: state.undoMode || ""
        };
    }

    function restoreUndoSnapshot(snapshot) {
        state.blocks = snapshot.blocks;
        state.items = snapshot.items;
        state.ignoredItems = snapshot.ignoredItems || [];
        state.tables = snapshot.tables;
        (snapshot.itemFields || []).forEach(function (entry) {
            var item = entry && entry.item;
            var fields = (entry && entry.fields) || {};
            if (!item) {
                return;
            }
            Object.keys(item).forEach(function (key) {
                if (!Object.prototype.hasOwnProperty.call(fields, key)) {
                    delete item[key];
                }
            });
            Object.keys(fields).forEach(function (key) {
                item[key] = fields[key];
            });
        });
    }

    function clearRemapKeys(items) {
        (items || []).forEach(function (item) {
            if (item && Object.prototype.hasOwnProperty.call(item, "_remapKey")) {
                delete item._remapKey;
            }
        });
    }

    function remapAfterAppliedItems(appliedItems, revisionMode) {
        var origActive = state.items.slice();
        var origIgnored = state.ignoredItems.slice();
        var appliedList = (appliedItems || []).filter(Boolean);
        if (!appliedList.length) {
            return { droppedActive: [], remapMatched: true };
        }
        var allLive = origActive.concat(origIgnored);
        var remapPrefix = "zhproof-remap-" + (++remapKeySeq) + "-";
        var liveByKey = {};
        var isIgnoredKey = {};
        var keyByLive = new Map();
        allLive.forEach(function (liveItem, index) {
            var key = remapPrefix + index;
            liveItem._remapKey = key;
            liveByKey[key] = liveItem;
            keyByLive.set(liveItem, key);
            if (index >= origActive.length) {
                isIgnoredKey[key] = true;
            }
        });
        var workingBlocks = state.blocks;
        var workingList = allLive.slice();
        try {
            appliedList.forEach(function (appliedItem) {
                var targetKey = keyByLive.get(appliedItem) || (appliedItem && appliedItem._remapKey);
                var targetInList = null;
                if (targetKey) {
                    for (var wi = 0; wi < workingList.length; wi += 1) {
                        if (workingList[wi] && workingList[wi]._remapKey === targetKey) {
                            targetInList = workingList[wi];
                            break;
                        }
                    }
                }
                if (!targetInList) {
                    targetInList = appliedItem;
                }
                var remapped = core.remapAfterApply
                    ? core.remapAfterApply(workingBlocks, workingList, targetInList, revisionMode)
                    : {
                        blocks: workingBlocks,
                        items: workingList.filter(function (entry) { return entry !== targetInList; })
                    };
                workingBlocks = remapped && remapped.blocks ? remapped.blocks : workingBlocks;
                workingList = remapped && Array.isArray(remapped.items) ? remapped.items : [];
            });
        } finally {
            clearRemapKeys(allLive);
        }

        var survivingActive = [];
        var survivingIgnored = [];
        var matchedKeys = {};
        var remapMatched = true;
        workingList.forEach(function (cloneItem) {
            if (!cloneItem) {
                remapMatched = false;
                return;
            }
            var key = cloneItem._remapKey;
            var liveItem = key && Object.prototype.hasOwnProperty.call(liveByKey, key)
                ? liveByKey[key]
                : (allLive.indexOf(cloneItem) !== -1 ? cloneItem : null);
            if (!liveItem || (key && matchedKeys[key])) {
                remapMatched = false;
                return;
            }
            if (key) {
                matchedKeys[key] = true;
            }
            if (liveItem !== cloneItem) {
                Object.keys(cloneItem).forEach(function (field) {
                    if (field === "_remapKey") {
                        return;
                    }
                    if (liveItem[field] !== cloneItem[field]) {
                        liveItem[field] = cloneItem[field];
                    }
                });
            }
            if (key && isIgnoredKey[key]) {
                survivingIgnored.push(liveItem);
            } else {
                survivingActive.push(liveItem);
            }
        });
        clearRemapKeys(workingList);

        var appliedSet = new Set(appliedList);
        if (remapMatched) {
            state.blocks = workingBlocks;
            state.items = survivingActive;
            state.ignoredItems = survivingIgnored;
            var droppedActive = origActive.filter(function (liveItem) {
                return !appliedSet.has(liveItem) && survivingActive.indexOf(liveItem) === -1;
            });
            return { droppedActive: droppedActive, remapMatched: true };
        }
        // 映射异常时退回 remap 结果并整体重绘，避免残留卡片闭包绑定旧对象。
        state.blocks = workingBlocks;
        state.items = survivingActive.length ? survivingActive : workingList.filter(Boolean);
        state.ignoredItems = survivingIgnored;
        allLive.forEach(function (liveItem) {
            liveItem._cardEl = null;
        });
        return { droppedActive: [], remapMatched: false };
    }

    function applySingleProofItem(item, btnEl) {
        if (!item || isObjectItem(item) || item.fixable === false) {
            setStatus("该条含对象或仅提示，不可自动应用。", "error");
            return;
        }
        if (!wps.applySingleItem) {
            setStatus("当前 WPS 接口不支持单条应用。", "error");
            return;
        }
        if (state.wpsBusy) {
            return;
        }
        var mode = $("modeRevision") && $("modeRevision").checked ? "revision" : "suggest";
        state.wpsBusy = true;
        if (btnEl) {
            btnEl.disabled = true;
            setBtn(btnEl, "loader-2", "应用中…", { size: "xs", spin: true });
        }
        setStatus("正在应用当前条…", "loading");
        nextPaint(function () {
            state.undoSnapshot = captureUndoSnapshot();
            try {
                var result = wps.applySingleItem(state.blocks, item, mode) || {};
                if (!result.applied) {
                    state.undoSnapshot = null;
                    if (btnEl) {
                        btnEl.disabled = false;
                        setBtn(btnEl, "check", "应用", { size: "xs" });
                    }
                    var reason = (result.skipped && result.skipped[0] && result.skipped[0].reason) ||
                        "所在段落/单元格已失效或原文已变更";
                    setStatus("该条未能写入：" + reason, "error");
                    toast("应用失败", "error");
                    return;
                }
                state.undoOps = result.undoOps || [];
                state.undoMode = mode;
                updateUndoButton();

                var remapResult = remapAfterAppliedItems([item], mode === "revision");
                if (remapResult.remapMatched) {
                    removeItemCardIncremental(item);
                    remapResult.droppedActive.forEach(function (droppedItem) {
                        removeItemCardIncremental(droppedItem);
                    });
                } else {
                    renderItems();
                }
                updateSummaryAndCounts();
                if (typeof state._lastRevisionBadgeCount === "number" && mode === "revision") {
                    updateRevisionBadge(state._lastRevisionBadgeCount + 1);
                }
                setStatus(
                    "已" + (mode === "revision" ? "以修订形式" : "直接") + "应用当前条" +
                        (result.via === "comment_scope" ? "（批注范围）" : "") +
                        "，剩余 " + state.items.length + " 项可继续处理。",
                    "success"
                );
                toast("已应用当前条", "success");
            } catch (error) {
                if (btnEl) {
                    btnEl.disabled = false;
                    setBtn(btnEl, "check", "应用", { size: "xs" });
                }
                setStatus("应用当前条失败：" + errorMessage(error), "error");
                toast("应用当前条失败", "error");
            } finally {
                state.wpsBusy = false;
            }
        });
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
            if (state.ignoredItems.indexOf(item) === -1) {
                state.ignoredItems.push(item);
            }
        }
        item._selected = false;
        item._ignoredSelected = false;
        removeItemCardIncremental(item);
        updateSummaryAndCounts();
        setStatus(
            "已忽略该条" + (removedComment ? "并移除对应批注" : "") + "，剩余 " + state.items.length + " 项（可在“已忽略”中恢复）。",
            "success"
        );
    }

    function ignoreSelected() {
        if (state.scanning || state.wpsBusy || state.filter === "ignored") {
            return;
        }
        var targets = getVisibleItems().filter(isItemChecked);
        if (!targets.length) {
            setStatus("请先勾选要忽略的建议。", "error");
            return;
        }
        var btn = $("btnIgnoreSelected");
        state.wpsBusy = true;
        if (btn) {
            btn.disabled = true;
            setBtn(btn, "loader-2", "忽略中…", { size: "xs", spin: true });
        }
        nextPaint(function () {
            var deletedComments = 0;
            try {
                if (typeof wps.removeCommentsForItems === "function") {
                    var res = wps.removeCommentsForItems(targets) || {};
                    deletedComments = Number(res.deleted) || 0;
                } else if (typeof wps.removeCommentForItem === "function") {
                    targets.forEach(function (item) {
                        try {
                            if (wps.removeCommentForItem(item)) {
                                deletedComments += 1;
                            }
                        } catch (error) {
                            // 单条删除失败不影响其余条目。
                        }
                    });
                }
            } catch (error) {
                // 忽略批注删除异常，仍移除卡片。
            } finally {
                state.wpsBusy = false;
            }
            var targetSet = new Set(targets);
            state.items = state.items.filter(function (item) {
                return !targetSet.has(item);
            });
            targets.forEach(function (item) {
                item._selected = false;
                item._ignoredSelected = false;
                item._cardEl = null;
                if (state.ignoredItems.indexOf(item) === -1) {
                    state.ignoredItems.push(item);
                }
            });
            if (state.filter !== "all" && state.filter !== "ignored" && !getVisibleItems().length && state.items.length > 0) {
                state.filter = "all";
                updateFilterPills();
            }
            renderItems();
            updateSummaryAndCounts();
            if (deletedComments > 0) {
                refreshDocumentInfo();
            }
            var msg = "已忽略 " + targets.length + " 项" +
                (deletedComments > 0 ? "（并移除 " + deletedComments + " 条对应批注）" : "") +
                "，剩余 " + state.items.length + " 项（可在“已忽略”中恢复）。";
            setStatus(msg, "success");
            toast("已忽略 " + targets.length + " 项", "success");
        });
    }

    function restoreIgnoredItems(targets) {
        var list = (targets || []).filter(function (item) {
            return state.ignoredItems.indexOf(item) !== -1;
        });
        if (!list.length || state.wpsBusy) {
            return;
        }
        var targetSet = new Set(list);
        state.ignoredItems = state.ignoredItems.filter(function (item) {
            return !targetSet.has(item);
        });
        list.forEach(function (item) {
            item._ignoredSelected = false;
            item._selected = isAutoFixableItem(item);
            item._cardEl = null;
            if (state.items.indexOf(item) === -1) {
                state.items.push(item);
            }
        });
        sortItemsByOrder(state.items);
        var reAdded = 0;
        if ($("autoAddComments") && $("autoAddComments").checked && typeof wps.addCommentsForItems === "function" && state.blocks.length) {
            try {
                var res = wps.addCommentsForItems(state.blocks, list) || {};
                reAdded = countOf(res.added);
                if (reAdded > 0) {
                    refreshDocumentInfo();
                }
            } catch (error) {
                reAdded = 0;
            }
        }
        if (!state.ignoredItems.length && state.filter === "ignored") {
            state.filter = "all";
            updateFilterPills();
        }
        renderItems();
        updateSummaryAndCounts();
        var msg = "已恢复 " + list.length + " 项建议" + (reAdded > 0 ? "（并补回 " + reAdded + " 条批注）" : "") + "。";
        setStatus(msg, "success");
        toast("已恢复 " + list.length + " 项", "success");
    }

    function restoreSelectedIgnored() {
        var targets = state.ignoredItems.filter(isIgnoredChecked);
        if (!targets.length) {
            setStatus("请先勾选要恢复的建议。", "error");
            return;
        }
        restoreIgnoredItems(targets);
    }

    function applySelected() {
        if (state.scanning || state.wpsBusy || state.filter === "ignored") {
            return;
        }
        if (!state.blocks.length || !state.items.length) {
            setStatus("请先执行一次校对。", "error");
            return;
        }
        var visibleChecked = getVisibleItems().filter(isItemChecked);
        var blocked = visibleChecked.filter(function (item) { return !isAutoFixableItem(item); });
        var items = visibleChecked.filter(isAutoFixableItem);
        if (!items.length) {
            setStatus("当前筛选下没有可应用的已勾选修改项；含对象或仅提示条目只能人工处理或批量忽略。", "error");
            return;
        }
        var mode = $("modeRevision") && $("modeRevision").checked ? "revision" : "suggest";
        var applyBtn = $("btnApply");
        state.wpsBusy = true;
        if (applyBtn) {
            applyBtn.disabled = true;
            setBtn(applyBtn, "loader-2", "应用中…", { size: "xs", spin: true });
        }
        setStatus("正在写入 " + items.length + " 处校对修改…", "loading");
        nextPaint(function () {
            state.undoSnapshot = captureUndoSnapshot();
            try {
                var result = wps.applyItems(state.blocks, items, mode) || {};
                var appliedCount = Number(result.applied) || 0;
                var appliedItems = Array.isArray(result.appliedItems)
                    ? result.appliedItems
                    : (appliedCount === items.length ? items.slice().reverse() : []);
                state.undoOps = result.undoOps || [];
                state.undoMode = mode;
                updateUndoButton();
                if (appliedItems.length > 0) {
                    remapAfterAppliedItems(appliedItems, mode === "revision");
                }
                if (state.filter !== "all" && state.filter !== "ignored" && !getVisibleItems().length && state.items.length > 0) {
                    state.filter = "all";
                    updateFilterPills();
                }
                renderItems();
                updateSummaryAndCounts();
                refreshDocumentInfo();
                var skippedCount = countOf(result.skipped);
                var message =
                    (mode === "revision"
                        ? "已写入 " + appliedCount + " 处修订，剩余 " + state.items.length + " 项可继续处理（请在 WPS“审阅”中接受或拒绝修订）。"
                        : "已应用 " + appliedCount + " 处修改，剩余 " + state.items.length + " 项可继续处理。") +
                    (blocked.length ? " 已跳过 " + blocked.length + " 处不可自动应用项。" : "") +
                    (skippedCount ? " 另有 " + skippedCount + " 处未写入（原文已变更或定位失败）。" : "");
                setStatus(message, skippedCount ? "warning" : "success");
                toast("已应用 " + appliedCount + " 处", skippedCount ? "warning" : "success");
            } catch (error) {
                setStatus("应用失败：" + errorMessage(error), "error");
                toast("应用失败", "error");
            } finally {
                state.wpsBusy = false;
                updateBatchUI();
            }
        });
    }

    function updateUndoButton() {
        var button = $("btnUndo");
        if (button) {
            button.disabled = !state.undoOps || !state.undoOps.length;
        }
    }

    function undoLastApply() {
        if (!state.undoOps || !state.undoOps.length || state.wpsBusy) {
            if (!state.wpsBusy) {
                setStatus("没有可撤销的本次应用。", "error");
            }
            return;
        }
        state.wpsBusy = true;
        var lastMode = state.undoMode || "";
        setStatus("正在撤销上次应用…", "loading");
        nextPaint(function () {
            try {
                var result = wps.undoItems(state.undoOps) || {};
                state.undoOps = [];
                state.undoMode = "";
                updateUndoButton();
                if (state.undoSnapshot) {
                    restoreUndoSnapshot(state.undoSnapshot);
                    state.undoSnapshot = null;
                    state.scanFinished = true;
                    renderItems();
                    updateSummaryAndCounts();
                }
                refreshDocumentInfo();
                var undoFailed = countOf(result.skipped);
                var note = lastMode === "revision"
                    ? "（修订模式下将以反向修订写回原文；如需完全抹除修订痕迹，请按 Ctrl+Z 或在 WPS“审阅”中处理。）"
                    : "";
                setStatus(
                    "已撤销本次应用的 " + (Number(result.applied) || 0) + " 处修改。" + note +
                        (undoFailed ? " 有 " + undoFailed + " 处未能撤销。" : ""),
                    undoFailed ? "warning" : "success"
                );
            } catch (error) {
                setStatus("撤销失败：" + errorMessage(error), "error");
                toast("撤销失败", "error");
            } finally {
                state.wpsBusy = false;
            }
        });
    }

    function toggleSelectAll() {
        var visible = getVisibleItems();
        if (!visible.length) {
            return;
        }
        if (state.filter === "ignored") {
            var allIgnoredSelected = visible.every(isIgnoredChecked);
            visible.forEach(function (item) {
                item._ignoredSelected = !allIgnoredSelected;
            });
        } else {
            var allSelected = visible.every(isItemChecked);
            visible.forEach(function (item) {
                item._selected = !allSelected;
            });
        }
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

    function createEmptyScienceState() {
        return {
            docType: "academic_paper",
            comments: [],
            ignoredComments: [],
            markdown: "",
            statsResults: [],
            searchResults: [],
            consistencyResults: [],
            coverage: null,
            limitations: [],
            technicalGate: null,
            summary: null,
            warnings: [],
            sourceMode: "",
            sourceSha256: "",
            reasoning: "",
            exportPath: "",
            revisions: null,
            finished: false,
            filter: "all",
            blocks: []
        };
    }

    function readStringPref(key, allowed, fallback) {
        try {
            var raw = localStorage.getItem(key);
            if (raw && allowed.indexOf(raw) !== -1) {
                return raw;
            }
        } catch (error) {
            // localStorage 不可用时使用默认值。
        }
        return fallback;
    }

    function writeStringPref(key, value) {
        try {
            localStorage.setItem(key, value);
        } catch (error) {
            // localStorage 不可用时仅本次会话生效。
        }
    }

    // ------------------------------------------------------------------
    // 词库管理（五类：正词 / 错词 / 敏感词 / 术语 / 姓名职务）
    // ------------------------------------------------------------------

    var DICT_KIND_META = {
        whitelist: {
            label: "正词",
            desc: "保护正确写法，避免规则引擎和 AI 误改（白名单）。",
            textLabel: "正词",
            textPlaceholder: "输入需要保护的正确词条",
            pasteHint: "每行一条正词；可选用 Tab 分隔备注（例：词条\t备注）。",
            pastePlaceholder: "例如：\n中科院\n白皮书\t固定专有表述"
        },
        wrong: {
            label: "错词",
            desc: "维护常见错写及对应正词，命中后自动提示并支持一键替换。",
            textLabel: "错词",
            textPlaceholder: "输入错误写法",
            pasteHint: "每行一条，用 -> / → / Tab / 逗号 分隔错词与正词。",
            pastePlaceholder: "例如：\n既使->即使\n必需\t必须\t副词搭配"
        },
        sensitive: {
            label: "敏感词",
            desc: "标记需谨慎核对或禁用的表述，可选填建议替换词。",
            textLabel: "敏感词",
            textPlaceholder: "输入需提醒的敏感词或禁用词",
            pasteHint: "每行一条；可选用 -> 填写建议替换词（例：禁用词->替代词）。",
            pastePlaceholder: "例如：\n内部机密\n某绝对化表述->更严谨表述"
        },
        term: {
            label: "术语",
            desc: "保护专业术语和固定译法，校对时保持全文一致。",
            textLabel: "术语",
            textPlaceholder: "输入专业术语或固定缩略语",
            pasteHint: "每行一条术语；可选用 Tab 分隔备注。",
            pastePlaceholder: "例如：\nCronbach's α\nRAG\t检索增强生成"
        },
        person_title: {
            label: "姓名职务",
            desc: "保护人名不被误改，并提示 AI 核对姓名与规范职务一致。",
            textLabel: "姓名",
            textPlaceholder: "输入人名",
            pasteHint: "每行一条，用 Tab / 冒号 / 逗号 / 空格 分隔姓名与职务。",
            pastePlaceholder: "例如：\n张明\t总编辑\n李华：研究员"
        }
    };

    var DICT_MATCH_LABELS = {
        substring: "包含",
        word: "词边界",
        regex: "正则"
    };

    function dictEntryKey(entry) {
        return String(entry.kind || entry.type || "whitelist") + "\u0000" +
            String(entry.text || "") + "\u0000" +
            String(entry.match || "substring");
    }

    function applyDictionarySnapshot(data) {
        state.dictEntries = Array.isArray(data && data.entries) ? data.entries : [];
        state.dictCounts = (data && data.counts) || {
            whitelist: 0, wrong: 0, sensitive: 0, term: 0, person_title: 0, total: 0
        };
        state.dictUserFile = String((data && data.user_file) || "");
        state.dictionariesLoaded = true;
        renderDictionaries();
    }

    function loadDictionaries() {
        return apiRequest("/dictionaries").then(function (data) {
            applyDictionarySnapshot(data);
            return data;
        });
    }

    function addItemToWhitelist(item) {
        var word = String((item && item.original) || "").trim();
        if (!word) {
            return;
        }
        apiRequest("/dictionaries/save", {
            method: "POST",
            body: { text: word, type: "whitelist", match: "substring", note: "从校对结果快捷添加" }
        }).then(function () {
            notifyConfigChanged("dictionaries");
            setStatus("已将「" + word + "」加入正词库并忽略本次提示。", "success");
            toast("已加入正词库", "success");
            ignoreProofItem(item);
        }).catch(function (error) {
            setStatus("加入正词库失败：" + errorMessage(error), "error");
            toast("加入正词库失败", "error");
        });
    }

    function getVisibleDictEntries() {
        var kind = state.dictKind || "whitelist";
        var q = String(state.dictSearch || "").trim().toLowerCase();
        return state.dictEntries.filter(function (entry) {
            var eKind = entry.kind || entry.type || "whitelist";
            if (eKind !== kind) {
                return false;
            }
            if (!q) {
                return true;
            }
            return String(entry.text || "").toLowerCase().indexOf(q) !== -1 ||
                String(entry.replacement || "").toLowerCase().indexOf(q) !== -1 ||
                String(entry.title || "").toLowerCase().indexOf(q) !== -1 ||
                String(entry.note || "").toLowerCase().indexOf(q) !== -1;
        });
    }

    function updateDictEditorLabels() {
        var kind = state.dictKind || "whitelist";
        var meta = DICT_KIND_META[kind] || DICT_KIND_META.whitelist;
        if ($("dictCategoryDesc")) {
            $("dictCategoryDesc").textContent = meta.desc;
        }
        if ($("dictInputTextLabel")) {
            $("dictInputTextLabel").textContent = meta.textLabel;
        }
        if ($("dictInputText")) {
            $("dictInputText").placeholder = meta.textPlaceholder;
        }
        if ($("dictPasteHint")) {
            $("dictPasteHint").textContent = meta.pasteHint;
        }
        if ($("dictPasteInput")) {
            $("dictPasteInput").placeholder = meta.pastePlaceholder;
        }
        var repWrap = $("dictReplacementWrap");
        var repLabel = $("dictInputReplacementLabel");
        var repInput = $("dictInputReplacement");
        if (repWrap) {
            if (kind === "wrong" || kind === "sensitive") {
                repWrap.classList.remove("hidden");
                if (repLabel) {
                    repLabel.textContent = kind === "wrong" ? "改为正词" : "建议替换";
                }
                if (repInput) {
                    repInput.placeholder = kind === "wrong" ? "必填：正确的写法" : "可选：建议替换表述";
                }
            } else {
                repWrap.classList.add("hidden");
            }
        }
        var titleWrap = $("dictTitleWrap");
        if (titleWrap) {
            titleWrap.classList.toggle("hidden", kind !== "person_title");
        }
    }

    function switchDictKind(kind) {
        if (!DICT_KIND_META[kind]) {
            kind = "whitelist";
        }
        state.dictKind = kind;
        state.dictSelected = {};
        state.dictEditing = null;
        if ($("dictEditorForm")) {
            $("dictEditorForm").classList.add("hidden");
        }
        var tabs = document.querySelectorAll("#dictCategoryTabs .dict-tab");
        for (var i = 0; i < tabs.length; i += 1) {
            var active = tabs[i].getAttribute("data-dict-kind") === kind;
            tabs[i].classList.toggle("active", active);
            tabs[i].setAttribute("aria-selected", active ? "true" : "false");
        }
        updateDictEditorLabels();
        renderDictionaries();
    }

    function openDictEditor(entry) {
        var form = $("dictEditorForm");
        if (!form) {
            return;
        }
        state.dictEditing = entry ? {
            old_text: entry.text || "",
            old_kind: entry.kind || entry.type || state.dictKind,
            old_match: entry.match || "substring"
        } : null;
        updateDictEditorLabels();
        if ($("dictInputText")) {
            $("dictInputText").value = entry ? (entry.text || "") : "";
        }
        if ($("dictInputReplacement")) {
            $("dictInputReplacement").value = entry ? (entry.replacement || "") : "";
        }
        if ($("dictInputTitle")) {
            $("dictInputTitle").value = entry ? (entry.title || "") : "";
        }
        if ($("dictInputMatch")) {
            $("dictInputMatch").value = entry ? (entry.match || "substring") : "substring";
        }
        if ($("dictInputNote")) {
            $("dictInputNote").value = entry ? (entry.note || "") : "";
        }
        if ($("dictPasteBox")) {
            $("dictPasteBox").classList.add("hidden");
        }
        form.classList.remove("hidden");
        if ($("dictInputText")) {
            $("dictInputText").focus();
        }
    }

    function closeDictEditor() {
        state.dictEditing = null;
        if ($("dictEditorForm")) {
            $("dictEditorForm").classList.add("hidden");
        }
    }

    function saveDictEntry() {
        var kind = state.dictKind || "whitelist";
        var text = ($("dictInputText") && $("dictInputText").value || "").trim();
        var replacement = ($("dictInputReplacement") && $("dictInputReplacement").value || "").trim();
        var title = ($("dictInputTitle") && $("dictInputTitle").value || "").trim();
        var match = ($("dictInputMatch") && $("dictInputMatch").value) || "substring";
        var note = ($("dictInputNote") && $("dictInputNote").value || "").trim();
        if (!text) {
            setStatus("请填写词条内容。", "error");
            toast("词条内容不能为空", "error");
            return;
        }
        if (kind === "wrong" && !replacement) {
            setStatus("错词必须填写对应的正词。", "error");
            toast("请填写改为正词", "error");
            return;
        }
        if (kind === "person_title" && !title) {
            setStatus("姓名职务必须填写规范职务。", "error");
            toast("请填写规范职务", "error");
            return;
        }
        var payload = {
            text: text,
            type: kind,
            match: match,
            note: note,
            enabled: true
        };
        if (kind === "wrong" || kind === "sensitive") {
            payload.replacement = replacement;
        }
        if (kind === "person_title") {
            payload.title = title;
        }
        if (state.dictEditing) {
            payload.old_text = state.dictEditing.old_text;
            payload.old_kind = state.dictEditing.old_kind;
            payload.old_match = state.dictEditing.old_match;
        }
        apiRequest("/dictionaries/save", {
            method: "POST",
            body: payload
        }).then(function (data) {
            applyDictionarySnapshot(data);
            closeDictEditor();
            notifyConfigChanged("dictionaries");
            setStatus("词条已保存：" + text, "success");
            toast("词条已保存", "success");
        }).catch(function (error) {
            setStatus("保存词条失败：" + errorMessage(error), "error");
            toast("保存失败", "error");
        });
    }

    function deleteDictEntries(items) {
        if (!items || !items.length) {
            return;
        }
        apiRequest("/dictionaries/delete", {
            method: "POST",
            body: { items: items }
        }).then(function (data) {
            state.dictSelected = {};
            applyDictionarySnapshot(data);
            notifyConfigChanged("dictionaries");
            var deleted = data.deleted || items.length;
            setStatus("已删除 " + deleted + " 条词条。", "success");
            toast("已删除 " + deleted + " 条", "success");
        }).catch(function (error) {
            setStatus("删除词条失败：" + errorMessage(error), "error");
            toast("删除失败", "error");
        });
    }

    function toggleDictEntry(entry) {
        var nextEnabled = entry.enabled === false;
        apiRequest("/dictionaries/toggle", {
            method: "POST",
            body: {
                text: entry.text,
                type: entry.kind || entry.type || state.dictKind,
                match: entry.match || "substring",
                enabled: nextEnabled
            }
        }).then(function (data) {
            applyDictionarySnapshot(data);
            notifyConfigChanged("dictionaries");
            setStatus((nextEnabled ? "已启用：" : "已停用：") + entry.text, "success");
        }).catch(function (error) {
            setStatus("切换词条状态失败：" + errorMessage(error), "error");
            toast("操作失败", "error");
        });
    }

    function importDictFile() {
        apiRequest("/dictionaries/import", {
            method: "POST",
            body: { kind: state.dictKind || "whitelist" }
        }).then(function (data) {
            if (data && data.canceled) {
                return;
            }
            applyDictionarySnapshot(data);
            notifyConfigChanged("dictionaries");
            var msg = "导入完成：新增 " + (data.added || 0) + " 条，覆盖 " + (data.updated || 0) + " 条";
            if (data.warnings && data.warnings.length) {
                msg += "（" + data.warnings.length + " 条跳过/提示）";
            }
            setStatus(msg, data.warnings && data.warnings.length ? "warning" : "success");
            toast("词库已导入", "success");
        }).catch(function (error) {
            setStatus("导入词库失败：" + errorMessage(error), "error");
            toast("导入失败", "error");
        });
    }

    function importDictPaste() {
        var input = $("dictPasteInput");
        var text = input ? (input.value || "").trim() : "";
        if (!text) {
            setStatus("请先粘贴要导入的词条文本。", "error");
            toast("请粘贴词条", "error");
            return;
        }
        apiRequest("/dictionaries/import", {
            method: "POST",
            body: { kind: state.dictKind || "whitelist", text: text }
        }).then(function (data) {
            if (input) {
                input.value = "";
            }
            if ($("dictPasteBox")) {
                $("dictPasteBox").classList.add("hidden");
            }
            applyDictionarySnapshot(data);
            notifyConfigChanged("dictionaries");
            var msg = "批量导入完成：新增 " + (data.added || 0) + " 条，覆盖 " + (data.updated || 0) + " 条";
            setStatus(msg, data.warnings && data.warnings.length ? "warning" : "success");
            toast("批量导入成功", "success");
        }).catch(function (error) {
            setStatus("批量导入失败：" + errorMessage(error), "error");
            toast("批量导入失败", "error");
        });
    }

    function exportDictFile() {
        apiRequest("/dictionaries/export", {
            method: "POST",
            body: { kind: state.dictKind || "whitelist", format: "csv" }
        }).then(function (data) {
            if (data && data.canceled) {
                return;
            }
            setStatus("词库已导出（" + (data.count || 0) + " 条）：" + (data.path || ""), "success");
            toast("词库已导出", "success");
        }).catch(function (error) {
            setStatus("导出词库失败：" + errorMessage(error), "error");
            toast("导出失败", "error");
        });
    }

    function renderDictionaries() {
        var kinds = ["whitelist", "wrong", "sensitive", "term", "person_title"];
        for (var k = 0; k < kinds.length; k += 1) {
            var countEl = $("dictCount-" + kinds[k]);
            if (countEl) {
                countEl.textContent = String((state.dictCounts && state.dictCounts[kinds[k]]) || 0);
            }
        }
        updateDictEditorLabels();
        var metaEl = $("dictMetaHint");
        if (metaEl) {
            metaEl.textContent = state.dictUserFile
                ? ("本地词库文件：" + state.dictUserFile + " · 共 " + ((state.dictCounts && state.dictCounts.total) || 0) + " 条")
                : "";
        }
        var listEl = $("dictList");
        if (!listEl) {
            return;
        }
        var visible = getVisibleDictEntries();
        var selectedKeys = {};
        var selectedCount = 0;
        for (var i = 0; i < visible.length; i += 1) {
            var key = dictEntryKey(visible[i]);
            if (state.dictSelected[key]) {
                selectedKeys[key] = true;
                selectedCount += 1;
            }
        }
        state.dictSelected = selectedKeys;
        var selectAllEl = $("dictSelectAll");
        if (selectAllEl) {
            selectAllEl.checked = visible.length > 0 && selectedCount === visible.length;
        }
        if ($("dictSelectLabel")) {
            $("dictSelectLabel").textContent = "全部 (" + selectedCount + "/" + visible.length + ")";
        }
        if ($("btnDictBatchDelete")) {
            $("btnDictBatchDelete").disabled = selectedCount === 0;
        }

        listEl.innerHTML = "";
        if (!visible.length) {
            var emptyText = state.dictSearch
                ? "未找到匹配的词条。"
                : "当前分类暂无词条，可点击「添加」「批量粘贴」或「导入文件」。";
            listEl.appendChild(makeDiv("dict-empty", emptyText));
            return;
        }

        visible.forEach(function (entry) {
            var rowKey = dictEntryKey(entry);
            var row = makeDiv("dict-row" + (entry.enabled === false ? " disabled" : ""), "");

            var cb = document.createElement("input");
            cb.type = "checkbox";
            cb.checked = Boolean(state.dictSelected[rowKey]);
            cb.addEventListener("change", function () {
                if (cb.checked) {
                    state.dictSelected[rowKey] = true;
                } else {
                    delete state.dictSelected[rowKey];
                }
                renderDictionaries();
            });
            row.appendChild(cb);

            var main = makeDiv("dict-row-main", "");
            var titleRow = makeDiv("dict-row-title", "");
            titleRow.appendChild(makeSpan("dict-word", entry.text || ""));
            if (entry.replacement) {
                titleRow.appendChild(makeSpan("dict-arrow", "→"));
                titleRow.appendChild(makeSpan("dict-target", entry.replacement));
            }
            if (entry.title) {
                titleRow.appendChild(makeSpan("dict-arrow", "·"));
                titleRow.appendChild(makeSpan("dict-target", entry.title));
            }
            main.appendChild(titleRow);

            var metaRow = makeDiv("dict-row-meta", "");
            metaRow.appendChild(makeSpan("dict-badge", DICT_MATCH_LABELS[entry.match] || "包含"));
            if (entry.enabled === false) {
                metaRow.appendChild(makeSpan("dict-badge", "已停用"));
            }
            if (entry.note) {
                metaRow.appendChild(makeSpan("", entry.note));
            }
            main.appendChild(metaRow);
            row.appendChild(main);

            var actions = makeDiv("dict-row-actions", "");
            var toggleBtn = document.createElement("button");
            toggleBtn.type = "button";
            toggleBtn.className = "icon-btn subtle";
            toggleBtn.title = entry.enabled === false ? "启用词条" : "停用词条";
            toggleBtn.appendChild(icons.el(entry.enabled === false ? "eye-off" : "eye", { size: "xs" }));
            toggleBtn.addEventListener("click", function () {
                toggleDictEntry(entry);
            });
            actions.appendChild(toggleBtn);

            var editBtn = document.createElement("button");
            editBtn.type = "button";
            editBtn.className = "icon-btn subtle";
            editBtn.title = "编辑词条";
            editBtn.appendChild(icons.el("sliders", { size: "xs" }));
            editBtn.addEventListener("click", function () {
                openDictEditor(entry);
            });
            actions.appendChild(editBtn);

            var delBtn = document.createElement("button");
            delBtn.type = "button";
            delBtn.className = "icon-btn danger";
            delBtn.title = "删除词条";
            delBtn.appendChild(icons.el("trash-2", { size: "xs" }));
            delBtn.addEventListener("click", function () {
                deleteDictEntries([{
                    text: entry.text,
                    type: entry.kind || entry.type || state.dictKind,
                    match: entry.match || "substring"
                }]);
            });
            actions.appendChild(delBtn);

            row.appendChild(actions);
            listEl.appendChild(row);
        });
    }

    function customRulesSourceLabel(source) {
        if (source === "custom_file") {
            return "已加载自定义规则文件";
        }
        if (source === "custom_dir") {
            return "已加载自定义规则目录";
        }
        if (source === "missing") {
            return "路径无效 · 已回退默认";
        }
        return "默认内置规则";
    }

    function renderCustomReviewRulesStatus() {
        var pill = $("customReviewRulesStatus");
        var hint = $("customReviewRulesHint");
        var info = state.customRules || { source: "builtin", found: false, path: "", files: [], warnings: [] };
        var source = String(info.source || "builtin");
        if (pill) {
            pill.textContent = customRulesSourceLabel(source);
            if (source === "custom_file" || source === "custom_dir") {
                pill.className = "pill ok";
            } else if (source === "missing") {
                pill.className = "pill warn";
            } else {
                pill.className = "pill muted";
            }
            pill.title = info.path || "";
        }
        if (hint) {
            var parts = [];
            if (info.files && info.files.length) {
                parts.push("已读取：" + info.files.join("、"));
            }
            if (info.warnings && info.warnings.length) {
                parts.push(info.warnings.join("；"));
            }
            if (parts.length) {
                hint.textContent = parts.join(" · ");
                hint.classList.remove("hidden");
            } else {
                hint.textContent = "";
                hint.classList.add("hidden");
            }
        }
        var rulePill = $("scienceCustomRulePill");
        if (rulePill) {
            var baseName = String(info.path || "").replace(/[\\/]+$/, "").split(/[\\/]/).pop() || "";
            if (source === "custom_file") {
                rulePill.textContent = "自定义：" + (baseName || "规则文件");
                rulePill.className = "pill ok";
                rulePill.title = info.path || "";
            } else if (source === "custom_dir") {
                rulePill.textContent = "自定义目录：" + (baseName || "规则目录");
                rulePill.className = "pill ok";
                rulePill.title = info.path || "";
            } else if (source === "missing") {
                rulePill.textContent = "规则失效 · 回退默认";
                rulePill.className = "pill warn";
                rulePill.title = (info.warnings || []).join("；") || info.path || "";
            } else {
                rulePill.textContent = "内置通用规则";
                rulePill.className = "pill muted";
                rulePill.title = "当前使用内置 5 维度通用科学性审校规则";
            }
        }
    }

    function loadReviewConfig() {
        return apiRequest("/review/config").then(function (data) {
            state.review = data.review || { custom_rules_path: "" };
            state.customRules = data.custom_rules || { source: "builtin", found: false, path: "", files: [], warnings: [] };
            state.reviewConfigLoaded = true;
            if ($("customReviewRulesPath")) {
                $("customReviewRulesPath").value = state.review.custom_rules_path || "";
            }
            renderCustomReviewRulesStatus();
            return data;
        });
    }

    function saveReviewConfig() {
        var input = $("customReviewRulesPath");
        var rulesPath = input ? (input.value || "").trim() : "";
        return apiRequest("/review/config", {
            method: "POST",
            body: { custom_rules_path: rulesPath }
        }).then(function (data) {
            state.review = data.review || { custom_rules_path: rulesPath };
            state.customRules = data.custom_rules || { source: "builtin", found: false, path: "", files: [], warnings: [] };
            state.reviewConfigLoaded = true;
            renderCustomReviewRulesStatus();
            notifyConfigChanged("review");
            var label = customRulesSourceLabel((state.customRules && state.customRules.source) || "builtin");
            setStatus("审校规则设置已保存（" + label + "）。", state.customRules && state.customRules.source === "missing" ? "warning" : "success");
            toast("审校规则已保存", "success");
        }).catch(function (error) {
            setStatus("保存审校规则失败：" + errorMessage(error), "error");
            toast("保存失败", "error");
        });
    }

    function resetCustomReviewRules() {
        if ($("customReviewRulesPath")) {
            $("customReviewRulesPath").value = "";
        }
        return saveReviewConfig();
    }

    function browseReviewRuleFile() {
        pickLocalPath({
            mode: "file",
            title: "选择审校规则文件",
            filters: [
                ["审校规则文件 (*.md;*.txt)", "*.md;*.markdown;*.txt"],
                ["Markdown (*.md)", "*.md;*.markdown"],
                ["文本文件 (*.txt)", "*.txt"],
                ["所有文件 (*.*)", "*.*"]
            ]
        }).then(function (result) {
            if (result.canceled || !result.path) {
                return;
            }
            if ($("customReviewRulesPath")) {
                $("customReviewRulesPath").value = result.path;
            }
            setStatus("已选择规则文件，请点击「保存」使其生效。", "info");
            toast("已填入规则文件", "info");
        }).catch(function (error) {
            setStatus("打开文件选择器失败：" + errorMessage(error), "error");
            toast("无法打开文件选择器", "error");
        });
    }

    function browseReviewRuleDir() {
        pickLocalPath({
            mode: "folder",
            title: "选择审校规则目录"
        }).then(function (result) {
            if (result.canceled || !result.path) {
                return;
            }
            if ($("customReviewRulesPath")) {
                $("customReviewRulesPath").value = result.path;
            }
            setStatus("已选择规则目录，请点击「保存」使其生效。", "info");
            toast("已填入规则目录", "info");
        }).catch(function (error) {
            setStatus("打开目录选择器失败：" + errorMessage(error), "error");
            toast("无法打开目录选择器", "error");
        });
    }

    function exportReviewRulesTemplate() {
        apiRequest("/review/rules/export-template", {
            method: "POST",
            body: {}
        }).then(function (data) {
            if (data && data.canceled) {
                return;
            }
            var saved = String((data && data.path) || "");
            setStatus("规则模板已导出：" + saved, "success");
            toast("模板已导出", "success");
        }).catch(function (error) {
            setStatus("导出规则模板失败：" + errorMessage(error), "error");
            toast("导出失败", "error");
        });
    }

    function readScienceDocTypePref() {
        return readStringPref(SCIENCE_DOC_TYPE_PREF_KEY, SCIENCE_DOC_TYPES, "academic_paper");
    }

    function setScienceDocType(value) {
        var next = SCIENCE_DOC_TYPES.indexOf(value) === -1 ? "academic_paper" : value;
        state.scienceDocType = next;
        writeStringPref(SCIENCE_DOC_TYPE_PREF_KEY, next);
        if (state.science) {
            state.science.docType = next;
        }
        if ($("scienceDocType")) {
            $("scienceDocType").value = next;
        }
        return next;
    }

    function appendScienceThinking(text) {
        if (!text) {
            return;
        }
        state.science.reasoning = (state.science.reasoning || "") + String(text);
        scienceThinking.append(text);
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
        var box = $("scienceVerifyBox");
        if (!list) {
            return;
        }
        list.innerHTML = "";
        var sc = state.science || {};
        var stats = sc.statsResults || [];
        var search = sc.searchResults || [];
        var consistency = sc.consistencyResults || [];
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
        consistency.forEach(function (entry) {
            total += 1;
            var row = makeDiv("verify-entry", "");
            row.appendChild(makeSpan("verify-kind", "结构一致性"));
            row.appendChild(document.createTextNode(prettyScienceEntry(entry)));
            list.appendChild(row);
        });
        if ($("scienceVerifyMeta")) {
            $("scienceVerifyMeta").textContent = total + " 条";
        }
        if (box) {
            if (total) {
                box.classList.remove("hidden");
            } else {
                box.classList.add("hidden");
                box.open = false;
                list.innerHTML = "";
                if ($("scienceVerifyMeta")) {
                    $("scienceVerifyMeta").textContent = "0 条";
                }
            }
        }
    }

    function scienceText(value) {
        if (value === null || value === undefined) {
            return "";
        }
        if (typeof value === "string") {
            return value;
        }
        if (Array.isArray(value)) {
            return value.map(function (item) {
                return scienceText(item);
            }).filter(function (text) {
                return Boolean(text);
            }).join("；");
        }
        if (typeof value === "object") {
            return prettyScienceEntry(value);
        }
        return String(value);
    }

    function gateCount(gate, keys) {
        if (!gate || typeof gate !== "object") {
            return null;
        }
        for (var i = 0; i < keys.length; i += 1) {
            var raw = gate[keys[i]];
            if (raw === undefined || raw === null || raw === "") {
                continue;
            }
            var num = Number(raw);
            if (!isNaN(num)) {
                return num;
            }
        }
        return null;
    }

    function gateCountText(gate, keys) {
        var value = gateCount(gate, keys);
        return value === null ? "?" : String(value);
    }

    function renderScienceCoverage() {
        var box = $("scienceCoverageBox");
        var content = $("scienceCoverageContent");
        var meta = $("scienceCoverageMeta");
        if (!box || !content) {
            return;
        }
        content.innerHTML = "";
        var sc = state.science || {};
        var cov = sc.coverage && typeof sc.coverage === "object" ? sc.coverage : null;
        var limitations = Array.isArray(sc.limitations) ? sc.limitations.filter(Boolean) : [];
        if (!limitations.length && cov && Array.isArray(cov.limitations)) {
            limitations = cov.limitations.filter(Boolean);
        }
        if (!limitations.length && cov && Array.isArray(cov.unassessed_boundaries)) {
            limitations = cov.unassessed_boundaries.filter(Boolean);
        }
        var gate = sc.technicalGate || (cov && cov.technical_gate) || null;
        if (!cov && !limitations.length && !gate) {
            box.classList.add("hidden");
            box.open = false;
            if (meta) {
                meta.textContent = "";
            }
            return;
        }
        var sha = String(sc.sourceSha256 || sc.source_sha256 || (cov && cov.source_sha256) || "").trim();
        if (sha) {
            content.appendChild(makeDiv("coverage-meta-line", "指纹：" + sha.slice(0, 8)));
        }
        var scopeValue = cov && cov.assessed_scope !== undefined ? cov.assessed_scope : sc.assessedScope;
        var scopeText = scienceText(scopeValue).trim();
        if (scopeText) {
            content.appendChild(makeDiv("coverage-meta-line", "审校范围：" + scopeText));
        }
        if (gate) {
            var gateLine = "";
            if (typeof gate === "string") {
                gateLine = "锚定预检：" + gate;
            } else if (typeof gate === "object") {
                gateLine = "锚定预检：精确 " +
                    gateCountText(gate, ["anchored_exact", "exact", "exact_count", "exactCount", "exact_hits", "exactHits", "precise"]) +
                    " / 目标 " +
                    gateCountText(gate, ["anchored_target", "target", "target_count", "targetCount", "target_hits", "targetHits", "targeted"]) +
                    " / 全局 " +
                    gateCountText(gate, ["anchored_global", "global", "global_count", "globalCount", "global_hits", "globalHits"]) +
                    " / 兜底 " +
                    gateCountText(gate, ["unanchored_fallback", "fallback", "fallback_count", "fallbackCount", "fallbacks", "fallback_hits", "fallbackHits"]);
                var dedup = gateCount(gate, [
                    "duplicates_removed", "deduplicated", "deduplicated_count", "deduplicatedCount",
                    "dedup", "dedupe", "dedupe_count",
                    "dupes", "duplicates", "removed", "removed_count",
                    "removedCount", "removed_duplicates"
                ]);
                if (dedup !== null && dedup > 0) {
                    gateLine += "（已去重 " + dedup + " 条）";
                }
            }
            if (gateLine) {
                content.appendChild(makeDiv("coverage-meta-line", gateLine));
            }
        }
        if (limitations.length) {
            content.appendChild(makeDiv("coverage-meta-line", "局限说明："));
            var list = document.createElement("ul");
            list.className = "coverage-list";
            limitations.forEach(function (item) {
                var li = document.createElement("li");
                li.textContent = scienceText(item);
                list.appendChild(li);
            });
            content.appendChild(list);
        }
        if (meta) {
            meta.textContent = limitations.length + " 项说明";
        }
        box.classList.remove("hidden");
    }

    function scienceCommentCategory(comment) {
        return String((comment && comment.category) || "未分类").trim() || "未分类";
    }

    function scienceCommentMatchesFilter(comment, filter) {
        if (!filter || filter === "all") {
            return true;
        }
        if (filter.indexOf("sev:") === 0) {
            return String((comment && comment.severity) || "") === filter.slice(4);
        }
        if (filter.indexOf("cat:") === 0) {
            return scienceCommentCategory(comment) === filter.slice(4);
        }
        return true;
    }

    function sortScienceCommentsByOrder(list) {
        list.sort(function (a, b) {
            var oa = a && typeof a._order === "number" ? a._order : Infinity;
            var ob = b && typeof b._order === "number" ? b._order : Infinity;
            return oa - ob;
        });
    }

    function buildScienceMarkdownFromComments(comments) {
        var list = Array.isArray(comments) ? comments : [];
        if (!list.length) {
            return "";
        }
        var groups = [];
        var map = {};
        list.forEach(function (comment) {
            var cat = scienceCommentCategory(comment);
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
        var lines = ["## 科学性审校意见", ""];
        groups.forEach(function (cat, gi) {
            lines.push("### " + (CN_NUM[gi] || String(gi + 1)) + "、" + cat);
            lines.push("");
            var ordered = map[cat].map(function (c, i) {
                return { comment: c, index: i };
            }).sort(function (a, b) {
                var rankA = a.comment && SEVERITY_META[a.comment.severity] ? SEVERITY_META[a.comment.severity].rank : 99;
                var rankB = b.comment && SEVERITY_META[b.comment.severity] ? SEVERITY_META[b.comment.severity].rank : 99;
                return rankA === rankB ? a.index - b.index : rankA - rankB;
            });
            ordered.forEach(function (entry, idx) {
                var c = entry.comment || {};
                var prefix = c.target_id ? ("[" + c.target_id + "] ") : "";
                var sev = c.severity && SEVERITY_META[c.severity] ? ("（" + SEVERITY_META[c.severity].label + "）") : "";
                lines.push((idx + 1) + ". " + prefix + sev + String(c.comment || c.text || "").trim());
                if (c.anchor_text) {
                    lines.push("   - 原文：" + String(c.anchor_text).trim());
                }
            });
            lines.push("");
        });
        return lines.join("\n").trim();
    }

    function updateScienceActionBar() {
        var bar = $("scienceActionBar");
        if (!bar) {
            return;
        }
        var sc = state.science || {};
        var comments = sc.comments || [];
        var ignored = sc.ignoredComments || [];
        var show = Boolean(sc.finished || comments.length || ignored.length);
        bar.classList.toggle("hidden", !show);
        var isIgnoredView = sc.filter === "ignored";
        var writeBtn = $("btnScienceWriteAll");
        var exportBtn = $("btnScienceExport");
        var copyBtn = $("btnScienceCopy");
        var restoreBtn = $("btnScienceRestoreAll");
        if (writeBtn) {
            writeBtn.classList.toggle("hidden", isIgnoredView);
            writeBtn.disabled = !comments.length;
        }
        if (exportBtn) {
            exportBtn.classList.toggle("hidden", isIgnoredView);
            exportBtn.disabled = !comments.length;
        }
        if (copyBtn) {
            copyBtn.classList.toggle("hidden", isIgnoredView);
            copyBtn.disabled = !comments.length;
        }
        if (restoreBtn) {
            restoreBtn.classList.toggle("hidden", !isIgnoredView);
            restoreBtn.disabled = !ignored.length;
            setBtn(restoreBtn, "undo-2", ignored.length ? ("全部恢复 (" + ignored.length + ")") : "全部恢复", { size: "xs" });
        }
    }

    function ignoreScienceComment(comment) {
        var sc = state.science || {};
        var comments = sc.comments || [];
        var ignored = sc.ignoredComments || [];
        var idx = comments.indexOf(comment);
        if (idx === -1) {
            return;
        }
        var removedComment = false;
        if (comment._commentAdded && typeof wps.removeReviewComment === "function") {
            try {
                removedComment = Boolean(wps.removeReviewComment(comment));
            } catch (error) {
                removedComment = false;
            }
            if (removedComment) {
                comment._commentAdded = false;
            }
        }
        comments.splice(idx, 1);
        if (ignored.indexOf(comment) === -1) {
            ignored.push(comment);
        }
        sc.comments = comments;
        sc.ignoredComments = ignored;
        renderScienceFilterRow();
        updateScienceActionBar();
        renderScience();
        if (removedComment) {
            refreshDocumentInfo();
        }
        setStatus(
            "已忽略该条审校意见" + (removedComment ? "并移除对应批注" : "") + "（可在“已忽略”中恢复），剩余 " + comments.length + " 条。",
            "success"
        );
    }

    function restoreScienceComments(targets) {
        var sc = state.science || {};
        var comments = sc.comments || [];
        var ignored = sc.ignoredComments || [];
        var list = (targets || []).filter(function (c) {
            return ignored.indexOf(c) !== -1;
        });
        if (!list.length) {
            return;
        }
        var targetSet = new Set(list);
        sc.ignoredComments = ignored.filter(function (c) {
            return !targetSet.has(c);
        });
        list.forEach(function (c) {
            if (comments.indexOf(c) === -1) {
                comments.push(c);
            }
        });
        sortScienceCommentsByOrder(comments);
        sc.comments = comments;
        if (!sc.ignoredComments.length && sc.filter === "ignored") {
            sc.filter = "all";
        }
        renderScienceFilterRow();
        updateScienceActionBar();
        renderScience();
        setStatus("已恢复 " + list.length + " 条审校意见。", "success");
        toast("已恢复 " + list.length + " 条", "success");
    }

    function renderScienceFilterRow() {
        var row = $("scienceFilterRow");
        if (!row) {
            return;
        }
        row.innerHTML = "";
        var sc = state.science || {};
        var comments = sc.comments || [];
        var ignored = sc.ignoredComments || [];
        if (!comments.length && !ignored.length) {
            sc.filter = "all";
            row.classList.add("hidden");
            return;
        }
        var sevCounts = { high: 0, medium: 0, low: 0 };
        comments.forEach(function (comment) {
            var severity = comment && comment.severity;
            if (severity && SEVERITY_META[severity]) {
                sevCounts[severity] += 1;
            }
        });
        var filters = [{ key: "all", label: "全部", count: comments.length }];
        ["high", "medium", "low"].forEach(function (severity) {
            if (sevCounts[severity] > 0) {
                filters.push({
                    key: "sev:" + severity,
                    label: SEVERITY_META[severity].label,
                    count: sevCounts[severity]
                });
            }
        });
        if (ignored.length > 0 || sc.filter === "ignored") {
            filters.push({ key: "ignored", label: "已忽略", count: ignored.length });
        }
        var active = sc.filter || "all";
        var activeValid = false;
        filters.forEach(function (filter) {
            if (filter.key === active) {
                activeValid = true;
            }
        });
        if (!activeValid) {
            sc.filter = "all";
            active = "all";
        }
        filters.forEach(function (filter) {
            var pill = document.createElement("button");
            pill.type = "button";
            pill.className = "pill-btn" + (filter.key === active ? " active" : "");
            pill.setAttribute("data-science-filter", filter.key);
            pill.appendChild(document.createTextNode(filter.label + " "));
            pill.appendChild(makeSpan("count", String(filter.count)));
            pill.addEventListener("click", function () {
                sc.filter = filter.key;
                var siblings = row.querySelectorAll(".pill-btn");
                for (var i = 0; i < siblings.length; i += 1) {
                    siblings[i].classList.toggle("active", siblings[i].getAttribute("data-science-filter") === filter.key);
                }
                updateScienceActionBar();
                renderScience();
            });
            row.appendChild(pill);
        });
        row.classList.remove("hidden");
    }

    function setScienceStage(text, kind) {
        var el = $("scienceStage");
        if (!el) {
            return;
        }
        el.className = "stage-line" + (kind ? " " + kind : "");
        renderIconText(el, statusIconFor(kind, "info"), text || "", {
            size: "xs",
            spin: kind === "active"
        });
    }

    function scienceGroupRank(category) {
        var idx = GENERAL_SCIENCE_GROUP_ORDER.indexOf(category);
        return idx === -1 ? 99 : idx;
    }

    function renderScienceSummary() {
        var el = $("scienceSummary");
        if (!el) {
            return;
        }
        var sc = state.science || {};
        var comments = sc.comments || [];
        var ignored = sc.ignoredComments || [];
        var parts = [];
        if (comments.length) {
            var categories = {};
            comments.forEach(function (c) {
                categories[scienceCommentCategory(c)] = true;
            });
            parts.push("共 " + comments.length + " 条修改意见，涉及 " + Object.keys(categories).length + " 个类别（仅批注，不改动正文）");
            var severityCounts = { high: 0, medium: 0, low: 0 };
            comments.forEach(function (c) {
                var severity = c && c.severity;
                if (severity && SEVERITY_META[severity]) {
                    severityCounts[severity] += 1;
                }
            });
            if (severityCounts.high || severityCounts.medium || severityCounts.low) {
                parts.push("严重 " + severityCounts.high + " / 中等 " + severityCounts.medium + " / 建议 " + severityCounts.low);
            }
        } else if (ignored.length) {
            parts.push("当前无待处理修改意见");
        }
        if (ignored.length) {
            parts.push("已忽略 " + ignored.length + " 条");
        }
        if (sc.sourceMode) {
            var sourceText = sc.sourceMode === "live_blocks"
                ? "当前 WPS 文档文本块"
                : (sc.sourceMode === "docx_accepted" ? "已保存 docx（接受修订后视图）" : sc.sourceMode);
            parts.push("提取来源：" + sourceText);
        }
        if (sc.exportPath) {
            parts.push("导出路径：" + sc.exportPath);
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
        var sc = state.science || {};
        var comments = sc.comments || [];
        var ignored = sc.ignoredComments || [];
        if (!comments.length && !ignored.length) {
            if (sc.finished) {
                container.appendChild(makeDiv("hint", "本次审校未输出修改意见。可查看“审校范围与局限说明”或复制 Markdown 报告。"));
            }
            return;
        }
        var filter = sc.filter || "all";
        var isIgnoredView = filter === "ignored";
        if (isIgnoredView) {
            if (!ignored.length) {
                container.appendChild(makeDiv("hint", "当前没有已忽略的审校意见。"));
                return;
            }
            ignored.forEach(function (comment) {
                container.appendChild(renderScienceCard(comment, true));
            });
            return;
        }
        if (!comments.length) {
            container.appendChild(makeDiv("hint", "当前没有待处理的审校意见，可在“已忽略”中查看或恢复。"));
            return;
        }
        if (filter.indexOf("sev:") === 0) {
            if (!SEVERITY_META[filter.slice(4)]) {
                filter = "all";
            }
        } else if (filter.indexOf("cat:") === 0) {
            var wantedCat = filter.slice(4);
            var hasWantedCat = false;
            comments.forEach(function (comment) {
                if (scienceCommentCategory(comment) === wantedCat) {
                    hasWantedCat = true;
                }
            });
            if (!hasWantedCat) {
                filter = "all";
            }
        } else if (filter !== "all") {
            filter = "all";
        }
        if (filter !== sc.filter) {
            sc.filter = filter;
            renderScienceFilterRow();
        }
        var visible = comments.filter(function (comment) {
            return scienceCommentMatchesFilter(comment, filter);
        });
        if (!visible.length) {
            container.appendChild(makeDiv("hint", "当前筛选条件下无审校意见。"));
            return;
        }
        var groups = [];
        var map = {};
        visible.forEach(function (comment) {
            var cat = scienceCommentCategory(comment);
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
            var groupComments = map[cat];
            groupComments = groupComments.map(function (comment, index) {
                return { comment: comment, index: index };
            }).sort(function (a, b) {
                var rankA = a.comment && SEVERITY_META[a.comment.severity] ? SEVERITY_META[a.comment.severity].rank : 99;
                var rankB = b.comment && SEVERITY_META[b.comment.severity] ? SEVERITY_META[b.comment.severity].rank : 99;
                return rankA === rankB ? a.index - b.index : rankA - rankB;
            }).map(function (entry) {
                return entry.comment;
            });
            groupComments.forEach(function (comment) {
                container.appendChild(renderScienceCard(comment, false));
            });
        });
    }

    function markScienceCardWritten(head) {
        if (!head) {
            return;
        }
        var badges = head.querySelectorAll(".badge");
        for (var i = 0; i < badges.length; i += 1) {
            if (badges[i].textContent === "已写入批注") {
                return;
            }
        }
        head.appendChild(makeSpan("badge", "已写入批注"));
    }

    function renderScienceCard(comment, isIgnoredView) {
        var card = makeDiv("item science-item" + (isIgnoredView ? " ignored" : ""), "");
        var head = makeDiv("item-head", "");
        if (comment.category) {
            head.appendChild(makeSpan("badge cat", comment.category));
        }
        if (comment.severity && SEVERITY_META[comment.severity]) {
            head.appendChild(makeSpan(
                "badge " + SEVERITY_META[comment.severity].cls,
                SEVERITY_META[comment.severity].label
            ));
        }
        if (comment.target_id) {
            head.appendChild(makeSpan("target", String(comment.target_id)));
        }
        head.appendChild(makeSpan("spacer", ""));
        if (comment.anchor_status === "fallback") {
            var anchorBadge = makeSpan("badge anchor-warn", "未精确定位");
            anchorBadge.title = "未精确匹配到锚定文本，已回退到附近段落";
            head.appendChild(anchorBadge);
        }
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
        var evidenceText = scienceText(comment.evidence);
        if (evidenceText) {
            card.appendChild(makeDiv("science-evidence", "依据：" + evidenceText));
        }

        var actions = makeDiv("item-actions", "");
        var locateBtn = document.createElement("button");
        locateBtn.type = "button";
        locateBtn.className = "mini ghost";
        setBtn(locateBtn, "crosshair", "定位", { size: "xs" });
        locateBtn.addEventListener("click", function () {
            try {
                var ok = false;
                if (typeof wps.locateReviewComment === "function") {
                    ok = Boolean(wps.locateReviewComment(comment, scienceBlocksForAnchor()));
                }
                setStatus(ok ? "已定位到意见对应位置。" : "已尽量定位（未精确匹配到锚定文本，已选中附近段落）。", ok ? "success" : "warning");
            } catch (error) {
                setStatus("定位失败：" + errorMessage(error), "error");
            }
        });
        actions.appendChild(locateBtn);
        actions.appendChild(makeSpan("spacer", ""));

        if (isIgnoredView) {
            var restoreBtn = document.createElement("button");
            restoreBtn.type = "button";
            restoreBtn.className = "mini";
            setBtn(restoreBtn, "undo-2", "恢复", { size: "xs" });
            restoreBtn.title = "恢复到待处理审校意见列表";
            restoreBtn.addEventListener("click", function () {
                restoreScienceComments([comment]);
            });
            actions.appendChild(restoreBtn);
        } else {
            var ignoreBtn = document.createElement("button");
            ignoreBtn.type = "button";
            ignoreBtn.className = "mini ghost";
            setBtn(ignoreBtn, "eye-off", "忽略", { size: "xs" });
            ignoreBtn.title = "忽略此条意见（如已写入 WPS 批注将一并删除，可在“已忽略”中恢复）";
            ignoreBtn.addEventListener("click", function () {
                ignoreScienceComment(comment);
            });
            actions.appendChild(ignoreBtn);

            var writeBtn = document.createElement("button");
            writeBtn.type = "button";
            writeBtn.className = "mini";
            setBtn(
                writeBtn,
                comment._commentAdded ? "check-circle" : "message-square-plus",
                comment._commentAdded ? "已写入" : "写入批注",
                { size: "xs" }
            );
            writeBtn.disabled = Boolean(comment._commentAdded);
            writeBtn.addEventListener("click", function () {
                try {
                    var result = wps.addReviewComments([comment], scienceBlocksForAnchor()) || {};
                    var added = countOf(result.added);
                    var failed = countOf(result.failed);
                    var fallbacks = countOf(result.fallbacks);
                    if (added > 0) {
                        comment._commentAdded = true;
                        setBtn(writeBtn, "check-circle", "已写入", { size: "xs" });
                        writeBtn.disabled = true;
                        markScienceCardWritten(head);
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
        }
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
        if ($("scienceDocType")) {
            $("scienceDocType").disabled = Boolean(flag);
        }
    }

    function startScience() {
        if (state.scienceBusy) {
            return;
        }
        if (!state.connected) {
            setStatus("请先在“设置”中连接本地服务。", "error");
            toast("请先连接本地服务", "error");
            openStudio("service");
            return;
        }
        var providerId = providerIdForCheck();
        if (!providerId) {
            setStatus("请先在“设置”中选择 AI 供应商。", "error");
            toast("请先选择 AI 供应商", "error");
            openStudio("providers");
            return;
        }
        var runDocType = state.scienceDocType || "academic_paper";
        state.science = createEmptyScienceState();
        state.science.docType = runDocType;
        state.scienceFinished = false;
        if ($("scienceResults")) {
            $("scienceResults").innerHTML = "";
        }
        scienceThinking.reset();
        renderScienceVerify();
        renderScienceCoverage();
        renderScienceFilterRow();
        if ($("scienceActionBar")) {
            $("scienceActionBar").classList.add("hidden");
        }
        showWarnings("scienceWarnings", []);
        renderScienceSummary();
        setScienceBusy(true);
        scienceProgress.start(5, 12, "正在准备文档…", 6000);
        setScienceStage("正在读取当前文档…", "active");

        nextPaint(function () {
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
                scienceProgress.hide();
                setScienceBusy(false);
                setScienceStage("未获取到可审校内容。", "error");
                setStatus("科学性审校需要已保存的 .docx（优先）或当前 WPS 文档中的文本块；请在 WPS 中打开文档后重试。", "error");
                toast("未获取到审校内容", "error");
                return;
            }
            state.science.blocks = state.blocks.slice();
            state.scienceBlocks = state.science.blocks;
            scienceProgress.advance(10, 18, "正在启动科学性审校…", 8000);
            setScienceStage("正在启动科学性审校…", "active");

            var scienceThinkingMode = ($("scienceThinkingMode") && $("scienceThinkingMode").value) || "default";
            var scienceOptions = {
                reasoning_effort: ($("scienceReasoningEffort") && $("scienceReasoningEffort").value) || "medium"
            };
            if (scienceThinkingMode === "enabled" || scienceThinkingMode === "disabled") {
                scienceOptions.thinking_mode = scienceThinkingMode;
            }
            var payload = {
                provider_id: providerId,
                options: scienceOptions
            };
            if (docxPath) {
                payload.docx_path = docxPath;
            }
            if (state.blocks.length) {
                payload.blocks = blocksPayload(state.blocks);
                payload.table_list = state.tables;
            }
            var endpoint = "/review/general/stream";
            payload.mode = "general";
            payload.doc_type = runDocType;
            payload.options.doc_type = runDocType;

            state.scienceAbort = new AbortController();
            var streamError = "";

            apiStream(endpoint, payload, {
                status: function (data) {
                    data = data || {};
                    var stage = String(data.stage || "");
                    var msg = data.message || stage || "";
                    if (stage === "stage1") {
                        scienceProgress.advance(16, 46, "阶段 1/3：模型审读全文", 30000);
                    } else if (stage === "verify") {
                        scienceProgress.advance(48, 60, "阶段 2/3：确定性统计复算与检索", 8000);
                    } else if (stage === "stage3") {
                        scienceProgress.advance(62, 95, "阶段 3/3：生成修改意见与批注", 32000);
                    }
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
                    if (data.source_sha256) {
                        state.science.sourceSha256 = data.source_sha256;
                    }
                    if (data.coverage) {
                        state.science.coverage = data.coverage;
                        renderScienceCoverage();
                    }
                    scienceProgress.advance(14, 44, "阶段 1/3：文本提取完成，正在审读全文", 30000);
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
                    scienceProgress.advance(54, 60, "统计学复算完成", 6000);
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
                    scienceProgress.advance(60, 66, "全文检索完成，准备汇总…", 6000);
                    setScienceStage("全文检索完成：" + results.length + " 条记录，正在汇总结论…", "active");
                },
                verify_consistency: function (data) {
                    data = data || {};
                    state.science.consistencyResults = Array.isArray(data.results) ? data.results : [];
                    if (data.coverage) {
                        state.science.coverage = data.coverage;
                    }
                    renderScienceVerify();
                    renderScienceCoverage();
                    scienceProgress.advance(60, 66, "正在核验文档结构一致性…", 9000);
                    setScienceStage("正在核验文档结构一致性…", "active");
                },
                result: function (data) {
                    data = data || {};
                    state.science.finished = true;
                    state.scienceFinished = true;
                    state.science.comments = (Array.isArray(data.comments) ? data.comments : []).map(function (comment, idx) {
                        var obj = comment || {};
                        obj._order = idx;
                        return obj;
                    });
                    state.science.ignoredComments = [];
                    state.science.markdown = data.markdown || "";
                    if (Array.isArray(data.stats_results)) {
                        state.science.statsResults = data.stats_results;
                    }
                    if (Array.isArray(data.search_results)) {
                        state.science.searchResults = data.search_results;
                    }
                    if (Array.isArray(data.consistency_results)) {
                        state.science.consistencyResults = data.consistency_results;
                    }
                    if (data.coverage !== undefined && data.coverage !== null) {
                        state.science.coverage = data.coverage;
                    }
                    if (data.limitations !== undefined && data.limitations !== null) {
                        state.science.limitations = Array.isArray(data.limitations)
                            ? data.limitations
                            : [data.limitations];
                    }
                    if (data.technical_gate !== undefined && data.technical_gate !== null) {
                        state.science.technicalGate = data.technical_gate;
                    }
                    if (data.summary !== undefined) {
                        state.science.summary = data.summary;
                    }
                    state.science.warnings = Array.isArray(data.warnings)
                        ? data.warnings
                        : (data.warnings ? [String(data.warnings)] : []);
                    state.science.sourceMode = data.source_mode || state.science.sourceMode;
                    if (data.source_sha256) {
                        state.science.sourceSha256 = data.source_sha256;
                    }
                    state.science.revisions = data.revisions;
                    if (data.reasoning !== undefined && data.reasoning !== null && data.reasoning !== "") {
                        var reasoningText = typeof data.reasoning === "string" ? data.reasoning : safeJson(data.reasoning);
                        state.science.reasoning = reasoningText;
                        if (!scienceThinking.hasContent()) {
                            scienceThinking.append(reasoningText);
                        }
                    }
                    scienceThinking.flush();
                    renderScienceVerify();
                    renderScienceCoverage();
                    renderScienceFilterRow();
                    renderScienceSummary();
                    renderScience();
                    showWarnings("scienceWarnings", state.science.warnings);
                    updateScienceActionBar();
                    scienceProgress.complete("审校完成：共 " + state.science.comments.length + " 条修改意见");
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
                    scienceProgress.fail("审校失败");
                    setScienceStage("审校失败：" + streamError, "error");
                    setStatus("科学性审校失败：" + streamError, "error");
                    showWarnings("scienceWarnings", [streamError]);
                    toast("科学性审校失败", "error");
                },
                onError: function (handlerError, name) {
                    try {
                        console.error("[zhproof] 审校流事件处理失败：" + name, handlerError);
                    } catch (error) {
                        // 忽略日志输出失败。
                    }
                }
            }, state.scienceAbort.signal).then(function () {
                if (!streamError && !state.scienceFinished) {
                    scienceProgress.stop("审校未完成");
                    setScienceStage("审校流已结束，但未收到最终结果；请查看服务日志。", "warning");
                }
            }).catch(function (error) {
                if (isAbortError(error)) {
                    scienceProgress.stop("已停止");
                    setScienceStage("已停止审校。", "warning");
                    setStatus("已停止科学性审校。", "warning");
                    toast("已停止科学性审校", "warning");
                } else {
                    scienceProgress.fail("审校失败");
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
        var sc = state.science || {};
        if (sc.blocks && sc.blocks.length) {
            return sc.blocks;
        }
        return state.scienceBlocks || state.blocks || [];
    }

    function writeAllScienceComments() {
        var comments = state.science.comments || [];
        if (!comments.length) {
            setStatus("没有可写入的修改意见，请先完成科学性审校。", "error");
            return;
        }
        var pending = comments.filter(function (comment) {
            return !comment._commentAdded;
        });
        if (!pending.length) {
            setStatus("当前审校意见均已写入批注。", "success");
            return;
        }
        try {
            var blocks = scienceBlocksForAnchor();
            var added = 0;
            var failed = 0;
            var fallbacks = 0;
            pending.forEach(function (comment) {
                var result = wps.addReviewComments([comment], blocks) || {};
                var oneAdded = countOf(result.added);
                added += oneAdded;
                failed += countOf(result.failed);
                fallbacks += countOf(result.fallbacks);
                if (oneAdded > 0) {
                    comment._commentAdded = true;
                }
            });
            if (added > 0) {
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
        apiRequest("/review/export-comments", {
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
        var sc = state.science || {};
        var text = (sc.ignoredComments && sc.ignoredComments.length > 0)
            ? buildScienceMarkdownFromComments(sc.comments || [])
            : (sc.markdown || buildScienceMarkdownFromComments(sc.comments || []));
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
        on("btnClearComments", "click", clearProofComments);
        on("btnUndo", "click", undoLastApply);
        on("btnSelectAll", "click", toggleSelectAll);
        on("btnApply", "click", applySelected);
        on("btnIgnoreSelected", "click", ignoreSelected);
        on("btnRestoreIgnored", "click", restoreSelectedIgnored);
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

        // 展开深度思考折叠面板时一次性刷新缓存内容。
        on("thinkingBox", "toggle", function () {
            if ($("thinkingBox") && $("thinkingBox").open) {
                proofThinking.flush();
            }
        });
        on("scienceThinkingBox", "toggle", function () {
            if ($("scienceThinkingBox") && $("scienceThinkingBox").open) {
                scienceThinking.flush();
            }
        });

        // 科学性审校
        on("btnScienceRefreshDoc", "click", function () {
            refreshDocumentInfo();
            toast("文档信息已刷新", "success");
        });
        on("scienceDocType", "change", function () {
            setScienceDocType($("scienceDocType").value);
        });
        on("btnScienceStart", "click", startScience);
        on("btnScienceStop", "click", stopScience);
        on("btnScienceWriteAll", "click", writeAllScienceComments);
        on("btnScienceExport", "click", exportScienceComments);
        on("btnScienceCopy", "click", copyScienceMarkdown);
        on("btnScienceRestoreAll", "click", function () {
            restoreScienceComments((state.science && state.science.ignoredComments || []).slice());
        });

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
        on("kbEnabled", "change", function () {
            setKbEnabled($("kbEnabled").checked, false);
        });
        on("btnKbClearSelect", "click", clearKbSelection);
        on("btnManageReviewRules", "click", function () { openStudio("review"); });
        on("btnKbCreate", "click", createKb);
        on("btnKbBrowseFile", "click", browseKbFiles);
        on("btnKbImportPath", "click", importKbPath);
        on("btnKbImportText", "click", importKbText);
        on("btnKbQuery", "click", queryKb);
        on("btnBrowseReviewRuleFile", "click", browseReviewRuleFile);
        on("btnBrowseReviewRuleDir", "click", browseReviewRuleDir);
        on("btnSaveReviewConfig", "click", saveReviewConfig);
        on("btnResetReviewRules", "click", resetCustomReviewRules);
        on("btnExportReviewTemplate", "click", exportReviewRulesTemplate);

        // 词库管理
        var dictTabs = document.querySelectorAll("#dictCategoryTabs .dict-tab");
        for (var dt = 0; dt < dictTabs.length; dt += 1) {
            (function (btn) {
                btn.addEventListener("click", function () {
                    switchDictKind(btn.getAttribute("data-dict-kind"));
                });
            })(dictTabs[dt]);
        }
        on("dictSearchInput", "input", function () {
            state.dictSearch = ($("dictSearchInput") && $("dictSearchInput").value) || "";
            renderDictionaries();
        });
        on("dictSelectAll", "change", function () {
            var checked = Boolean($("dictSelectAll") && $("dictSelectAll").checked);
            var visible = getVisibleDictEntries();
            state.dictSelected = {};
            if (checked) {
                for (var vi = 0; vi < visible.length; vi += 1) {
                    state.dictSelected[dictEntryKey(visible[vi])] = true;
                }
            }
            renderDictionaries();
        });
        on("btnDictAddToggle", "click", function () { openDictEditor(null); });
        on("btnDictSaveEntry", "click", saveDictEntry);
        on("btnDictCancelEdit", "click", closeDictEditor);
        on("btnDictBatchDelete", "click", function () {
            var visible = getVisibleDictEntries();
            var toDelete = [];
            for (var vi = 0; vi < visible.length; vi += 1) {
                if (state.dictSelected[dictEntryKey(visible[vi])]) {
                    toDelete.push({
                        text: visible[vi].text,
                        type: visible[vi].kind || visible[vi].type || state.dictKind,
                        match: visible[vi].match || "substring"
                    });
                }
            }
            deleteDictEntries(toDelete);
        });
        on("btnDictImportFile", "click", importDictFile);
        on("btnDictPasteToggle", "click", function () {
            var box = $("dictPasteBox");
            if (!box) {
                return;
            }
            closeDictEditor();
            box.classList.toggle("hidden");
            if (!box.classList.contains("hidden") && $("dictPasteInput")) {
                $("dictPasteInput").focus();
            }
        });
        on("btnDictPasteConfirm", "click", importDictPaste);
        on("btnDictPasteCancel", "click", function () {
            if ($("dictPasteBox")) {
                $("dictPasteBox").classList.add("hidden");
            }
        });
        on("btnDictExport", "click", exportDictFile);
        ["dictInputText", "dictInputReplacement", "dictInputTitle", "dictInputNote"].forEach(function (id) {
            on(id, "keydown", function (event) {
                if (event.key === "Enter") {
                    event.preventDefault();
                    saveDictEntry();
                }
            });
        });

        // 配置中心左侧导航 & 侧边栏快捷入口
        var studioNavItems = document.querySelectorAll("#studioNav .studio-nav-item");
        for (var sn = 0; sn < studioNavItems.length; sn += 1) {
            (function (btn) {
                btn.addEventListener("click", function () {
                    switchStudioSection(btn.getAttribute("data-studio-section"));
                });
            })(studioNavItems[sn]);
        }
        on("btnQuickSettings", "click", function () { openStudio("providers"); });
        on("btnManagePrompts", "click", function () { openStudio("prompts"); });
        on("btnManageKb", "click", function () { openStudio("kb"); });

        // 设置
        on("btnConnect", "click", function () {
            connectService().then(function () {
                if (IS_STUDIO) {
                    notifyConfigChanged("service");
                }
            }).catch(function () {});
        });
        on("btnNewProvider", "click", startNewProviderDraft);
        on("btnDeleteProvider", "click", deleteCurrentProvider);
        on("btnReloadProviders", "click", function () {
            loadProviders().then(function () {
                toast("供应商列表已刷新", "success");
            }).catch(function (error) {
                setStatus("刷新供应商失败：" + errorMessage(error), "error");
            });
        });
        on("providerSelect", "change", function () {
            var val = $("providerSelect").value;
            if (val === "__new__") {
                startNewProviderDraft();
                return;
            }
            var found = findSavedProvider(val);
            if (found) {
                selectSavedProvider(found);
            }
        });
        var modeTabs = document.querySelectorAll("#providerModeTabs .seg-tab");
        for (var mt = 0; mt < modeTabs.length; mt += 1) {
            (function (btn) {
                btn.addEventListener("click", function () {
                    switchProviderMode(btn.getAttribute("data-provider-mode"));
                });
            })(modeTabs[mt]);
        }
        on("providerPresetSelect", "change", function () {
            applyPresetSelection($("providerPresetSelect").value);
        });
        on("provPresetBaseUrl", "input", function () {
            if ($("provBaseUrl")) {
                $("provBaseUrl").value = $("provPresetBaseUrl").value;
            }
            if ($("provAdvBaseUrl")) {
                $("provAdvBaseUrl").value = $("provPresetBaseUrl").value;
            }
            syncProviderJsonFromForm();
        });
        on("provAdvBaseUrl", "input", function () {
            if ($("provBaseUrl")) {
                $("provBaseUrl").value = $("provAdvBaseUrl").value;
            }
            if ($("provPresetBaseUrl")) {
                $("provPresetBaseUrl").value = $("provAdvBaseUrl").value;
            }
            syncProviderJsonFromForm();
        });
        on("provBaseUrl", "input", function () {
            if ($("provAdvBaseUrl")) {
                $("provAdvBaseUrl").value = $("provBaseUrl").value;
            }
            if ($("provPresetBaseUrl")) {
                $("provPresetBaseUrl").value = $("provBaseUrl").value;
            }
            syncProviderJsonFromForm();
        });
        var quickIds = [
            "provId", "provType", "provDisplayName", "provChatPath", "provModelsPath",
            "provModel", "provApiKey", "provApiKeyEnv",
            "provAcpCommand", "provAcpArgs", "provAcpCwd",
            "provThinkingMode", "provReasoningEffort", "provThinkingDialect", "provTimeout", "provMaxTokens"
        ];
        quickIds.forEach(function (id) {
            on(id, "input", syncProviderJsonFromForm);
            on(id, "change", syncProviderJsonFromForm);
        });
        on("provType", "change", updateProviderModeUI);
        on("provModel", "input", renderProviderModels);
        on("providerJson", "input", syncProviderFormFromJson);
        on("btnToggleProvKey", "click", function () {
            togglePasswordInput("provApiKey", "btnToggleProvKey");
        });
        on("btnToggleEmbKey", "click", function () {
            togglePasswordInput("embApiKey", "btnToggleEmbKey");
        });
        on("btnFetchModels", "click", fetchAvailableModels);
        on("modelSearchInput", "input", renderModelPicker);
        on("btnModelSelectVisible", "click", function () {
            filteredFetchedModels().forEach(function (item) {
                if (item && item.id) {
                    state.fetchedSelection[item.id] = true;
                }
            });
            renderModelPicker();
        });
        on("btnModelClearSelect", "click", function () {
            state.fetchedSelection = {};
            renderModelPicker();
        });
        on("btnModelPickerClose", "click", function () {
            if ($("modelPickerDrawer")) {
                $("modelPickerDrawer").classList.add("hidden");
            }
        });
        on("btnImportModels", "click", importSelectedModels);
        on("btnAddModelToggle", "click", function () {
            var row = $("addModelRow");
            openAddModelRow(Boolean(row && row.classList.contains("hidden")));
        });
        on("btnAddModelConfirm", "click", addManualModel);
        on("btnAddModelCancel", "click", function () { openAddModelRow(false); });
        on("newModelInput", "keydown", function (ev) {
            if (ev.key === "Enter") {
                ev.preventDefault();
                addManualModel();
            } else if (ev.key === "Escape") {
                openAddModelRow(false);
            }
        });
        on("btnSaveProvider", "click", saveProvider);
        on("btnTestProvider", "click", testProvider);
        on("btnSaveEmbedding", "click", saveEmbedding);
        on("btnTestEmbedding", "click", testEmbedding);
    }

    // ------------------------------------------------------------------
    // 功能区（Ribbon）待办命令轮询
    // ------------------------------------------------------------------

    function pollPendingCommand() {
        if (IS_STUDIO) {
            return;
        }
        if (!state.scanning && !state.scienceBusy && !state.wpsBusy) {
            syncFromStudio();
        }
        if (document.hidden || state.scanning || state.scienceBusy || state.wpsBusy) {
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
        if (pending === "proof") {
            switchTab("proof");
            refreshDocumentInfo();
        } else if (pending === "science") {
            switchTab("science");
            refreshDocumentInfo();
        } else if ((pending === "selection" || pending === "full") && state.connected) {
            switchTab("proof");
            startScan(pending);
        }
    }

    function init() {
        if (typeof icons.hydrate === "function") {
            icons.hydrate(document);
        }
        loadSettings();
        bindEvents();
        if (IS_STUDIO) {
            switchStudioSection(resolveInitialStudioSection());
            updateProviderModeUI();
            renderProviderKeyHint();
            renderProviderModels();
            connectService().catch(function () {});
            return;
        }
        if ($("scienceDocType")) {
            $("scienceDocType").value = state.scienceDocType;
        }
        setScienceStage("就绪");
        var initial = (location.hash || "").replace(/^#/, "");
        switchTab(initial || "proof");
        connectService().catch(function () {});
        window.addEventListener("storage", function (ev) {
            if (ev && ev.key === SYNC_REV_KEY && !state.scanning && !state.scienceBusy && !state.wpsBusy) {
                syncFromStudio();
            }
        });
        setInterval(pollPendingCommand, 800);
        setInterval(function () {
            if (!document.hidden && !state.scanning && !state.scienceBusy && !state.wpsBusy) {
                refreshRevisionBadge();
            }
        }, 10000);
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }
})();
