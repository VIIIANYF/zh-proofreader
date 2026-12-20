// 任务窗格/功能区共享的入口逻辑。
var ZHPROOF_TASKPANE_VERSION = "0.5.3";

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

function OnAction(control) {
    var id = control && control.Id;
    var pending = "";
    if (id === "btnProofSelection") {
        pending = "selection";
    } else if (id === "btnProofFull") {
        pending = "full";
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
        case "btnProofSelection":
            return "images/proof-selection.svg";
        case "btnProofFull":
            return "images/proof-full.svg";
        default:
            return "images/open-pane.svg";
    }
}

function OnGetEnabled() {
    return true;
}

function OnGetVisible() {
    return true;
}
