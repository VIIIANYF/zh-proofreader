"use strict";

const assert = require("assert");

// 模拟 WPS 全局对象，验证文档读取与应用计划。
global.window = global;
require("../js/core.js");

// 模拟文档文本：Range(start,end).Text 从区间表切片，用于校验“原文是否已变更”。
let textRanges = [];
function textAt(start, end) {
    for (const entry of textRanges) {
        if (start >= entry.start && end <= entry.end) {
            return entry.text.slice(start - entry.start, end - entry.start);
        }
    }
    return "";
}

function makeParagraph(start, end, text) {
    return {
        Start: start,
        End: end,
        Text: text,
        HighlightColorIndex: 0,
        Select: function () {}
    };
}

const paragraphs = [
    makeParagraph(0, 3, "abc"),
    makeParagraph(4, 8, "defg")
];

const edits = [];
const fakeDoc = {
    Paragraphs: {
        Count: 2,
        Item: function (index) {
            return { Range: paragraphs[index - 1] };
        }
    },
    Range: function (start, end) {
        return {
            Start: start,
            End: end,
            HighlightColorIndex: 0,
            Select: function () {},
            get Text() {
                return textAt(start, end);
            },
            set Text(value) {
                edits.push({ start: start, end: end, value: value });
                // 真实 WPS 的段落文本与 Range.End 会随写入实时变化。
                const paragraph = paragraphs.find((item) => start >= item.Start && end <= item.End);
                if (paragraph) {
                    const localStart = start - paragraph.Start;
                    const localEnd = end - paragraph.Start;
                    paragraph.Text =
                        paragraph.Text.slice(0, localStart) + value + paragraph.Text.slice(localEnd);
                    paragraph.End = paragraph.Start + paragraph.Text.length;
                    textRanges = [{ start: paragraph.Start, end: paragraph.End, text: paragraph.Text }];
                }
            }
        };
    }
};

global.window.Application = {
    ActiveDocument: fakeDoc,
    Selection: {
        Range: {
            Start: 1,
            End: 2,
            Select: function () {}
        }
    }
};

const wps = require("../js/wps-api.js");

const full = wps.collectBlocks("full");
assert.strictEqual(full.blocks.length, 2);
assert.strictEqual(full.blocks[0].text, "abc");
assert.strictEqual(full.blocks[1].text, "defg");
assert.strictEqual(full.blocks[0].range_start, 0);
assert.deepStrictEqual(full.tables, []);

const selected = wps.collectBlocks("selection");
assert.strictEqual(selected.blocks.length, 1);
assert.strictEqual(selected.blocks[0].text, "abc");

textRanges = [{ start: 0, end: 3, text: "abc" }];
const block = { index: 0, text: "abc", range_start: 0, paragraph_number: 1 };
const applied = wps.applyItems(
    [block],
    [
        { paragraph_index: 0, start: 1, end: 2, original: "b", revised: "B", fixable: true },
        { paragraph_index: 0, start: 3, end: 3, original: "", revised: "!", fixable: true }
    ],
    "suggest"
);
assert.strictEqual(applied.applied, 2);
assert.strictEqual(applied.skipped.length, 0);
assert.strictEqual(applied.undoOps.length, 2);
// 块内倒序：先写 position 3，再写 position 1。
assert.deepStrictEqual(edits, [
    { start: 3, end: 3, value: "!" },
    { start: 1, end: 2, value: "B" }
]);
edits.length = 0;
assert.strictEqual(wps.undoItems(applied.undoOps).applied, 2);
assert.ok(edits.length > 0);

// 表格、页眉页脚与内联对象边界测试。
function makeCell(start, end, text, row, col) {
    return {
        RowIndex: row,
        ColumnIndex: col,
        Range: makeParagraph(start, end, text)
    };
}

const tableCells = {
    1: [makeCell(31, 35, "表头一\r\u0007", 1, 1), makeCell(36, 40, "表头二\r\u0007", 1, 2)],
    2: [makeCell(41, 45, "既使\r\u0007", 2, 1), makeCell(46, 50, "正常\r\u0007", 2, 2)]
};
const richEdits = [];
const richParagraphs = [
    makeParagraph(0, 6, "页眉内容\r"),
    makeParagraph(10, 20, "正文段落\r"),
    makeParagraph(35, 40, "表内段落\r"),
    makeParagraph(75, 95, "前面X后面\r")
];
const inlineShapes = {
    Count: 1,
    Item: function () {
        return { Range: { Start: 77, End: 78 } };
    }
};
richParagraphs[3].InlineShapes = inlineShapes;
const richDoc = {
    Content: { Start: 0, End: 100 },
    Sections: {
        Count: 1,
        Item: function () {
            return {
                Headers: { Count: 1, Item: function () { return { Range: { Start: 0, End: 6 } }; } },
                Footers: { Count: 1, Item: function () { return { Range: { Start: 0, End: 0 } }; } }
            };
        }
    },
    Tables: {
        Count: 1,
        Item: function () {
            return {
                Range: { Start: 30, End: 70 },
                Rows: {
                    Count: 2,
                    Item: function (row) {
                        return {
                            Cells: {
                                Count: 2,
                                Item: function (col) {
                                    return tableCells[row][col - 1];
                                }
                            }
                        };
                    }
                },
                Columns: { Count: 2 }
            };
        }
    },
    Paragraphs: {
        Count: richParagraphs.length,
        Item: function (index) {
            return { Range: richParagraphs[index - 1] };
        }
    },
    Range: function (start, end) {
        return {
            Start: start,
            End: end,
            HighlightColorIndex: 0,
            Select: function () {},
            get Text() {
                return textAt(start, end);
            },
            set Text(value) {
                richEdits.push({ start: start, end: end, value: value });
            }
        };
    }
};
global.window.Application.ActiveDocument = richDoc;
// 表格单元格“表头一”位于 31..35（含尾部 \r\u0007）。
textRanges = [{ start: 31, end: 35, text: "表头一\r\u0007" }];
const boundary = wps.collectBlocks("full");
assert.strictEqual(boundary.tables.length, 1);
assert.deepStrictEqual(boundary.tables[0].data, [["表头一", "表头二"], ["既使", "正常"]]);
assert.strictEqual(boundary.blocks.length, 6);
assert.strictEqual(boundary.blocks[0].kind, "paragraph");
assert.strictEqual(boundary.blocks[0].text, "正文段落");
assert.strictEqual(boundary.blocks.filter(function (block) { return block.kind === "table_cell"; }).length, 4);
assert.strictEqual(boundary.blocks.filter(function (block) { return block.kind === "table_cell"; })[0].table_index, 1);
assert.strictEqual(boundary.blocks[boundary.blocks.length - 1].has_objects, true);
assert.strictEqual(boundary.blocks[boundary.blocks.length - 1].text, "前面⟦图片1⟧后面");
assert.strictEqual(boundary.blocks[boundary.blocks.length - 1].object_labels[0], "图片");
assert.ok(!boundary.blocks.some(function (block) { return block.text === "页眉内容" || block.text === "表内段落"; }));
assert.strictEqual(
    wps.applyItems(
        [boundary.blocks[boundary.blocks.length - 1]],
        [{ paragraph_index: boundary.blocks[boundary.blocks.length - 1].index, start: 2, end: 3, revised: "Y", fixable: true }],
        "suggest"
    ).applied,
    0
);
assert.deepStrictEqual(richEdits, []);

const cellBlock = boundary.blocks.filter(function (block) { return block.kind === "table_cell"; })[0];
assert.strictEqual(
    wps.applyItems(
        [cellBlock],
        [{ paragraph_index: cellBlock.index, start: 0, end: 3, original: "表头一", revised: "表头X", fixable: true }],
        "suggest"
    ).applied,
    1
);
assert.deepStrictEqual(richEdits, [
    { start: cellBlock.range_start, end: cellBlock.range_start + 3, value: "表头X" }
]);

// ===========================================================================
// v0.4.0：批注生命周期、Comment.Scope 单条应用、修订保护与审校批注
// ===========================================================================

// 共享的批注集合模拟：删除后的批注再读 Scope/Range 会抛错（与 COM 失效对象一致）。
function attachCommentsApi(state) {
    const api = {
        get Count() {
            return state.comments.length;
        },
        Item: function (index) {
            return state.comments[index - 1];
        },
        Add: function (range, text) {
            const comment = {
                Id: state.nextId++,
                _text: text,
                _scope: range,
                _deleted: false,
                author: "zhproof",
                get Scope() {
                    if (this._deleted) {
                        throw new Error("批注已删除");
                    }
                    return this._scope;
                },
                get Range() {
                    if (this._deleted) {
                        throw new Error("批注已删除");
                    }
                    return { Start: this._scope.Start, End: this._scope.End, Text: text };
                },
                Delete: function () {
                    if (this._deleted) {
                        throw new Error("批注已删除");
                    }
                    this._deleted = true;
                    const idx = state.comments.indexOf(this);
                    if (idx >= 0) {
                        state.comments.splice(idx, 1);
                    }
                }
            };
            state.comments.push(comment);
            return comment;
        }
    };
    return api;
}

// 单段落文档：用于批注生命周期、applySingleItem 与 getDocumentInfo。
function makeCommentHarness(text) {
    const state = { edits: [], comments: [], selects: [], nextId: 1, trackRevisions: false };
    function makeRange(start, end) {
        return {
            Start: start,
            End: end,
            HighlightColorIndex: 0,
            Select: function () {
                state.selects.push({ start: start, end: end });
            },
            get Text() {
                return text.slice(start, end);
            },
            set Text(value) {
                state.edits.push({ start: start, end: end, value: value });
            }
        };
    }
    const paragraphRange = makeRange(0, text.length);
    const commentsApi = attachCommentsApi(state);
    const doc = {
        Name: "proof-demo.docx",
        FullName: "sample/proof-demo.docx",
        Saved: false,
        TrackRevisions: false,
        Revisions: { Count: 2 },
        Comments: commentsApi,
        Paragraphs: {
            Count: 1,
            Item: function () {
                return { Range: paragraphRange };
            }
        },
        Range: makeRange
    };
    global.window.Application = {
        ActiveDocument: doc,
        Selection: { Range: { Start: 0, End: 0, Select: function () {} } }
    };
    return { state, doc, commentsApi };
}

