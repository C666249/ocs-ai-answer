#!/usr/bin/env node
/* 把 OCS题库助手.user.js 里的 DOCX 生成代码抽出来独立跑一遍，写出真正的 docx。
 *
 * 为什么需要它：脚本里的 docx 是在浏览器现场拼的（手写 zip），
 * 改了脚本就得确认「生成出来的东西仍然合法、仍能被 study-hub 解析」。
 * 这个 harness 只取 DOCX-BEGIN / DOCX-END 之间的代码，不依赖浏览器环境。
 *
 * 用法：
 *   node tools/test_docx_js.js <题库.json> <输出.docx> [标题]
 *   runtime\python.exe tools\validate_studyhub_docx.py <输出.docx>
 */
const fs = require('fs');
const path = require('path');

const scriptPath = path.join(__dirname, '..', 'OCS题库助手.user.js');
const src = fs.readFileSync(scriptPath, 'utf8');

const beginMark = src.indexOf('DOCX-BEGIN');
const endMark = src.indexOf('DOCX-END');
if (beginMark < 0 || endMark < 0) {
  console.error('找不到 DOCX-BEGIN / DOCX-END 标记');
  process.exit(2);
}
const code = src.slice(src.indexOf('*/', beginMark) + 2, src.lastIndexOf('/*', endMark));
const api = new Function(code + '\nreturn { dhBuildBlob: dhBuildBlob, dhNormalize: dhNormalize, dhParas: dhParas };')();

const input = process.argv[2];
const output = process.argv[3];
if (!input || !output) {
  console.error('用法: node tools/test_docx_js.js <题库.json> <输出.docx> [标题]');
  process.exit(2);
}

const items = JSON.parse(fs.readFileSync(input, 'utf8'));
const title = process.argv[4] || 'OCS作业';
const r = api.dhBuildBlob(Array.isArray(items) ? items : (items.items || []), title);

r.blob.arrayBuffer().then((buf) => {
  fs.writeFileSync(output, Buffer.from(buf));
  console.log('题目 %d 道 / 规整提示 %d 条 / %d 字节 -> %s',
    r.count, r.warnings.length, buf.byteLength, output);
  r.warnings.slice(0, 6).forEach((w) => console.log('  - ' + w));
}).catch((e) => {
  console.error('生成失败: ' + e.message);
  process.exit(1);
});
