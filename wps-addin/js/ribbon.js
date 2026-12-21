// 任务窗格/功能区共享的入口逻辑。
var ZHPROOF_TASKPANE_VERSION = "0.5.4-beta3";
var ZHPROOF_STUDIO_SECTIONS = ["dictionaries", "prompts", "kb", "providers", "embedding", "service", "review"];

function OnAddinLoad(ribbonUI) {
    if (typeof window.Application !== "object" || !window.Application) {
        return false;
    }
    if (typeof window.Application.ribbonUI !== "object") {
        window.Application.ribbonUI = ribbonUI;
    }
    if (typeof window.Application.Enum !== "object") {
        window.Application.Enum = WPS_Enum;
    }
    return true;
}

function showZhProofTaskPane() {
    var app = window.Application;
    if (!app) {
        alert("无法获取 WPS 应用对象。");
        return null;
    }
    var paneId = "";
    try {
        paneId = app.PluginStorage.getItem("zhproof_taskpane_id") || "";
        var loadedVersion = app.PluginStorage.getItem("zhproof_taskpane_version") || "";
        if (loadedVersion !== ZHPROOF_TASKPANE_VERSION) {
            // 加载项更新后不复用旧任务窗格，避免 WPS/CEF 继续使用缓存的旧 JS。
            paneId = "";
        }
    } catch (error) {
        paneId = "";
    }
    if (paneId) {
        try {
            var existing = app.GetTaskPane(paneId);
            if (existing) {
                existing.Visible = true;
                return existing;
            }
        } catch (error) {
            paneId = "";
        }
    }
    var paneUrl = GetUrlPath() + "/ui/taskpane.html?v=" +
        encodeURIComponent(ZHPROOF_TASKPANE_VERSION);
    var pane = app.CreateTaskPane(paneUrl);
    if (pane) {
        try {
            app.PluginStorage.setItem("zhproof_taskpane_id", pane.ID);
            app.PluginStorage.setItem("zhproof_taskpane_version", ZHPROOF_TASKPANE_VERSION);
        } catch (error) {
            // 记录失败不影响使用。
        }
        pane.Visible = true;
    }
    return pane;
}

function toggleZhProofTaskPane() {
    var app = window.Application;
    if (!app) {
        alert("无法获取 WPS 应用对象。");
        return null;
    }
    var paneId = "";
    try {
        paneId = app.PluginStorage.getItem("zhproof_taskpane_id") || "";
        var loadedVersion = app.PluginStorage.getItem("zhproof_taskpane_version") || "";
        if (loadedVersion !== ZHPROOF_TASKPANE_VERSION) {
            paneId = "";
        }
    } catch (error) {
        paneId = "";
    }
    if (paneId) {
        try {
            var existing = app.GetTaskPane(paneId);
            if (existing) {
                existing.Visible = !existing.Visible;
                return existing;
            }
        } catch (error) {
            // 未找到已有窗格时重新创建。
        }
    }
    return showZhProofTaskPane();
}

function showZhProofStudio(section) {
    var app = window.Application;
    if (!app) {
        alert("无法获取 WPS 应用对象。");
        return false;
    }
    var target = String(section || "providers").trim();
    if (ZHPROOF_STUDIO_SECTIONS.indexOf(target) === -1) {
        target = "providers";
    }
    try {
        if (app.PluginStorage) {
            app.PluginStorage.setItem("zhproof_studio_section", target);
        }
    } catch (error) {
        // 记录失败不影响打开弹窗。
    }
    var dpr = Number(window.devicePixelRatio || 1);
    if (!dpr || isNaN(dpr) || dpr < 1) {
        dpr = 1;
    }
    var availW = (window.screen && window.screen.availWidth) || 1280;
    var availH = (window.screen && window.screen.availHeight) || 800;
    var logicalW = Math.min(860, Math.max(700, Math.round(availW * 0.66)));
    var logicalH = Math.min(640, Math.max(520, Math.round(availH * 0.76)));
    var width = Math.round(logicalW * dpr);
    var height = Math.round(logicalH * dpr);
    var studioUrl = GetUrlPath() + "/ui/studio.html?v=" +
        encodeURIComponent(ZHPROOF_TASKPANE_VERSION) +
        "&section=" + encodeURIComponent(target) +
        "#" + encodeURIComponent(target);
    // 使用非模态对话框（false）：避免部分 WPS 版本模态白屏，且允许边看文档边配置。
    app.ShowDialog(studioUrl, "zhproof 配置中心", width, height, false);
    return true;
}

function OnAction(control) {
    var id = control && control.Id;
    if (id === "btnOpenPane") {
        toggleZhProofTaskPane();
        return true;
    }
    if (id === "btnOpenDictionaries") {
        return showZhProofStudio("dictionaries");
    }
    if (id === "btnOpenPromptsKb") {
        return showZhProofStudio("prompts");
    }
    if (id === "btnOpenSettings") {
        return showZhProofStudio("providers");
    }
    var pending = "";
    if (id === "btnProofread") {
        pending = "proof";
    } else if (id === "btnScienceReview") {
        pending = "science";
    }
    try {
        if (pending) {
            window.Application.PluginStorage.setItem("zhproof_pending", pending);
        }
    } catch (error) {
        pending = "";
    }
    showZhProofTaskPane();
    return true;
}

function GetImage(control) {
    var id = control && control.Id;
    switch (id) {
        case "btnOpenPane":
            return "images/open-pane.svg";
        case "btnProofread":
            return "images/proof-full.svg";
        case "btnScienceReview":
            return "images/science-review.svg";
        case "btnOpenDictionaries":
            return "images/dictionaries.svg";
        case "btnOpenPromptsKb":
            return "images/prompts-kb.svg";
        case "btnOpenSettings":
            return "images/settings.svg";
        default:
            return "images/open-pane.svg";
    }
}

function OnGetEnabled(control) {
    return true;
}

function OnGetVisible(control) {
    return true;
}