// 1) addCommentsForItems 生成带标签的批注；clearProofComments 只删 zhproof 批注。
{
    const h = makeCommentHarness("abc def");
    const doc = h.doc;
    // 预置：作者批注 + 审校意见（都不是 zhproof 标签批注，清理时必须保留）。
    h.commentsApi.Add(doc.Range(0, 1), "作者批注：请确认此处改动。");
    h.commentsApi.Add(doc.Range(0, 1), "【审校意见】样本量偏小，请核对。");
    const blocks = [{ index: 0, kind: "paragraph", text: "abc def", range_start: 0, range_end: 7, paragraph_number: 1 }];
    const items = [
        { paragraph_index: 0, start: 0, end: 0, original: "", revised: "X", fixable: true, source: "ai", reason: "补字" },
        { paragraph_index: 0, start: 4, end: 7, original: "def", revised: "DEF", fixable: true, source: "rule", category: "规则", reason: "统一大小写" },
        { paragraph_index: 0, start: 1, end: 2, original: "b", fixable: false, source: "ai", reason: "请人工核对上下文" }
    ];
    assert.deepStrictEqual(wps.addCommentsForItems(blocks, items), { added: 3, skipped: 0, failed: 0 });
    assert.strictEqual(doc.Comments.Count, 5);
    assert.strictEqual(items[0]._commentTag, "【zhproof #1】");
    assert.strictEqual(items[1]._commentTag, "【zhproof #2】");
    assert.strictEqual(items[2]._commentTag, "【zhproof #3】");
    assert.strictEqual(items[0]._commentIndex, 1);
    assert.strictEqual(items[1]._commentIndex, 2);
    assert.strictEqual(items[2]._commentIndex, 3);
    assert.ok(items[0]._commentRef && items[1]._commentRef && items[2]._commentRef);
    const zhComments = h.state.comments.slice(2);
    // v0.4.1 起同段批注倒序添加（插入批注引用不影响更靠前的坐标），
    // 因此集合顺序与 items 顺序相反；展示编号仍按 items 顺序固定为 #1/#2/#3。
    const byTag = (tag) => zhComments.find((c) => c._text.indexOf(tag) === 0);
    const comment1 = byTag("【zhproof #1");
    const comment2 = byTag("【zhproof #2");
    const comment3 = byTag("【zhproof #3");
    assert.ok(comment1 && comment2 && comment3);
    assert.strictEqual(comment1._text, "【zhproof #1｜AI校对】建议「」→「X」\n理由：补字");
    assert.strictEqual(comment1._scope.Start, 0);
    assert.strictEqual(comment1._scope.End, 1);
    assert.strictEqual(comment2._text, "【zhproof #2｜规则】建议「def」→「DEF」\n理由：统一大小写");
    assert.strictEqual(comment2._scope.Start, 4);
    assert.strictEqual(comment2._scope.End, 7);
    assert.strictEqual(comment3._text, "【zhproof #3｜仅提示】请人工核对上下文");
    assert.strictEqual(comment3._scope.Start, 1);
    assert.strictEqual(comment3._scope.End, 2);
    // 已有有效批注的项再次添加时跳过，不重复创建。
    assert.deepStrictEqual(wps.addCommentsForItems(blocks, items), { added: 0, skipped: 3, failed: 0 });
    assert.strictEqual(doc.Comments.Count, 5);
    // 只删带 zhproof 标签的批注，作者/审校批注原样保留。
    assert.deepStrictEqual(wps.clearProofComments(), { deleted: 3 });
    assert.strictEqual(doc.Comments.Count, 2);
    assert.strictEqual(doc.Comments.Item(1).Range.Text, "作者批注：请确认此处改动。");
    assert.strictEqual(doc.Comments.Item(2).Range.Text, "【审校意见】样本量偏小，请核对。");
    assert.strictEqual(zhComments[0]._deleted, true);
    assert.deepStrictEqual(wps.clearProofComments(), { deleted: 0 });
    assert.strictEqual(doc.Comments.Count, 2);
    // 清理后可以重新添加；removeCommentForItem 能单独删除并清空引用。
    assert.deepStrictEqual(wps.addCommentsForItems(blocks, [items[0]]), { added: 1, skipped: 0, failed: 0 });
    assert.strictEqual(doc.Comments.Count, 3);
    assert.strictEqual(wps.removeCommentForItem(items[0]), true);
    assert.strictEqual(doc.Comments.Count, 2);
    assert.strictEqual(items[0]._commentRef, null);
    assert.strictEqual(items[0]._commentTag, "");
}

// 2) applySingleItem：默认修订模式，经 Comment.Scope 定位写入并自动删除临时批注。
{
    const text = "hello world";
    const h = makeCommentHarness(text);
    const doc = h.doc;
    const blocks = [{ index: 0, kind: "paragraph", text: text, range_start: 0, range_end: text.length, paragraph_number: 1 }];
    const item = { paragraph_index: 0, start: 6, end: 11, original: "world", revised: "there", fixable: true, source: "ai", reason: "替换" };
    assert.deepStrictEqual(wps.addCommentsForItems(blocks, [item]), { added: 1, skipped: 0, failed: 0 });
    assert.strictEqual(doc.Comments.Count, 1);
    assert.strictEqual(doc.TrackRevisions, false);
    assert.strictEqual(h.state.edits.length, 0);
    const result = wps.applySingleItem(blocks, item);
    assert.strictEqual(result.via, "comment_scope");
    assert.strictEqual(result.applied, 1);
    assert.deepStrictEqual(result.located, { comment_scope: 1 });
    assert.deepStrictEqual(result.skipped, []);
    assert.deepStrictEqual(result.undoOps, [{ start: 6, end: 11, text: "world" }]);
    assert.strictEqual(doc.TrackRevisions, true);
    assert.deepStrictEqual(h.state.edits, [{ start: 6, end: 11, value: "there" }]);
    assert.strictEqual(doc.Comments.Count, 0);
    assert.strictEqual(item._commentRef, null);
    assert.strictEqual(item._commentTag, "");
    // 含对象 / 不可自动应用：blocked，不写入。
    const blocked = wps.applySingleItem(blocks, { paragraph_index: 0, start: 0, end: 1, original: "h", revised: "H", fixable: false });
    assert.strictEqual(blocked.via, "blocked");
    assert.strictEqual(blocked.applied, 0);
    assert.strictEqual(blocked.skipped.length, 1);
    assert.strictEqual(blocked.skipped[0].reason, "含对象或不可自动应用");
    assert.deepStrictEqual(blocked.undoOps, []);
    assert.strictEqual(h.state.edits.length, 1);
    // 没有批注时退回块内定位。
    const fallback = wps.applySingleItem(
        blocks,
        { paragraph_index: 0, start: 0, end: 5, original: "hello", revised: "hi", fixable: true },
        "suggest"
    );
    assert.strictEqual(fallback.via, "block_range");
    assert.strictEqual(fallback.applied, 1);
    assert.deepStrictEqual(h.state.edits[1], { start: 0, end: 5, value: "hi" });
    // getDocumentInfo：字段齐全且取值正确。
    assert.deepStrictEqual(wps.getDocumentInfo(), {
        name: "proof-demo.docx",
        full_name: "sample/proof-demo.docx",
        saved: false,
        track_revisions: true,
        revision_count: 2,
        comment_count: 0
    });
    assert.strictEqual(wps.setTrackRevisions(false), true);
    assert.strictEqual(doc.TrackRevisions, false);
    assert.strictEqual(wps.getDocumentInfo().track_revisions, false);
    assert.strictEqual(wps.setTrackRevisions(true), true);
    assert.strictEqual(doc.TrackRevisions, true);
}

// 3) 已接受修订守卫：WPS 把 wdRevisionDelete(Type 2) 文本计入 Range.Text 时剔除，
//    并按 u16_map 精确定位；WPS 本就返回逻辑文本时保持原样、u16_map = null。
function makeRevisionHarness(paragraphText, revisions, base) {
    const startBase = base == null ? 100 : base;
    const state = { edits: [], selects: [], trackRevisions: false };
    function makeRange(start, end) {
        return {
            Start: start,
            End: end,
            HighlightColorIndex: 0,
            Select: function () {
                state.selects.push({ start: start, end: end });
            },
            get Text() {
                return paragraphText.slice(start - startBase, end - startBase);
            },
            set Text(value) {
                state.edits.push({ start: start, end: end, value: value });
            }
        };
    }
    const paragraphRange = makeRange(startBase, startBase + paragraphText.length);
    paragraphRange.Revisions = {
        Count: revisions.length,
        Item: function (index) {
            return revisions[index - 1];
        }
    };
    const doc = {
        Name: "revision-demo.docx",
        Content: { Start: 0, End: startBase + paragraphText.length + 50 },
        Tables: { Count: 0, Item: function () { return null; } },
        Paragraphs: {
            Count: 1,
            Item: function () {
                return { Range: paragraphRange };
            }
        },
        TrackRevisions: false,
        Range: makeRange
    };
    global.window.Application = {
        ActiveDocument: doc,
        Selection: { Range: { Start: 0, End: 0, Select: function () {} } }
    };
    return { state, doc };
}

