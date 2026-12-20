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

// 12) acceptAllRevisions / rejectAllRevisions：0 修订短路，非 0 时暂停/恢复 ScreenUpdating。
{
    let acceptCalls = 0;
    let rejectCalls = 0;
    let revCount = 0;
    const trace = [];
    global.window.Application = {
        _su: true,
        get ScreenUpdating() { return this._su; },
        set ScreenUpdating(v) { trace.push(v); this._su = v; },
        ScreenRefresh() {},
        ActiveDocument: {
            Revisions: {
                get Count() { return revCount; },
                AcceptAll() { acceptCalls += 1; revCount = 0; },
                RejectAll() { rejectCalls += 1; revCount = 0; }
            }
        }
    };
    wps.acceptAllRevisions();
    wps.rejectAllRevisions();
    assert.strictEqual(acceptCalls, 0);
    assert.strictEqual(rejectCalls, 0);
    assert.deepStrictEqual(trace, []);

    revCount = 3;
    wps.acceptAllRevisions();
    assert.strictEqual(acceptCalls, 1);
    assert.deepStrictEqual(trace, [false, true]);

    revCount = 2;
    wps.rejectAllRevisions();
    assert.strictEqual(rejectCalls, 1);
    assert.deepStrictEqual(trace, [false, true, false, true]);
}

console.log("wps-api tests OK");
