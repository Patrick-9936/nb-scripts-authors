// The CLI must agree with shared/protocol.json and shared/vectors.json, the
// single description of the battle protocol used by every client.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { IDS, NAMES, DEFAULTS, MIN, MAX, isDelta, isFlag } from "../src/params.mjs";
import { battleLink, encodeValues, parseBattleLink } from "../src/battle.mjs";

const read = name => JSON.parse(readFileSync(new URL(`../../shared/${name}`, import.meta.url), "utf8"));
const protocol = read("protocol.json");
const vectors = read("vectors.json");

test("parameter tables match the shared protocol", () => {
  const { battle } = protocol;
  assert.deepEqual(IDS, battle.ids);
  assert.deepEqual(NAMES, battle.names);
  assert.deepEqual(DEFAULTS, battle.defaults);
  assert.deepEqual(MIN, battle.min);
  assert.deepEqual(MAX, battle.max);
  assert.deepEqual(IDS.map((_, i) => i).filter(isDelta), battle.delta);
  assert.deepEqual(IDS.map((_, i) => i).filter(isFlag), battle.flags);
});

test("battle links match every shared vector byte for byte", () => {
  for (const item of vectors.valid) {
    const link = battleLink({ script: item.script, token: item.token, values: item.values, banned: item.banned, map: item.map });
    assert.equal(link, item.link, item.name);
    const parsed = parseBattleLink(link);
    assert.equal(parsed.script, item.script);
    assert.deepEqual(parsed.values, item.values);
    assert.deepEqual(parsed.banned, item.payload.bc);
  }
});

test("invalid values are rejected", () => {
  for (const item of vectors.invalid) assert.throws(() => encodeValues(item.values), undefined, item.name);
});