{
    // 模拟 WPS 把被删除的“丙丁”也放进了 paragraph.Range.Text。
    const rawText = "甲乙丙丁戊己庚辛壬癸";
    const h = makeRevisionHarness(rawText, [
        { Type: 2, Range: { Start: 102, End: 104, Text: "丙丁" } },
        { Type: 1, Range: { Start: 106, End: 107, Text: "庚" } }
    ]);
    const collected = wps.collectBlocks("full");
    assert.strictEqual(collected.blocks.length, 1);
    const b = collected.blocks[0];
    assert.strictEqual(b.text, "甲乙戊己庚辛壬癸");
    assert.deepStrictEqual(b.u16_map, [0, 1, 4, 5, 6, 7, 8, 9, 10]);
    assert.strictEqual(b.has_revisions, true);
    assert.strictEqual(b.original_length, 10);
    assert.strictEqual(b.range_start, 100);
    assert.strictEqual(b.range_end, 108);
    const applied = wps.applyItems(
        collected.blocks,
        [
            { paragraph_index: 0, start: 4, end: 5, original: "庚", revised: "更", fixable: true },
            { paragraph_index: 0, start: 0, end: 1, original: "甲", revised: "头", fixable: true }
        ],
        "revision"
    );
    assert.strictEqual(applied.applied, 2);
    assert.strictEqual(applied.skipped.length, 0);
    // 删除区间之后的“庚”落到原始偏移 106..107，之前的“甲”落到 100..101。
    assert.deepStrictEqual(h.state.edits, [
        { start: 106, end: 107, value: "更" },
        { start: 100, end: 101, value: "头" }
    ]);
    assert.strictEqual(h.doc.TrackRevisions, true);
    // locateItem 使用同一映射：干净偏移 5..6（辛）→ 原始 107..108。
    h.state.selects.length = 0;
    assert.strictEqual(wps.locateItem(collected.blocks, { paragraph_index: 0, start: 5, end: 6 }), true);
    assert.deepStrictEqual(h.state.selects, [{ start: 107, end: 108 }]);
}

{
    // WPS 已返回接受修订后的逻辑文本：revText 与 rawText 同位置对不上，不剔除、不建映射。
    const logicalText = "甲乙戊己庚辛壬癸";
    const h = makeRevisionHarness(logicalText, [
        { Type: 2, Range: { Start: 102, End: 104, Text: "丙丁" } }
    ]);
    const collected = wps.collectBlocks("full");
    const b = collected.blocks[0];
    assert.strictEqual(b.text, "甲乙戊己庚辛壬癸");
    assert.strictEqual(b.has_revisions, true);
    assert.strictEqual(b.u16_map, null);
    assert.strictEqual(b.original_length, 8);
    const result = wps.applyItems(
        collected.blocks,
        [{ paragraph_index: 0, start: 2, end: 3, original: "戊", revised: "务", fixable: true }],
        "suggest"
    );
    assert.strictEqual(result.applied, 1);
    assert.deepStrictEqual(h.state.edits, [{ start: 102, end: 103, value: "务" }]);
}

{
    // 没有修订：has_revisions 为 false，u16_map 为 null。
    makeRevisionHarness("abc", []);
    const collected = wps.collectBlocks("full");
    assert.strictEqual(collected.blocks[0].has_revisions, false);
    assert.strictEqual(collected.blocks[0].u16_map, null);
}

// 4) addReviewComments：P### / T###:R#:C# 锚定批注，绝不修改正文（edits 始终为空）。
{
    const pEmpty = "\r";
    const pA = "摘要：样本量偏小，结果需谨慎。\r";
    const cellA = "表格甲内容\r\u0007";
    const cellB = "表格乙内容\r\u0007";
    const pB = "结论：本研究纳入样本120例。\r";
    const fullText = pEmpty + pA + cellA + cellB + pB;
    const offsets = { pEmpty: 0 };
    let cursor = pEmpty.length;
    offsets.pA = cursor;
    cursor += pA.length;
    offsets.cellA = cursor;
    cursor += cellA.length;
    offsets.cellB = cursor;
    cursor += cellB.length;
    offsets.pB = cursor;
    const state = { edits: [], comments: [], nextId: 1, selects: [], trackRevisions: false };
    function makeRange(start, end) {
        return {
            Start: start,
            End: end,
            HighlightColorIndex: 0,
            Select: function () {
                state.selects.push({ start: start, end: end });
            },
            get Text() {
                return fullText.slice(start, end);
            },
            set Text(value) {
                state.edits.push({ start: start, end: end, value: value });
            }
        };
    }
    const paraRanges = [
        makeRange(offsets.pEmpty, offsets.pEmpty + pEmpty.length),
        makeRange(offsets.pA, offsets.pA + pA.length),
        makeRange(offsets.pB, offsets.pB + pB.length)
    ];
    const cellRangeA = makeRange(offsets.cellA, offsets.cellA + cellA.length);
    const cellRangeB = makeRange(offsets.cellB, offsets.cellB + cellB.length);
    const cellObjects = [
        { Range: cellRangeA, RowIndex: 1, ColumnIndex: 1 },
        { Range: cellRangeB, RowIndex: 1, ColumnIndex: 2 }
    ];
    const table = {
        Range: makeRange(offsets.cellA, offsets.pB),
        Cell: function (row, col) {
            if (row !== 1) {
                return null;
            }
            return cellObjects[col - 1] || null;
        },
        Rows: {
            Count: 1,
            Item: function (row) {
                if (row !== 1) {
                    return null;
                }
                return {
                    Cells: {
                        Count: 2,
                        Item: function (col) {
                            return cellObjects[col - 1] || null;
                        }
                    }
                };
            }
        },
        Columns: { Count: 2 }
    };
    const doc = {
        Name: "review-demo.docx",
        Content: { Start: 0, End: fullText.length },
        Tables: {
            Count: 1,
            Item: function (index) {
                return index === 1 ? table : null;
            }
        },
        Paragraphs: {
            Count: paraRanges.length,
            Item: function (index) {
                return paraRanges[index - 1] ? { Range: paraRanges[index - 1] } : undefined;
            }
        },
        TrackRevisions: false,
        Comments: attachCommentsApi(state),
        Range: makeRange
    };
    global.window.Application = {
        ActiveDocument: doc,
        Selection: { Range: { Start: 0, End: 0, Select: function () {} } }
    };
    const blocks = wps.collectBlocks("full").blocks;
    assert.strictEqual(blocks.length, 4);
    const reviewComments = [
        { target_id: "P002", anchor_text: "120例", category: "数据与事实表述准确性", comment: "样本量请核对。" },
        { target_id: "T001:R1:C2", anchor_text: "表格乙", category: "表格", comment: "建议改为表格丙。" },
        { target_id: "T001", comment: "表格整体意见。" },
        { target_id: "P001", anchor_text: "样本量 偏小", category: "结构", comment: "空白归一匹配。" },
        { target_id: "P999", anchor_text: "不存在的锚点文本", comment: "请核对。" }
    ];
    const result = wps.addReviewComments(reviewComments, blocks);
    assert.deepStrictEqual(result, { added: 5, failed: 0, fallbacks: 1 });
    assert.strictEqual(state.edits.length, 0);
    assert.strictEqual(state.trackRevisions, false);
    assert.strictEqual(state.comments.length, 5);
    const created = state.comments;
    assert.strictEqual(created[0]._text, "【数据与事实表述准确性】样本量请核对。");
    assert.strictEqual(created[0]._scope.Start, offsets.pB + 10);
    assert.strictEqual(created[0]._scope.End, offsets.pB + 14);
    assert.strictEqual(created[1]._text, "【表格】建议改为表格丙。");
    assert.strictEqual(created[1]._scope.Start, offsets.cellB);
    assert.strictEqual(created[1]._scope.End, offsets.cellB + 3);
    assert.strictEqual(created[2]._text, "【审校意见】表格整体意见。");
    assert.strictEqual(created[2]._scope.Start, offsets.cellA);
    assert.strictEqual(created[2]._scope.End, offsets.pB);
    assert.strictEqual(created[3]._text, "【结构】空白归一匹配。");
    assert.strictEqual(created[3]._scope.Start, offsets.pA + 3);
    assert.strictEqual(created[3]._scope.End, offsets.pA + 8);
    assert.strictEqual(created[4]._text, "[未精确定位：P999 不存在的锚点文本] 【审校意见】请核对。");
    assert.strictEqual(created[4]._scope.Start, 0);
    assert.strictEqual(created[4]._scope.End, 1);
    assert.strictEqual(state.edits.length, 0);
    // locateReviewComment：精确定位返回 true 并选中，fallback_start 返回 false。
    state.selects.length = 0;
    assert.strictEqual(wps.locateReviewComment({ target_id: "P002", anchor_text: "120例" }, blocks), true);
    assert.deepStrictEqual(state.selects[state.selects.length - 1], { start: offsets.pB + 10, end: offsets.pB + 14 });
    state.selects.length = 0;
    assert.strictEqual(wps.locateReviewComment({ target_id: "P999", anchor_text: "不存在的锚点文本" }, blocks), false);
    assert.deepStrictEqual(state.selects, [{ start: 0, end: 1 }]);
    assert.strictEqual(state.edits.length, 0);
}

// ===========================================================================
// v0.4.1：真实 WPS 故事区坐标漂移回归（P#14 <w:del> 偏移、P#208 批注引用偏移）
// ===========================================================================

