// The CLI ships in the same release as the app and the desktop build, under one version.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { VERSION } from "../src/cli.mjs";

test("CLI version matches package.json and the repository VERSION file", () => {
  const pkg = JSON.parse(readFileSync(new URL("../package.json", import.meta.url), "utf8"));
  const shared = readFileSync(new URL("../../VERSION", import.meta.url), "utf8").trim();
  assert.equal(pkg.version, shared);
  assert.equal(VERSION, shared);
});
