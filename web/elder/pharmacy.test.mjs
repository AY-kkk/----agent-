import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = dirname(fileURLToPath(import.meta.url));

test("药事导购页提供适老入口、药品卡和安全提示", async () => {
  const html = await readFile(resolve(root, "pharmacy.html"), "utf8");
  assert.match(html, /药事导购/);
  for (const marker of ["pharmacy-heading", "medicine-input", "product-list", "safety-note", "pharmacy-nav"]) {
    assert.match(html, new RegExp(`id=["']${marker}["']`), `缺少 ${marker}`);
  }
});

test("药事前端使用受控转写协议并处理风险与购物车帧", async () => {
  const js = await readFile(resolve(root, "pharmacy.js"), "utf8");
  assert.match(js, /\/ws\/pharmacy\//);
  assert.match(js, /user_transcript/);
  assert.match(js, /blocked/);
  assert.match(js, /cart_confirmation/);
});

test("长辈端底部导航将药事导购放在通话与关心我的事之间", async () => {
  const html = await readFile(resolve(root, "index.html"), "utf8");
  const nav = html.slice(html.indexOf('<nav class="tabbar"'));
  const call = nav.indexOf('href="./index.html"');
  const pharmacy = nav.indexOf('href="./pharmacy.html"');
  const memories = nav.indexOf('href="./memories.html"');
  assert.ok(call >= 0 && pharmacy >= 0 && memories >= 0);
  assert.ok(call < pharmacy && pharmacy < memories);
});

test("Vercel 路由将仓库根路径映射到 web 前端入口", async () => {
  const config = JSON.parse(await readFile(resolve(root, "../../vercel.json"), "utf8"));
  const sources = (config.rewrites || []).map((item) => item.source);
  for (const source of ["/", "/index.html", "/elder", "/elder/", "/parent", "/shared/:path*"]) {
    assert.ok(sources.includes(source), `缺少 ${source} 路由`);
  }
});