// 5) P#14：Paragraph.Range.Text 漏掉 <w:del> 中的“引起”，但故事区坐标仍计入它。
{
    const rawStory = "长期刺激可造成局部紧张，加重引起焦虑、抑郁等情绪加重；反之";
    const cleanText = "长期刺激可造成局部紧张，加重焦虑、抑郁等情绪加重；反之";
    const base = 100;
    // 第二个“加重”的真实故事区起点（100 + 24 = 124）。
    const SECOND_START = base + rawStory.indexOf("情绪加重") + 2;
    const SECOND_END = SECOND_START + 2;

    function makeP14Harness() {
        const state = { story: rawStory, edits: [], selects: [], comments: [], nextId: 1, trackRevisions: false };
        function makeRange(start, end) {
            return {
                Start: start,
                End: end,
                HighlightColorIndex: 0,
                Select: function () {
                    state.selects.push({ start: start, end: end });
                },
                get Text() {
                    return state.story.slice(start - base, end - base);
                },
                set Text(value) {
                    state.edits.push({ start: start, end: end, value: value });
                    state.story = state.story.slice(0, start - base) + value + state.story.slice(end - base);
                }
            };
        }
        const calls = [];
        const commentsApi = attachCommentsApi(state);
        const rawAdd = commentsApi.Add;
        commentsApi.Add = function (range, text) {
            calls.push({ start: range.Start, end: range.End, text: text });
            return rawAdd(range, text);
        };
        const paragraphRange = makeRange(base, base + rawStory.length);
        const doc = {
            Name: "P14.docx",
            Content: { Start: 0, End: base + rawStory.length + 10 },
            Tables: { Count: 0, Item: function () { return null; } },
            Paragraphs: { Count: 1, Item: function () { return { Range: paragraphRange }; } },
            TrackRevisions: false,
            Comments: commentsApi,
            Range: makeRange
        };
        global.window.Application = {
            ActiveDocument: doc,
            Selection: { Range: { Start: 0, End: 0, Select: function () {} } }
        };
        const blocks = [{
            index: 0,
            kind: "paragraph",
            text: cleanText,
            range_start: base,
            range_end: base + cleanText.length,
            original_range_end: base + cleanText.length,
            original_length: cleanText.length,
            paragraph_number: 1
        }];
        return { state, doc, blocks, calls };
    }
    function makeP14Item() {
        return {
            paragraph_index: 0,
            start: 22,
            end: 24,
            original: "加重",
            revised: "",
            type: "delete",
            fixable: true,
            source: "ai",
            reason: "语义重复"
        };
    }

    // 旧算法把逻辑偏移 22 直接加到故事区起点：122..124 实际是“情绪”。
    assert.strictEqual(rawStory.slice(22, 24), "情绪");
    assert.strictEqual(rawStory.slice(SECOND_START - base, SECOND_END - base), "加重");

    // 5a) 加批注 → locateItem → applySingleItem（批注 Scope 分支）。
    {
        const h = makeP14Harness();
        const item = makeP14Item();
        assert.deepStrictEqual(wps.addCommentsForItems(h.blocks, [item]), { added: 1, skipped: 0, failed: 0 });
        assert.strictEqual(h.calls.length, 1);
        assert.strictEqual(h.calls[0].start, SECOND_START);
        assert.strictEqual(h.calls[0].end, SECOND_END);
        assert.strictEqual(h.state.story.slice(h.calls[0].start - base, h.calls[0].end - base), "加重");
        assert.strictEqual(item._commentTag, "【zhproof #1】");
        assert.strictEqual(item._commentRef._scope.Text, "加重");
        assert.notStrictEqual(item._commentRef._scope.Start, base + 22);
        // locateItem：批注 Scope 仍精确覆盖第二个“加重”时直接选中它。
        assert.strictEqual(wps.locateItem(h.blocks, item), true);
        assert.deepStrictEqual(h.state.selects[h.state.selects.length - 1], {
            start: SECOND_START,
            end: SECOND_END
        });
        // 单条应用：只删掉第二个“加重”，第一个“加重”与 <w:del> 里的“引起”都还在。
        const result = wps.applySingleItem(h.blocks, item, "suggest");
        assert.strictEqual(result.applied, 1);
        assert.strictEqual(result.via, "comment_scope");
        assert.deepStrictEqual(result.undoOps, [{ start: SECOND_START, end: SECOND_START, text: "加重" }]);
        assert.strictEqual(h.state.story, "长期刺激可造成局部紧张，加重引起焦虑、抑郁等情绪；反之");
        assert.strictEqual(h.state.story.split("加重").length - 1, 1);
        assert.deepStrictEqual(h.state.edits, [{ start: SECOND_START, end: SECOND_END, value: "" }]);
        assert.strictEqual(h.doc.Comments.Count, 0);
        assert.strictEqual(item._commentRef, null);
    }

    // 5b) 没有批注时：locateItem / applySingleItem 走上下文锚定的块内分支。
    {
        const h = makeP14Harness();
        const item = makeP14Item();
        assert.strictEqual(wps.locateItem(h.blocks, item), true);
        assert.deepStrictEqual(h.state.selects[h.state.selects.length - 1], {
            start: SECOND_START,
            end: SECOND_END
        });
        const result = wps.applySingleItem(h.blocks, item, "suggest");
        assert.strictEqual(result.via, "block_range");
        assert.strictEqual(result.applied, 1);
        assert.deepStrictEqual(result.skipped, []);
        assert.deepStrictEqual(h.state.edits, [{ start: SECOND_START, end: SECOND_END, value: "" }]);
        assert.strictEqual(h.state.story, "长期刺激可造成局部紧张，加重引起焦虑、抑郁等情绪；反之");
    }
}

// 6) P#208：同段连续加 4 个批注，每次 comments.Add 都把 <w:commentReference/>（\u0005）
//    插在 range.End。后续批注不能因此漂移到“红/赵/芳”等相邻字上。
{
    const paragraphText = "张某某, 李某某, 王某, 等. 示例[J]. 杂志, 2025.";
    const commaStarts = [];
    for (let i = 0; i < paragraphText.length; i += 1) {
        if (paragraphText.charAt(i) === ",") {
            commaStarts.push(i);
        }
    }
    assert.deepStrictEqual(commaStarts, [3, 8, 12, 26]);

    const state = { story: paragraphText, comments: [], edits: [], selects: [], nextId: 1, trackRevisions: false };
    function stripControls(text) {
        return String(text).replace(/[\u0001-\u0008\u000b\u000c\u000e-\u001f]/g, "");
    }
    function makeRange(start, end) {
        return {
            Start: start,
            End: end,
            HighlightColorIndex: 0,
            Select: function () {
                state.selects.push({ start: start, end: end });
            },
            get Text() {
                return state.story.slice(start, end);
            },
            set Text(value) {
                state.edits.push({
                    start: start,
                    end: end,
                    value: value,
                    before: state.story.slice(start, end)
                });
                state.story = state.story.slice(0, start) + value + state.story.slice(end);
            }
        };
    }
    const commentsApi = {
        get Count() {
            return state.comments.length;
        },
        Item: function (index) {
            return state.comments[index - 1];
        },
        Add: function (range, text) {
            const comment = {
                Id: state.nextId++,
                _text: text,
                _createdScopeText: state.story.slice(range.Start, range.End),
                _scopeStart: range.Start,
                _scopeEnd: range.End,
                _deleted: false,
                get Scope() {
                    if (this._deleted) {
                        throw new Error("批注已删除");
                    }
                    return makeRange(this._scopeStart, this._scopeEnd);
                },
                get Range() {
                    if (this._deleted) {
                        throw new Error("批注已删除");
                    }
                    return { Start: this._scopeStart, End: this._scopeEnd, Text: text };
                },
                Delete: function () {
                    if (this._deleted) {
                        throw new Error("批注已删除");
                    }
                    this._deleted = true;
                    const idx = state.comments.indexOf(this);
                    if (idx >= 0) {
                        state.comments.splice(idx, 1);
                    }
                }
            };
            state.comments.push(comment);
            // 真实 WPS：批注引用插在 range.End 之后，后面的故事区坐标整体后移。
            // 已存在的批注 Scope 是活 Range，会跟随内容一起移动。
            const insertAt = range.End;
            state.story = state.story.slice(0, insertAt) + "\u0005" + state.story.slice(insertAt);
            state.comments.forEach(function (existing) {
                if (existing._scopeStart >= insertAt) {
                    existing._scopeStart += 1;
                    existing._scopeEnd += 1;
                } else if (existing._scopeEnd > insertAt) {
                    existing._scopeEnd += 1;
                }
            });
            return comment;
        }
    };
    const paragraphRange = {
        get Start() {
            return 0;
        },
        get End() {
            return state.story.length;
        },
        // 与真实 WPS 一致：Paragraph.Range.Text 不包含 <w:commentReference/>（\u0005）。
        get Text() {
            return stripControls(state.story);
        },
        Select: function () {}
    };
    const doc = {
        Name: "P208.docx",
        Content: {
            get Start() {
                return 0;
            },
            get End() {
                return state.story.length;
            }
        },
        Tables: { Count: 0, Item: function () { return null; } },
        Paragraphs: { Count: 1, Item: function () { return { Range: paragraphRange }; } },
        TrackRevisions: false,
        Comments: commentsApi,
        Range: makeRange
    };
    global.window.Application = {
        ActiveDocument: doc,
        Selection: { Range: { Start: 0, End: 0, Select: function () {} } }
    };

    const blocks = wps.collectBlocks("full").blocks;
    assert.strictEqual(blocks.length, 1);
    assert.strictEqual(blocks[0].text, paragraphText);
    const items = commaStarts.map(function (start) {
        return {
            paragraph_index: 0,
            start: start,
            end: start + 1,
            original: ",",
            revised: "，",
            fixable: true,
            source: "rule",
            category: "规则",
            reason: "英文逗号改中文逗号"
        };
    });

    assert.deepStrictEqual(wps.addCommentsForItems(blocks, items), { added: 4, skipped: 0, failed: 0 });
    assert.strictEqual(state.comments.length, 4);
    // 每次 Add 都在 range.End 后插入一个 \u0005：4 个批注引用都将出现在故事区里。
    assert.strictEqual(state.story, paragraphText.replace(/,/g, ",\u0005"));
    // 每条批注创建时的范围与最终活 Scope 都精确覆盖逗号，而不是“红/赵/芳”。
    const finalCommaStarts = [];
    for (let i = 0; i < state.story.length; i += 1) {
        if (state.story.charAt(i) === ",") {
            finalCommaStarts.push(i);
        }
    }
    assert.strictEqual(finalCommaStarts.length, 4);
    state.comments.forEach(function (comment) {
        assert.strictEqual(comment._createdScopeText, ",");
        assert.strictEqual(state.story.slice(comment._scopeStart, comment._scopeEnd), ",");
        assert.strictEqual(comment._scopeEnd - comment._scopeStart, 1);
    });
    assert.deepStrictEqual(
        state.comments.map(function (comment) { return comment._scopeStart; }).sort(function (a, b) { return a - b; }),
        finalCommaStarts
    );
    // 展示编号仍按进入时的 items 顺序固定为 #1..#4。
    items.forEach(function (item, index) {
        assert.ok(item._commentRef);
        assert.strictEqual(item._commentRef._text.indexOf("【zhproof #" + (index + 1) + "｜"), 0);
        assert.strictEqual(item._commentIndex, index + 1);
    });
    const texts = items.map(function (item) { return item._commentRef._text; }).join("\n");
    ["红", "赵", "芳"].forEach(function (ch) {
        assert.strictEqual(texts.indexOf("建议「" + ch + "」"), -1);
    });

    // 顺序 applySingleItem：4 条都成功，且每次写入前的文本确实是逗号。
    items.forEach(function (item) {
        const result = wps.applySingleItem(blocks, item, "suggest");
        assert.strictEqual(result.via, "comment_scope");
        assert.strictEqual(result.applied, 1);
        assert.deepStrictEqual(result.skipped, []);
    });
    assert.strictEqual(state.comments.length, 0);
    assert.strictEqual(stripControls(state.story), paragraphText.replace(/,/g, "，"));
    assert.strictEqual(state.edits.length, 4);
    state.edits.forEach(function (edit) {
        assert.strictEqual(edit.before, ",");
        assert.strictEqual(edit.value, "，");
    });
}

