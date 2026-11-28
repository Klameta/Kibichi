import assert from "node:assert/strict";
import test from "node:test";
import { UI_PACKAGE_NAME } from "../dist/index.js";

test("UI package exports its scaffold identity", () => {
  assert.equal(UI_PACKAGE_NAME, "@kibichi/ui");
});
