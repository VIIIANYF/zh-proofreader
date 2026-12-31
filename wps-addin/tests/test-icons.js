"use strict";

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const icons = require("../js/icons.js");

const root = path.resolve(__dirname, "..");
const repoRoot = path.resolve(root, "..");

const html = fs.readFileSync(path.join(root, "ui", "taskpane.html"), "utf8");
const studioHtml = fs.readFileSync(path.join(root, "ui", "studio.html"), "utf8");
const taskpaneCss = fs.readFileSync(path.join(root, "ui", "taskpane.css"), "utf8");
const studioCss = fs.readFileSync(path.join(root, "ui", "studio.css"), "utf8");
const taskpaneJs = fs.readFileSync(path.join(root, "js", "taskpane.js"), "utf8");
const ribbonXml = fs.readFileSync(path.join(root, "ribbon.xml"), "utf8");
const ribbonJs = fs.readFileSync(path.join(root, "js", "ribbon.js"), "utf8");
const presetsPy = fs.readFileSync(path.join(repoRoot, "zhproof", "ai", "presets.py"), "utf8");

function checkSvgString(name, markup, requireExplicitSize) {
    assert.strictEqual(typeof markup, "string", name + " must be string");
    const openCount = (markup.match(/<svg\b/g) || []).length;
    const closeCount = (markup.match(/<\/svg>/g) || []).length;
    assert.strictEqual(openCount, 1, name + " must have exactly one <svg>");
    assert.strictEqual(closeCount, 1, name + " must have exactly one </svg>");
    assert.match(markup, /viewBox="[^"]+"/, name + " must declare viewBox");
    if (requireExplicitSize) {
        assert.match(markup, /\bwidth="\d+"/, name + " must declare explicit numeric width");
        assert.match(markup, /\bheight="\d+"/, name + " must declare explicit numeric height");
        assert.ok(!/var\(--/.test(markup), name + " must not use CSS variables");
        assert.ok(!/currentColor/.test(markup), name + " must not use currentColor");
    }
}

// 1) All built-in ICONS and VENDOR_ICONS are valid SVGs.
Object.keys(icons.ICONS).forEach((name) => {
    checkSvgString("ICONS." + name, icons.ICONS[name], false);
});
Object.keys(icons.VENDOR_ICONS).forEach((name) => {
    checkSvgString("VENDOR_ICONS." + name, icons.VENDOR_ICONS[name].svg, false);
});

// 2) Every data-icon in taskpane.html and studio.html exists in ICONS.
const htmlIconMatches = [
    ...html.matchAll(/data-icon="([^"]+)"/g),
    ...studioHtml.matchAll(/data-icon="([^"]+)"/g)
].map((m) => m[1]);
assert.ok(htmlIconMatches.length >= 25, "expected rich icon coverage across taskpane.html and studio.html");
htmlIconMatches.forEach((name) => {
    assert.ok(icons.hasIcon(name), "Missing icon in icons.js for HTML data-icon: " + name);
});

// 3) Every data-vendor-icon in taskpane.html and studio.html exists in VENDOR_ICONS.
const htmlVendorMatches = [
    ...html.matchAll(/data-vendor-icon="([^"]+)"/g),
    ...studioHtml.matchAll(/data-vendor-icon="([^"]+)"/g)
].map((m) => m[1]);
htmlVendorMatches.forEach((name) => {
    assert.ok(
        Object.prototype.hasOwnProperty.call(icons.VENDOR_ICONS, name),
        "Missing vendor icon in icons.js: " + name
    );
});

// 4) Every literal icon used in taskpane.js via icons.el / setBtn / renderIconText exists.
const jsIconPatterns = [
    /icons\.el\(\s*"([^"]+)"/g,
    /setBtn\([^,]+,\s*"([^"]+)"/g,
    /renderIconText\([^,]+,\s*"([^"]+)"/g
];
const jsIcons = new Set();
jsIconPatterns.forEach((re) => {
    for (const match of taskpaneJs.matchAll(re)) {
        if (match[1]) {
            jsIcons.add(match[1]);
        }
    }
});
jsIcons.forEach((name) => {
    assert.ok(icons.hasIcon(name), "Missing icon in icons.js for taskpane.js: " + name);
});

