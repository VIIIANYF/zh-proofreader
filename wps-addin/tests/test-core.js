"use strict";

const assert = require("assert");
const core = require("../js/core.js");

// Unicode 码点 → UTF-16 偏移
assert.strictEqual(core.cpToU16Offset("abc", 1), 1);
assert.strictEqual(core.cpToU16Offset("中文字", 2), 2);
assert.strictEqual(core.cpToU16Offset("😀a", 1), 2);
assert.strictEqual(core.cpToU16Offset("😀a", 2), 3);

const block = { index: 0, text: "abc", range_start: 100 };
const items = [
    { start: 1, end: 2, revised: "X", fixable: true, paragraph_index: 0 },
    { start: 0, end: 0, revised: "Y", fixable: true, paragraph_index: 0 },
    { start: 2, end: 3, revised: "", fixable: true, paragraph_index: 0 },
    { start: 0, end: 1, revised: "ignored", fixable: false, paragraph_index: 0 }
];
const ops = core.planApply(block, items);
assert.deepStrictEqual(
    ops.map((op) => [op.start, op.end, op.revised]),
    [
        [102, 103, ""],
        [101, 102, "X"],
        [100, 100, "Y"]
    ]
);

const all = core.planApplyAll([block], items);
assert.strictEqual(all.length, 3);

const grouped = core.groupItems(items);
assert.strictEqual(grouped[0].length, 4);

const fixable = core.selectedFixable(items);
assert.strictEqual(fixable.length, 3);
items[0]._selected = false;
assert.strictEqual(core.selectedFixable(items).length, 2);

const summary = core.summarize([
    { source: "ai", fixable: true, revised: "x", _selected: true },
    { source: "rule", fixable: false, revised: "", _selected: true }
]);
assert.deepStrictEqual(summary, { total: 2, ai: 1, rule: 1, fixable: 1, selected: 2 });

// 单条应用后的偏移重映射：保留其他项，不整体清空。
const remapBlocks = [
    { index: 0, text: "abcd", range_start: 10, range_end: 14 },
    { index: 1, text: "ef", range_start: 20, range_end: 22 }
];
const appliedItem = { paragraph_index: 0, start: 1, end: 2, original: "b", revised: "XX", fixable: true };
const remapItems = [
    appliedItem,
    { paragraph_index: 0, start: 2, end: 3, original: "c", revised: "C", fixable: true },
    { paragraph_index: 0, start: 0, end: 1, original: "a", revised: "A", fixable: true },
    { paragraph_index: 1, start: 0, end: 1, original: "e", revised: "E", fixable: true }
];
const remapped = core.remapAfterApply(remapBlocks, remapItems, appliedItem);
assert.strictEqual(remapped.blocks[0].text, "aXXcd");
assert.strictEqual(remapped.blocks[0].range_end, 15);
assert.strictEqual(remapped.blocks[1].range_start, 21);
assert.strictEqual(remapped.blocks[1].range_end, 23);
assert.strictEqual(remapped.items.length, 3);
const remappedAfter = remapped.items.find((item) => item.original === "c");
assert.strictEqual(remappedAfter.start, 3);
assert.strictEqual(remappedAfter.end, 4);
const remappedBefore = remapped.items.find((item) => item.original === "a");
assert.strictEqual(remappedBefore.start, 0);
const remappedLater = remapped.items.find((item) => item.original === "e");
assert.strictEqual(remappedLater.start, 0);

// 修订模式：可见文本与普通模式一致（被删原文不计入 Range.Text），
// 依据 COM 实测 track=True/backward 得到 012XX456Y89，可见长度 10→11。
const revisionRemapped = core.remapAfterApply(
    remapBlocks,
    remapItems,
    appliedItem,
    true
);
assert.strictEqual(revisionRemapped.blocks[0].text, "aXXcd");
assert.strictEqual(revisionRemapped.blocks[0].range_end, 15);
assert.strictEqual(revisionRemapped.blocks[1].range_start, 21);
const revisionAfter = revisionRemapped.items.find((item) => item.original === "c");
assert.strictEqual(revisionAfter.start, 3);
assert.strictEqual(revisionAfter.end, 4);

