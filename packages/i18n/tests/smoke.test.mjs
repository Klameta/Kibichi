import assert from "node:assert/strict";
import test from "node:test";
import { I18N_PACKAGE_NAME } from "../dist/index.js";

test("i18n package exports its scaffold identity", () => {
  assert.equal(I18N_PACKAGE_NAME, "@kibichi/i18n");
});