// 7) 旧批次留下的错位批注：Scope 指向别的字时必须改用块内上下文定位，
//    绝不能照着错位的 Scope 写入，并在成功后清掉旧批注。
{
    const text = "甲乙丙丁乙戊";
    const h = makeCommentHarness(text);
    const doc = h.doc;
    const blocks = [{ index: 0, kind: "paragraph", text: text, range_start: 0, range_end: text.length, paragraph_number: 1 }];
    const item = {
        paragraph_index: 0,
        start: 4,
        end: 5,
        original: "乙",
        revised: "丙",
        fixable: true,
        source: "ai",
        reason: "错字",
        _commentTag: "【zhproof #1】"
    };
    // 模拟旧版左到右加批注后被引用字符挤偏的 Scope：批注范围落在第一个“甲”上。
    const stale = h.commentsApi.Add(doc.Range(0, 1), "【zhproof #1｜AI校对】建议「乙」→「丙」\n理由：错字");
    item._commentRef = stale;
    assert.strictEqual(stale.Scope.Text, "甲");
    const result = wps.applySingleItem(blocks, item, "suggest");
    assert.strictEqual(result.via, "block_range");
    assert.strictEqual(result.applied, 1);
    assert.deepStrictEqual(result.skipped, []);
    assert.deepStrictEqual(h.state.edits, [{ start: 4, end: 5, value: "丙" }]);
    assert.strictEqual(stale._deleted, true);
    assert.strictEqual(doc.Comments.Count, 0);
    assert.strictEqual(item._commentRef, null);
    assert.strictEqual(item._commentTag, "");
}

// ===========================================================================
// v0.4.4：性能与 RPC 次数回归测试
// ===========================================================================

// 8) Mode A（1:1 故事区）：300 字长段含 <w:del> 偏移，定位目标的 doc.Range 调用 <= 3 次。
{
    const prefix = "前文内容重复校验。".repeat(20); // 180 字
    const deleted = "被删文字";
    const mid = "中间正文段落内容。".repeat(10); // 90 字
    const tail = "最后目标词句收尾。";
    const rawStory = prefix + deleted + mid + "情绪加重；反之" + tail;
    const cleanText = prefix + mid + "情绪加重；反之" + tail;
    const base = 100;
    const targetStart = base + rawStory.indexOf("情绪加重") + 2;
    let rangeCalls = 0;

    const pRange = { Start: base, End: base + rawStory.length, Text: rawStory };
    const doc = {
        Paragraphs: { Count: 1, Item: function () { return { Range: pRange }; } },
        Tables: { Count: 0, Item: function () { return null; } },
        Range: function (s, e) {
            rangeCalls += 1;
            return {
                Start: s,
                End: e,
                get Text() { return rawStory.slice(s - base, e - base); }
            };
        }
    };
    const block = { index: 0, kind: "paragraph", text: cleanText, range_start: base, paragraph_number: 1 };
    const item = {
        paragraph_index: 0,
        start: cleanText.indexOf("情绪加重") + 2,
        end: cleanText.indexOf("情绪加重") + 4,
        original: "加重",
        revised: "",
        type: "delete",
        fixable: true
    };
    const sub = wps.resolveItemSubRange(doc, block, { range: pRange, start: base, via: "index" }, item);
    assert.ok(sub, "Mode A 应精确定位到目标");
    assert.strictEqual(sub.start, targetStart);
    assert.strictEqual(sub.end, targetStart + 2);
    assert.ok(rangeCalls <= 3, "Mode A doc.Range 调用次数过高: " + rangeCalls);
}

// 9) Mode B（压缩故事区：Range.Text 隐藏 <w:del> 与 \u0005）：
//    二分定位 300 字长段 <= 16 次 doc.Range；不存在的目标 <= 3 次快速退出。
{
    const prefix = "连续观察显示指标变化稳定。".repeat(16); // ~208 字
    const deleted = "已删冗余内容";
    const mid = "调查结果记录完整，";
    const target = "加重";
    const suffix = "需要进一步评估研究效果。";
    const rawStory = prefix + deleted + mid + "情绪" + target + suffix;
    const cleanText = prefix + mid + "情绪" + target + suffix;
    const base = 200;
    const targetStoryStart = base + rawStory.indexOf("情绪" + target) + 2;
    let rangeCalls = 0;

    function visibleSlice(s, e) {
        const a = Math.max(0, s - base);
        const b = Math.min(rawStory.length, e - base);
        const delStart = prefix.length;
        const delEnd = prefix.length + deleted.length;
        if (b <= delStart || a >= delEnd) {
            return rawStory.slice(a, b);
        }
        return rawStory.slice(a, Math.min(b, delStart)) + rawStory.slice(Math.max(a, delEnd), b);
    }

    const pRange = { Start: base, End: base + rawStory.length, Text: cleanText };
    const doc = {
        Range: function (s, e) {
            rangeCalls += 1;
            return {
                Start: s,
                End: e,
                get Text() { return visibleSlice(s, e); }
            };
        }
    };
    const block = { index: 0, kind: "paragraph", text: cleanText, range_start: base, paragraph_number: 1 };
    const item = {
        paragraph_index: 0,
        start: cleanText.indexOf("情绪" + target) + 2,
        end: cleanText.indexOf("情绪" + target) + 4,
        original: target,
        revised: "",
        type: "delete",
        fixable: true
    };
    const sub = wps.resolveItemSubRange(doc, block, { range: pRange, start: base, via: "index" }, item);
    assert.ok(sub, "Mode B 应通过二分精确定位到目标");
    assert.strictEqual(sub.start, targetStoryStart);
    assert.strictEqual(sub.end, targetStoryStart + 2);
    assert.ok(rangeCalls <= 16, "Mode B doc.Range 调用次数过高: " + rangeCalls);

    // 缺失文本：0 额外扫描直接返回 null。
    rangeCalls = 0;
    const missing = wps.resolveItemSubRange(
        doc,
        block,
        { range: pRange, start: base, via: "index" },
        { paragraph_index: 0, start: 10, end: 14, original: "不存在词", revised: "", fixable: true }
    );
    assert.strictEqual(missing, null);
    assert.ok(rangeCalls <= 3, "Mode B 缺失文本应 <= 3 次退出，实际: " + rangeCalls);
}

// 10) collectBlocks 提升文档级对象与修订集合计数：40 段文档各集合 Count 最多读 2 次。
{
    const counts = { inlineShapes: 0, shapes: 0, hyperlinks: 0, fields: 0, revisions: 0 };
    const paras = [];
    let offset = 0;
    for (let i = 0; i < 40; i += 1) {
        const text = "第" + (i + 1) + "段正文内容示例。";
        const start = offset;
        const end = offset + text.length + 1;
        offset = end;
        paras.push({
            Range: {
                Start: start,
                End: end,
                Text: text + "\r"
            }
        });
    }
    const emptyCol = (key) => ({
        get Count() {
            counts[key] += 1;
            return 0;
        },
        Item: function () { return null; }
    });
    const doc = {
        Content: { Start: 0, End: offset },
        Sections: { Count: 0, Item: function () { return null; } },
        Tables: { Count: 0, Item: function () { return null; } },
        Paragraphs: { Count: paras.length, Item: function (idx) { return paras[idx - 1]; } },
        InlineShapes: emptyCol("inlineShapes"),
        Shapes: emptyCol("shapes"),
        Hyperlinks: emptyCol("hyperlinks"),
        Fields: emptyCol("fields"),
        Revisions: emptyCol("revisions")
    };
    global.window.Application = { ActiveDocument: doc };
    const collected = wps.collectBlocks("full");
    assert.strictEqual(collected.blocks.length, 40);
    Object.keys(counts).forEach((key) => {
        assert.ok(counts[key] <= 2, "文档级集合 " + key + " 读取次数过多: " + counts[key]);
    });
}