// 5) Every preset icon in zhproof/ai/presets.py exists in VENDOR_ICONS (+ fallback types).
const presetIcons = [...presetsPy.matchAll(/"icon":\s*"([^"]+)"/g)].map((m) => m[1]);
assert.ok(presetIcons.length >= 11, "expected >=11 preset icons in presets.py");
[...presetIcons, "custom", "acp_stdio", "mock"].forEach((key) => {
    assert.ok(
        Object.prototype.hasOwnProperty.call(icons.VENDOR_ICONS, key),
        "Missing VENDOR_ICONS entry for preset/type: " + key
    );
});

// 6) inferVendorKey resolves presets, hostnames, and types.
assert.strictEqual(icons.inferVendorKey({ type: "mock" }), "mock");
assert.strictEqual(icons.inferVendorKey({ type: "acp_stdio" }), "acp_stdio");
assert.strictEqual(icons.inferVendorKey({ preset_id: "dsh", type: "openai_compatible" }), "dsh");
assert.strictEqual(icons.inferVendorKey({ base_url: "https://api.deepseek.com/v1" }), "deepseek");
assert.strictEqual(icons.inferVendorKey({ base_url: "http://127.0.0.1:9999/v1" }), "custom");

// 7) WPS Ribbon XML + JS + standalone SVG assets + ShowDialog behavior.
const buttonIds = [...ribbonXml.matchAll(/<button[^>]*\bid="([^"]+)"/g)].map((m) => m[1]);
assert.strictEqual(buttonIds.length, 6, "expected 6 Ribbon buttons");
const sciIdx = buttonIds.indexOf("btnScienceReview");
const dictIdx = buttonIds.indexOf("btnOpenDictionaries");
assert.ok(sciIdx !== -1 && dictIdx === sciIdx + 1, "btnOpenDictionaries must sit right after btnScienceReview");
const ribbonButtons = [...ribbonXml.matchAll(/<button[^>]*>/g)].map((m) => m[0]);
ribbonButtons.forEach((tag) => {
    assert.match(tag, /getImage="GetImage"/, "Ribbon button missing getImage: " + tag);
});

const storageMap = new Map();
const dialogCalls = [];
const taskpaneCalls = [];
const fakePane = { ID: "pane-1", Visible: false };
const sandbox = {
    window: {
        devicePixelRatio: 1.5,
        screen: { availWidth: 1920, availHeight: 1080 },
        Application: {
            PluginStorage: {
                getItem: (k) => (storageMap.has(k) ? storageMap.get(k) : ""),
                setItem: (k, v) => storageMap.set(k, String(v))
            },
            ShowDialog: (url, title, w, h, isModal) => dialogCalls.push({ url, title, w, h, isModal }),
            CreateTaskPane: (url) => {
                taskpaneCalls.push(url);
                fakePane.Visible = false;
                return fakePane;
            },
            GetTaskPane: () => fakePane
        }
    },
    GetUrlPath: () => "file:///addin"
};
vm.runInNewContext(ribbonJs, sandbox);
assert.strictEqual(typeof sandbox.GetImage, "function", "ribbon.js must define GetImage");
buttonIds.forEach((id) => {
    const relPath = sandbox.GetImage({ Id: id });
    const absPath = path.join(root, relPath);
    assert.ok(fs.existsSync(absPath), "Missing Ribbon SVG asset: " + absPath);
    const svgContent = fs.readFileSync(absPath, "utf8");
    checkSvgString(relPath, svgContent, true);
});

