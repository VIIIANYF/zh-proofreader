(function (root, factory) {
    var api = factory();
    if (typeof module === "object" && module.exports) {
        module.exports = api;
    }
    root.ZhProofIcons = api;
})(typeof window !== "undefined" ? window : globalThis, function () {
    "use strict";

    function lineIcon(body) {
        return '<svg viewBox="0 0 24 24" width="100%" height="100%" fill="none" ' +
            'stroke="currentColor" stroke-width="1.85" stroke-linecap="round" ' +
            'stroke-linejoin="round" aria-hidden="true" focusable="false">' +
            body + "</svg>";
    }

    function brandSvg(body) {
        return '<svg viewBox="0 0 24 24" width="100%" height="100%" fill="none" ' +
            'aria-hidden="true" focusable="false">' + body + "</svg>";
    }

    var ICONS = {
        // 品牌标志（白线在蓝底 brand-mark 上，或配合 currentColor）
        "brand-logo": brandSvg(
            '<path d="M5 4.5C5 3.67 5.67 3 6.5 3h8l4.5 4.5v12c0 .83-.67 1.5-1.5 1.5h-11C5.67 21 5 20.33 5 19.5v-15Z" ' +
            'stroke="currentColor" stroke-width="1.9" stroke-linejoin="round"/>' +
            '<path d="M14 3v4.5h5" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/>' +
            '<path d="M8.5 13.5l2.3 2.3 4.8-4.8" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/>'
        ),

        // 导航 Tab
        "file-check": lineIcon(
            '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>' +
            '<path d="M14 2v6h6"/>' +
            '<path d="M9 15l2 2 4-4"/>'
        ),
        "microscope": lineIcon(
            '<path d="M6 18h8"/>' +
            '<path d="M3 22h18"/>' +
            '<path d="M14 22a7 7 0 1 0 0-14h-1"/>' +
            '<path d="M9 14h2"/>' +
            '<path d="M9 12a2 2 0 0 1-2-2V6h6v4a2 2 0 0 1-2 2Z"/>' +
            '<path d="M12 6V3a1 1 0 0 0-1-1H9a1 1 0 0 0-1 1v3"/>'
        ),
        "book-open": lineIcon(
            '<path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z"/>' +
            '<path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z"/>'
        ),
        "settings": lineIcon(
            '<circle cx="12" cy="12" r="3"/>' +
            '<path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 ' +
            '1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83' +
            'l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 ' +
            '1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.01a1.65 1.65 0 0 0 1-1.51V3' +
            'a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51h.01a1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06' +
            'a1.65 1.65 0 0 0-.33 1.82v.01a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>'
        ),

        // 校对与操作图标
        "scan-text": lineIcon(
            '<path d="M3 7V5a2 2 0 0 1 2-2h2"/>' +
            '<path d="M17 3h2a2 2 0 0 1 2 2v2"/>' +
            '<path d="M21 17v2a2 2 0 0 1-2 2h-2"/>' +
            '<path d="M7 21H5a2 2 0 0 1-2-2v-2"/>' +
            '<path d="M7 8h8"/>' +
            '<path d="M7 12h10"/>' +
            '<path d="M7 16h6"/>'
        ),
        "text-select": lineIcon(
            '<path d="M5 3a2 2 0 0 0-2 2"/>' +
            '<path d="M19 3a2 2 0 0 1 2 2"/>' +
            '<path d="M21 19a2 2 0 0 1-2 2"/>' +
            '<path d="M5 21a2 2 0 0 1-2-2"/>' +
            '<path d="M9 3h1"/><path d="M14 3h1"/>' +
            '<path d="M9 21h1"/><path d="M14 21h1"/>' +
            '<path d="M3 9v1"/><path d="M3 14v1"/>' +
            '<path d="M21 9v1"/><path d="M21 14v1"/>' +
            '<path d="M7 9h10"/><path d="M7 13h7"/><path d="M7 17h4"/>'
        ),
        "square": lineIcon('<rect x="6" y="6" width="12" height="12" rx="2"/>'),
        "message-square-plus": lineIcon(
            '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>' +
            '<path d="M12 7v6"/><path d="M9 10h6"/>'
        ),
        "eraser": lineIcon(
            '<path d="M7 21h10"/>' +
            '<path d="M5.1 13.3L13.3 5.1a2 2 0 0 1 2.8 0l2.8 2.8a2 2 0 0 1 0 2.8L9.6 20H6.3l-1.2-1.2a2 2 0 0 1 0-2.8Z"/>' +
            '<path d="M10.5 8.5l5 5"/>'
        ),
        "highlighter": lineIcon(
            '<path d="M9 11l-6 6v3h9l3-3"/>' +
            '<path d="M22 12l-4.6 4.6a2 2 0 0 1-2.8 0l-5.2-5.2a2 2 0 0 1 0-2.8L14 4"/>'
        ),
        "eye": lineIcon(
            '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7z"/>' +
            '<circle cx="12" cy="12" r="3"/>'
        ),
        "eye-off": lineIcon(
            '<path d="M17.94 17.94A10.9 10.9 0 0 1 12 19c-6.5 0-10-7-10-7a18.4 18.4 0 0 1 5.06-5.94"/>' +
            '<path d="M9.9 4.24A9.1 9.1 0 0 1 12 4c6.5 0 10 7 10 7a18.5 18.5 0 0 1-2.16 3.19"/>' +
            '<path d="M14.12 14.12a3 3 0 1 1-4.24-4.24"/>' +
            '<path d="M2 2l20 20"/>'
        ),
        "undo-2": lineIcon(
            '<path d="M9 14L4 9l5-5"/>' +
            '<path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>'
        ),
        "check-square": lineIcon(
            '<rect x="3" y="3" width="18" height="18" rx="3"/>' +
            '<path d="M8.5 12.2l2.3 2.3 4.7-4.8"/>'
        ),
        "check-check": lineIcon(
            '<path d="M18 6L7 17l-5-5"/>' +
            '<path d="M22 10l-7.5 7.5L13 16"/>'
        ),
        "check-circle": lineIcon(
            '<circle cx="12" cy="12" r="9"/>' +
            '<path d="M8.5 12.2l2.3 2.3 4.7-4.8"/>'
        ),
        "x-circle": lineIcon(
            '<circle cx="12" cy="12" r="9"/>' +
            '<path d="M15 9l-6 6"/><path d="M9 9l6 6"/>'
        ),
        "crosshair": lineIcon(
            '<circle cx="12" cy="12" r="7"/>' +
            '<path d="M22 12h-4"/><path d="M6 12H2"/>' +
            '<path d="M12 6V2"/><path d="M12 22v-4"/>'
        ),
        "check": lineIcon('<path d="M20 6L9 17l-5-5"/>'),
        "x": lineIcon('<path d="M18 6L6 18"/><path d="M6 6l12 12"/>'),
        "play": lineIcon('<path d="M6 4l14 8-14 8V4z"/>'),
        "download": lineIcon(
            '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>' +
            '<path d="M7 10l5 5 5-5"/><path d="M12 15V3"/>'
        ),
        "copy": lineIcon(
            '<rect x="9" y="9" width="11" height="11" rx="2"/>' +
            '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'
        ),
        "plus": lineIcon('<path d="M12 5v14"/><path d="M5 12h14"/>'),
        "trash-2": lineIcon(
            '<path d="M3 6h18"/>' +
            '<path d="M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2"/>' +
            '<path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>' +
            '<path d="M10 11v6"/><path d="M14 11v6"/>'
        ),
        "save": lineIcon(
            '<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/>' +
            '<path d="M17 21v-8H7v8"/><path d="M7 3v5h8"/>'
        ),
        "refresh-cw": lineIcon(
            '<path d="M21 12a9 9 0 0 1-15.4 6.4L3 16"/>' +
            '<path d="M3 12A9 9 0 0 1 18.4 5.6L21 8"/>' +
            '<path d="M21 3v5h-5"/><path d="M3 21v-5h5"/>'
        ),
        "search": lineIcon(
            '<circle cx="11" cy="11" r="7"/>' +
            '<path d="M20 20l-3.5-3.5"/>'
        ),
        "upload": lineIcon(
            '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>' +
            '<path d="M17 8l-5-5-5 5"/><path d="M12 3v12"/>'
        ),
        "file-text": lineIcon(
            '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>' +
            '<path d="M14 2v6h6"/><path d="M8 13h8"/><path d="M8 17h6"/>'
        ),
        "file-plus": lineIcon(
            '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>' +
            '<path d="M14 2v6h6"/><path d="M12 18v-6"/><path d="M9 15h6"/>'
        ),
        "folder-plus": lineIcon(
            '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>' +
            '<path d="M12 11v6"/><path d="M9 14h6"/>'
        ),
        "folder-check": lineIcon(
            '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>' +
            '<path d="M9 14l2 2 4-4"/>'
        ),
        "database": lineIcon(
            '<ellipse cx="12" cy="5" rx="8" ry="3"/>' +
            '<path d="M4 5v14c0 1.66 3.58 3 8 3s8-1.34 8-3V5"/>' +
            '<path d="M4 12c0 1.66 3.58 3 8 3s8-1.34 8-3"/>'
        ),
        "server": lineIcon(
            '<rect x="3" y="3" width="18" height="7" rx="2"/>' +
            '<rect x="3" y="14" width="18" height="7" rx="2"/>' +
            '<path d="M7 6.5h.01"/><path d="M7 17.5h.01"/>'
        ),
        "cpu": lineIcon(
            '<rect x="6" y="6" width="12" height="12" rx="2"/>' +
            '<rect x="9.5" y="9.5" width="5" height="5" rx="0.8"/>' +
            '<path d="M9 2v4"/><path d="M15 2v4"/><path d="M9 18v4"/><path d="M15 18v4"/>' +
            '<path d="M2 9h4"/><path d="M2 15h4"/><path d="M18 9h4"/><path d="M18 15h4"/>'
        ),
        "layers": lineIcon(
            '<path d="M12 2L2 7l10 5 10-5-10-5z"/>' +
            '<path d="M2 17l10 5 10-5"/>' +
            '<path d="M2 12l10 5 10-5"/>'
        ),
        "sliders": lineIcon(
            '<path d="M4 21v-7"/><path d="M4 10V3"/>' +
            '<path d="M12 21v-9"/><path d="M12 8V3"/>' +
            '<path d="M20 21v-5"/><path d="M20 12V3"/>' +
            '<path d="M2 14h4"/><path d="M10 8h4"/><path d="M18 16h4"/>'
        ),
        "plug": lineIcon(
            '<path d="M12 22v-5"/>' +
            '<path d="M9 8V2"/><path d="M15 8V2"/>' +
            '<path d="M18 8v5a6 6 0 0 1-12 0V8z"/>'
        ),
        "cloud-download": lineIcon(
            '<path d="M20 16.5A4.5 4.5 0 0 0 18 8h-1.26A7 7 0 1 0 4 14.5"/>' +
            '<path d="M12 12v9"/><path d="M8.5 17.5L12 21l3.5-3.5"/>'
        ),
        "sparkles": lineIcon(
            '<path d="M12 3l1.7 5.3L19 10l-5.3 1.7L12 17l-1.7-5.3L5 10l5.3-1.7L12 3z"/>' +
            '<path d="M19 3v4"/><path d="M17 5h4"/>'
        ),
        "code-2": lineIcon(
            '<path d="M16 18l6-6-6-6"/>' +
            '<path d="M8 6l-6 6 6 6"/>'
        ),
        "git-compare": lineIcon(
            '<circle cx="18" cy="18" r="3"/>' +
            '<circle cx="6" cy="6" r="3"/>' +
            '<path d="M13 6h3a2 2 0 0 1 2 2v7"/>' +
            '<path d="M11 18H8a2 2 0 0 1-2-2V9"/>'
        ),
        "key-round": lineIcon(
            '<circle cx="8" cy="15" r="4"/>' +
            '<path d="M10.8 12.2L20 3"/>' +
            '<path d="M17 6l3 3"/><path d="M14.5 8.5l2 2"/>'
        ),
        "shield-check": lineIcon(
            '<path d="M12 2l8 4v6c0 5-3.4 9.2-8 10-4.6-.8-8-5-8-10V6l8-4z"/>' +
            '<path d="M9 12l2 2 4-4"/>'
        ),
        "bookmark": lineIcon(
            '<path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z"/>'
        ),
        "calculator": lineIcon(
            '<rect x="4" y="2" width="16" height="20" rx="2"/>' +
            '<path d="M8 6h8"/><path d="M8 10h.01"/><path d="M12 10h.01"/><path d="M16 10h.01"/>' +
            '<path d="M8 14h.01"/><path d="M12 14h.01"/><path d="M16 14h.01"/>' +
            '<path d="M8 18h.01"/><path d="M12 18h4"/>'
        ),

        // 状态与控件
        "loader-2": lineIcon('<path d="M21 12a9 9 0 1 1-6.22-8.56"/>'),
        "info": lineIcon(
            '<circle cx="12" cy="12" r="9"/>' +
            '<path d="M12 16v-4"/><path d="M12 8h.01"/>'
        ),
        "alert-triangle": lineIcon(
            '<path d="M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/>' +
            '<path d="M12 9v4"/><path d="M12 17h.01"/>'
        ),
        "alert-circle": lineIcon(
            '<circle cx="12" cy="12" r="9"/>' +
            '<path d="M12 8v4"/><path d="M12 16h.01"/>'
        ),
        "help-circle": lineIcon(
            '<circle cx="12" cy="12" r="9"/>' +
            '<path d="M9.1 9a3 3 0 0 1 5.8 1c0 2-3 3-3 3"/>' +
            '<path d="M12 17h.01"/>'
        ),
        "chevron-right": lineIcon('<path d="M9 18l6-6-6-6"/>'),
        "chevron-down": lineIcon('<path d="M6 9l6 6 6-6"/>')
    };

    var VENDOR_ICONS = {
        "deepseek": {
            color: "#2563EB",
            bg: "#EFF6FF",
            border: "#BFDBFE",
            label: "DeepSeek",
            svg: brandSvg(
                '<path d="M4.5 13.5c1.8-4.5 6.4-7 11-5.8 1.5.4 2.8 1.1 3.9 2.1l1.1-1.3-.4 3.4c-.2 3.3-2.9 6.1-6.5 6.6-4 .6-7.6-1.4-9.1-5Z" fill="currentColor" opacity="0.2"/>' +
                '<path d="M4.5 13.5c1.8-4.5 6.4-7 11-5.8 1.5.4 2.8 1.1 3.9 2.1l1.1-1.3-.4 3.4c-.2 3.3-2.9 6.1-6.5 6.6-4 .6-7.6-1.4-9.1-5Z" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/>' +
                '<circle cx="13.8" cy="11.6" r="1.2" fill="currentColor"/>' +
                '<path d="M6.8 12.6L4 10.6l.8 3.2-1.8 1.6 3.1-.1" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>'
            )
        },
        "dashscope": {
            color: "#6D28D9",
            bg: "#F5F3FF",
            border: "#DDD6FE",
            label: "通义千问",
            svg: brandSvg(
                '<path d="M12 3.5l7.4 4.25v8.5L12 20.5l-7.4-4.25v-8.5L12 3.5z" fill="currentColor" opacity="0.14" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/>' +
                '<circle cx="12" cy="12" r="3.2" stroke="currentColor" stroke-width="1.7"/>' +
                '<path d="M14.4 14.4l2.2 2.2" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>'
            )
        },
        "openai": {
            color: "#0F766E",
            bg: "#F0FDFA",
            border: "#99F6E4",
            label: "OpenAI",
            svg: brandSvg(
                '<path d="M12 3.2a4.3 4.3 0 0 1 3.8 2.3 4.3 4.3 0 0 1 3.7 4.3 4.3 4.3 0 0 1-1.9 3.6 4.3 4.3 0 0 1-3.8 5.8 4.3 4.3 0 0 1-3.8-2.3 4.3 4.3 0 0 1-3.7-4.3 4.3 4.3 0 0 1 1.9-3.6A4.3 4.3 0 0 1 12 3.2z" stroke="currentColor" stroke-width="1.6"/>' +
                '<circle cx="12" cy="12" r="2.4" fill="currentColor" opacity="0.25" stroke="currentColor" stroke-width="1.5"/>'
            )
        },
        "moonshot": {
            color: "#1E293B",
            bg: "#F1F5F9",
            border: "#CBD5E1",
            label: "Kimi",
            svg: brandSvg(
                '<path d="M16.5 4.8A7.8 7.8 0 1 0 19.2 16a6.4 6.4 0 1 1-2.7-11.2z" fill="currentColor" opacity="0.22" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/>' +
                '<path d="M16.5 6.8l.6 1.5 1.5.6-1.5.6-.6 1.5-.6-1.5-1.5-.6 1.5-.6.6-1.5z" fill="currentColor"/>'
            )
        },
        "zhipu": {
            color: "#1D4ED8",
            bg: "#EFF6FF",
            border: "#BFDBFE",
            label: "智谱 GLM",
            svg: brandSvg(
                '<rect x="4" y="4" width="16" height="16" rx="4" fill="currentColor" opacity="0.14" stroke="currentColor" stroke-width="1.6"/>' +
                '<path d="M8 8.5h8l-8 7h8" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'
            )
        },
        "volcengine": {
            color: "#0284C7",
            bg: "#F0F9FF",
            border: "#BAE6FD",
            label: "火山方舟",
            svg: brandSvg(
                '<path d="M4.5 17.5L10.5 6.5l3 5.2L16.5 8l3 9.5H4.5z" fill="currentColor" opacity="0.2" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/>' +
                '<path d="M9.5 17.5l2.5-4.3 2.5 4.3" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/>'
            )
        },
        "siliconflow": {
            color: "#7C3AED",
            bg: "#F5F3FF",
            border: "#DDD6FE",
            label: "硅基流动",
            svg: brandSvg(
                '<path d="M4.5 9.5C7 6.5 10.5 6.5 12 9.5s5 3 7.5 0" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/>' +
                '<path d="M4.5 14.5C7 11.5 10.5 11.5 12 14.5s5 3 7.5 0" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/>'
            )
        },
        "openrouter": {
            color: "#4338CA",
            bg: "#EEF2FF",
            border: "#C7D2FE",
            label: "OpenRouter",
            svg: brandSvg(
                '<circle cx="6" cy="12" r="2" fill="currentColor"/>' +
                '<circle cx="18" cy="7" r="2" fill="currentColor"/>' +
                '<circle cx="18" cy="17" r="2" fill="currentColor"/>' +
                '<path d="M8 12h3.5l4.5-4.5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>' +
                '<path d="M11.5 12l4.5 4.5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>'
            )
        },
        "gemini": {
            color: "#2563EB",
            bg: "#EFF6FF",
            border: "#BFDBFE",
            label: "Gemini",
            svg: brandSvg(
                '<path d="M12 3.5c.8 4.6 3.9 7.7 8.5 8.5-4.6.8-7.7 3.9-8.5 8.5-.8-4.6-3.9-7.7-8.5-8.5 4.6-.8 7.7-3.9 8.5-8.5z" fill="currentColor" opacity="0.22" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/>'
            )
        },
        "dsh": {
            color: "#059669",
            bg: "#ECFDF5",
            border: "#A7F3D0",
            label: "DSH 网关",
            svg: brandSvg(
                '<rect x="3.5" y="4.5" width="17" height="15" rx="3" fill="currentColor" opacity="0.14" stroke="currentColor" stroke-width="1.6"/>' +
                '<path d="M7.5 10l3 2.5-3 2.5" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/>' +
                '<path d="M12.5 15h4" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/>'
            )
        },
        "ollama": {
            color: "#334155",
            bg: "#F8FAFC",
            border: "#CBD5E1",
            label: "Ollama",
            svg: brandSvg(
                '<path d="M8.5 8V5.5a1.5 1.5 0 0 1 3 0V7h1V5.5a1.5 1.5 0 0 1 3 0V8c1.6.9 2.5 2.7 2.5 5 0 3.7-2.4 6.5-6 6.5S6 16.7 6 13c0-2.3.9-4.1 2.5-5z" fill="currentColor" opacity="0.14" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/>' +
                '<circle cx="9.8" cy="12" r="1" fill="currentColor"/>' +
                '<circle cx="14.2" cy="12" r="1" fill="currentColor"/>' +
                '<path d="M10.5 15c.9.7 2.1.7 3 0" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>'
            )
        },
        "custom": {
            color: "#475569",
            bg: "#F1F5F9",
            border: "#CBD5E1",
            label: "自定义 API",
            svg: lineIcon(
                '<path d="M16 18l6-6-6-6"/>' +
                '<path d="M8 6l-6 6 6 6"/>'
            )
        },
        "acp_stdio": {
            color: "#B45309",
            bg: "#FFFBEB",
            border: "#FDE68A",
            label: "ACP 代理",
            svg: lineIcon(
                '<rect x="3" y="4" width="18" height="16" rx="2"/>' +
                '<path d="M7 9l3 3-3 3"/><path d="M12 15h5"/>'
            )
        },
        "mock": {
            color: "#0369A1",
            bg: "#F0F9FF",
            border: "#BAE6FD",
            label: "本地演示",
            svg: lineIcon(
                '<path d="M12 2l8 4v6c0 5-3.4 9.2-8 10-4.6-.8-8-5-8-10V6l8-4z"/>' +
                '<path d="M9 12l2 2 4-4"/>'
            )
        }
    };

    var HOST_MATCHERS = [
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

    function hasIcon(name) {
        return Boolean(name && Object.prototype.hasOwnProperty.call(ICONS, name));
    }

    function svg(name) {
        if (!hasIcon(name)) {
            return ICONS.info;
        }
        return ICONS[name];
    }

    function el(name, size, extraClass) {
        var span = document.createElement("span");
        var sz = size || "sm";
        span.className = "zp-icon zp-icon-" + sz + (extraClass ? " " + extraClass : "");
        span.setAttribute("aria-hidden", "true");
        span.innerHTML = svg(name);
        return span;
    }

    function vendorMeta(vendorKey) {
        var key = String(vendorKey || "").trim().toLowerCase();
        if (Object.prototype.hasOwnProperty.call(VENDOR_ICONS, key)) {
            return VENDOR_ICONS[key];
        }
        return VENDOR_ICONS.custom;
    }

    function vendorEl(vendorKey, size, extraClass) {
        var meta = vendorMeta(vendorKey);
        var span = document.createElement("span");
        var sz = size || "md";
        span.className = "vendor-badge vendor-badge-" + sz + (extraClass ? " " + extraClass : "");
        span.style.color = meta.color;
        span.style.backgroundColor = meta.bg;
        span.style.borderColor = meta.border;
        span.setAttribute("aria-hidden", "true");
        span.innerHTML = meta.svg;
        return span;
    }

    function inferVendorKey(provider) {
        if (!provider || typeof provider !== "object") {
            return "custom";
        }
        var type = String(provider.type || "").trim().toLowerCase();
        if (type === "mock") {
            return "mock";
        }
        if (type === "acp_stdio") {
            return "acp_stdio";
        }
        var explicit = String(provider.preset_id || provider.icon || "").trim().toLowerCase();
        if (explicit && Object.prototype.hasOwnProperty.call(VENDOR_ICONS, explicit)) {
            return explicit;
        }
        var id = String(provider.id || "").trim().toLowerCase();
        if (id && Object.prototype.hasOwnProperty.call(VENDOR_ICONS, id)) {
            return id;
        }
        var baseUrl = String(provider.base_url || "").trim().toLowerCase();
        if (baseUrl) {
            for (var i = 0; i < HOST_MATCHERS.length; i += 1) {
                if (baseUrl.indexOf(HOST_MATCHERS[i][0]) !== -1) {
                    return HOST_MATCHERS[i][1];
                }
            }
        }
        return "custom";
    }

    function hydrate(root) {
        var container = root || (typeof document !== "undefined" ? document : null);
        if (!container || typeof container.querySelectorAll !== "function") {
            return;
        }
        var iconNodes = container.querySelectorAll("[data-icon]");
        for (var i = 0; i < iconNodes.length; i += 1) {
            var node = iconNodes[i];
            var iconName = node.getAttribute("data-icon");
            var size = node.getAttribute("data-icon-size") || "sm";
            node.classList.add("zp-icon", "zp-icon-" + size);
            node.setAttribute("aria-hidden", "true");
            node.innerHTML = svg(iconName);
        }
        var vendorNodes = container.querySelectorAll("[data-vendor-icon]");
        for (var j = 0; j < vendorNodes.length; j += 1) {
            var vNode = vendorNodes[j];
            var vKey = vNode.getAttribute("data-vendor-icon");
            var vSize = vNode.getAttribute("data-icon-size") || "md";
            var meta = vendorMeta(vKey);
            vNode.classList.add("vendor-badge", "vendor-badge-" + vSize);
            vNode.style.color = meta.color;
            vNode.style.backgroundColor = meta.bg;
            vNode.style.borderColor = meta.border;
            vNode.setAttribute("aria-hidden", "true");
            vNode.innerHTML = meta.svg;
        }
    }

    function setButton(btn, iconName, label, opts) {
        if (!btn) {
            return;
        }
        opts = opts || {};
        btn.innerHTML = "";
        if (iconName) {
            var iconClass = opts.spin ? "zp-spin" : "";
            btn.appendChild(el(iconName, opts.size || "sm", iconClass));
        }
        if (label !== undefined && label !== null && label !== "") {
            var textSpan = document.createElement("span");
            textSpan.className = "btn-label";
            textSpan.textContent = String(label);
            btn.appendChild(textSpan);
        }
    }

    return {
        ICONS: ICONS,
        VENDOR_ICONS: VENDOR_ICONS,
        hasIcon: hasIcon,
        svg: svg,
        el: el,
        vendorMeta: vendorMeta,
        vendorEl: vendorEl,
        inferVendorKey: inferVendorKey,
        hydrate: hydrate,
        setButton: setButton
    };
});