// 11) applyItems 批注 Scope 快路径 + ScreenUpdating 暂停/恢复 + 0 段落回查。
{
    const text = "甲乙丙丁戊己庚辛壬癸";
    let story = text;
    let paragraphReads = 0;
    const screenTrace = [];
    let refreshed = 0;
    let trackWrites = 0;
    const comments = [];
    function mkRange(s, e) {
        return {
            Start: s,
            End: e,
            get Text() { return story.slice(s, e); },
            set Text(v) { story = story.slice(0, s) + v + story.slice(e); }
        };
    }
    const items = [1, 3, 5, 7, 9].map((pos, idx) => {
        const orig = text[pos];
        const rev = String(idx);
        const c = {
            _deleted: false,
            _s: pos,
            _e: pos + 1,
            get Scope() { return mkRange(this._s, this._e); },
            get Range() { return { Text: "【zhproof #" + (idx + 1) + "】" }; },
            Delete() {
                this._deleted = true;
                const i = comments.indexOf(this);
                if (i >= 0) comments.splice(i, 1);
            }
        };
        comments.push(c);
        return {
            paragraph_index: 0,
            start: pos,
            end: pos + 1,
            original: orig,
            revised: rev,
            fixable: true,
            _commentRef: c,
            _commentTag: "【zhproof #" + (idx + 1) + "】"
        };
    });
    const doc = {
        _track: true,
        get TrackRevisions() { return this._track; },
        set TrackRevisions(v) { trackWrites += 1; this._track = v; },
        Paragraphs: {
            get Count() { paragraphReads += 1; return 1; },
            Item() { paragraphReads += 1; return { Range: mkRange(0, story.length) }; }
        },
        Tables: { Count: 0, Item: () => null },
        Comments: { Count: comments.length, Item: (i) => comments[i - 1] },
        Range: mkRange
    };
    const app = {
        _su: true,
        get ScreenUpdating() { return this._su; },
        set ScreenUpdating(v) { screenTrace.push(v); this._su = v; },
        ScreenRefresh() { refreshed += 1; },
        ActiveDocument: doc,
        Selection: { Range: { Select() {} } }
    };
    global.window.Application = app;
    const blocks = [{ index: 0, kind: "paragraph", text: text, range_start: 0, paragraph_number: 1 }];
    const result = wps.applyItems(blocks, items, "revision");
    assert.strictEqual(result.applied, 5);
    assert.strictEqual(result.located.comment_scope, 5);
    assert.strictEqual(paragraphReads, 0, "comment_scope 快路径不应扫描 doc.Paragraphs");
    assert.strictEqual(trackWrites, 0, "TrackRevisions 已为 true 时不应重复写入");
    assert.strictEqual(comments.length, 0);
    assert.strictEqual(story, "甲0丙1戊2庚3壬4");
    assert.deepStrictEqual(screenTrace, [false, true]);
    assert.strictEqual(refreshed, 1);
}

// 12) 安全清理与新接口：移除文档级 AcceptAll/RejectAll，新增批量删批注、锚定预览高亮与 appliedItems 返回。
{
    assert.strictEqual(wps.acceptAllRevisions, undefined, "acceptAllRevisions must be removed");
    assert.strictEqual(wps.rejectAllRevisions, undefined, "rejectAllRevisions must be removed");

    // 12a) removeCommentsForItems：单次 ScreenUpdating 暂停，仅删除目标条目的 zhproof 批注。
    const trace = [];
    const comments = [
        { Range: { Text: "【zhproof #1｜错别字】a" }, Scope: {}, deleted: false, Delete() { this.deleted = true; } },
        { Range: { Text: "【zhproof #2｜标点】b" }, Scope: {}, deleted: false, Delete() { this.deleted = true; } },
        { Range: { Text: "人工批注，不可误删" }, Scope: {}, deleted: false, Delete() { this.deleted = true; } },
        { Range: { Text: "【zhproof #3｜格式】c" }, Scope: {}, deleted: false, Delete() { this.deleted = true; } }
    ];
    global.window.Application = {
        _su: true,
        get ScreenUpdating() { return this._su; },
        set ScreenUpdating(v) { trace.push(v); this._su = v; },
        ScreenRefresh() {},
        ActiveDocument: {
            Comments: {
                get Count() { return comments.length; },
                Item(i) { return comments[i - 1]; }
            }
        }
    };
    const item1 = { _commentTag: "【zhproof #1】" };
    const item3 = { _commentTag: "【zhproof #3】" };
    const itemNone = { _commentTag: "【zhproof #9】" };
    const rm = wps.removeCommentsForItems([item1, item3, itemNone]);
    assert.strictEqual(rm.deleted, 2);
    assert.strictEqual(comments[0].deleted, true);
    assert.strictEqual(comments[1].deleted, false);
    assert.strictEqual(comments[2].deleted, false);
    assert.strictEqual(comments[3].deleted, true);
    assert.strictEqual(item1._commentTag, "");
    assert.strictEqual(item3._commentTag, "");
    assert.deepStrictEqual(trace, [false, true]);

    // 12b) highlightPreview：含隐藏控制字符时按锚定故事区坐标高亮，不偏移。
    const storyText = "前\u0005\u0005文错别字后文";
    const visibleText = "前文错别字后文";
    const highlighted = [];
    const docHL = {
        Paragraphs: {
            Count: 1,
            Item() {
                return {
                    Range: { Start: 0, End: storyText.length, Text: visibleText }
                };
            }
        },
        Range(start, end) {
            return {
                Start: start,
                End: end,
                Text: storyText.slice(start, end),
                HighlightColorIndex: 0
            };
        }
    };
    const origRange = docHL.Range;
    docHL.Range = function (start, end) {
        const r = origRange(start, end);
        Object.defineProperty(r, "HighlightColorIndex", {
            get() { return this._h || 0; },
            set(v) { this._h = v; if (v === 7) highlighted.push({ start: r.Start, end: r.End, text: r.Text }); }
        });
        return r;
    };
    global.window.Application = {
        ScreenUpdating: true,
        ScreenRefresh() {},
        ActiveDocument: docHL
    };
    const hlBlocks = [{
        index: 0,
        kind: "paragraph",
        text: visibleText,
        range_start: 0,
        range_end: visibleText.length,
        paragraph_number: 1
    }];
    const hlItems = [{
        paragraph_index: 0,
        start: 2,
        end: 5,
        original: "错别字",
        revised: "正确词",
        fixable: true
    }];
    const ranges = wps.highlightPreview(hlBlocks, hlItems);
    assert.strictEqual(ranges.length, 1);
    assert.strictEqual(highlighted.length, 1);
    assert.strictEqual(highlighted[0].text, "错别字", "highlightPreview must land on anchored text despite hidden chars");

    // 12c) applyItems：返回 appliedItems，且仅包含实际写入成功的项。
    let docStr = "甲错乙对丙";
    const docApply = {
        TrackRevisions: true,
        Paragraphs: {
            Count: 1,
            Item() {
                return { Range: { Start: 0, End: docStr.length, Text: docStr } };
            }
        },
        Range(s, e) {
            return {
                Start: s,
                End: e,
                get Text() { return docStr.slice(s, e); },
                set Text(v) { docStr = docStr.slice(0, s) + v + docStr.slice(e); }
            };
        },
        Comments: { Count: 0, Item() { return null; } }
    };
    global.window.Application = {
        ScreenUpdating: true,
        ScreenRefresh() {},
        ActiveDocument: docApply
    };
    const apBlocks = [{
        index: 0,
        kind: "paragraph",
        text: docStr,
        range_start: 0,
        range_end: docStr.length,
        paragraph_number: 1
    }];
    const okItem = { paragraph_index: 0, start: 1, end: 2, original: "错", revised: "正", fixable: true };
    const staleItem = { paragraph_index: 0, start: 3, end: 4, original: "不存在", revised: "改", fixable: true };
    const apRes = wps.applyItems(apBlocks, [okItem, staleItem], "revision");
    assert.strictEqual(apRes.applied, 1);
    assert.strictEqual(apRes.skipped.length, 1);
    assert.deepStrictEqual(apRes.appliedItems, [okItem]);
    assert.strictEqual(docStr, "甲正乙对丙");
}

// 13) 同段重复词上的批注漂移：Scope 文本仍等于原文但上下文对不上时必须拒绝，
//     并通过 block_range 改到正确位置，成功后清理旧批注。
{
    const text = "甲乙丙丁乙戊";
    const h = makeCommentHarness(text);
    const doc = h.doc;
    const blocks = [{ index: 0, kind: "paragraph", text: text, range_start: 0, range_end: text.length, paragraph_number: 1 }];
    const item = {
        paragraph_index: 0,
        start: 4,
        end: 5,
        original: "乙",
        revised: "丙",
        fixable: true,
        source: "ai",
        reason: "错字",
        _commentTag: "【zhproof #1】"
    };
    // 漂移后的批注落在第一个“乙”上：Scope.Text 仍是“乙”，但左上下文已不是“甲乙丙丁”。
    const drifted = h.commentsApi.Add(doc.Range(1, 2), "【zhproof #1｜AI校对】建议「乙」→「丙」\n理由：错字");
    item._commentRef = drifted;
    assert.strictEqual(drifted.Scope.Text, "乙");
    assert.strictEqual(wps.validateCommentScope(doc, blocks[0], item, drifted.Scope).ok, false);
    const result = wps.applyItems(blocks, [item], "suggest");
    assert.strictEqual(result.applied, 1);
    assert.ok(!result.located.comment_scope, "错位批注不得走 comment_scope 快路径");
    assert.deepStrictEqual(result.skipped, []);
    assert.deepStrictEqual(h.state.edits, [{ start: 4, end: 5, value: "丙" }]);
    assert.strictEqual(drifted._deleted, true);
    assert.strictEqual(doc.Comments.Count, 0);
    assert.strictEqual(item._commentRef, null);
    assert.strictEqual(item._commentTag, "");
}

