import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

test("console build emits its entry page", async () => {
  const html = await readFile(new URL("../dist/index.html", import.meta.url), "utf8");
  assert.match(html, /Kibichi Console/);
});
