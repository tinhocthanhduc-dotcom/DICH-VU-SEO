// Dựng video từ file dữ liệu: node render.mjs props/hp108w.json ra/video.mp4
// Biến môi trường: CHROME=<đường dẫn chrome-headless-shell> (bỏ trống thì Remotion tự tải),
//                 SO_LUONG=<số khung dựng song song> (mặc định nửa số nhân CPU).
import {bundle} from '@remotion/bundler';
import {renderMedia, selectComposition} from '@remotion/renderer';
import {readFileSync, mkdirSync} from 'node:fs';
import {dirname, resolve} from 'node:path';
import os from 'node:os';

const [propsFile = 'props/hp108w.json', out = 'ra/video.mp4'] = process.argv.slice(2);
const inputProps = JSON.parse(readFileSync(propsFile, 'utf8'));
const t0 = Date.now();
const serveUrl = await bundle({entryPoint: resolve('src/index.ts'), publicDir: resolve('public')});
const t1 = Date.now();
const opts = {
  serveUrl, id: 'VideoBanHang', inputProps,
  browserExecutable: process.env.CHROME || null,
  chromiumOptions: {gl: 'swangle'},
};
const composition = await selectComposition(opts);
mkdirSync(dirname(out), {recursive: true});
let last = -1;
await renderMedia({
  ...opts, composition, codec: 'h264', crf: 20, outputLocation: out,
  concurrency: Number(process.env.SO_LUONG) || Math.max(1, Math.floor(os.cpus().length / 2)),
  audioCodec: 'aac',
  onProgress: ({progress}) => {
    const p = Math.floor(progress * 10);
    if (p !== last) { last = p; process.stdout.write(`${p * 10}% `); }
  },
});
const t2 = Date.now();
console.log(`\nXong ${out}: ${composition.durationInFrames / composition.fps}s video, đóng gói ${(t1 - t0) / 1000}s, dựng ${(t2 - t1) / 1000}s, ${os.cpus().length} nhân CPU`);
