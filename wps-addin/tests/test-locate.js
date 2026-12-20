"use strict";

// 定位算法回归：倒序应用、原文校验跳过、段号锚定 + 指纹兜底。

const assert = require("assert");
const core = require("../js/core.js");

global.window = global;

function makeDoc(texts) {
    const doc = { texts: texts.slice(), starts: [], ends: [] };
    const reindex = () => {
        let offset = 0;
        doc.starts = [];
        doc.ends = [];
        doc.texts.forEach((text) => {
            doc.starts.push(offset);
            doc.ends.push(offset + text.length);
            offset += text.length;
        });
    };
    reindex();
    doc.full = () => doc.texts.join("");
    doc.replace = (start, end, value) => {
        for (let i = 0; i < doc.texts.length; i += 1) {
            if (start >= doc.starts[i] && end <= doc.ends[i]) {
                const local = start - doc.starts[i];
                const localEnd = end - doc.starts[i];
                doc.texts[i] =
                    doc.texts[i].slice(0, local) + value + doc.texts[i].slice(localEnd);
                reindex();
                return;
            }
        }
        throw new Error("mock 不支持跨段替换");
    };
    doc.paragraphCollection = () => ({
        get Count() {
            return doc.texts.length;
        },
        Item(index) {
            const i = index - 1;
            return {
                Range: {
                    get Start() {
                        return doc.starts[i];
                    },
                    get End() {
                        return doc.ends[i];
                    },
                    get Text() {
                        return doc.texts[i];
                    }
                }
            };
        }
    });
    doc.range = (start, end) => ({
        Start: start,
        End: end,
        HighlightColorIndex: 0,
        Select() {},
        get Text() {
            return doc.full().slice(start, end);
        },
        set Text(value) {
            doc.replace(start, end, value);
        }
    });
    return doc;
}

function install(doc) {
    global.window.Application = {
        ActiveDocument: {
            Paragraphs: doc.paragraphCollection(),
            Tables: { Count: 0, Item: () => null },
            Range: (start, end) => doc.range(start, end)
        },
        Selection: { Range: { Start: 0, End: 0, Select() {} } }
    };
}

const wps = require("../js/wps-api.js");

// 1) 同段两处修改：块内倒序，前面变长不影响后面。
{
    const doc = makeDoc(["0123456789"]);
    install(doc);
    const block = { index: 0, text: "0123456789", range_start: 0, paragraph_number: 1 };
    const result = wps.applyItems(
        [block],
        [
            { paragraph_index: 0, start: 3, end: 4, original: "3", revised: "XX", fixable: true },
            { paragraph_index: 0, start: 7, end: 8, original: "7", revised: "Y", fixable: true }
        ],
        "suggest"
    );
    assert.strictEqual(result.applied, 2);
    assert.strictEqual(result.skipped.length, 0);
    // 正序会得到 012XX45Y789（落到原 6 上），倒序才是正确答案。
    assert.strictEqual(doc.texts[0], "012XX456Y89");
}

// 2) 原文对不上：跳过，绝不写入。
{
    const doc = makeDoc(["0123456789"]);
    install(doc);
    const block = { index: 0, text: "0123456789", range_start: 0, paragraph_number: 1 };
    const result = wps.applyItems(
        [block],
        [{ paragraph_index: 0, start: 3, end: 4, original: "9", revised: "XX", fixable: true }],
        "suggest"
    );
    assert.strictEqual(result.applied, 0);
    assert.strictEqual(result.skipped.length, 1);
    assert.ok(result.skipped[0].reason.indexOf("原文已变更") >= 0);
    assert.strictEqual(doc.texts[0], "0123456789");
}

// 3) 段号失效但全文能精确匹配：靠 exact 兜底找回。
{
    const body = "B".repeat(25);
    const doc = makeDoc(["C", body]);
    install(doc);
    const block = { index: 0, text: body, range_start: 25, paragraph_number: 1 };
    const result = wps.applyItems(
        [block],
        [{ paragraph_index: 0, start: 0, end: 1, original: "B", revised: "Z", fixable: true }],
        "suggest"
    );
    assert.strictEqual(result.applied, 1);
    assert.strictEqual(result.located.exact, 1);
    assert.strictEqual(doc.texts[1], "Z" + "B".repeat(24));
}

// 4) 段号失效、中间被改过：靠首尾指纹兜底。
{
    const PREFIX = "AAAAAAAABBBB";
    const TAIL = "DDDDEEEEEEEE";
    const want = PREFIX + "CCCC" + TAIL;
    const got = PREFIX + "ZZZZ" + TAIL;
    const doc = makeDoc(["另一段完全不同的内容", got]);
    install(doc);
    const block = { index: 0, text: want, range_start: 0, paragraph_number: 1 };
    const result = wps.applyItems(
        [block],
        [{ paragraph_index: 0, start: 0, end: 1, original: "A", revised: "Q", fixable: true }],
        "suggest"
    );
    assert.strictEqual(result.applied, 1);
    assert.strictEqual(result.located.fingerprint, 1);
    assert.strictEqual(doc.texts[1], "Q" + got.slice(1));
}

// 5) 短段落不做指纹：宁可定位不到，也不写到相似短句上。
{
    assert.strictEqual(core.matchesFingerprint("abc", "abd"), false);
    assert.strictEqual(core.matchesFingerprint("abc", "abc"), true);
    const doc = makeDoc(["abc", "abd"]);
    install(doc);
    const block = { index: 0, text: "abd", range_start: 0, paragraph_number: 1 };
    const result = wps.applyItems(
        [block],
        [{ paragraph_index: 0, start: 0, end: 1, original: "a", revised: "Q", fixable: true }],
        "suggest"
    );
    assert.strictEqual(result.applied, 1);
    assert.strictEqual(result.located.exact, 1);
    assert.strictEqual(doc.texts[1], "Qbd");
}

// 6) 目标文本已不存在：上下文锚定失败时 locateItem 必须返回 false，
//    绝不能悄悄按快照相对偏移算出一个位置、选中它并返回 true。
{
    const doc = makeDoc(["甲乙丙丁戊己"]);
    install(doc);
    const block = { index: 0, text: "甲乙丙丁戊己", range_start: 0, paragraph_number: 1 };
    const result = wps.locateItem(
        [block],
        { paragraph_index: 0, start: 1, end: 2, original: "不存在", revised: "X", fixable: true }
    );
    assert.strictEqual(result, false);
    assert.strictEqual(doc.texts[0], "甲乙丙丁戊己");
}

console.log("locate tests OK");