// 修订模式下同一 block 的连续应用：同长度替换不产生位移。
const sequentialBlocks = [{ index: 0, text: "abcdef", range_start: 0, range_end: 6 }];
const first = { paragraph_index: 0, start: 1, end: 2, original: "b", revised: "B", fixable: true };
const second = { paragraph_index: 0, start: 3, end: 4, original: "d", revised: "D", fixable: true };
const sequential = core.remapAfterApply(sequentialBlocks, [first, second], first, true);
assert.strictEqual(sequential.blocks[0].text, "aBcdef");
assert.strictEqual(sequential.items[0].start, 3);
assert.strictEqual(core.planApply(sequential.blocks[0], sequential.items)[0].start, 3);

// remapAfterApply 应用后同步刷新长度、指纹并清空修订映射，且不修改入参。
const snapshotText = "一二三四五六七八九十甲乙丙丁戊己庚辛壬癸";
const linkedBlock = {
    index: 0,
    text: snapshotText,
    range_start: 100,
    range_end: 120,
    original_range_end: 120,
    original_length: 20,
    head: "旧首",
    tail: "旧尾",
    u16_map: [0, 1, 2],
    raw_text: "原始故事区"
};
const snapshotItem = { paragraph_index: 0, start: 10, end: 12, original: "甲乙", revised: "子丑寅", fixable: true };
const snapshotRemap = core.remapAfterApply([linkedBlock], [snapshotItem], snapshotItem);
const snapshotRemapBlock = snapshotRemap.blocks[0];
const snapshotExpectedText = snapshotText.slice(0, 10) + "子丑寅" + snapshotText.slice(12);
assert.strictEqual(snapshotRemapBlock.text, snapshotExpectedText);
assert.strictEqual(snapshotRemapBlock.range_end, 100 + snapshotExpectedText.length);
assert.strictEqual(snapshotRemapBlock.original_range_end, snapshotRemapBlock.range_end);
assert.strictEqual(snapshotRemapBlock.original_length, snapshotExpectedText.length);
const snapshotFingerprint = core.blockFingerprint(snapshotExpectedText);
assert.strictEqual(snapshotRemapBlock.head, snapshotFingerprint.head);
assert.strictEqual(snapshotRemapBlock.tail, snapshotFingerprint.tail);
assert.strictEqual(snapshotRemapBlock.u16_map, null);
assert.strictEqual(snapshotRemapBlock.raw_text, null);
assert.strictEqual(linkedBlock.text, snapshotText);
assert.strictEqual(linkedBlock.original_length, 20);
assert.strictEqual(linkedBlock.head, "旧首");
assert.deepStrictEqual(linkedBlock.u16_map, [0, 1, 2]);
assert.strictEqual(linkedBlock.raw_text, "原始故事区");

// applyItemToBlockSnapshot：替换返回浅拷贝，不改原 block。
const snapshotBase = Object.assign({ extra: "keep" }, linkedBlock);
const snapshotReplaced = core.applyItemToBlockSnapshot(snapshotBase, snapshotItem);
assert.notStrictEqual(snapshotReplaced, snapshotBase);
assert.strictEqual(snapshotReplaced.text, snapshotExpectedText);
assert.strictEqual(snapshotReplaced.range_end, 100 + snapshotExpectedText.length);
assert.strictEqual(snapshotReplaced.original_range_end, snapshotReplaced.range_end);
assert.strictEqual(snapshotReplaced.original_length, snapshotExpectedText.length);
const replacedFingerprint = core.blockFingerprint(snapshotExpectedText);
assert.strictEqual(snapshotReplaced.head, replacedFingerprint.head);
assert.strictEqual(snapshotReplaced.tail, replacedFingerprint.tail);
assert.strictEqual(snapshotReplaced.u16_map, null);
assert.strictEqual(snapshotReplaced.raw_text, null);
assert.strictEqual(snapshotReplaced.extra, "keep");
assert.strictEqual(snapshotBase.text, snapshotText);
assert.strictEqual(snapshotBase.original_length, 20);
assert.strictEqual(snapshotBase.head, "旧首");
assert.deepStrictEqual(snapshotBase.u16_map, [0, 1, 2]);
assert.strictEqual(snapshotBase.raw_text, "原始故事区");

