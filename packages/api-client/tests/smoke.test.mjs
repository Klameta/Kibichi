import assert from "node:assert/strict";
import test from "node:test";
import { API_CLIENT_PACKAGE_NAME } from "../dist/index.js";

test("API client package exports its scaffold identity", () => {
  assert.equal(API_CLIENT_PACKAGE_NAME, "@kibichi/api-client");
});
