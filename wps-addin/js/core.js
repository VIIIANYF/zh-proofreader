(function (root, factory) {
    var api = factory();
    if (typeof module === "object" && module.exports) {
        module.exports = api;
    }
    root.ZhProofCore = api;
})(typeof window !== "undefined" ? window : globalThis, function () {
    "use strict";

    // 将 Python 侧按 Unicode 码点计算的偏移转换为 WPS Range 使用的 UTF-16 偏移。
    function cpToU16Offset(text, offset) {
        if (!text) {
            return 0;
        }
        var chars = Array.from(text);
        var safe = Math.max(0, Math.min(Number(offset) || 0, chars.length));
        return chars.slice(0, safe).join("").length;
    }

    function cpLength(text) {
        return Array.from(String(text == null ? "" : text)).length;
    }

    // 段落短于该长度时不用首尾指纹，只接受完全一致，避免把相似短句认错。
    var FINGERPRINT_MIN_LENGTH = 20;
    var FINGERPRINT_WINDOW = 12;

    // 只去尾部段落/单元格标记，不动正文空白（校对可能就是要改空格）。
    function normalizeComparable(text) {
        return String(text == null ? "" : text).replace(/[\r\n\u0007]+$/g, "");
    }

    function blockFingerprint(text) {
        var normalized = normalizeComparable(text);
        return {
            text: normalized,
            length: normalized.length,
            head: normalized.slice(0, FINGERPRINT_WINDOW),
            tail: normalized.slice(-FINGERPRINT_WINDOW)
        };
    }

    function matchesFingerprint(expected, current) {
        var want = normalizeComparable(
            typeof expected === "string" ? expected : expected && expected.text
        );
        var got = normalizeComparable(current);
        if (got === want) {
            return true;
        }
        // 短段落不可指纹化：宁可放弃定位，也不要写到相似的另一段上。
        if (want.length < FINGERPRINT_MIN_LENGTH) {
            return false;
        }
        var head = want.slice(0, FINGERPRINT_WINDOW);
        var tail = want.slice(-FINGERPRINT_WINDOW);
        if (got.length < head.length + tail.length) {
            return false;
        }
        return got.slice(0, head.length) === head && got.slice(-tail.length) === tail;
    }

    /**
     * 单条应用后原地重映射：
     * - 更新被编辑 block 的 text / range_end；
     * - 同 block 中位于编辑点之后的 item 偏移；
     * - 文档中位于该 block 之后的 block 绝对 Range 偏移；
     * - 删除被应用项，保留其余待应用项。
     */
    function remapAfterApply(blocks, items, applied, revisionMode) {
        var resultBlocks = (blocks || []).map(function (block) {
            return Object.assign({}, block);
        });
        var resultItems = (items || []).filter(function (item) {
            return item !== applied;
        }).map(function (item) {
            return Object.assign({}, item);
        });
        if (!applied) {
            return { blocks: resultBlocks, items: resultItems };
        }
        var blockIndex = applied.paragraph_index;
        var appliedBlock = null;
        for (var i = 0; i < resultBlocks.length; i += 1) {
            if (resultBlocks[i].index === blockIndex) {
                appliedBlock = resultBlocks[i];
                break;
            }
        }
        if (!appliedBlock) {
            return { blocks: resultBlocks, items: resultItems };
        }
        var start = Math.max(0, Number(applied.start) || 0);
        var end = Math.max(start, Number(applied.end) || 0);
        var before = cpLength(applied.original);
        var after = cpLength(applied.revised);
        var originalU16 = String(applied.original == null ? "" : applied.original).length;
        var revisedU16 = String(applied.revised == null ? "" : applied.revised).length;
        // 依据 WPS 修订模式实测：Paragraph.Range.Text 返回逻辑文本，
        // 可见长度变化与普通模式一致，所以 delta 不做特殊化。
        var deltaCp = after - before;
        var deltaU16 = revisedU16 - originalU16;
        void revisionMode;

        var chars = Array.from(String(appliedBlock.text || ""));
        start = Math.min(start, chars.length);
        end = Math.min(end, chars.length);
        var replacement = Array.from(String(applied.revised == null ? "" : applied.revised));
        // 两种模式的可见文本一致：都是“把 [start, end) 换成 revised”。
        chars.splice.apply(chars, [start, end - start].concat(replacement));
        appliedBlock.text = chars.join("");
        appliedBlock.range_start = Number(appliedBlock.range_start || 0);
        appliedBlock.range_end = appliedBlock.range_start + String(appliedBlock.text).length;
        appliedBlock.original_length = String(appliedBlock.text).length;
        if (Object.prototype.hasOwnProperty.call(appliedBlock, "original_range_end")) {
            appliedBlock.original_range_end = appliedBlock.range_end;
        }
        var appliedFingerprint = blockFingerprint(appliedBlock.text);
        appliedBlock.head = appliedFingerprint.head;
        appliedBlock.tail = appliedFingerprint.tail;
        appliedBlock.u16_map = null;
        appliedBlock.raw_text = null;

        resultItems = resultItems.filter(function (item) {
            if (item.paragraph_index !== blockIndex) {
                return true;
            }
            var itemStart = Number(item.start) || 0;
            var itemEnd = Number(item.end) || 0;
            if (itemStart >= end) {
                item.start = itemStart + deltaCp;
                item.end = itemEnd + deltaCp;
                return true;
            }
            if (itemEnd <= start) {
                return true;
            }
            return false;
        });

        resultBlocks.forEach(function (block) {
            if (block.index === blockIndex) {
                return;
            }
            if (Number(block.range_start || 0) > Number(appliedBlock.range_start || 0)) {
                block.range_start = Number(block.range_start || 0) + deltaU16;
                block.range_end = Number(block.range_end || 0) + deltaU16;
                if (Object.prototype.hasOwnProperty.call(block, "original_range_end")) {
                    block.original_range_end = Number(block.original_range_end || 0) + deltaU16;
                }
            }
        });
        return { blocks: resultBlocks, items: resultItems };
    }

    /**
     * 单条应用后的块快照：与 remapAfterApply 相同的码点偏移语义，
     * 返回浅拷贝，不修改原 block。
     */
    function applyItemToBlockSnapshot(block, item) {
        var source = block || {};
        var result = Object.assign({}, source);
        var chars = Array.from(String(source.text || ""));
        var start = Math.max(0, Number(item && item.start) || 0);
        var end = Math.max(start, Number(item && item.end) || 0);
        start = Math.min(start, chars.length);
        end = Math.min(end, chars.length);
        var revised = item && item.revised != null ? item.revised : "";
        var replacement = Array.from(String(revised));
        chars.splice.apply(chars, [start, end - start].concat(replacement));
        result.text = chars.join("");
        result.range_end = Number(result.range_start || 0) + String(result.text).length;
        result.original_length = String(result.text).length;
        if (Object.prototype.hasOwnProperty.call(result, "original_range_end")) {
            result.original_range_end = result.range_end;
        }
        var fingerprint = blockFingerprint(result.text);
        result.head = fingerprint.head;
        result.tail = fingerprint.tail;
        result.u16_map = null;
        result.raw_text = null;
        return result;
    }

    function isFixable(item) {
        return item && item.fixable !== false && typeof item.revised === "string";
    }

    function groupItems(items) {
        var grouped = {};
        (items || []).forEach(function (item) {
            var key = item.paragraph_index;
            if (!grouped[key]) {
                grouped[key] = [];
            }
            grouped[key].push(item);
        });
        return grouped;
    }

    function planApply(block, items) {
        var base = Number((block && block.range_start) || 0);
        var ops = [];
        (items || []).forEach(function (item) {
            if (!isFixable(item)) {
                return;
            }
            if (item.start === item.end && !item.revised) {
                return;
            }
            var u16Start = cpToU16Offset(block.text, item.start);
            var u16End = cpToU16Offset(block.text, item.end);
            if (u16End < u16Start) {
                var swap = u16Start;
                u16Start = u16End;
                u16End = swap;
            }
            ops.push({
                blockIndex: block.index,
                block: block,
                // u16Start/u16End 是“块内相对偏移”，应用时用实时的块起点重新相加，
                // 不依赖这里算出的绝对 start/end。
                u16Start: u16Start,
                u16End: u16End,
                start: base + u16Start,
                end: base + u16End,
                revised: String(item.revised || ""),
                item: item
            });
        });
        ops.sort(function (left, right) {
            return (right.start - left.start) || (right.end - left.end);
        });
        return ops;
    }

    function planApplyAll(blocks, items) {
        var blockMap = {};
        (blocks || []).forEach(function (block) {
            blockMap[block.index] = block;
        });
        var grouped = groupItems(items);
        var ops = [];
        Object.keys(grouped).forEach(function (index) {
            var block = blockMap[index];
            if (!block) {
                return;
            }
            ops = ops.concat(planApply(block, grouped[index]));
        });
        ops.sort(function (left, right) {
            return (right.start - left.start) || (right.end - left.end);
        });
        return ops;
    }

    /**
     * 按块分组：块间按 range_start 降序，块内按 start 降序。
     * 应用时逐块重新定位并取实时 Range.Start，块内从后往前写。
     */
    function planBlockOps(blocks, items) {
        var blockMap = {};
        (blocks || []).forEach(function (block) {
            blockMap[block.index] = block;
        });
        var grouped = groupItems(items);
        var groups = [];
        Object.keys(grouped).forEach(function (index) {
            var block = blockMap[index];
            if (!block) {
                return;
            }
            var ops = planApply(block, grouped[index]);
            if (!ops.length) {
                return;
            }
            groups.push({ block: block, ops: ops });
        });
        groups.sort(function (left, right) {
            return Number(right.block.range_start || 0) - Number(left.block.range_start || 0);
        });
        return groups;
    }

    function absoluteRange(block, item) {
        var base = Number((block && block.range_start) || 0);
        var start = base + cpToU16Offset(block.text, item.start);
        var end = base + cpToU16Offset(block.text, item.end);
        return { start: start, end: Math.max(start, end) };
    }

    function selectedFixable(items) {
        return (items || []).filter(function (item) {
            return item._selected !== false && isFixable(item);
        });
    }

    function summarize(items) {
        var result = { total: 0, ai: 0, rule: 0, fixable: 0, selected: 0 };
        (items || []).forEach(function (item) {
            result.total += 1;
            if (item.source === "ai") {
                result.ai += 1;
            } else if (item.source === "rule") {
                result.rule += 1;
            }
            if (isFixable(item)) {
                result.fixable += 1;
            }
            if (item._selected !== false) {
                result.selected += 1;
            }
        });
        return result;
    }

    // WPS 批注标签：只有带此前缀的批注才是 zhproof 自己创建的，清理时只删这些。
    var COMMENT_TAG_PREFIX = "【zhproof #";

    // 从批注文本中提取 zhproof 标签（如 "【zhproof #1】"），非 zhproof 批注返回空串。
    // 兼容完整格式 "【zhproof #1｜AI校对】..." 与简写 "【zhproof #1】"。
    function extractCommentTag(text) {
        var value = String(text == null ? "" : text);
        var leading = value.match(/^【zhproof #(\d+)/);
        if (leading) {
            return COMMENT_TAG_PREFIX + leading[1] + "】";
        }
        var embedded = value.match(/【zhproof #\d+】/);
        return embedded ? embedded[0] : "";
    }

    // 批注气泡里的理由尽量短：折叠空白、去首尾标点、剔除空洞的填充语，
    // 超过 maxChars 个 Unicode 码点时截断并补省略号。
    var COMMENT_REASON_MAX_CHARS = 20;
    var REASON_EDGE_PUNCT = /^[\s\u00b7\u2010-\u2027\u2030-\u205e\u3000-\u303f\uff01-\uff0f\uff1a-\uff20\uff3b-\uff40\uff5b-\uff65!-\/:-@\[-`{-~]+|[\s\u00b7\u2010-\u2027\u2030-\u205e\u3000-\u303f\uff01-\uff0f\uff1a-\uff20\uff3b-\uff40\uff5b-\uff65!-\/:-@\[-`{-~]+$/g;

    function trimCommentReason(reason, maxChars) {
        var limit = Number(maxChars);
        if (!isFinite(limit) || limit < 1) {
            limit = COMMENT_REASON_MAX_CHARS;
        }
        limit = Math.floor(limit);
        var value = String(reason == null ? "" : reason).replace(/\s+/g, " ").trim();
        value = value.replace(REASON_EDGE_PUNCT, "").trim();
        var compact = value.replace(/\s+/g, "");
        // 这类填充语没有信息量，不能占满批注气泡（含中英文空格差异）。
        if (compact === "AI校对建议" || compact === "校对建议") {
            return "";
        }
        var chars = Array.from(value);
        if (chars.length > limit) {
            return chars.slice(0, limit - 1).join("") + "…";
        }
        return value;
    }

    // 生成写入 WPS 批注的展示文本。
    function formatProofComment(item, index) {
        var entry = item || {};
        var cat = entry.category || (entry.source === "rule" ? "规则" : "AI校对");
        var reason = trimCommentReason(entry.reason, COMMENT_REASON_MAX_CHARS);
        var note = String(entry.note || "").trim();
        if (entry.fixable === false || entry.has_objects) {
            return (
                "【zhproof #" + index + "｜仅提示】" +
                (reason || "请人工核对") +
                (note ? "\n" + note : "")
            );
        }
        var orig = entry.type === "insert" ? "（插入）" : String(entry.original || "");
        var rev = entry.type === "delete" ? "（删除）" : String(entry.revised || "");
        return (
            "【zhproof #" + index + "｜" + cat + "】建议「" + orig + "」→「" + rev + "」" +
            (reason ? "\n理由：" + reason : "") +
            (note ? "\n" + note : "")
        );
    }

    // 干净文本（已剔除修订删除内容）的码点偏移 → 实时 WPS Range 的原始 UTF-16 偏移。
    // 没有 u16_map 时与旧的 cpToU16Offset 行为完全一致。
    function mapCleanOffsetToRaw(block, cpOffset) {
        if (block && Array.isArray(block.u16_map) && block.u16_map.length > 0) {
            var idx = Math.max(0, Math.min(Number(cpOffset) || 0, block.u16_map.length - 1));
            return block.u16_map[idx];
        }
        return cpToU16Offset(block ? block.text : "", cpOffset);
    }

    return {
        FINGERPRINT_MIN_LENGTH: FINGERPRINT_MIN_LENGTH,
        FINGERPRINT_WINDOW: FINGERPRINT_WINDOW,
        COMMENT_TAG_PREFIX: COMMENT_TAG_PREFIX,
        cpToU16Offset: cpToU16Offset,
        cpLength: cpLength,
        normalizeComparable: normalizeComparable,
        blockFingerprint: blockFingerprint,
        matchesFingerprint: matchesFingerprint,
        remapAfterApply: remapAfterApply,
        applyItemToBlockSnapshot: applyItemToBlockSnapshot,
        groupItems: groupItems,
        planApply: planApply,
        planApplyAll: planApplyAll,
        planBlockOps: planBlockOps,
        absoluteRange: absoluteRange,
        selectedFixable: selectedFixable,
        summarize: summarize,
        extractCommentTag: extractCommentTag,
        trimCommentReason: trimCommentReason,
        formatProofComment: formatProofComment,
        mapCleanOffsetToRaw: mapCleanOffsetToRaw
    };
});