// applyItemToBlockSnapshot：插入（start === end）与 emoji 的码点偏移语义。
const snapshotInserted = core.applyItemToBlockSnapshot(
    snapshotBase,
    { paragraph_index: 0, start: 2, end: 2, original: "", revised: "【新】", type: "insert", fixable: true }
);
const insertedExpectedText = snapshotText.slice(0, 2) + "【新】" + snapshotText.slice(2);
assert.strictEqual(snapshotInserted.text, insertedExpectedText);
assert.strictEqual(snapshotInserted.range_end, 100 + insertedExpectedText.length);
assert.strictEqual(snapshotInserted.original_range_end, snapshotInserted.range_end);
assert.strictEqual(snapshotInserted.original_length, insertedExpectedText.length);
const insertedFingerprint = core.blockFingerprint(insertedExpectedText);
assert.strictEqual(snapshotInserted.head, insertedFingerprint.head);
assert.strictEqual(snapshotInserted.tail, insertedFingerprint.tail);
assert.strictEqual(snapshotInserted.u16_map, null);
assert.strictEqual(snapshotInserted.raw_text, null);
assert.strictEqual(snapshotBase.text, snapshotText);

const emojiBlock = {
    index: 1,
    text: "a😀b",
    range_start: 0,
    range_end: 4,
    original_range_end: 4,
    original_length: 4,
    u16_map: [9],
    raw_text: "原始"
};
const emojiSnapshot = core.applyItemToBlockSnapshot(
    emojiBlock,
    { paragraph_index: 1, start: 1, end: 2, original: "😀", revised: "中", fixable: true }
);
assert.strictEqual(emojiSnapshot.text, "a中b");
assert.strictEqual(emojiSnapshot.range_end, 3);
assert.strictEqual(emojiSnapshot.original_range_end, 3);
assert.strictEqual(emojiSnapshot.original_length, 3);
assert.strictEqual(emojiSnapshot.u16_map, null);
assert.strictEqual(emojiSnapshot.raw_text, null);
assert.strictEqual(emojiBlock.text, "a😀b");

// ---------------------------------------------------------------------------
// v0.4.0：校对批注展示文本、标签识别与“干净偏移 → 实时 Range 偏移”映射
// ---------------------------------------------------------------------------

assert.strictEqual(core.COMMENT_TAG_PREFIX, "【zhproof #");

// formatProofComment：可一键应用的替换项。
assert.strictEqual(
    core.formatProofComment(
        { source: "rule", original: "abc", revised: "abd", reason: " 错别字 ", note: " 参见规则 R1 ", fixable: true },
        3
    ),
    "【zhproof #3｜规则】建议「abc」→「abd」\n理由：错别字\n参见规则 R1"
);
assert.strictEqual(
    core.formatProofComment({ source: "ai", original: "x", revised: "y", fixable: true }, 1),
    "【zhproof #1｜AI校对】建议「x」→「y」"
);
// 插入 / 删除类型用占位说明代替空的原文 / 修订。
assert.strictEqual(
    core.formatProofComment({ type: "insert", revised: "新增", fixable: true }, 2),
    "【zhproof #2｜AI校对】建议「（插入）」→「新增」"
);
assert.strictEqual(
    core.formatProofComment({ type: "delete", original: "删掉", revised: "ignored", fixable: true }, 3),
    "【zhproof #3｜AI校对】建议「删掉」→「（删除）」"
);
// 不可自动应用 / 含对象：仅提示，不展示替换建议；理由为空时用“请人工核对”。
assert.strictEqual(
    core.formatProofComment({ fixable: false, source: "ai", reason: " 请人工核对 ", note: " 上下文不足 " }, 4),
    "【zhproof #4｜仅提示】请人工核对\n上下文不足"
);
assert.strictEqual(
    core.formatProofComment({ has_objects: true, source: "rule", reason: "", note: "" }, 5),
    "【zhproof #5｜仅提示】请人工核对"
);

// extractCommentTag：完整格式、简写、内嵌标签；非 zhproof 批注返回空串。
assert.strictEqual(core.extractCommentTag("【zhproof #12｜AI校对】建议「a」→「b」"), "【zhproof #12】");
assert.strictEqual(core.extractCommentTag("【zhproof #7】仅提示"), "【zhproof #7】");
assert.strictEqual(core.extractCommentTag("前缀【zhproof #3】后缀"), "【zhproof #3】");
assert.strictEqual(core.extractCommentTag("【审校意见】样本量偏小，请核对。"), "");
assert.strictEqual(core.extractCommentTag("作者批注：请勿改动。"), "");
assert.strictEqual(core.extractCommentTag(""), "");
assert.strictEqual(core.extractCommentTag(null), "");