sandbox.OnAction({ Id: "btnOpenDictionaries" });
sandbox.OnAction({ Id: "btnOpenPromptsKb" });
sandbox.OnAction({ Id: "btnOpenSettings" });
assert.strictEqual(dialogCalls.length, 3, "expected 3 ShowDialog calls from Ribbon studio buttons");
assert.strictEqual(dialogCalls[0].isModal, false, "studio dialog must be non-modal");
assert.match(dialogCalls[0].url, /\/ui\/studio\.html\?v=0\.5\.5-beta3&section=dictionaries#dictionaries/);
assert.strictEqual(dialogCalls[1].isModal, false, "studio dialog must be non-modal");
assert.match(dialogCalls[1].url, /\/ui\/studio\.html\?v=0\.5\.5-beta3&section=prompts#prompts/);
assert.strictEqual(dialogCalls[2].isModal, false, "studio dialog must be non-modal");
assert.match(dialogCalls[2].url, /\/ui\/studio\.html\?v=0\.5\.5-beta3&section=providers#providers/);
assert.ok(dialogCalls[0].w > 900 && dialogCalls[0].h > 700, "dialog size should scale with DPR");

sandbox.OnAction({ Id: "btnProofread" });
assert.strictEqual(storageMap.get("zhproof_pending"), "proof");
assert.strictEqual(taskpaneCalls.length, 1);
assert.strictEqual(fakePane.Visible, true);

sandbox.OnAction({ Id: "btnOpenPane" });
assert.strictEqual(fakePane.Visible, false, "btnOpenPane should toggle existing pane closed");
sandbox.OnAction({ Id: "btnOpenPane" });
assert.strictEqual(fakePane.Visible, true, "btnOpenPane should toggle existing pane open");

sandbox.OnAction({ Id: "btnScienceReview" });
assert.strictEqual(storageMap.get("zhproof_pending"), "science");
assert.strictEqual(fakePane.Visible, true);

// 8) Version sync & forbidden calls audit.
assert.strictEqual((html.match(/\?v=0\.5\.5-beta2/g) || []).length, 0, "stale ?v=0.5.5-beta2 link found in taskpane.html");
assert.strictEqual((html.match(/\?v=0\.5\.5-beta3/g) || []).length, 6, "expected 6 ?v=0.5.5-beta3 links in taskpane.html");
assert.strictEqual((studioHtml.match(/\?v=0\.5\.5-beta3/g) || []).length, 7, "expected 7 ?v=0.5.5-beta3 links in studio.html");
assert.ok(!html.includes("thinkingMeta"), "thinkingMeta word count pill must be removed");
assert.ok(!html.includes("scienceThinkingMeta"), "scienceThinkingMeta word count pill must be removed");
assert.ok(!taskpaneJs.includes("thinkingMeta"), "taskpane.js must not reference thinkingMeta");
assert.ok(!taskpaneJs.includes("scienceThinkingMeta"), "taskpane.js must not reference scienceThinkingMeta");
assert.strictEqual((taskpaneJs.match(/\balert\s*\(/g) || []).length, 0, "alert() forbidden in taskpane.js");
assert.strictEqual((taskpaneJs.match(/\bconfirm\s*\(/g) || []).length, 0, "confirm() forbidden in taskpane.js");
assert.ok(html.includes("v0.5.5-beta3"), "taskpane header version pill must show v0.5.5-beta3");
assert.ok(studioHtml.includes("v0.5.5-beta3"), "studio header version pill must show v0.5.5-beta3");

// 9) Decoupled UI anchors: slim 2-tab taskpane + unified studio dialog.
["tab-proof", "tab-science", "btnQuickSettings", "btnManagePrompts", "btnManageKb",
 "kbEnabled", "btnKbClearSelect", "scienceRuleMeta", "scienceCustomRulePill", "btnManageReviewRules",
 "scienceDocType", "scienceFilterRow", "scienceCoverageBox",
 "btnIgnoreSelected", "btnRestoreIgnored", "filterBtn-other", "filterBtn-ignored",
 "btnClearComments", "btnUndo", "btnScienceRestoreAll"].forEach((id) => {
    assert.ok(html.includes('id="' + id + '"'), "taskpane.html missing #" + id);
});
assert.ok(taskpaneJs.includes("ignoreScienceComment"), "taskpane.js must define ignoreScienceComment");
assert.ok(taskpaneJs.includes("restoreScienceComments"), "taskpane.js must define restoreScienceComments");
["btnAcceptRevisions", "btnRejectRevisions", "btnAddComments", "btnPreview", "btnClearPreview"].forEach((id) => {
    assert.ok(!html.includes('id="' + id + '"'), "taskpane.html must not contain removed #" + id);
});
assert.ok(!taskpaneJs.includes("acceptAllRevisions"), "taskpane.js must not call acceptAllRevisions");
assert.ok(!taskpaneJs.includes("rejectAllRevisions"), "taskpane.js must not call rejectAllRevisions");
assert.ok(!taskpaneJs.includes("highlightPreview"), "taskpane.js must not call highlightPreview");
assert.ok(!taskpaneJs.includes("clearHighlights"), "taskpane.js must not call clearHighlights");
// Regression guard: loadKbs must render KB checkboxes independently of #kbManagerList (moved to studio.html).
assert.match(taskpaneJs, /function renderAllKbViews\(/, "taskpane.js must define renderAllKbViews()");
const kbManagerMatch = taskpaneJs.match(/function renderKbManager\(\)\s*\{[\s\S]*?\n    \}/);
assert.ok(kbManagerMatch, "renderKbManager must exist");
assert.ok(!kbManagerMatch[0].includes("renderKbChecks("), "renderKbManager must not trap renderKbChecks behind #kbManagerList");
["tab-prompts", "tab-settings"].forEach((id) => {
    assert.ok(!html.includes('id="' + id + '"'), "taskpane.html must not contain moved #" + id);
});
["studioNav", "studio-dictionaries", "dictCategoryTabs", "dictList", "btnDictImportFile",
 "btnDictExport", "btnDictAddToggle", "studio-prompts", "studio-kb", "studio-providers",
 "studio-embedding", "studio-service", "studio-review", "presetEditorSelect", "kbManagerList",
 "btnKbBrowseFile", "providerSelect", "embBaseUrl", "serviceUrl", "customReviewRulesPath",
 "btnBrowseReviewRuleFile", "btnBrowseReviewRuleDir", "btnSaveReviewConfig",
 "btnResetReviewRules", "btnExportReviewTemplate"].forEach((id) => {
    assert.ok(studioHtml.includes('id="' + id + '"'), "studio.html missing #" + id);
});
assert.match(studioCss, /\.studio-nav-item\s*\{[^}]*justify-content:\s*flex-start/s, "studio nav items must left-align icons");

// 10) UI audit: no unexpected mode-specific UI or residual references.
// 片段拆分拼接，避免测试源码自身在版本审计的正则扫描中命中。
const join = (...parts) => parts.join("");
const forbiddenFragments = [
    join("science", "Mode", "Tabs"),
    join("data-", "science-", "mode"),
    join("nur", "sing", "SkillDir"),
    join("skill", "Status"),
    join("/review/", "nur", "sing"),
    join("skill", "Source"),
    join("skill_", "source"),
    join("skill_", "dir"),
    join("science", "Nur", "sing"),
    join("数据与", "科学性"),
    join("统计与", "方法"),
    "\u62a4\u7406",
    join("nur", "sing")
];
[
    ["ui/taskpane.html", html],
    ["ui/studio.html", studioHtml],
    ["ui/taskpane.css", taskpaneCss],
    ["ui/studio.css", studioCss],
    ["js/taskpane.js", taskpaneJs]
].forEach(([name, content]) => {
    const lowered = content.toLowerCase();
    forbiddenFragments.forEach((fragment) => {
        assert.ok(
            !lowered.includes(fragment.toLowerCase()),
            name + " must not contain residual reference: " + fragment
        );
    });
});

console.log("icons tests OK");