// 14) 跨段标签碰撞：两段都含短词“的”，批注标签指向第一段的“的”时，
//     必须拒绝错误段落批注，并在第二段正确位置写入。
{
    const textA = "这是甲段的内容";
    const textB = "这是乙段的内容";
    const fullText = textA + textB;
    const state = { edits: [], comments: [], nextId: 1, selects: [], trackRevisions: false };
    function makeRange(start, end) {
        return {
            Start: start,
            End: end,
            HighlightColorIndex: 0,
            Select: function () {
                state.selects.push({ start: start, end: end });
            },
            get Text() {
                return fullText.slice(start, end);
            },
            set Text(value) {
                state.edits.push({ start: start, end: end, value: value });
            }
        };
    }
    const paragraphRanges = [
        makeRange(0, textA.length),
        makeRange(textA.length, fullText.length)
    ];
    const commentsApi = attachCommentsApi(state);
    const doc = {
        Name: "tag-collision.docx",
        Comments: commentsApi,
        Paragraphs: {
            Count: 2,
            Item: function (index) {
                return { Range: paragraphRanges[index - 1] };
            }
        },
        Tables: { Count: 0, Item: function () { return null; } },
        TrackRevisions: false,
        Range: makeRange
    };
    global.window.Application = {
        ActiveDocument: doc,
        Selection: { Range: { Start: 0, End: 0, Select: function () {} } }
    };
    const block = {
        index: 1,
        kind: "paragraph",
        text: textB,
        range_start: textA.length,
        range_end: fullText.length,
        original_range_end: fullText.length,
        original_length: textB.length,
        paragraph_number: 2
    };
    const item = {
        paragraph_index: 1,
        start: 4,
        end: 5,
        original: "的",
        revised: "地",
        fixable: true,
        source: "rule",
        reason: "错字",
        _commentTag: "【zhproof #1】"
    };
    const wrongParagraph = commentsApi.Add(makeRange(4, 5), "【zhproof #1｜规则】建议「的」→「地」");
    assert.strictEqual(wrongParagraph.Scope.Text, "的");
    assert.strictEqual(wps.validateCommentScope(doc, block, item, wrongParagraph.Scope).ok, false);
    const result = wps.applyItems([block], [item], "suggest");
    assert.strictEqual(result.applied, 1);
    assert.ok(!result.located.comment_scope, "错误段落批注不得走 comment_scope 快路径");
    assert.deepStrictEqual(state.edits, [
        { start: textA.length + 4, end: textA.length + 5, value: "地" }
    ]);
    assert.strictEqual(wrongParagraph._deleted, true);
    assert.strictEqual(doc.Comments.Count, 0);
    assert.strictEqual(item._commentRef, null);
    assert.strictEqual(item._commentTag, "");
}

// 15) storyLength === blockLength + 2（含 1 个隐藏 \u0005 与 1 个可见/被删字符）：
//     Mode A 与 Mode B 都不再按长度差绕过上下文校验，算术 p0 处的弱命中必须拒绝。
{
    const blockText = "甲目标乙";
    const item = { paragraph_index: 0, start: 1, end: 3, original: "目标", revised: "X", fixable: true };

    // Mode A：Range.Text 1:1 返回整个故事区文本（包含 \u0005 与多出的可见字符）。
    const baseA = 100;
    const rawStoryA = "丙目标乙\u0005丁";
    const docA = {
        Range: function (start, end) {
            return {
                Start: start,
                End: end,
                get Text() {
                    return rawStoryA.slice(start - baseA, end - baseA);
                }
            };
        }
    };
    const blockA = { index: 0, kind: "paragraph", text: blockText, range_start: baseA, paragraph_number: 1 };
    const resolvedA = { range: { Start: baseA, End: baseA + rawStoryA.length }, start: baseA, via: "index" };
    assert.strictEqual(rawStoryA.length, blockText.length + 2);
    assert.strictEqual(wps.resolveItemSubRange(docA, blockA, resolvedA, item), null);

    // Mode B：Range.Text 省略 \u0005（长度比故事区短），fastTextB 在 p0 处仍能命中“目标”。
    const baseB = 200;
    const rawStoryB = rawStoryA;
    function visibleSliceB(start, end) {
        const from = Math.max(0, start - baseB);
        const to = Math.min(rawStoryB.length, end - baseB);
        if (to <= from) {
            return "";
        }
        return rawStoryB.slice(from, to).replace(/\u0005/g, "");
    }
    const docB = {
        Range: function (start, end) {
            return {
                Start: start,
                End: end,
                get Text() {
                    return visibleSliceB(start, end);
                }
            };
        }
    };
    const blockB = { index: 0, kind: "paragraph", text: blockText, range_start: baseB, paragraph_number: 1 };
    const resolvedB = { range: { Start: baseB, End: baseB + rawStoryB.length }, start: baseB, via: "index" };
    assert.ok(visibleSliceB(baseB, baseB + rawStoryB.length).length < rawStoryB.length);
    assert.strictEqual(wps.resolveItemSubRange(docB, blockB, resolvedB, item), null);
}

// 16) p0 弱上下文命中（2+2/20）不得提前返回 direct：继续扫描找到同段 10+10 满分位置。
{
    const LEFT = "甲".repeat(5) + "乙".repeat(5);
    const RIGHT = "丙".repeat(5) + "丁".repeat(5);
    const WORD = "目标";
    const leftWeak = "戊".repeat(8) + "乙乙";
    const rightWeak = "丙丙" + "己".repeat(8);
    const blockText = LEFT + WORD + RIGHT;
    const story = leftWeak + WORD + rightWeak + LEFT + WORD + RIGHT;
    const base = 500;
    const targetStart = leftWeak.length + WORD.length + rightWeak.length + LEFT.length;
    const doc = {
        Range: function (start, end) {
            return {
                Start: start,
                End: end,
                get Text() {
                    return story.slice(start - base, end - base);
                }
            };
        }
    };
    const block = { index: 0, kind: "paragraph", text: blockText, range_start: base, paragraph_number: 1 };
    const item = { paragraph_index: 0, start: 10, end: 12, original: WORD, revised: "X", fixable: true };
    const sub = wps.resolveItemSubRange(
        doc,
        block,
        { range: { Start: base, End: base + story.length }, start: base, via: "index" },
        item
    );
    assert.ok(sub, "应找到同段的满分候选");
    assert.strictEqual(sub.start, base + targetStart);
    assert.strictEqual(sub.end, base + targetStart + WORD.length);
    assert.strictEqual(sub.via, "anchored");
}