// mapCleanOffsetToRaw：有 u16_map 时按码点索引查表（越界钳制），否则退回 cpToU16Offset。
const mappedBlock = { text: "甲乙戊己", u16_map: [0, 1, 4, 5, 6] };
assert.strictEqual(core.mapCleanOffsetToRaw(mappedBlock, 0), 0);
assert.strictEqual(core.mapCleanOffsetToRaw(mappedBlock, 1), 1);
assert.strictEqual(core.mapCleanOffsetToRaw(mappedBlock, 2), 4);
assert.strictEqual(core.mapCleanOffsetToRaw(mappedBlock, 4), 6);
assert.strictEqual(core.mapCleanOffsetToRaw(mappedBlock, 999), 6);
assert.strictEqual(core.mapCleanOffsetToRaw(mappedBlock, -5), 0);
assert.strictEqual(
    core.mapCleanOffsetToRaw({ text: "😀a" }, 1),
    core.cpToU16Offset("😀a", 1)
);
assert.strictEqual(core.mapCleanOffsetToRaw({ text: "😀a" }, 1), 2);
assert.strictEqual(core.mapCleanOffsetToRaw({ text: "abc", u16_map: [] }, 2), 2);
assert.strictEqual(core.mapCleanOffsetToRaw(null, 2), 0);

// ---------------------------------------------------------------------------
// v0.4.1：批注理由精简（<=20 码点、去首尾标点与空洞填充语）
// ---------------------------------------------------------------------------

assert.strictEqual(typeof core.trimCommentReason, "function");
// 短理由原样保留（只折叠空白、去首尾标点）。
assert.strictEqual(core.trimCommentReason("  错别字  "), "错别字");
assert.strictEqual(core.trimCommentReason("，错别字。"), "错别字");
assert.strictEqual(core.trimCommentReason("语意  重复"), "语意 重复");
// 填充语没有信息量：去掉后为空。
assert.strictEqual(core.trimCommentReason("AI 校对建议"), "");
assert.strictEqual(core.trimCommentReason("AI校对建议"), "");
assert.strictEqual(core.trimCommentReason(" 校对建议 "), "");
assert.strictEqual(core.trimCommentReason("   "), "");
assert.strictEqual(core.trimCommentReason(null), "");
// 恰好 20 个码点不截断。
const twenty = "一二三四五六七八九十一二三四五六七八九十";
assert.strictEqual(Array.from(twenty).length, 20);
assert.strictEqual(core.trimCommentReason(twenty), twenty);
// 超过 20 个码点：截到 19 个码点 + "…"（总长 20）。
const longReason = "一二三四五六七八九十甲乙丙丁戊己庚辛壬癸子丑";
assert.strictEqual(Array.from(longReason).length, 22);
const trimmedLong = Array.from(longReason).slice(0, 19).join("") + "…";
assert.strictEqual(core.trimCommentReason(longReason), trimmedLong);
assert.strictEqual(Array.from(core.trimCommentReason(longReason)).length, 20);
// 按 Unicode 码点计数：emoji 算 1 个，不会截坏代理对。
assert.strictEqual(core.trimCommentReason("😀".repeat(21)), "😀".repeat(19) + "…");
// 自定义上限。
assert.strictEqual(core.trimCommentReason("自定义上限", 4), "自定义…");

// formatProofComment 使用精简后的理由：超长理由被截断。
assert.strictEqual(
    core.formatProofComment(
        { source: "ai", original: "x", revised: "y", reason: longReason, fixable: true },
        8
    ),
    "【zhproof #8｜AI校对】建议「x」→「y」\n理由：" + trimmedLong
);
// 填充语理由不占气泡：可应用项省略“理由：”行，仅提示项回退“请人工核对”。
assert.strictEqual(
    core.formatProofComment(
        { source: "rule", original: "a", revised: "b", reason: "AI 校对建议", fixable: true },
        9
    ),
    "【zhproof #9｜规则】建议「a」→「b」"
);
assert.strictEqual(
    core.formatProofComment({ source: "ai", fixable: false, reason: "校对建议" }, 10),
    "【zhproof #10｜仅提示】请人工核对"
);
// 标签前缀仍可被 extractCommentTag 识别。
assert.strictEqual(
    core.extractCommentTag(core.formatProofComment({ source: "ai", original: "x", revised: "y", reason: longReason, fixable: true }, 11)),
    "【zhproof #11】"
);

console.log("core tests OK");
