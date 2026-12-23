(function (root) {
    "use strict";

    var core = root.ZhProofCore || (typeof require === "function" ? require("./core.js") : null);

    function getApplication() {
        var app = null;
        if (typeof window !== "undefined") {
            app = window.Application;
            if (!app && window.wps && window.wps.Application) {
                app = window.wps.Application;
            }
        }
        if (!app) {
            throw new Error("无法获取 WPS 应用对象。请确认当前在 WPS 文字加载项中运行。");
        }
        return app;
    }

    function getActiveDocument() {
        var app = getApplication();
        var doc = app.ActiveDocument;
        if (!doc) {
            throw new Error("当前没有打开的 WPS 文字文档。");
        }
        return doc;
    }

    function toNumber(value) {
        var number = Number(value);
        return isNaN(number) ? 0 : number;
    }

    function stripTrailingMarks(text) {
        return String(text == null ? "" : text).replace(/[\r\n\u0007]+$/g, "");
    }

    function rangesOverlap(leftStart, leftEnd, rightStart, rightEnd) {
        return leftStart < rightEnd && rightStart < leftEnd;
    }

    function collectHeaderFooterRanges(doc) {
        var ranges = [];
        function addRange(range) {
            if (!range) {
                return;
            }
            var start = toNumber(range.Start);
            var end = toNumber(range.End);
            if (end > start) {
                ranges.push({ start: start, end: end });
            }
        }
        try {
            var sections = doc.Sections;
            var sectionCount = toNumber(sections.Count);
            for (var s = 1; s <= sectionCount; s += 1) {
                var section = sections.Item(s);
                ["Headers", "Footers"].forEach(function (name) {
                    try {
                        var collection = section[name];
                        var count = toNumber(collection.Count);
                        for (var i = 1; i <= count; i += 1) {
                            addRange(collection.Item(i).Range);
                        }
                    } catch (error) {
                        // 某些 WPS 版本/节没有该 story，忽略。
                    }
                });
            }
        } catch (error) {
            // 不支持 Sections/Headers 时，依赖 doc.Paragraphs 的正文范围。
        }
        return ranges;
    }

    function withScreenUpdatingPaused(app, fn) {
        var changed = false;
        var previous = true;
        if (app) {
            try {
                if (app.ScreenUpdating !== undefined) {
                    previous = app.ScreenUpdating;
                    if (previous !== false) {
                        app.ScreenUpdating = false;
                        changed = true;
                    }
                }
            } catch (error) {
                changed = false;
            }
        }
        try {
            return fn();
        } finally {
            if (changed && app) {
                try {
                    app.ScreenUpdating = previous;
                } catch (error) {
                    // 宿主不支持恢复 ScreenUpdating 时忽略。
                }
                try {
                    if (typeof app.ScreenRefresh === "function") {
                        app.ScreenRefresh();
                    }
                } catch (error) {
                    // 忽略刷新异常。
                }
            }
        }
    }

    function ensureTrackRevisions(doc) {
        try {
            if (!doc.TrackRevisions) {
                doc.TrackRevisions = true;
            }
        } catch (error) {
            throw new Error("无法开启修订模式，请确认文档未被保护。");
        }
    }

    function collectDocumentObjects(doc) {
        var cache = {
            spans: [],
            hasInlineShapes: null,
            hasShapes: null,
            hasHyperlinks: null,
            hasFields: null,
            hasRevisions: true
        };
        if (!doc) {
            return cache;
        }
        function scanDocCollection(propName, flagName, label, includeSpans) {
            try {
                var collection = doc[propName];
                if (!collection) {
                    return;
                }
                var count = toNumber(collection.Count);
                cache[flagName] = count > 0;
                if (!includeSpans || count <= 0) {
                    return;
                }
                for (var i = 1; i <= count; i += 1) {
                    try {
                        var item = collection.Item(i);
                        var objectRange = item && item.Range;
                        if (!objectRange) {
                            continue;
                        }
                        var start = toNumber(objectRange.Start);
                        var end = toNumber(objectRange.End);
                        if (end > start) {
                            cache.spans.push({ start: start, end: end, label: label });
                        }
                    } catch (error) {
                        // 单个对象读取失败不影响其余对象。
                    }
                }
            } catch (error) {
                cache[flagName] = null;
            }
        }
        scanDocCollection("InlineShapes", "hasInlineShapes", "图片", true);
        scanDocCollection("Shapes", "hasShapes", "图形", true);
        scanDocCollection("Hyperlinks", "hasHyperlinks", "链接", true);
        scanDocCollection("Fields", "hasFields", "域", false);
        try {
            if (doc.Revisions) {
                cache.hasRevisions = toNumber(doc.Revisions.Count) > 0;
            }
        } catch (error) {
            cache.hasRevisions = true;
        }
        return cache;
    }

    function collectObjects(range, baseStart, textLength, doc, docObjCache) {
        var spans = [];
        function addSpan(objectRange, label) {
            if (!objectRange) {
                return;
            }
            var start = toNumber(objectRange.Start) - baseStart;
            var end = toNumber(objectRange.End) - baseStart;
            if (end <= start || start < 0 || start > textLength) {
                return;
            }
            spans.push({
                start: start,
                end: Math.min(end, textLength),
                label: label
            });
        }
        function addCollection(collection, label) {
            try {
                if (!collection) {
                    return;
                }
                var count = toNumber(collection.Count);
                for (var i = 1; i <= count; i += 1) {
                    var item = collection.Item(i);
                    addSpan(item && item.Range, label);
                }
            } catch (error) {
                // 该 Range 不支持此类对象集合时忽略。
            }
        }
        function addRangeProperty(name, label) {
            try {
                addCollection(range[name], label);
            } catch (error) {
                // 某些 WPS 版本 Range 上没有该集合。
            }
        }
        function addDocumentProperty(name, label) {
            if (!doc) {
                return;
            }
            try {
                addCollection(doc[name], label);
            } catch (error) {
                // 某些 WPS 版本 Document 上没有该集合。
            }
        }
        if (docObjCache) {
            if (docObjCache.hasInlineShapes !== false) {
                addRangeProperty("InlineShapes", "图片");
            }
            if (docObjCache.hasShapes !== false) {
                addRangeProperty("ShapeRange", "图形");
            }
            if (docObjCache.hasHyperlinks !== false) {
                addRangeProperty("Hyperlinks", "链接");
            }
            if (docObjCache.hasFields !== false) {
                addRangeProperty("Fields", "域");
            }
            if (docObjCache.spans && docObjCache.spans.length) {
                for (var ds = 0; ds < docObjCache.spans.length; ds += 1) {
                    var docSpan = docObjCache.spans[ds];
                    var relStart = docSpan.start - baseStart;
                    var relEnd = docSpan.end - baseStart;
                    if (relEnd <= relStart || relStart < 0 || relStart > textLength) {
                        continue;
                    }
                    spans.push({
                        start: relStart,
                        end: Math.min(relEnd, textLength),
                        label: docSpan.label
                    });
                }
            }
        } else {
            addRangeProperty("InlineShapes", "图片");
            addRangeProperty("ShapeRange", "图形");
            addRangeProperty("Hyperlinks", "链接");
            addRangeProperty("Fields", "域");
            addDocumentProperty("InlineShapes", "图片");
            addDocumentProperty("Shapes", "图形");
            addDocumentProperty("Hyperlinks", "链接");
        }
        spans.sort(function (left, right) {
            return (left.start - right.start) || (right.end - left.end);
        });
        var deduped = [];
        spans.forEach(function (span) {
            var last = deduped[deduped.length - 1];
            if (last && last.start === span.start && last.end === span.end) {
                return;
            }
            deduped.push(span);
        });
        return deduped;
    }

    function mergeRevisionSpans(spans) {
        var sorted = spans.slice().sort(function (left, right) {
            return left.start - right.start;
        });
        var merged = [];
        sorted.forEach(function (span) {
            var last = merged[merged.length - 1];
            if (last && span.start <= last.end) {
                last.end = Math.max(last.end, span.end);
            } else {
                merged.push({ start: span.start, end: span.end });
            }
        });
        return merged;
    }

    // 读取 range.Revisions，判断 WPS 是否真的把“已删除但尚未接受”的文本放进了
    // range.Text：只有 revText 非空且与 rawText 同位置内容完全一致时才算“包含”。
    // 若 WPS 返回的本来就是接受修订后的逻辑文本（真实 COM 探测结果），则不动 rawText。
    function collectDeletedRevisions(range, baseStart, rawText) {
        var info = { has_revisions: false, spans: [] };
        try {
            var revisions = range.Revisions;
            if (!revisions) {
                return info;
            }
            var count = toNumber(revisions.Count);
            info.has_revisions = count > 0;
            for (var i = 1; i <= count; i += 1) {
                try {
                    var revision = revisions.Item(i);
                    if (!revision || toNumber(revision.Type) !== 2) {
                        continue;
                    }
                    var revRange = revision.Range;
                    if (!revRange) {
                        continue;
                    }
                    var relStart = toNumber(revRange.Start) - baseStart;
                    var relEnd = toNumber(revRange.End) - baseStart;
                    if (relStart < 0 || relEnd > rawText.length || relEnd <= relStart) {
                        continue;
                    }
                    var revText = stripTrailingMarks(revRange.Text);
                    if (!revText) {
                        continue;
                    }
                    if (rawText.slice(relStart, relEnd) !== revText) {
                        continue;
                    }
                    info.spans.push({ start: relStart, end: relEnd });
                } catch (error) {
                    // 单条修订读取失败时忽略该条。
                }
            }
            info.spans = mergeRevisionSpans(info.spans);
        } catch (error) {
            // 不支持 Revisions 的宿主按无修订处理。
        }
        return info;
    }

    function extractTextAndObjects(range, doc, docObjCache) {
        var baseStart = toNumber(range.Start);
        var rawText = stripTrailingMarks(range.Text);
        var revisionInfo = (!docObjCache || docObjCache.hasRevisions !== false)
            ? collectDeletedRevisions(range, baseStart, rawText)
            : { has_revisions: false, spans: [] };
        var deleteSpans = revisionInfo.spans;
        var hasRevisions = revisionInfo.has_revisions;
        var spans = collectObjects(range, baseStart, rawText.length, doc, docObjCache);

        // 没有真的需要剔除的删除修订：保持原有逻辑，rawText 原样作为逻辑文本。
        if (!deleteSpans.length) {
            if (!spans.length) {
                return {
                    text: rawText,
                    original_length: rawText.length,
                    has_objects: false,
                    object_labels: [],
                    has_revisions: hasRevisions,
                    u16_map: null,
                    raw_text: null
                };
            }
            var labelsOnly = [];
            var countersOnly = {};
            var piecesOnly = [];
            var positionOnly = 0;
            spans.forEach(function (span) {
                if (span.start < positionOnly) {
                    return;
                }
                piecesOnly.push(rawText.slice(positionOnly, span.start));
                countersOnly[span.label] = (countersOnly[span.label] || 0) + 1;
                var placeholderOnly = "⟦" + span.label + countersOnly[span.label] + "⟧";
                piecesOnly.push(placeholderOnly);
                labelsOnly.push(span.label);
                positionOnly = span.end;
            });
            piecesOnly.push(rawText.slice(positionOnly));
            return {
                text: piecesOnly.join(""),
                original_length: rawText.length,
                has_objects: true,
                object_labels: labelsOnly,
                has_revisions: hasRevisions,
                u16_map: null,
                raw_text: null
            };
        }

        // WPS 把删除修订也放进了 Range.Text：剔除这些区间，并记录
        // “干净文本码点偏移 → 原始 UTF-16 偏移”的映射，写回时仍能精确落到实时 Range。
        var rawChars = Array.from(rawText);
        var keptChars = [];
        var keptRawOffsets = [];
        var rawOffset = 0;
        for (var i = 0; i < rawChars.length; i += 1) {
            var isDeleted = false;
            for (var d = 0; d < deleteSpans.length; d += 1) {
                if (rawOffset >= deleteSpans[d].start && rawOffset < deleteSpans[d].end) {
                    isDeleted = true;
                    break;
                }
            }
            if (!isDeleted) {
                keptChars.push(rawChars[i]);
                keptRawOffsets.push(rawOffset);
            }
            rawOffset += rawChars[i].length;
        }

        function strippedIndexAtRaw(rawPos) {
            var count = 0;
            for (var k = 0; k < keptRawOffsets.length; k += 1) {
                if (keptRawOffsets[k] < rawPos) {
                    count += 1;
                } else {
                    break;
                }
            }
            return count;
        }

        var labels = [];
        var counters = {};
        var finalChars = [];
        var finalMap = [];
        var position = 0;
        spans.forEach(function (span) {
            var spanStart = strippedIndexAtRaw(span.start);
            var spanEnd = strippedIndexAtRaw(span.end);
            if (spanEnd <= spanStart || spanStart < position) {
                return;
            }
            for (var k = position; k < spanStart; k += 1) {
                finalChars.push(keptChars[k]);
                finalMap.push(keptRawOffsets[k]);
            }
            counters[span.label] = (counters[span.label] || 0) + 1;
            var placeholder = "⟦" + span.label + counters[span.label] + "⟧";
            var placeholderChars = Array.from(placeholder);
            for (var p = 0; p < placeholderChars.length; p += 1) {
                finalChars.push(placeholderChars[p]);
                finalMap.push(span.start);
            }
            labels.push(span.label);
            position = spanEnd;
        });
        for (var rest = position; rest < keptChars.length; rest += 1) {
            finalChars.push(keptChars[rest]);
            finalMap.push(keptRawOffsets[rest]);
        }
        finalMap.push(rawText.length);
        return {
            text: finalChars.join(""),
            original_length: rawText.length,
            has_objects: labels.length > 0,
            object_labels: labels,
            has_revisions: true,
            u16_map: finalMap,
            raw_text: rawText
        };
    }

    function collectBlocks(scope) {
        var app = getApplication();
        var doc = getActiveDocument();
        var startFilter = 0;
        var endFilter = Infinity;

        if (scope === "selection") {
            var selection = app.Selection;
            if (!selection) {
                throw new Error("未获取到当前选区。");
            }
            var selected = selection.Range;
            startFilter = toNumber(selected.Start);
            endFilter = toNumber(selected.End);
            if (startFilter === endFilter) {
                throw new Error("请先在文档中选中要校对的文字（按段落/单元格扩展）。");
            }
        }

        var contentStart = 0;
        var contentEnd = Infinity;
        try {
            var content = doc.Content;
            contentStart = toNumber(content.Start);
            contentEnd = toNumber(content.End);
        } catch (error) {
            // 没有 Content 时退化为全文。
        }
        var protectedRanges = collectHeaderFooterRanges(doc);
        var docObjCache = collectDocumentObjects(doc);

        function inBody(start, end) {
            if (end <= start) {
                return false;
            }
            if (contentEnd > contentStart && !rangesOverlap(start, end, contentStart, contentEnd)) {
                return false;
            }
            for (var i = 0; i < protectedRanges.length; i += 1) {
                if (rangesOverlap(start, end, protectedRanges[i].start, protectedRanges[i].end)) {
                    return false;
                }
            }
            return true;
        }

        function inSelection(start, end) {
            return scope !== "selection" || rangesOverlap(start, end, startFilter, endFilter);
        }

        var entries = [];
        var tables = [];
        var tableRanges = [];
        var totalChars = 0;

        function addEntry(entry) {
            totalChars += entry.text.length;
            if (entries.length >= 800) {
                throw new Error("段落/单元格数量过多（最多 800 个），请缩小选中范围。");
            }
            if (totalChars > 200000) {
                throw new Error("选中的文本过长（最多 20 万字符），请分段校对。");
            }
            entries.push(entry);
        }

        var tableCount = 0;
        try {
            tableCount = toNumber(doc.Tables.Count);
        } catch (error) {
            tableCount = 0;
        }
        for (var tableIndex = 1; tableIndex <= tableCount; tableIndex += 1) {
            var table;
            try {
                table = doc.Tables.Item(tableIndex);
            } catch (error) {
                continue;
            }
            var tableRange;
            try {
                tableRange = table.Range;
            } catch (error) {
                continue;
            }
            if (!tableRange) {
                continue;
            }
            var tableStart = toNumber(tableRange.Start);
            var tableEnd = toNumber(tableRange.End);
            if (!inBody(tableStart, tableEnd) || !inSelection(tableStart, tableEnd)) {
                continue;
            }
            var rowCount = 0;
            var columnCount = 0;
            try {
                rowCount = toNumber(table.Rows.Count);
            } catch (error) {
                rowCount = 0;
            }
            try {
                columnCount = toNumber(table.Columns.Count);
            } catch (error) {
                columnCount = 0;
            }
            if (rowCount <= 0) {
                continue;
            }
            // 合并单元格时 Columns.Count 可能为 0，先按 1 列占位，后续由实际单元格扩展。
            columnCount = Math.max(columnCount, 1);
            var maxRow = rowCount;
            var maxColumn = columnCount;
            tableRanges.push({ start: tableStart, end: tableEnd });
            var data = [];
            for (var r = 0; r < rowCount; r += 1) {
                data.push(new Array(columnCount).fill(""));
            }
            var seenCells = {};
            var cells = [];
            for (var rowIndex = 1; rowIndex <= rowCount; rowIndex += 1) {
                var row;
                try {
                    row = table.Rows.Item(rowIndex);
                } catch (error) {
                    continue;
                }
                var rowCells;
                try {
                    rowCells = row.Cells;
                } catch (error) {
                    continue;
                }
                var cellCount = 0;
                try {
                    cellCount = toNumber(rowCells.Count);
                } catch (error) {
                    cellCount = 0;
                }
                for (var cellIndex = 1; cellIndex <= cellCount; cellIndex += 1) {
                    var cell;
                    try {
                        cell = rowCells.Item(cellIndex);
                    } catch (error) {
                        continue;
                    }
                    var cellRange;
                    try {
                        cellRange = cell.Range;
                    } catch (error) {
                        continue;
                    }
                    if (!cellRange) {
                        continue;
                    }
                    var cellStart = toNumber(cellRange.Start);
                    var cellEnd = toNumber(cellRange.End);
                    if (!inBody(cellStart, cellEnd)) {
                        continue;
                    }
                    var actualRow = toNumber(cell.RowIndex) || rowIndex;
                    var actualCol = toNumber(cell.ColumnIndex) || cellIndex;
                    actualRow = Math.min(Math.max(actualRow, 1), rowCount);
                    actualCol = Math.min(Math.max(actualCol, 1), Math.max(columnCount, actualCol));
                    maxRow = Math.max(maxRow, actualRow);
                    maxColumn = Math.max(maxColumn, actualCol);
                    var cellInfo = extractTextAndObjects(cellRange, doc, docObjCache);
                    if (!data[actualRow - 1]) {
                        data[actualRow - 1] = [];
                    }
                    data[actualRow - 1][actualCol - 1] = cellInfo.text;
                    if (!inSelection(cellStart, cellEnd)) {
                        continue;
                    }
                    var key = String(cellStart);
                    if (seenCells[key]) {
                        continue;
                    }
                    seenCells[key] = true;
                    if (!cellInfo.text.trim()) {
                        continue;
                    }
                    var cellFingerprint = core.blockFingerprint(cellInfo.text);
                    cells.push({
                        table_index: tableIndex,
                        row: actualRow,
                        col: actualCol,
                        text: cellInfo.text,
                        has_objects: cellInfo.has_objects,
                        object_labels: cellInfo.object_labels,
                        has_revisions: cellInfo.has_revisions,
                        u16_map: cellInfo.u16_map,
                        raw_text: cellInfo.raw_text,
                        range_start: cellStart,
                        range_end: cellStart + cellInfo.text.length,
                        original_range_end: cellStart + cellInfo.original_length,
                        original_length: cellInfo.original_length,
                        head: cellFingerprint.head,
                        tail: cellFingerprint.tail,
                        kind: "table_cell"
                    });
                }
            }
            for (var dataRow = 0; dataRow < maxRow; dataRow += 1) {
                if (!data[dataRow]) {
                    data[dataRow] = [];
                }
                while (data[dataRow].length < maxColumn) {
                    data[dataRow].push("");
                }
            }
            tables.push({
                table_index: tableIndex,
                row_count: maxRow,
                column_count: maxColumn,
                data: data
            });
            cells.forEach(addEntry);
        }

        var paragraphs;
        try {
            paragraphs = doc.Paragraphs;
        } catch (error) {
            paragraphs = null;
        }
        var paragraphCount = paragraphs ? toNumber(paragraphs.Count) : 0;
        for (var index = 1; index <= paragraphCount; index += 1) {
            var paragraph;
            try {
                paragraph = paragraphs.Item(index);
            } catch (error) {
                continue;
            }
            var range = paragraph.Range;
            var paragraphStart = toNumber(range.Start);
            var paragraphEnd = toNumber(range.End);
            if (!inBody(paragraphStart, paragraphEnd) || !inSelection(paragraphStart, paragraphEnd)) {
                continue;
            }
            var insideTable = false;
            for (var t = 0; t < tableRanges.length; t += 1) {
                if (
                    paragraphStart >= tableRanges[t].start &&
                    paragraphStart < tableRanges[t].end
                ) {
                    insideTable = true;
                    break;
                }
            }
            if (insideTable) {
                continue;
            }
            var info = extractTextAndObjects(range, doc, docObjCache);
            if (!info.text.trim()) {
                continue;
            }
            var paragraphFingerprint = core.blockFingerprint(info.text);
            addEntry({
                kind: "paragraph",
                text: info.text,
                has_objects: info.has_objects,
                object_labels: info.object_labels,
                has_revisions: info.has_revisions,
                u16_map: info.u16_map,
                raw_text: info.raw_text,
                range_start: paragraphStart,
                range_end: paragraphStart + info.text.length,
                original_range_end: paragraphStart + info.original_length,
                original_length: info.original_length,
                head: paragraphFingerprint.head,
                tail: paragraphFingerprint.tail,
                paragraph_number: index
            });
        }

        entries.sort(function (left, right) {
            return (left.range_start - right.range_start) || (left.range_end - right.range_end);
        });
        var blocks = entries.map(function (entry, index) {
            entry.index = index;
            return entry;
        });
        if (!blocks.length) {
            throw new Error("没有可校对的正文段落或表格单元格。页眉页脚不参与校对。");
        }
        return { blocks: blocks, tables: tables };
    }

    function blockMap(blocks) {
        var map = {};
        (blocks || []).forEach(function (block) {
            map[block.index] = block;
        });
        return map;
    }

    // ------------------------------------------------------------------
    // 运行时定位：对齐 OfficeAI 的三层锚定
    //   L1 段号 / row-col 优先，完全一致次之，首尾指纹兜底；
    //   L2 返回实时 Range.Start 作为段内偏移的基准，绝不使用快照里的绝对偏移。
    // ------------------------------------------------------------------

    function safeItem(collection, index) {
        try {
            return collection ? collection.Item(index) : null;
        } catch (error) {
            return null;
        }
    }

    function rangeText(range) {
        try {
            return range && range.Text != null ? String(range.Text) : null;
        } catch (error) {
            return null;
        }
    }

    function textEqualsBlock(block, current) {
        if (current === null) {
            return false;
        }
        var normalized = core.normalizeComparable(current);
        if (normalized === core.normalizeComparable(block.text)) {
            return true;
        }
        // 含“删除修订被 WPS 计入 Range.Text”的块：实时段落文本是含删除内容的原始文本。
        if (block && block.raw_text != null) {
            return normalized === core.normalizeComparable(block.raw_text);
        }
        return false;
    }

    function matchesBlockFingerprint(block, current) {
        if (core.matchesFingerprint(block, current)) {
            return true;
        }
        if (block && block.raw_text != null && block.raw_text !== block.text) {
            return core.matchesFingerprint(block.raw_text, current);
        }
        return false;
    }

    function makeResolved(range, via, ownerObj) {
        if (!range) {
            return null;
        }
        return { range: range, start: toNumber(range.Start), via: via, ownerObj: ownerObj || null };
    }

    // 编辑后段落/单元格的 Range 可能已随内容移动：优先重新取 owner 对象的实时 Range，
    // 无法刷新时仅清掉文本缓存，让调用方下次按原 Range 重新读取。
    function refreshResolvedRange(resolved) {
        if (!resolved) {
            return;
        }
        try {
            var owner = resolved.ownerObj;
            if (owner && owner.Range) {
                resolved.range = owner.Range;
                resolved.start = toNumber(resolved.range.Start);
            }
        } catch (error) {
            // ownerObj 失效时保留原 range，仅清理缓存。
        }
        delete resolved._storyText;
    }

    function resolveParagraph(block, doc, cache) {
        if (cache && block.index !== undefined && cache[block.index]) {
            return cache[block.index];
        }
        var paragraphs = null;
        try {
            paragraphs = doc.Paragraphs;
        } catch (error) {
            paragraphs = null;
        }
        if (!paragraphs) {
            return null;
        }
        var number = toNumber(block.paragraph_number);
        if (number >= 1) {
            var direct = safeItem(paragraphs, number);
            var directRange = direct && direct.Range;
            if (directRange && textEqualsBlock(block, rangeText(directRange))) {
                var directResolved = makeResolved(directRange, "index", direct);
                if (cache && block.index !== undefined) {
                    cache[block.index] = directResolved;
                }
                return directResolved;
            }
        }
        // 单遍扫描同时查找 exact 与首个 fingerprint 兜底，避免最坏情况下双倍 COM 遍历。
        var count = toNumber(paragraphs.Count);
        var firstFingerprint = null;
        var firstFingerprintOwner = null;
        for (var i = 1; i <= count; i += 1) {
            var candidate = safeItem(paragraphs, i);
            var candidateRange = candidate && candidate.Range;
            if (!candidateRange) {
                continue;
            }
            var current = rangeText(candidateRange);
            if (textEqualsBlock(block, current)) {
                var exactResolved = makeResolved(candidateRange, "exact", candidate);
                if (cache && block.index !== undefined) {
                    cache[block.index] = exactResolved;
                }
                return exactResolved;
            }
            if (!firstFingerprint && matchesBlockFingerprint(block, current)) {
                firstFingerprint = candidateRange;
                firstFingerprintOwner = candidate;
            }
        }
        if (firstFingerprint) {
            var fpResolved = makeResolved(firstFingerprint, "fingerprint", firstFingerprintOwner);
            if (cache && block.index !== undefined) {
                cache[block.index] = fpResolved;
            }
            return fpResolved;
        }
        return null;
    }

    function resolveTableCell(block, doc) {
        var tables = null;
        try {
            tables = doc.Tables;
        } catch (error) {
            tables = null;
        }
        if (!tables) {
            return null;
        }
        var table = safeItem(tables, toNumber(block.table_index));
        if (!table) {
            return null;
        }
        var cell = null;
        try {
            cell = table.Cell(block.row, block.col);
        } catch (error) {
            cell = null;
        }
        if (!cell) {
            var row = safeItem(table.Rows, block.row);
            cell = row ? safeItem(row.Cells, block.col) : null;
        }
        if (cell && cell.Range && textEqualsBlock(block, rangeText(cell.Range))) {
            return makeResolved(cell.Range, "cell", cell);
        }
        var rows = table.Rows;
        var rowCount = toNumber(rows && rows.Count);
        for (var r = 1; r <= rowCount; r += 1) {
            var rowItem = safeItem(rows, r);
            var cells = rowItem && rowItem.Cells;
            var cellCount = toNumber(cells && cells.Count);
            for (var c = 1; c <= cellCount; c += 1) {
                var candidate = safeItem(cells, c);
                var candidateRange = candidate && candidate.Range;
                if (!candidateRange) {
                    continue;
                }
                var current = rangeText(candidateRange);
                if (textEqualsBlock(block, current) || matchesBlockFingerprint(block, current)) {
                    return makeResolved(candidateRange, "fingerprint", candidate);
                }
            }
        }
        return null;
    }

    function resolveBlockRange(block, doc, cache) {
        if (!block) {
            return null;
        }
        if (cache && block.index !== undefined && cache[block.index]) {
            return cache[block.index];
        }
        var res = block.kind === "table_cell"
            ? resolveTableCell(block, doc)
            : resolveParagraph(block, doc, cache);
        if (res && cache && block.index !== undefined) {
            cache[block.index] = res;
        }
        return res;
    }

    // ------------------------------------------------------------------
    // 子区间定位：真实 WPS 的 Paragraph.Range.Text 会漏掉 <w:del> 与
    // <w:commentReference/> 等“故事区”字符，而 doc.Range(start, end) 的坐标
    // 仍按含这些字符的原始故事区计数，单纯用逻辑偏移相加会整体漂移。
    // 这里把目标前后文当作锚点，在解析出的故事区里重新找到目标。
    // ------------------------------------------------------------------

    function stripStoryControl(text) {
        return String(text == null ? "" : text).replace(/[\u0001-\u0008\u000b\u000c\u000e-\u001f]/g, "");
    }

    function storyContextChars(text) {
        return Array.from(stripStoryControl(text).replace(/[\r\n\u0007]+$/g, ""));
    }

    function suffixMatchLen(actualLeft, expectedLeft) {
        var actual = storyContextChars(actualLeft);
        var expected = storyContextChars(expectedLeft);
        var max = Math.min(actual.length, expected.length);
        var count = 0;
        while (
            count < max &&
            actual[actual.length - 1 - count] === expected[expected.length - 1 - count]
        ) {
            count += 1;
        }
        return count;
    }

    function prefixMatchLen(actualRight, expectedRight) {
        var actual = storyContextChars(actualRight);
        var expected = storyContextChars(expectedRight);
        var max = Math.min(actual.length, expected.length);
        var count = 0;
        while (count < max && actual[count] === expected[count]) {
            count += 1;
        }
        return count;
    }

    // 上下文接受阈值：既要求两侧都有足够锚点，也允许“一侧整段完全吻合”
    // （例如 <w:del> 恰好紧挨着目标左侧，左上下文里混入了被删除的文字）。
    function contextAccepted(lMatch, rMatch, leftLen, rightLen) {
        if (leftLen === 0 && rightLen === 0) {
            return true;
        }
        var baseOk = false;
        if (leftLen > 0 && rightLen > 0) {
            baseOk = lMatch >= Math.min(2, leftLen) && rMatch >= Math.min(2, rightLen);
        } else if (leftLen > 0) {
            baseOk = lMatch >= Math.min(3, leftLen);
        } else {
            baseOk = rMatch >= Math.min(3, rightLen);
        }
        if (baseOk) {
            return true;
        }
        var leftFull = leftLen >= 3 && lMatch >= Math.min(4, leftLen);
        var rightFull = rightLen >= 3 && rMatch >= Math.min(4, rightLen);
        return leftFull || rightFull;
    }

    // 只保留同一段落/单元格内的上下文：遇到段落标记、换行或单元格标记即截断。
    function sliceSameBlockLeft(text) {
        var value = String(text == null ? "" : text);
        return value.slice(
            Math.max(value.lastIndexOf("\r"), value.lastIndexOf("\n"), value.lastIndexOf("\u0007")) + 1
        );
    }

    function sliceSameBlockRight(text) {
        var value = String(text == null ? "" : text);
        var end = value.length;
        for (var i = 0; i < value.length; i += 1) {
            var ch = value.charAt(i);
            if (ch === "\r" || ch === "\n" || ch === "\u0007") {
                end = i;
                break;
            }
        }
        return value.slice(0, end);
    }

    /**
     * 校验一条活批注的 Scope 是否仍与快照中的目标一一对应。
     * 只通过 doc.Range 探测上下文，绝不访问 doc.Paragraphs。
     */
    function validateCommentScope(doc, block, item, scope) {
        function fail(reason) {
            return { ok: false, reason: reason };
        }
        if (!doc || !block || !item || !scope) {
            return fail("missing_scope");
        }
        if (item.type === "insert") {
            return fail("insert_item");
        }
        var expected = core.normalizeComparable(item.original || "");
        if (expected.length === 0) {
            return fail("empty_original");
        }
        var scopeStart = toNumber(scope.Start);
        var scopeEnd = toNumber(scope.End);
        if (scopeEnd <= scopeStart) {
            return fail("empty_scope");
        }
        var scopeText = rangeText(scope);
        if (scopeText === null || scopeText === "") {
            return fail("unreadable_scope");
        }
        if (core.normalizeComparable(scopeText) !== expected) {
            return fail("scope_text_mismatch");
        }
        if (stripStoryControl(scopeText) !== scopeText) {
            return fail("scope_has_control");
        }

        var chars = Array.from(String(block.text || ""));
        var cpStart = Math.max(0, Number(item.start) || 0);
        var cpEnd = Math.max(cpStart, Number(item.end) || 0);
        var leftCtx = chars.slice(Math.max(0, cpStart - 10), cpStart).join("");
        var rightCtx = chars.slice(cpEnd, cpEnd + 10).join("");
        var leftLen = Array.from(leftCtx).length;
        var rightLen = Array.from(rightCtx).length;

        function readProbe(start, end) {
            if (end <= start) {
                return "";
            }
            try {
                return rangeText(doc.Range(start, end));
            } catch (error) {
                return null;
            }
        }

        if (leftLen > 0 || rightLen > 0) {
            var leftText = "";
            if (leftLen > 0 && scopeStart > 0) {
                var leftProbe = Math.min(scopeStart, leftLen + 24);
                leftText = readProbe(scopeStart - leftProbe, scopeStart);
                if (leftText === null) {
                    return fail("left_probe_failed");
                }
                leftText = sliceSameBlockLeft(leftText);
            }
            var rightText = "";
            if (rightLen > 0) {
                var rightEnd = scopeEnd + rightLen + 24;
                try {
                    if (doc.Content && doc.Content.End != null) {
                        rightEnd = Math.min(rightEnd, toNumber(doc.Content.End));
                    }
                } catch (contentError) {
                    // 无法读取文档结尾时不额外截断，由 Range 调用自身兜底。
                }
                if (rightEnd > scopeEnd) {
                    rightText = readProbe(scopeEnd, rightEnd);
                    if (rightText === null) {
                        return fail("right_probe_failed");
                    }
                    rightText = sliceSameBlockRight(rightText);
                }
            }
            var lMatch = suffixMatchLen(leftText, leftCtx);
            var rMatch = prefixMatchLen(rightText, rightCtx);
            if (!contextAccepted(lMatch, rMatch, leftLen, rightLen)) {
                return fail("context_mismatch");
            }
            if (
                leftLen > 0 &&
                rightLen > 0 &&
                lMatch < leftLen &&
                rMatch < rightLen &&
                (lMatch < 2 || rMatch < 2)
            ) {
                return fail("context_too_weak");
            }
            if (leftLen + rightLen <= 3 && (lMatch < leftLen || rMatch < rightLen)) {
                return fail("context_too_short");
            }
            return { ok: true };
        }

        // 整段就是目标词：必须紧贴段落边界，避免把“短词”当成整段。
        var leftBoundaryOk = scopeStart <= 0;
        if (!leftBoundaryOk) {
            var beforeText = readProbe(scopeStart - 1, scopeStart);
            leftBoundaryOk = beforeText === "\r" || beforeText === "\u0007";
        }
        if (!leftBoundaryOk) {
            return fail("paragraph_start_mismatch");
        }
        var afterText = readProbe(scopeEnd, scopeEnd + 1);
        var rightBoundaryOk = afterText === "" || afterText === "\r" || afterText === "\u0007";
        if (!rightBoundaryOk) {
            try {
                if (doc.Content && scopeEnd >= toNumber(doc.Content.End)) {
                    rightBoundaryOk = true;
                }
            } catch (contentError) {
                rightBoundaryOk = false;
            }
        }
        if (!rightBoundaryOk) {
            return fail("paragraph_end_mismatch");
        }
        return { ok: true };
    }

    function resolveItemSubRange(doc, block, resolved, item) {
        if (!doc || !block || !resolved || !resolved.range || !item) {
            return null;
        }
        var storyStart = toNumber(resolved.range.Start);
        var rangeEnd = resolved.range.End == null ? null : toNumber(resolved.range.End);
        var fallbackLength =
            Math.max(String(block.text || "").length, Number(block.original_length) || 0) + 16;
        var storyEnd =
            rangeEnd !== null && rangeEnd > storyStart ? rangeEnd : storyStart + fallbackLength;
        var chars = Array.from(String(block.text || ""));
        var cpStart = Math.max(0, Number(item.start) || 0);
        var cpEnd = Math.max(cpStart, Number(item.end) || 0);
        var leftCtx;
        var rightCtx;
        if (
            block.raw_text != null &&
            Array.isArray(block.u16_map) &&
            block.u16_map.length > 1 &&
            block.raw_text !== block.text
        ) {
            // 快照 text 剔除了 WPS 计入故事区的删除修订；上下文也按原始故事区
            // （raw_text + u16_map）还原，才能与实时 Paragraph.Range.Text 对上。
            var rawStory = String(block.raw_text);
            var cleanLen = chars.length;
            var leftCleanStart = Math.max(0, cpStart - 10);
            var rightCleanEnd = Math.min(cleanLen, cpEnd + 10);
            leftCtx = rawStory.slice(
                core.mapCleanOffsetToRaw(block, leftCleanStart),
                core.mapCleanOffsetToRaw(block, cpStart)
            );
            rightCtx = rawStory.slice(
                core.mapCleanOffsetToRaw(block, cpEnd),
                core.mapCleanOffsetToRaw(block, rightCleanEnd)
            );
        } else {
            leftCtx = chars.slice(Math.max(0, cpStart - 10), cpStart).join("");
            rightCtx = chars.slice(cpEnd, cpEnd + 10).join("");
        }
        var leftLen = Array.from(leftCtx).length;
        var rightLen = Array.from(rightCtx).length;
        var expected = core.normalizeComparable(item.original);
        var expectedLen = expected.length;
        var relStart = core.mapCleanOffsetToRaw(block, item.start);
        var p0 = storyStart + relStart;
        var storyLength = storyEnd - storyStart;
        var blockLength = String(block.text || "").length;
        // Mode A/B 一律走上下文校验；仅 Mode C 的有界回退允许按故事区长度差绕过。
        var canBypassContext = false;

        function readText(start, end) {
            try {
                return rangeText(doc.Range(start, end));
            } catch (error) {
                return null;
            }
        }

        function evaluate(p, q) {
            var leftProbe = Math.min(p - storyStart, leftLen + 24);
            var leftText = leftProbe > 0 ? readText(p - leftProbe, p) : "";
            var rightProbe = Math.min(storyEnd - q, rightLen + 24);
            var rightText = rightProbe > 0 ? readText(q, q + rightProbe) : "";
            var lMatch = suffixMatchLen(leftText || "", leftCtx);
            var rMatch = prefixMatchLen(rightText || "", rightCtx);
            return {
                lMatch: lMatch,
                rMatch: rMatch,
                score: lMatch + rMatch,
                accepted: contextAccepted(lMatch, rMatch, leftLen, rightLen)
            };
        }

        function evaluateInMemory(text, relP, relQ) {
            var leftProbe = Math.min(relP, leftLen + 24);
            var leftText = leftProbe > 0 ? text.slice(relP - leftProbe, relP) : "";
            var rightProbe = Math.min(text.length - relQ, rightLen + 24);
            var rightText = rightProbe > 0 ? text.slice(relQ, relQ + rightProbe) : "";
            var lMatch = suffixMatchLen(leftText, leftCtx);
            var rMatch = prefixMatchLen(rightText, rightCtx);
            return {
                lMatch: lMatch,
                rMatch: rMatch,
                score: lMatch + rMatch,
                accepted: contextAccepted(lMatch, rMatch, leftLen, rightLen)
            };
        }

        function mapCleanToStoryPos(cleanPos) {
            var lo = storyStart;
            var hi = storyEnd;
            while (lo < hi) {
                var mid = Math.ceil((lo + hi) / 2);
                var midText = readText(storyStart, mid);
                var midLen = midText === null ? 0 : stripStoryControl(midText).length;
                if (midLen <= cleanPos) {
                    lo = mid;
                } else {
                    hi = mid - 1;
                }
            }
            return lo;
        }

        // 反向映射：在故事区里找到“清洗后长度恰好覆盖 cleanPos”的最小右边界。
        function mapCleanEndToStoryPos(cleanPos) {
            var lo = storyStart;
            var hi = storyEnd;
            while (lo < hi) {
                var mid = Math.floor((lo + hi) / 2);
                var midText = readText(storyStart, mid);
                var midLen = midText === null ? 0 : stripStoryControl(midText).length;
                if (midLen >= cleanPos) {
                    hi = mid;
                } else {
                    lo = mid + 1;
                }
            }
            return lo;
        }

        // 优先一次性读取整个段落故事区文本，把扫描全部留在 JS 内存中，
        // 避免长段落里数百次 doc.Range().Text 跨进程 RPC 造成的严重卡顿。
        var fullStoryText = resolved._storyText !== undefined
            ? resolved._storyText
            : readText(storyStart, storyEnd);
        if (resolved._storyText === undefined && fullStoryText !== null) {
            resolved._storyText = fullStoryText;
        }

        // Mode A：精确 1:1 故事区文本（长度与 storyEnd - storyStart 一致）
        if (fullStoryText !== null && fullStoryText.length === storyLength) {
            var relP0 = p0 - storyStart;
            if (item.type === "insert" || expected.length === 0) {
                var ptBaseA = Math.max(0, Math.min(fullStoryText.length, relP0));
                var ptMaxA = Math.max(ptBaseA, fullStoryText.length - ptBaseA);
                var ptBestA = null;
                for (var insDeltaA = 0; insDeltaA <= ptMaxA; insDeltaA += 1) {
                    var insOffA = insDeltaA === 0 ? [0] : [insDeltaA, -insDeltaA];
                    for (var ioA = 0; ioA < insOffA.length; ioA += 1) {
                        var ipA = ptBaseA + insOffA[ioA];
                        if (ipA < 0 || ipA > fullStoryText.length) {
                            continue;
                        }
                        var evInsA = evaluateInMemory(fullStoryText, ipA, ipA);
                        if (!evInsA.accepted) {
                            continue;
                        }
                        if (evInsA.score === leftLen + rightLen && evInsA.score > 0) {
                            var absExactA = storyStart + ipA;
                            return { range: doc.Range(absExactA, absExactA), start: absExactA, end: absExactA, via: "anchored" };
                        }
                        if (
                            !ptBestA ||
                            evInsA.score > ptBestA.score ||
                            (evInsA.score === ptBestA.score && Math.abs(ipA - relP0) < Math.abs(ptBestA.rp - relP0))
                        ) {
                            ptBestA = { rp: ipA, score: evInsA.score };
                        }
                    }
                }
                if (ptBestA) {
                    var absBestPtA = storyStart + ptBestA.rp;
                    return { range: doc.Range(absBestPtA, absBestPtA), start: absBestPtA, end: absBestPtA, via: "anchored" };
                }
                return null;
            }

            if (relP0 >= 0 && relP0 + expectedLen <= fullStoryText.length) {
                if (core.normalizeComparable(fullStoryText.slice(relP0, relP0 + expectedLen)) === expected) {
                    var fastEvalA = leftLen + rightLen === 0
                        ? { score: 0, accepted: true }
                        : evaluateInMemory(fullStoryText, relP0, relP0 + expectedLen);
                    if (
                        fastEvalA.accepted &&
                        (leftLen + rightLen === 0 || fastEvalA.score === leftLen + rightLen)
                    ) {
                        return {
                            range: doc.Range(p0, p0 + expectedLen),
                            start: p0,
                            end: p0 + expectedLen,
                            via: "direct"
                        };
                    }
                }
            }

            var scanHiA = fullStoryText.length - expectedLen;
            var bestA = null;
            if (scanHiA >= 0) {
                var clampedA = Math.max(0, Math.min(scanHiA, relP0));
                var maxDeltaA = Math.max(clampedA, scanHiA - clampedA);
                for (var deltaA = 0; deltaA <= maxDeltaA; deltaA += 1) {
                    var offsA = deltaA === 0 ? [0] : [deltaA, -deltaA];
                    for (var oiA = 0; oiA < offsA.length; oiA += 1) {
                        var rpA = clampedA + offsA[oiA];
                        if (rpA < 0 || rpA > scanHiA) {
                            continue;
                        }
                        var rqA = rpA + expectedLen;
                        if (core.normalizeComparable(fullStoryText.slice(rpA, rqA)) !== expected) {
                            continue;
                        }
                        var evA = evaluateInMemory(fullStoryText, rpA, rqA);
                        if (!evA.accepted) {
                            continue;
                        }
                        if (evA.score === leftLen + rightLen && evA.score > 0) {
                            var winStartA = storyStart + rpA;
                            var winEndA = storyStart + rqA;
                            return { range: doc.Range(winStartA, winEndA), start: winStartA, end: winEndA, via: "anchored" };
                        }
                        if (
                            !bestA ||
                            evA.score > bestA.score ||
                            (evA.score === bestA.score && Math.abs(rpA - relP0) < Math.abs(bestA.rp - relP0))
                        ) {
                            bestA = { rp: rpA, rq: rqA, score: evA.score };
                        }
                    }
                }
            }
            if (bestA) {
                var bStartA = storyStart + bestA.rp;
                var bEndA = storyStart + bestA.rq;
                return { range: doc.Range(bStartA, bEndA), start: bStartA, end: bEndA, via: "anchored" };
            }

            if (storyLength > blockLength) {
                var expHiA = fullStoryText.length - expectedLen - 1;
                if (expHiA >= 0) {
                    var expBaseA = Math.max(0, Math.min(expHiA, relP0));
                    var expMaxA = Math.max(expBaseA, expHiA - expBaseA);
                    var expBestA = null;
                    for (var edA = 0; edA <= expMaxA; edA += 1) {
                        var eoffsA = edA === 0 ? [0] : [edA, -edA];
                        for (var eiA = 0; eiA < eoffsA.length; eiA += 1) {
                            var epA = expBaseA + eoffsA[eiA];
                            if (epA < 0 || epA > expHiA) {
                                continue;
                            }
                            for (var extraA = 1; extraA <= 6; extraA += 1) {
                                var eqA = epA + expectedLen + extraA;
                                if (eqA > fullStoryText.length) {
                                    break;
                                }
                                if (core.normalizeComparable(stripStoryControl(fullStoryText.slice(epA, eqA))) !== expected) {
                                    continue;
                                }
                                var eevA = evaluateInMemory(fullStoryText, epA, eqA);
                                if (!eevA.accepted) {
                                    continue;
                                }
                                if (eevA.score === leftLen + rightLen && eevA.score > 0) {
                                    var absEpA = storyStart + epA;
                                    var absEqA = storyStart + eqA;
                                    return { range: doc.Range(absEpA, absEqA), start: absEpA, end: absEqA, via: "expanded" };
                                }
                                if (
                                    !expBestA ||
                                    eevA.score > expBestA.score ||
                                    (eevA.score === expBestA.score && Math.abs(epA - relP0) < Math.abs(expBestA.rp - relP0))
                                ) {
                                    expBestA = { rp: epA, rq: eqA, score: eevA.score };
                                }
                            }
                        }
                    }
                    if (expBestA) {
                        var bEpA = storyStart + expBestA.rp;
                        var bEqA = storyStart + expBestA.rq;
                        return { range: doc.Range(bEpA, bEqA), start: bEpA, end: bEqA, via: "expanded" };
                    }
                }
            }
            return null;
        }

        // Mode B：压缩故事区模式（真实 WPS 的 Range.Text 省略了 <w:del> 或 \u0005）
        // 在内存 cleanStory 中完成全部匹配与上下文打分，再用单调二分把命中的逻辑位置映射回故事区坐标。
        if (fullStoryText !== null && fullStoryText.length < storyLength) {
            var cleanStory = stripStoryControl(fullStoryText);
            var u16Start = core.cpToU16Offset(block.text, cpStart);
            if (item.type === "insert" || expected.length === 0) {
                var ptBaseB = Math.max(0, Math.min(cleanStory.length, u16Start));
                var ptMaxB = Math.max(ptBaseB, cleanStory.length - ptBaseB);
                var ptBestB = null;
                for (var insDeltaB = 0; insDeltaB <= ptMaxB; insDeltaB += 1) {
                    var insOffB = insDeltaB === 0 ? [0] : [insDeltaB, -insDeltaB];
                    for (var ioB = 0; ioB < insOffB.length; ioB += 1) {
                        var ipB = ptBaseB + insOffB[ioB];
                        if (ipB < 0 || ipB > cleanStory.length) {
                            continue;
                        }
                        var evInsB = evaluateInMemory(cleanStory, ipB, ipB);
                        if (!evInsB.accepted) {
                            continue;
                        }
                        if (evInsB.score === leftLen + rightLen && evInsB.score > 0) {
                            ptBestB = { cp: ipB, score: evInsB.score };
                            break;
                        }
                        if (
                            !ptBestB ||
                            evInsB.score > ptBestB.score ||
                            (evInsB.score === ptBestB.score && Math.abs(ipB - u16Start) < Math.abs(ptBestB.cp - u16Start))
                        ) {
                            ptBestB = { cp: ipB, score: evInsB.score };
                        }
                    }
                    if (ptBestB && ptBestB.score === leftLen + rightLen && ptBestB.score > 0) {
                        break;
                    }
                }
                if (!ptBestB) {
                    return null;
                }
                var mappedIns = mapCleanToStoryPos(ptBestB.cp);
                return {
                    range: doc.Range(mappedIns, mappedIns),
                    start: mappedIns,
                    end: mappedIns,
                    via: "anchored"
                };
            }

            if (p0 >= storyStart && p0 + expectedLen <= storyEnd) {
                var fastTextB = readText(p0, p0 + expectedLen);
                if (fastTextB !== null && core.normalizeComparable(fastTextB) === expected) {
                    var fastEvalB = leftLen + rightLen === 0
                        ? { score: 0, accepted: true }
                        : evaluate(p0, p0 + expectedLen);
                    if (
                        fastEvalB.accepted &&
                        (leftLen + rightLen === 0 || fastEvalB.score === leftLen + rightLen)
                    ) {
                        return {
                            range: doc.Range(p0, p0 + expectedLen),
                            start: p0,
                            end: p0 + expectedLen,
                            via: "direct"
                        };
                    }
                }
            }

            var bestCleanB = null;
            var scanHiB = cleanStory.length - expectedLen;
            if (scanHiB >= 0) {
                var clampedB = Math.max(0, Math.min(scanHiB, u16Start));
                var maxDeltaB = Math.max(clampedB, scanHiB - clampedB);
                for (var deltaB = 0; deltaB <= maxDeltaB; deltaB += 1) {
                    var offsB = deltaB === 0 ? [0] : [deltaB, -deltaB];
                    for (var oiB = 0; oiB < offsB.length; oiB += 1) {
                        var ciB = clampedB + offsB[oiB];
                        if (ciB < 0 || ciB > scanHiB) {
                            continue;
                        }
                        var cjB = ciB + expectedLen;
                        if (core.normalizeComparable(cleanStory.slice(ciB, cjB)) !== expected) {
                            continue;
                        }
                        var evB = evaluateInMemory(cleanStory, ciB, cjB);
                        if (!evB.accepted) {
                            continue;
                        }
                        if (evB.score === leftLen + rightLen && evB.score > 0) {
                            bestCleanB = { ci: ciB, cj: cjB, score: evB.score };
                            break;
                        }
                        if (
                            !bestCleanB ||
                            evB.score > bestCleanB.score ||
                            (evB.score === bestCleanB.score && Math.abs(ciB - u16Start) < Math.abs(bestCleanB.ci - u16Start))
                        ) {
                            bestCleanB = { ci: ciB, cj: cjB, score: evB.score };
                        }
                    }
                    if (bestCleanB && bestCleanB.score === leftLen + rightLen && bestCleanB.score > 0) {
                        break;
                    }
                }
            }
            if (!bestCleanB) {
                return null;
            }
            var mappedStart = mapCleanToStoryPos(bestCleanB.ci);
            var mappedEnd = mappedStart + expectedLen;
            if (mappedEnd <= storyEnd) {
                var verifyText = readText(mappedStart, mappedEnd);
                if (verifyText !== null && core.normalizeComparable(verifyText) === expected) {
                    return {
                        range: doc.Range(mappedStart, mappedEnd),
                        start: mappedStart,
                        end: mappedEnd,
                        via: "anchored"
                    };
                }
            }
            // 目标内部夹有隐藏控制字符：在 [mappedStart, storyEnd] 内二分找到覆盖 cleanEnd 的最小右边界，
            // 不再使用写死的 +12 上限（目标内部可能含更长的 <w:del> 修订）。
            var mappedExpandedEnd = mapCleanEndToStoryPos(bestCleanB.cj);
            var expVerify = readText(mappedStart, mappedExpandedEnd);
            if (
                expVerify !== null &&
                core.normalizeComparable(stripStoryControl(expVerify)) === expected
            ) {
                return {
                    range: doc.Range(mappedStart, mappedExpandedEnd),
                    start: mappedStart,
                    end: mappedExpandedEnd,
                    via: "expanded"
                };
            }
            return null;
        }

        // Mode C：部分 mock 无法一次读取完整段落文本时的有界回退扫描。
        // 插入项（或原文为空的项）：只找一个插入点，不消费任何正文。
        canBypassContext =
            storyLength <= blockLength + (block && block.kind === "table_cell" ? 2 : 1);
        var bypassDirectPoint = null;
        if (item.type === "insert" || expected.length === 0) {
            if (canBypassContext) {
                var directPoint = Math.max(storyStart, Math.min(storyEnd, p0));
                return {
                    range: doc.Range(directPoint, directPoint),
                    start: directPoint,
                    end: directPoint,
                    via: "direct"
                };
            }
            var pointBase = Math.max(storyStart, Math.min(storyEnd, p0));
            var pointMax = Math.min(
                Math.max(pointBase - storyStart, storyEnd - pointBase),
                Math.max(48, Math.abs(storyLength - blockLength) + 24)
            );
            var pointBest = null;
            for (var insDelta = 0; insDelta <= pointMax; insDelta += 1) {
                var insOffsets = insDelta === 0 ? [0] : [insDelta, -insDelta];
                for (var io = 0; io < insOffsets.length; io += 1) {
                    var ip = pointBase + insOffsets[io];
                    if (ip < storyStart || ip > storyEnd) {
                        continue;
                    }
                    var insEval = evaluate(ip, ip);
                    if (!insEval.accepted) {
                        continue;
                    }
                    if (insEval.score === leftLen + rightLen && insEval.score > 0) {
                        return { range: doc.Range(ip, ip), start: ip, end: ip, via: "anchored" };
                    }
                    if (
                        !pointBest ||
                        insEval.score > pointBest.score ||
                        (insEval.score === pointBest.score &&
                            Math.abs(ip - p0) < Math.abs(pointBest.p - p0))
                    ) {
                        pointBest = { p: ip, score: insEval.score };
                    }
                }
            }
            if (pointBest) {
                return {
                    range: doc.Range(pointBest.p, pointBest.p),
                    start: pointBest.p,
                    end: pointBest.p,
                    via: "anchored"
                };
            }
            return null;
        }

        // 快路径：清洗后的逻辑偏移刚好落在原文上。
        if (p0 >= storyStart && p0 + expectedLen <= storyEnd) {
            var fastText = readText(p0, p0 + expectedLen);
            if (fastText !== null && core.normalizeComparable(fastText) === expected) {
                var fastEval = leftLen + rightLen === 0
                    ? { score: 0, accepted: true }
                    : evaluate(p0, p0 + expectedLen);
                if (
                    (canBypassContext || fastEval.accepted) &&
                    (leftLen + rightLen === 0 || fastEval.score === leftLen + rightLen)
                ) {
                    return {
                        range: doc.Range(p0, p0 + expectedLen),
                        start: p0,
                        end: p0 + expectedLen,
                        via: "direct"
                    };
                }
                if (canBypassContext) {
                    // Mode C 的宽松回退：先记下算术位置，完整扫描找不到更优候选时再使用。
                    bypassDirectPoint = p0;
                }
            }
        }

        // 向外有界扫描等长候选，上下文得分最高者胜（同分取离 p0 最近的）。
        var scanLo = storyStart;
        var scanHi = storyEnd - expectedLen;
        var best = null;
        if (scanHi >= scanLo) {
            var clampedP0 = Math.max(scanLo, Math.min(scanHi, p0));
            var maxDelta = Math.min(
                Math.max(clampedP0 - scanLo, scanHi - clampedP0),
                Math.max(48, Math.abs(storyLength - blockLength) + 24)
            );
            for (var delta = 0; delta <= maxDelta; delta += 1) {
                var offsets = delta === 0 ? [0] : [delta, -delta];
                for (var oi = 0; oi < offsets.length; oi += 1) {
                    var p = clampedP0 + offsets[oi];
                    if (p < scanLo || p > scanHi) {
                        continue;
                    }
                    var q = p + expectedLen;
                    var candidateText = readText(p, q);
                    if (candidateText === null || core.normalizeComparable(candidateText) !== expected) {
                        continue;
                    }
                    var ev = evaluate(p, q);
                    if (!ev.accepted) {
                        continue;
                    }
                    if (ev.score === leftLen + rightLen && ev.score > 0) {
                        return { range: doc.Range(p, q), start: p, end: q, via: "anchored" };
                    }
                    if (
                        !best ||
                        ev.score > best.score ||
                        (ev.score === best.score && Math.abs(p - p0) < Math.abs(best.p - p0))
                    ) {
                        best = { p: p, q: q, score: ev.score };
                    }
                }
            }
        }
        if (best) {
            return { range: doc.Range(best.p, best.q), start: best.p, end: best.q, via: "anchored" };
        }

        // 目标内部夹了隐藏控制字符（如批注引用、书签标记）时的扩展兜底：
        // 只有剥掉控制字符后与原文完全一致才接受。普通文本绝不放宽。
        if (storyLength > blockLength) {
            var expLo = storyStart;
            var expHi = storyEnd - expectedLen - 1;
            if (expHi >= expLo) {
                var expBase = Math.max(expLo, Math.min(expHi, p0));
                var expMax = Math.min(
                    Math.max(expBase - expLo, expHi - expBase),
                    Math.max(48, Math.abs(storyLength - blockLength) + 24)
                );
                var expBest = null;
                for (var ed = 0; ed <= expMax; ed += 1) {
                    var eoffs = ed === 0 ? [0] : [ed, -ed];
                    for (var ei = 0; ei < eoffs.length; ei += 1) {
                        var ep = expBase + eoffs[ei];
                        if (ep < expLo || ep > expHi) {
                            continue;
                        }
                        for (var extra = 1; extra <= 6; extra += 1) {
                            var eq = ep + expectedLen + extra;
                            if (eq > storyEnd) {
                                break;
                            }
                            var etext = readText(ep, eq);
                            if (etext === null) {
                                continue;
                            }
                            if (core.normalizeComparable(stripStoryControl(etext)) !== expected) {
                                continue;
                            }
                            var eev = evaluate(ep, eq);
                            if (!eev.accepted) {
                                continue;
                            }
                            if (eev.score === leftLen + rightLen && eev.score > 0) {
                                return {
                                    range: doc.Range(ep, eq),
                                    start: ep,
                                    end: eq,
                                    via: "expanded"
                                };
                            }
                            if (
                                !expBest ||
                                eev.score > expBest.score ||
                                (eev.score === expBest.score &&
                                    Math.abs(ep - p0) < Math.abs(expBest.p - p0))
                            ) {
                                expBest = { p: ep, q: eq, score: eev.score };
                            }
                        }
                    }
                }
                if (expBest) {
                    return {
                        range: doc.Range(expBest.p, expBest.q),
                        start: expBest.p,
                        end: expBest.q,
                        via: "expanded"
                    };
                }
            }
        }
        if (bypassDirectPoint !== null) {
            return {
                range: doc.Range(bypassDirectPoint, bypassDirectPoint + expectedLen),
                start: bypassDirectPoint,
                end: bypassDirectPoint + expectedLen,
                via: "direct"
            };
        }
        return null;
    }

    function highlightPreview(blocks, items) {
        var app = null;
        try { app = getApplication(); } catch (e) { app = null; }
        var doc = getActiveDocument();
        var map = blockMap(blocks);
        var ranges = [];
        var blockCache = {};
        return withScreenUpdatingPaused(app, function () {
            (items || []).forEach(function (item) {
                if (!item || item.fixable === false || item.has_objects) {
                    return;
                }
                var block = map[item.paragraph_index];
                if (!block || block.has_objects) {
                    return;
                }
                var resolved = resolveBlockRange(block, doc, blockCache);
                if (!resolved) {
                    return;
                }
                var sub = resolveItemSubRange(doc, block, resolved, item);
                if (!sub) {
                    return;
                }
                var subStart = sub.start;
                var subEnd = sub.end;
                if (subEnd <= subStart) {
                    var storyStart = toNumber(resolved.range.Start);
                    var storyEnd =
                        resolved.range.End != null && toNumber(resolved.range.End) > storyStart
                            ? toNumber(resolved.range.End)
                            : storyStart +
                              Math.max(
                                  String(block.text || "").length,
                                  Number(block.original_length) || 0
                              ) +
                              16;
                    if (subStart + 1 <= storyEnd) {
                        subEnd = subStart + 1;
                    } else if (subStart - 1 >= storyStart) {
                        subStart = subStart - 1;
                    } else {
                        subEnd = subStart + 1;
                    }
                }
                try {
                    var range = doc.Range(subStart, subEnd);
                    range.HighlightColorIndex = 7;
                    ranges.push(range);
                } catch (error) {
                    // 单个高亮失败不影响其他项。
                }
            });
            return ranges;
        });
    }

    function clearHighlights(ranges) {
        var app = null;
        try { app = getApplication(); } catch (e) { app = null; }
        withScreenUpdatingPaused(app, function () {
            (ranges || []).forEach(function (range) {
                try {
                    range.HighlightColorIndex = 0;
                } catch (error) {
                    // Range 可能已随编辑失效，忽略。
                }
            });
        });
    }

    function locateItem(blocks, item) {
        var doc = getActiveDocument();
        var map = blockMap(blocks);
        var block = map[item.paragraph_index];
        if (!block) {
            throw new Error("找不到对应的段落/单元格，请重新校对。");
        }
        // 已有批注且 Scope 仍精确覆盖原文：直接选中批注范围（它跟随文档移动）。
        var liveComment = findCommentForItem(doc, item);
        if (liveComment) {
            try {
                var liveScope = liveComment.Scope;
                var liveCheck = validateCommentScope(doc, block, item, liveScope);
                if (liveScope && liveCheck.ok) {
                    liveScope.Select();
                    return true;
                }
            } catch (error) {
                // 批注已失效时继续走块内定位。
            }
        }
        var resolved = resolveBlockRange(block, doc);
        if (!resolved) {
            // 定位失败：退化到快照区间，只为了让用户看到大致位置，不做写入。
            var fallbackStart = Number(block.range_start) || 0;
            var fallbackEnd = Number(block.original_range_end || block.range_end) || fallbackStart + 1;
            doc.Range(fallbackStart, Math.max(fallbackStart + 1, fallbackEnd)).Select();
            return false;
        }
        if (block.has_objects) {
            var blockLength = Math.max(1, Number(block.original_length || block.text.length || 1));
            doc.Range(resolved.start, resolved.start + blockLength).Select();
            return true;
        }
        var sub = resolveItemSubRange(doc, block, resolved, item);
        if (sub) {
            var subEnd = Math.max(sub.start + 1, sub.end);
            doc.Range(sub.start, subEnd).Select();
            return true;
        }
        // 上下文锚定失败：只选中已解析的段落范围提示用户，绝不按算术偏移假装定位成功。
        var resolvedEnd = resolved.range && resolved.range.End != null
            ? toNumber(resolved.range.End)
            : resolved.start + Math.max(1, Number(block.original_length || String(block.text || "").length || 1));
        try {
            doc.Range(resolved.start, Math.max(resolved.start + 1, resolvedEnd)).Select();
        } catch (selectError) {
            // 选区不可用时仍明确返回定位失败。
        }
        return false;
    }

    function applyItems(blocks, items, mode) {
        mode = mode || "revision";
        var app = null;
        try { app = getApplication(); } catch (e) { app = null; }
        var doc = getActiveDocument();
        var allowedBlocks = (blocks || []).filter(function (block) {
            return !block.has_objects;
        });
        var allowedMap = blockMap(allowedBlocks);
        var allowedItems = (items || []).filter(function (item) {
            return Boolean(allowedMap[item.paragraph_index]) && !item.has_objects;
        });
        if (mode === "revision") {
            ensureTrackRevisions(doc);
        }

        // 块间倒序 + 块内倒序：贴前的修改不会移动贴后项的位置。
        var groups = core.planBlockOps(allowedBlocks, allowedItems);
        var applied = 0;
        var appliedItems = [];
        var undoOps = [];
        var skipped = [];
        var located = { index: 0, exact: 0, cell: 0, fingerprint: 0 };
        var blockCache = {};
        var commentCache = { built: false, byTag: {} };

        withScreenUpdatingPaused(app, function () {
            groups.forEach(function (group) {
                var resolved = null;
                var resolvedAttempted = false;
                var workingBlock = Object.assign({}, group.block);
                // 删除修订快照的原始故事区映射：快照本身会被清空，但同一批次的
                // 其余项仍要按它还原 raw 上下文，避免把 WPS 计入故事区的 <w:del> 当错位。
                var rawSnapshot = group.block &&
                    group.block.raw_text != null &&
                    Array.isArray(group.block.u16_map) &&
                    group.block.u16_map.length > 1
                    ? { raw_text: group.block.raw_text, u16_map: group.block.u16_map }
                    : null;
                function carryRawSnapshot(block) {
                    if (rawSnapshot) {
                        block.raw_text = rawSnapshot.raw_text;
                        block.u16_map = rawSnapshot.u16_map;
                    }
                    return block;
                }
                group.ops.forEach(function (op) {
                    var expected = core.normalizeComparable(op.item.original);
                    // 快路径：已有活批注且 Scope 通过上下文校验时直接写入并删除批注，完全跳过段落重定位。
                    if (op.item.type !== "insert" && (op.item._commentRef || op.item._commentTag)) {
                        var liveComment = findCommentForItem(doc, op.item, commentCache);
                        if (liveComment) {
                            try {
                                var liveScope = liveComment.Scope;
                                var scopeCheck = validateCommentScope(doc, workingBlock, op.item, liveScope);
                                if (liveScope && scopeCheck.ok) {
                                    var scopeStart = toNumber(liveScope.Start);
                                    var scopeRevised = String(op.revised == null ? "" : op.revised);
                                    liveScope.Text = scopeRevised;
                                    undoOps.push({
                                        start: scopeStart,
                                        end: scopeStart + scopeRevised.length,
                                        text: String(op.item.original || "")
                                    });
                                    applied += 1;
                                    appliedItems.push(op.item);
                                    located.comment_scope = (located.comment_scope || 0) + 1;
                                    try {
                                        liveComment.Delete();
                                    } catch (delErr) {
                                        // 批注删除失败不影响写入。
                                    }
                                    if (op.item._commentTag && commentCache.byTag) {
                                        delete commentCache.byTag[op.item._commentTag];
                                    }
                                    op.item._commentRef = null;
                                    op.item._commentTag = "";
                                    workingBlock = core.applyItemToBlockSnapshot(workingBlock, op.item);
                                    carryRawSnapshot(workingBlock);
                                    refreshResolvedRange(resolved);
                                    return;
                                }
                            } catch (scopeErr) {
                                // Scope 不可用时继续走块内定位。
                            }
                        }
                    }

                    if (!resolvedAttempted) {
                        resolvedAttempted = true;
                        resolved = resolveBlockRange(workingBlock, doc, blockCache);
                        if (resolved) {
                            located[resolved.via] = (located[resolved.via] || 0) + 1;
                        }
                    }
                    if (!resolved) {
                        skipped.push({ item: op.item, reason: "所在段落/单元格已变更，无法定位" });
                        return;
                    }
                    var base = resolved.start;
                    var relStart = core.mapCleanOffsetToRaw(workingBlock, op.item.start);
                    var relEnd = core.mapCleanOffsetToRaw(workingBlock, op.item.end);
                    if (relEnd < relStart) {
                        var swap = relStart;
                        relStart = relEnd;
                        relEnd = swap;
                    }
                    var sub = resolveItemSubRange(doc, workingBlock, resolved, op.item);
                    if (!sub) {
                        // 上下文锚点找不到目标：只读取算术区间用于诊断，绝不写入。
                        var diagStart = base + relStart;
                        var diagEnd = base + relEnd;
                        var diagText = null;
                        try {
                            diagText = rangeText(doc.Range(diagStart, diagEnd));
                        } catch (error) {
                            diagText = null;
                        }
                        if (diagText === null) {
                            skipped.push({ item: op.item, reason: "读取不到目标文本，已跳过" });
                        } else if (core.normalizeComparable(diagText) !== expected) {
                            skipped.push({
                                item: op.item,
                                reason:
                                    "原文已变更：期望「" +
                                    expected +
                                    "」，实际「" +
                                    core.normalizeComparable(diagText) +
                                    "」"
                            });
                        } else {
                            skipped.push({
                                item: op.item,
                                reason: "无法确认目标位置（上下文已变化），已跳过"
                            });
                        }
                        return;
                    }
                    var absStart = sub.start;
                    var absEnd = sub.end;
                    var target;
                    try {
                        target = doc.Range(absStart, absEnd);
                    } catch (error) {
                        skipped.push({ item: op.item, reason: "无法创建 Range" });
                        return;
                    }
                    var current = rangeText(target);
                    if (current === null) {
                        skipped.push({ item: op.item, reason: "读取不到目标文本，已跳过" });
                        return;
                    }
                    var normalizedCurrent = core.normalizeComparable(current);
                    var matchedCurrent =
                        normalizedCurrent === expected ||
                        (sub.via === "expanded" &&
                            core.normalizeComparable(stripStoryControl(current)) === expected);
                    if (!matchedCurrent) {
                        skipped.push({
                            item: op.item,
                            reason:
                                "原文已变更：期望「" +
                                expected +
                                "」，实际「" +
                                normalizedCurrent +
                                "」"
                        });
                        return;
                    }
                    try {
                        target.Text = op.revised;
                    } catch (error) {
                        skipped.push({ item: op.item, reason: "写入失败：" + error.message });
                        return;
                    }
                    // 反向操作按 UTF-16 长度记录；撤销时按 start 升序恢复。
                    undoOps.push({
                        start: sub.start,
                        end: sub.start + String(op.revised || "").length,
                        text: String(op.item.original || "")
                    });
                    applied += 1;
                    appliedItems.push(op.item);
                    removeCommentFromDoc(doc, op.item, commentCache);
                    workingBlock = core.applyItemToBlockSnapshot(workingBlock, op.item);
                    carryRawSnapshot(workingBlock);
                    refreshResolvedRange(resolved);
                });
            });
        });

        undoOps.sort(function (left, right) {
            return left.start - right.start;
        });
        if (applied > 0 && typeof window !== "undefined") {
            try {
                var selection = getApplication().Selection;
                if (selection && selection.Range) {
                    selection.Range.Select();
                }
            } catch (error) {
                // 重绘失败不影响已应用的修改。
            }
        }
        return {
            applied: applied,
            appliedItems: appliedItems,
            skipped: skipped,
            undoOps: undoOps,
            located: located
        };
    }

    function undoItems(undoOps) {
        var app = null;
        try { app = getApplication(); } catch (e) { app = null; }
        var doc = getActiveDocument();
        var applied = 0;
        var skipped = [];
        withScreenUpdatingPaused(app, function () {
            (undoOps || []).forEach(function (op) {
                var target;
                try {
                    target = doc.Range(op.start, op.end);
                } catch (error) {
                    skipped.push({ op: op, reason: "无法创建 Range" });
                    return;
                }
                try {
                    target.Text = String(op.text || "");
                    applied += 1;
                } catch (error) {
                    skipped.push({ op: op, reason: "写入失败：" + error.message });
                }
            });
        });
        return { applied: applied, skipped: skipped };
    }

    function getRevisionCount() {
        var doc = getActiveDocument();
        try {
            return toNumber(doc.Revisions.Count);
        } catch (error) {
            return 0;
        }
    }

    function getDocumentName() {
        try {
            return getActiveDocument().Name;
        } catch (error) {
            return "";
        }
    }

    // ------------------------------------------------------------------
    // 文档信息 / 修订开关
    // ------------------------------------------------------------------

    function getDocumentInfo() {
        var info = {
            name: "",
            full_name: "",
            saved: true,
            track_revisions: false,
            revision_count: 0,
            comment_count: 0
        };
        var doc = null;
        try {
            doc = getActiveDocument();
        } catch (error) {
            doc = null;
        }
        if (!doc) {
            return info;
        }
        try {
            if (doc.Name != null) {
                info.name = String(doc.Name);
            }
        } catch (error) {
            // 读取失败时保留默认值。
        }
        try {
            if (doc.FullName != null) {
                info.full_name = String(doc.FullName);
            }
        } catch (error) {
            // 读取失败时保留默认值。
        }
        try {
            if (doc.Saved != null) {
                info.saved = Boolean(doc.Saved);
            }
        } catch (error) {
            // 读取失败时保留默认值。
        }
        try {
            if (doc.TrackRevisions != null) {
                info.track_revisions = Boolean(doc.TrackRevisions);
            }
        } catch (error) {
            // 读取失败时保留默认值。
        }
        try {
            info.revision_count = toNumber(doc.Revisions.Count);
        } catch (error) {
            // 读取失败时保留默认值。
        }
        try {
            info.comment_count = toNumber(doc.Comments.Count);
        } catch (error) {
            // 读取失败时保留默认值。
        }
        return info;
    }

    function setTrackRevisions(enabled) {
        try {
            var doc = getActiveDocument();
            doc.TrackRevisions = Boolean(enabled);
            return true;
        } catch (error) {
            return false;
        }
    }

    // ------------------------------------------------------------------
    // WPS 批注：展示、失效检测、清理（只清理 zhproof 自己的标签批注）
    // ------------------------------------------------------------------

    function ensureCommentTagCache(doc, commentCache) {
        if (!commentCache) {
            return null;
        }
        if (commentCache.built) {
            return commentCache.byTag;
        }
        commentCache.built = true;
        commentCache.byTag = {};
        try {
            var comments = doc.Comments;
            if (!comments) {
                return commentCache.byTag;
            }
            var count = toNumber(comments.Count);
            for (var i = 1; i <= count; i += 1) {
                var comment = null;
                try {
                    comment = comments.Item(i);
                } catch (error) {
                    continue;
                }
                if (!comment) {
                    continue;
                }
                var text = rangeText(comment.Range);
                if (text === null) {
                    continue;
                }
                var extracted = core.extractCommentTag(text);
                if (extracted && !commentCache.byTag[extracted]) {
                    commentCache.byTag[extracted] = comment;
                }
            }
        } catch (error) {
            commentCache.byTag = {};
        }
        return commentCache.byTag;
    }

    function findCommentForItem(doc, item, commentCache) {
        if (!doc || !item) {
            return null;
        }
        if (item._commentRef) {
            var alive = null;
            try {
                alive = item._commentRef.Scope;
            } catch (error) {
                alive = null;
            }
            if (!alive) {
                try {
                    alive = item._commentRef.Range;
                } catch (error) {
                    alive = null;
                }
            }
            if (alive) {
                return item._commentRef;
            }
            item._commentRef = null;
        }
        var tag = item._commentTag;
        if (!tag) {
            return null;
        }
        if (commentCache) {
            var byTag = ensureCommentTagCache(doc, commentCache);
            return (byTag && byTag[tag]) || null;
        }
        try {
            var comments = doc.Comments;
            if (!comments) {
                return null;
            }
            var count = toNumber(comments.Count);
            for (var i = 1; i <= count; i += 1) {
                var comment = null;
                try {
                    comment = comments.Item(i);
                } catch (error) {
                    continue;
                }
                if (!comment) {
                    continue;
                }
                var text = rangeText(comment.Range);
                if (text === null) {
                    continue;
                }
                if (text.indexOf(tag) >= 0 || core.extractCommentTag(text) === tag) {
                    return comment;
                }
            }
        } catch (error) {
            return null;
        }
        return null;
    }

    function removeCommentFromDoc(doc, item, commentCache) {
        if (!doc || !item) {
            return false;
        }
        try {
            var comment = findCommentForItem(doc, item, commentCache);
            if (!comment) {
                return false;
            }
            try {
                comment.Delete();
            } catch (error) {
                return false;
            }
            if (item._commentTag && commentCache && commentCache.byTag) {
                delete commentCache.byTag[item._commentTag];
            }
            item._commentRef = null;
            item._commentTag = "";
            return true;
        } catch (error) {
            return false;
        }
    }

    function removeCommentForItem(item) {
        var doc = getActiveDocument();
        var comment = findCommentForItem(doc, item);
        if (!comment) {
            return false;
        }
        try {
            comment.Delete();
        } catch (error) {
            return false;
        }
        item._commentRef = null;
        item._commentTag = "";
        return true;
    }

    function removeCommentsForItems(items) {
        var app = null;
        try { app = getApplication(); } catch (e) { app = null; }
        var doc = getActiveDocument();
        var deleted = 0;
        var list = Array.isArray(items) ? items : [];
        if (!list.length) {
            return { deleted: 0 };
        }
        var commentCache = { built: false, byTag: {} };
        withScreenUpdatingPaused(app, function () {
            list.forEach(function (item) {
                if (removeCommentFromDoc(doc, item, commentCache)) {
                    deleted += 1;
                }
            });
        });
        return { deleted: deleted };
    }

    function clearProofComments() {
        var app = null;
        try { app = getApplication(); } catch (e) { app = null; }
        var doc = getActiveDocument();
        var deleted = 0;
        var comments = null;
        try {
            comments = doc.Comments;
        } catch (error) {
            comments = null;
        }
        if (!comments) {
            return { deleted: 0 };
        }
        withScreenUpdatingPaused(app, function () {
            var count = toNumber(comments.Count);
            for (var i = count; i >= 1; i -= 1) {
                var comment = null;
                try {
                    comment = comments.Item(i);
                } catch (error) {
                    continue;
                }
                if (!comment) {
                    continue;
                }
                var text = rangeText(comment.Range);
                if (text === null || !core.extractCommentTag(text)) {
                    continue;
                }
                try {
                    comment.Delete();
                    deleted += 1;
                } catch (error) {
                    // 单条删除失败不影响其他批注。
                }
            }
        });
        return { deleted: deleted };
    }

    function addCommentsForItems(blocks, items) {
        var app = null;
        try { app = getApplication(); } catch (e) { app = null; }
        var doc = getActiveDocument();
        var comments = null;
        try {
            comments = doc.Comments;
        } catch (error) {
            comments = null;
        }
        if (!comments || typeof comments.Add !== "function") {
            throw new Error("当前 WPS 版本不支持批注功能（Comments.Add 不可用），无法添加校对批注。");
        }
        var map = blockMap(blocks);
        var added = 0;
        var skipped = 0;
        var failed = 0;
        var blockCache = {};
        var commentCache = { built: false, byTag: {} };
        // 先固定展示编号，再按“块范围降序 → 块内 start 降序 → 编号降序”处理。
        // 每插入一个 <w:commentReference/> 只会让它后面的故事区位置后移，
        // 倒序处理才能让更靠前的批注仍然按原坐标命中目标。
        var entries = [];
        (items || []).forEach(function (item, idx) {
            entries.push({ item: item, num: idx + 1 });
        });
        function entryBlockStart(entry) {
            var entryBlock = entry.item ? map[entry.item.paragraph_index] : null;
            return entryBlock ? Number(entryBlock.range_start || 0) : -Infinity;
        }
        entries.sort(function (left, right) {
            var leftBlockStart = entryBlockStart(left);
            var rightBlockStart = entryBlockStart(right);
            if (leftBlockStart !== rightBlockStart) {
                return rightBlockStart - leftBlockStart;
            }
            var leftStart = left.item ? Number(left.item.start) || 0 : -Infinity;
            var rightStart = right.item ? Number(right.item.start) || 0 : -Infinity;
            if (leftStart !== rightStart) {
                return rightStart - leftStart;
            }
            return right.num - left.num;
        });
        withScreenUpdatingPaused(app, function () {
            entries.forEach(function (entry) {
                var item = entry.item;
                var num = entry.num;
                if (!item) {
                    skipped += 1;
                    return;
                }
                var existing = findCommentForItem(doc, item, commentCache);
                if (existing) {
                    if (!item._commentRef) {
                        item._commentRef = existing;
                    }
                    skipped += 1;
                    return;
                }
                var block = map[item.paragraph_index];
                if (!block) {
                    skipped += 1;
                    return;
                }
                var resolved = resolveBlockRange(block, doc, blockCache);
                if (!resolved) {
                    skipped += 1;
                    return;
                }
                try {
                    var targetRange;
                    if (block.has_objects || item.has_objects) {
                        var blockLength = Math.max(1, Number(block.original_length || block.text.length || 1));
                        targetRange = doc.Range(resolved.start, resolved.start + blockLength);
                    } else {
                        var sub = resolveItemSubRange(doc, block, resolved, item);
                        if (sub) {
                            var subStart = sub.start;
                            var subEnd = sub.end;
                            if (subEnd <= subStart) {
                                // 零长度插入点：在故事区内扩 1 个字符，批注才看得见。
                                var storyStart = toNumber(resolved.range.Start);
                                var storyEnd =
                                    resolved.range.End != null &&
                                    toNumber(resolved.range.End) > storyStart
                                        ? toNumber(resolved.range.End)
                                        : storyStart +
                                          Math.max(
                                              String(block.text || "").length,
                                              Number(block.original_length) || 0
                                          ) +
                                          16;
                                if (subStart + 1 <= storyEnd) {
                                    subEnd = subStart + 1;
                                } else if (subStart - 1 >= storyStart) {
                                    subStart = subStart - 1;
                                } else {
                                    subEnd = subStart + 1;
                                }
                            }
                            targetRange = doc.Range(subStart, subEnd);
                        } else if (item.type === "insert") {
                            // 插入项没有可锚定的原文时退回算术区间（仍只扩 1 个字符）。
                            var relStart = core.mapCleanOffsetToRaw(block, item.start);
                            var relEnd = Math.max(relStart, core.mapCleanOffsetToRaw(block, item.end));
                            var totalLength = Math.max(
                                1,
                                Number(block.original_length || block.text.length || 1)
                            );
                            if (relEnd === relStart) {
                                var widened = Math.min(relStart + 1, totalLength);
                                if (widened > relStart) {
                                    relEnd = widened;
                                } else if (relStart > 0) {
                                    relEnd = relStart;
                                    relStart = Math.max(0, relStart - 1);
                                } else {
                                    relEnd = relStart + 1;
                                }
                            }
                            targetRange = doc.Range(resolved.start + relStart, resolved.start + relEnd);
                        } else {
                            // 找不到经过校验的子区间：宁可不加批注，也绝不贴到错误的字上。
                            failed += 1;
                            return;
                        }
                    }
                    var commentObj = comments.Add(targetRange, core.formatProofComment(item, num));
                    item._commentTag = core.COMMENT_TAG_PREFIX + num + "】";
                    item._commentRef = commentObj;
                    item._commentIndex = num;
                    if (commentCache.built && commentCache.byTag) {
                        commentCache.byTag[item._commentTag] = commentObj;
                    }
                    // comments.Add 会向故事区插入 \u0005：刷新实时 Range 并失效同段文本缓存，供后续更靠前条目重新读取。
                    refreshResolvedRange(resolved);
                    added += 1;
                } catch (error) {
                    // 单条失败不中断整批批注。
                    failed += 1;
                }
            });
        });
        return { added: added, skipped: skipped, failed: failed };
    }

    // ------------------------------------------------------------------
    // 单条应用：优先用临时批注的 Scope 精确定位，失败再退回 L1/L2 块内定位。
    // ------------------------------------------------------------------

    function applySingleItem(blocks, item, mode) {
        mode = mode || "revision";
        var app = null;
        try { app = getApplication(); } catch (e) { app = null; }
        var doc = getActiveDocument();
        var map = blockMap(blocks);
        var block = item ? map[item.paragraph_index] : null;
        if (
            !item ||
            item.fixable === false ||
            item.has_objects ||
            (block && block.has_objects) ||
            typeof item.revised !== "string"
        ) {
            return {
                applied: 0,
                skipped: [{ item: item, reason: "含对象或不可自动应用" }],
                undoOps: [],
                via: "blocked"
            };
        }
        if (mode === "revision") {
            ensureTrackRevisions(doc);
        }
        var scopeResult = withScreenUpdatingPaused(app, function () {
            var comment = null;
            try {
                comment = findCommentForItem(doc, item);
            } catch (error) {
                comment = null;
            }
            if (comment) {
                try {
                    var scope = comment.Scope;
                    var singleScopeCheck = validateCommentScope(doc, block, item, scope);
                    if (scope && singleScopeCheck.ok) {
                        var absStart = toNumber(scope.Start);
                        var revised = String(item.revised == null ? "" : item.revised);
                        scope.Text = revised;
                        var undoOp = {
                            start: absStart,
                            end: absStart + revised.length,
                            text: String(item.original == null ? "" : item.original)
                        };
                        try {
                            comment.Delete();
                        } catch (deleteError) {
                            // 批注删除失败不影响已写入的修改。
                        }
                        item._commentRef = null;
                        item._commentTag = "";
                        return {
                            applied: 1,
                            skipped: [],
                            undoOps: [undoOp],
                            located: { comment_scope: 1 },
                            via: "comment_scope"
                        };
                    }
                } catch (error) {
                    // Scope 读取或写入失败时退回常规块内定位。
                }
            }
            return null;
        });
        if (scopeResult) {
            return scopeResult;
        }
        var result = applyItems(blocks, [item], mode);
        result.via = "block_range";
        return result;
    }

    // ------------------------------------------------------------------
    // 科学性审校批注：只插入批注，绝不修改文档正文（Range.Text 从不赋值）。
    // ------------------------------------------------------------------

    function addCandidateRange(candidates, range) {
        if (!range) {
            return;
        }
        var start = toNumber(range.Start);
        var end = toNumber(range.End);
        for (var i = 0; i < candidates.length; i += 1) {
            if (toNumber(candidates[i].Start) === start && toNumber(candidates[i].End) === end) {
                return;
            }
        }
        candidates.push(range);
    }

    function findParagraphBlockByOrdinal(blocks, ordinal) {
        var seen = 0;
        for (var i = 0; i < (blocks || []).length; i += 1) {
            var block = blocks[i];
            if (!block || block.kind === "table_cell") {
                continue;
            }
            if (!String(block.text == null ? "" : block.text).trim()) {
                continue;
            }
            seen += 1;
            if (seen === ordinal) {
                return block;
            }
        }
        return null;
    }

    // 真实 WPS 的 range.Text 不含 <w:del> / <w:commentReference>（\u0005）等隐藏字符，
    // 但 Range.Start/End 仍按含这些字符的故事区坐标计数。候选范围存在隐藏字符时，
    // 按“前缀可见长度”二分把可见文本偏移映射回故事区坐标，避免审校批注/定位整体漂移。
    function mapVisibleRangeToStory(doc, candidateRange, visibleText, startIndex, endIndex) {
        var base = toNumber(candidateRange.Start);
        var span = toNumber(candidateRange.End) - base;
        if (span <= 0 || visibleText.length >= span) {
            return { start: base + startIndex, end: base + endIndex };
        }
        function prefixLength(pos) {
            try {
                var prefixText = rangeText(doc.Range(base, pos));
                return prefixText === null ? 0 : stripStoryControl(prefixText).length;
            } catch (error) {
                return 0;
            }
        }
        function boundary(visibleCount) {
            var lo = base;
            var hi = base + span;
            while (lo < hi) {
                var mid = Math.floor((lo + hi) / 2);
                if (prefixLength(mid) >= visibleCount) {
                    hi = mid;
                } else {
                    lo = mid + 1;
                }
            }
            return lo;
        }
        var storyEnd = boundary(endIndex);
        var storyStart = storyEnd;
        if (endIndex > startIndex) {
            storyStart = Math.max(base, boundary(startIndex + 1) - 1);
        }
        return { start: storyStart, end: storyEnd };
    }

    function findAnchorSubRange(doc, candidateRange, anchorText) {
        if (!candidateRange) {
            return null;
        }
        var text = rangeText(candidateRange);
        if (text === null || text === "") {
            return null;
        }
        var anchor = String(anchorText == null ? "" : anchorText);
        if (!anchor) {
            return null;
        }
        var index = text.indexOf(anchor);
        if (index >= 0) {
            var mapped = mapVisibleRangeToStory(
                doc, candidateRange, text, index, index + anchor.length
            );
            return doc.Range(mapped.start, mapped.end);
        }
        // 忽略空白差异的兜底：去掉全部空白后匹配，再映射回原文 UTF-16 偏移。
        var normalizedText = "";
        var indexMap = [];
        for (var i = 0; i < text.length; i += 1) {
            var ch = text.charAt(i);
            if (/\s/.test(ch)) {
                continue;
            }
            normalizedText += ch;
            indexMap.push(i);
        }
        var normalizedAnchor = anchor.replace(/\s+/g, "");
        if (!normalizedAnchor) {
            return null;
        }
        var hit = normalizedText.indexOf(normalizedAnchor);
        if (hit < 0) {
            return null;
        }
        var startRel = indexMap[hit];
        var lastIndex = hit + normalizedAnchor.length - 1;
        var endRel = indexMap[lastIndex] + 1;
        var mappedFallback = mapVisibleRangeToStory(doc, candidateRange, text, startRel, endRel);
        return doc.Range(mappedFallback.start, mappedFallback.end);
    }

    function scanCollectionForAnchor(doc, collection, anchorText) {
        if (!collection) {
            return null;
        }
        var count = 0;
        try {
            count = toNumber(collection.Count);
        } catch (error) {
            return null;
        }
        for (var i = 1; i <= count; i += 1) {
            var item = null;
            try {
                item = collection.Item(i);
            } catch (error) {
                continue;
            }
            var range = null;
            try {
                range = item && item.Range;
            } catch (error) {
                range = null;
            }
            if (!range) {
                continue;
            }
            var matched = findAnchorSubRange(doc, range, anchorText);
            if (matched) {
                return matched;
            }
        }
        return null;
    }

    function locateReviewCommentRange(doc, reviewComment, blocks) {
        var rc = reviewComment || {};
        var targetId = String(rc.target_id == null ? "" : rc.target_id).trim();
        var anchorText = rc.anchor_text == null ? "" : String(rc.anchor_text);
        var candidates = [];

        var cellMatch = targetId.match(/^T(\d+):R(\d+):C(\d+)$/i);
        var tableMatch = cellMatch ? null : targetId.match(/^T(\d+)$/i);
        var paraMatch = cellMatch || tableMatch ? null : targetId.match(/^P(\d+)$/i);

        if (cellMatch) {
            var tableIndex = toNumber(cellMatch[1]);
            var rowIndex = toNumber(cellMatch[2]);
            var colIndex = toNumber(cellMatch[3]);
            var cellRange = null;
            try {
                var table = doc.Tables.Item(tableIndex);
                try {
                    var cell = table.Cell(rowIndex, colIndex);
                    cellRange = cell && cell.Range;
                } catch (error) {
                    cellRange = null;
                }
                if (!cellRange) {
                    try {
                        var row = table.Rows.Item(rowIndex);
                        var fallbackCell = row.Cells.Item(colIndex);
                        cellRange = fallbackCell && fallbackCell.Range;
                    } catch (error) {
                        cellRange = null;
                    }
                }
            } catch (error) {
                cellRange = null;
            }
            addCandidateRange(candidates, cellRange);
        } else if (tableMatch) {
            try {
                var onlyTable = doc.Tables.Item(toNumber(tableMatch[1]));
                addCandidateRange(candidates, onlyTable && onlyTable.Range);
            } catch (error) {
                // 表格不存在或不可用。
            }
        } else if (paraMatch) {
            var pNum = toNumber(paraMatch[1]);
            if (blocks && blocks.length) {
                // Python 侧 P### 只给非空正文段落编号，先按 blocks 的非空段落序号匹配。
                var ordinalBlock = findParagraphBlockByOrdinal(blocks, pNum);
                if (ordinalBlock) {
                    var ordinalResolved = resolveBlockRange(ordinalBlock, doc);
                    if (ordinalResolved && ordinalResolved.range) {
                        addCandidateRange(candidates, ordinalResolved.range);
                    }
                }
                for (var bi = 0; bi < blocks.length; bi += 1) {
                    var numberedBlock = blocks[bi];
                    if (
                        numberedBlock &&
                        numberedBlock.kind !== "table_cell" &&
                        toNumber(numberedBlock.paragraph_number) === pNum &&
                        String(numberedBlock.text == null ? "" : numberedBlock.text).trim()
                    ) {
                        var numberedResolved = resolveBlockRange(numberedBlock, doc);
                        if (numberedResolved && numberedResolved.range) {
                            addCandidateRange(candidates, numberedResolved.range);
                        }
                        break;
                    }
                }
            }
            try {
                var directParagraph = doc.Paragraphs.Item(pNum);
                addCandidateRange(candidates, directParagraph && directParagraph.Range);
            } catch (error) {
                // 段落集合不可用时忽略。
            }
        }

        // 1) 目标范围内精确匹配 anchor_text。
        if (anchorText) {
            for (var c = 0; c < candidates.length; c += 1) {
                var hitRange = findAnchorSubRange(doc, candidates[c], anchorText);
                if (hitRange) {
                    return { range: hitRange, via: "anchor" };
                }
            }
        }
        // Fallback 1：整个目标段落/单元格。
        if (candidates.length) {
            return { range: candidates[0], via: "target" };
        }
        // Fallback 2：全文档段落与表格扫描 anchor_text。
        if (anchorText) {
            var globalHit = null;
            try {
                globalHit = scanCollectionForAnchor(doc, doc.Paragraphs, anchorText);
            } catch (error) {
                globalHit = null;
            }
            if (!globalHit) {
                try {
                    globalHit = scanCollectionForAnchor(doc, doc.Tables, anchorText);
                } catch (error) {
                    globalHit = null;
                }
            }
            if (globalHit) {
                return { range: globalHit, via: "global" };
            }
        }
        // Fallback 3：首段或文档开头。
        var fallbackRange = null;
        try {
            var firstParagraph = doc.Paragraphs.Item(1);
            if (firstParagraph && firstParagraph.Range) {
                fallbackRange = firstParagraph.Range;
            }
        } catch (error) {
            fallbackRange = null;
        }
        if (!fallbackRange) {
            try {
                var docEnd = toNumber(doc.Content.End);
                var startEnd = Math.min(1, docEnd);
                if (startEnd <= 0) {
                    startEnd = 1;
                }
                fallbackRange = doc.Range(0, startEnd);
            } catch (error) {
                fallbackRange = null;
            }
        }
        return { range: fallbackRange, via: "fallback_start" };
    }

    function addReviewComments(reviewComments, blocks) {
        var app = null;
        try { app = getApplication(); } catch (e) { app = null; }
        var doc = getActiveDocument();
        var comments = null;
        try {
            comments = doc.Comments;
        } catch (error) {
            comments = null;
        }
        if (!comments || typeof comments.Add !== "function") {
            throw new Error("当前 WPS 版本不支持批注功能（Comments.Add 不可用），无法添加审校批注。");
        }
        var added = 0;
        var failed = 0;
        var fallbacks = 0;
        withScreenUpdatingPaused(app, function () {
            (reviewComments || []).forEach(function (rc) {
                var entry = rc || {};
                try {
                    var located = locateReviewCommentRange(doc, entry, blocks);
                    if (!located || !located.range) {
                        failed += 1;
                        return;
                    }
                    var text =
                        "【" + (entry.category || "审校意见") + "】" +
                        String(entry.comment == null ? "" : entry.comment);
                    if (located.via === "fallback_start") {
                        fallbacks += 1;
                        text =
                            "[未精确定位：" +
                            (entry.target_id == null ? "" : entry.target_id) +
                            (entry.anchor_text ? " " + entry.anchor_text : "") +
                            "] " +
                            text;
                    }
                    comments.Add(located.range, text);
                    added += 1;
                } catch (error) {
                    failed += 1;
                }
            });
        });
        return { added: added, failed: failed, fallbacks: fallbacks };
    }

    function locateReviewComment(reviewComment, blocks) {
        var doc = getActiveDocument();
        var located = locateReviewCommentRange(doc, reviewComment, blocks);
        var range = located && located.range;
        if (!range) {
            return false;
        }
        try {
            range.Select();
        } catch (error) {
            // 选中失败不影响定位结果。
        }
        return located.via !== "fallback_start";
    }

    root.ZhProofWps = {
        getApplication: getApplication,
        getActiveDocument: getActiveDocument,
        collectBlocks: collectBlocks,
        resolveBlockRange: resolveBlockRange,
        resolveItemSubRange: resolveItemSubRange,
        refreshResolvedRange: refreshResolvedRange,
        validateCommentScope: validateCommentScope,
        sliceSameBlockLeft: sliceSameBlockLeft,
        sliceSameBlockRight: sliceSameBlockRight,
        highlightPreview: highlightPreview,
        clearHighlights: clearHighlights,
        locateItem: locateItem,
        applyItems: applyItems,
        applySingleItem: applySingleItem,
        undoItems: undoItems,
        getRevisionCount: getRevisionCount,
        getDocumentName: getDocumentName,
        getDocumentInfo: getDocumentInfo,
        setTrackRevisions: setTrackRevisions,
        addCommentsForItems: addCommentsForItems,
        findCommentForItem: findCommentForItem,
        removeCommentForItem: removeCommentForItem,
        removeCommentsForItems: removeCommentsForItems,
        clearProofComments: clearProofComments,
        locateReviewCommentRange: locateReviewCommentRange,
        addReviewComments: addReviewComments,
        locateReviewComment: locateReviewComment
    };

    if (typeof module === "object" && module.exports) {
        module.exports = root.ZhProofWps;
    }
})(typeof window !== "undefined" ? window : globalThis);