// 17) Mode B 目标词内部含 >12 字符 <w:del> 修订（按 Range.Text 省略），
//     且静态快照 range 必须经 ownerObj.Range 刷新（同段多条倒序操作）。
{
    // 17a) 目标词“甲乙丙丁”内部夹 15 字符删除修订：映射终点必须二分到 storyEnd，
    //      旧的 +12 上限会漏掉。
    {
        const storyBase = 700;
        const hidden = "删".repeat(15);
        const rawStory = "甲" + hidden + "乙丙丁";
        function visibleAt(start, end) {
            const from = Math.max(0, start - storyBase);
            const to = Math.min(rawStory.length, end - storyBase);
            if (to <= from) {
                return "";
            }
            const delStart = 1;
            const delEnd = 1 + hidden.length;
            if (to <= delStart || from >= delEnd) {
                return rawStory.slice(from, to);
            }
            return rawStory.slice(from, Math.min(to, delStart)) +
                rawStory.slice(Math.max(from, delEnd), to);
        }
        const storyDoc = {
            Range: function (start, end) {
                return {
                    Start: start,
                    End: end,
                    get Text() {
                        return visibleAt(start, end);
                    }
                };
            }
        };
        const storyBlock = { index: 0, kind: "paragraph", text: "甲乙丙丁", range_start: storyBase, paragraph_number: 1 };
        const storyItem = { paragraph_index: 0, start: 0, end: 4, original: "甲乙丙丁", revised: "乙丁", fixable: true };
        const sub = wps.resolveItemSubRange(
            storyDoc,
            storyBlock,
            { range: { Start: storyBase, End: storyBase + rawStory.length }, start: storyBase, via: "index" },
            storyItem
        );
        assert.ok(sub, "目标内部含 >12 字符删除修订时仍应映射到完整终点");
        assert.strictEqual(sub.start, storyBase);
        assert.strictEqual(sub.end, storyBase + rawStory.length);
        assert.strictEqual(sub.via, "expanded");
    }

    // 17b) 同段两条倒序操作：第一条写入后，静态快照 range 必须经 ownerObj.Range 刷新，
    //      否则第二条会读到过期的 End 与 _storyText 缓存而定位失败。
    const base = 300;
    const visibleText = "错误错误戊己庚辛";
    const state = {
        raw: visibleText + "删".repeat(5),
        hiddenStart: visibleText.length,
        hiddenEnd: visibleText.length + 5,
        edits: [],
        selects: [],
        trackRevisions: false
    };
    function visibleSlice(start, end) {
        const from = Math.max(0, start - base);
        const to = Math.min(state.raw.length, end - base);
        if (to <= from) {
            return "";
        }
        if (to <= state.hiddenStart || from >= state.hiddenEnd) {
            return state.raw.slice(from, to);
        }
        return state.raw.slice(from, Math.min(to, state.hiddenStart)) +
            state.raw.slice(Math.max(from, state.hiddenEnd), to);
    }
    function makeRange(start, end) {
        return {
            Start: start,
            End: end,
            HighlightColorIndex: 0,
            Select: function () {
                state.selects.push({ start: start, end: end });
            },
            get Text() {
                return visibleSlice(start, end);
            },
            set Text(value) {
                state.edits.push({ start: start, end: end, value: value });
                const from = start - base;
                const to = end - base;
                const delta = value.length - (to - from);
                state.raw = state.raw.slice(0, from) + value + state.raw.slice(to);
                if (from <= state.hiddenStart) {
                    state.hiddenStart += delta;
                    state.hiddenEnd += delta;
                } else if (from < state.hiddenEnd) {
                    state.hiddenEnd += delta;
                }
            }
        };
    }
    const paragraphObj = {
        get Range() {
            return makeRange(base, base + state.raw.length);
        }
    };
    const doc = {
        Name: "mode-b-expanded.docx",
        Content: {
            get Start() { return 0; },
            get End() { return base + state.raw.length; }
        },
        Tables: { Count: 0, Item: function () { return null; } },
        Paragraphs: { Count: 1, Item: function () { return paragraphObj; } },
        TrackRevisions: false,
        Range: makeRange
    };
    global.window.Application = {
        ActiveDocument: doc,
        Selection: { Range: { Start: 0, End: 0, Select: function () {} } }
    };
    const block = {
        index: 0,
        kind: "paragraph",
        text: visibleText,
        range_start: base,
        range_end: base + visibleText.length,
        original_range_end: base + visibleText.length,
        original_length: visibleText.length,
        paragraph_number: 1
    };

    // refreshResolvedRange：静态快照 range 通过 ownerObj.Range 刷新，并清掉 _storyText 缓存。
    const staleResolved = {
        range: makeRange(base, base + visibleText.length),
        start: base,
        via: "index",
        ownerObj: paragraphObj,
        _storyText: "旧故事区文本"
    };
    wps.refreshResolvedRange(staleResolved);
    assert.strictEqual(staleResolved.range.End, base + state.raw.length);
    assert.strictEqual(staleResolved.start, base);
    assert.strictEqual(staleResolved._storyText, undefined);
    const brokenOwner = {
        range: makeRange(base, base + 1),
        start: base,
        via: "index",
        ownerObj: {
            get Range() {
                throw new Error("段落已失效");
            }
        },
        _storyText: "旧故事区文本"
    };
    wps.refreshResolvedRange(brokenOwner);
    assert.strictEqual(brokenOwner._storyText, undefined);
    assert.strictEqual(brokenOwner.range.End, base + 1);

    const items = [
        { paragraph_index: 0, start: 2, end: 4, original: "错误", revised: "非常非常长的正确词", fixable: true },
        { paragraph_index: 0, start: 0, end: 2, original: "错误", revised: "正确", fixable: true }
    ];
    const result = wps.applyItems([block], items, "suggest");
    assert.strictEqual(result.applied, 2);
    assert.deepStrictEqual(result.skipped, []);
    assert.deepStrictEqual(state.edits, [
        { start: base + 2, end: base + 4, value: "非常非常长的正确词" },
        { start: base, end: base + 2, value: "正确" }
    ]);
    assert.strictEqual(visibleSlice(base, base + state.raw.length), "正确非常非常长的正确词戊己庚辛");
}

// ===========================================================================
// 科学性审校 anchor 定位回归：隐藏修订字符导致的可见文本→故事区坐标偏移
// ===========================================================================

// 18) 真实 WPS 的 Paragraph.Range.Text 不含 <w:del> 隐藏字符，但 Range 坐标仍按
//     原始故事区计数。审校批注按 anchor_text 找到的可见文本偏移必须映射回故事区坐标，
//     否则选中/写入批注会整体左移（与截图中的错位一致）。
{
    const base = 100;
    // [文本, 是否隐藏]：hidden=true 模拟被删除修订文本（不出现在 Range.Text 中，但占坐标）。
    const layout = [
        ["摘 要：", false],
        ["\"自强\"", true],
        ["“自强”", false],
        ["、", false],
        ["\"求富\"", true],
        ["“求富”", false],
        ["为口号的近代化运动。", false],
        ["余", true],
        ["研究梳理了档案与奏折若干，", false],
        ["约", true],
        ["翻译西书超过", false],
        ["160", false],
        ["种", false],
        ["以上，", true],
        ["在客观上推动了中国近代工业与科技的发展；但由于其封建衙门式的管理体制，所有洋务企业最终都未能实现“自强”的目标。", false]
    ];
    const cells = [];
    layout.forEach(function (entry) {
        Array.from(entry[0]).forEach(function (ch) {
            cells.push({ ch: ch, hidden: Boolean(entry[1]) });
        });
    });
    const visibleOfSlice = function (start, end) {
        let out = "";
        const from = Math.max(0, start - base);
        const to = Math.min(cells.length, end - base);
        for (let i = from; i < to; i += 1) {
            if (!cells[i].hidden) {
                out += cells[i].ch;
            }
        }
        return out;
    };
    const visibleText = visibleOfSlice(base, base + cells.length);
    const anchor1 = "但由于其封建衙门式的管理体制";
    const anchor2 = "所有洋务企业最终都未能实现“自强”的目标。";
    assert.ok(visibleText.indexOf(anchor1) >= 0);
    assert.ok(visibleText.indexOf(anchor2) > visibleText.indexOf(anchor1));

    const state = { selects: [], comments: [] };
    function makeRange(start, end) {
        return {
            Start: start,
            End: end,
            get Text() {
                return visibleOfSlice(start, end);
            },
            Select: function () {
                state.selects.push({ start: start, end: end });
            }
        };
    }
    const commentsApi = {
        get Count() {
            return state.comments.length;
        },
        Item: function (i) {
            return state.comments[i - 1];
        },
        Add: function (range, text) {
            const record = {
                start: range.Start,
                end: range.End,
                text: text,
                // comments.Add 会在 range.End 后插入隐藏的 \u0005 引用字符（占故事区坐标）。
                anchor: visibleOfSlice(range.Start, range.End)
            };
            state.comments.push(record);
            cells.splice(range.End - base, 0, { ch: "\u0005", hidden: true });
            return { Scope: makeRange(record.start, record.end), Range: makeRange(record.start, record.end) };
        }
    };
    const paragraphObj = {
        get Range() {
            return makeRange(base, base + cells.length);
        }
    };
    const doc = {
        Name: "review-anchor-offset.docx",
        get Content() {
            return { Start: 0, End: base + cells.length };
        },
        Tables: { Count: 0, Item: function () { return null; } },
        Paragraphs: { Count: 1, Item: function () { return paragraphObj; } },
        TrackRevisions: false,
        Comments: commentsApi,
        Range: makeRange
    };
    global.window.Application = {
        ActiveDocument: doc,
        Selection: { Range: { Start: 0, End: 0, Select: function () {} } }
    };
    const blocks = [{
        index: 0,
        kind: "paragraph",
        text: visibleText,
        range_start: base,
        range_end: base + visibleText.length,
        paragraph_number: 1
    }];

    // 计算 anchor1 的原始故事区起点（含隐藏字符）与旧算法的可见文本起点。
    const visibleIdx1 = visibleText.indexOf(anchor1);
    const rawIdx1 = (function () {
        let seen = 0;
        for (let i = 0; i < cells.length; i += 1) {
            if (!cells[i].hidden) {
                if (seen === visibleIdx1) {
                    return i;
                }
                seen += 1;
            }
        }
        return -1;
    })();
    assert.ok(rawIdx1 > visibleIdx1, "fixture must contain hidden chars before anchor");
    const oldWrongRange = wps.locateReviewCommentRange(doc, { target_id: "P001", anchor_text: anchor1 }, blocks);
    assert.strictEqual(oldWrongRange.via, "anchor");
    assert.strictEqual(oldWrongRange.range.Start, base + rawIdx1, "寻址必须落在原始故事区坐标");
    assert.strictEqual(oldWrongRange.range.End, base + rawIdx1 + anchor1.length);
    assert.strictEqual(visibleOfSlice(oldWrongRange.range.Start, oldWrongRange.range.End), anchor1);
    state.selects.length = 0;
    assert.strictEqual(wps.locateReviewComment({ target_id: "P001", anchor_text: anchor1 }, blocks), true);
    assert.deepStrictEqual(state.selects[state.selects.length - 1], {
        start: base + rawIdx1,
        end: base + rawIdx1 + anchor1.length
    });

    // 连续写入两条批注：第一条 Comments.Add 会插入隐藏 \u0005，后续 anchor 仍需重新映射。
    const addResult = wps.addReviewComments(
        [
            { target_id: "P001", anchor_text: anchor1, category: "逻辑严密性", comment: "边界需说明。" },
            { target_id: "P001", anchor_text: anchor2, category: "论点与论据一致性", comment: "论据需补充。" }
        ],
        blocks
    );
    assert.deepStrictEqual(addResult, { added: 2, failed: 0, fallbacks: 0 });
    assert.strictEqual(state.comments[0].anchor, anchor1);
    assert.strictEqual(state.comments[1].anchor, anchor2);
    assert.strictEqual(state.comments[0].start, base + rawIdx1);
    assert.ok(state.comments[1].start > state.comments[0].start);

    // 忽略空白差异的兜底分支同样须做可见→故事区坐标映射。
    const spacedAnchor = anchor2.replace("所有", "所 有");
    const fallbackLocated = wps.locateReviewCommentRange(
        doc, { target_id: "P001", anchor_text: spacedAnchor }, blocks
    );
    assert.strictEqual(fallbackLocated.via, "anchor");
    assert.strictEqual(
        visibleOfSlice(fallbackLocated.range.Start, fallbackLocated.range.End).replace(/\s+/g, ""),
        anchor2.replace(/\s+/g, "")
    );
}

console.log("wps-api tests OK");
