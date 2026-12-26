import { readdir } from "node:fs/promises";
import assert from "node:assert/strict";
import { browserLanes } from "../e2e-lanes.mjs";

const specs = (await readdir(new URL("../e2e", import.meta.url))).filter(name => name.endsWith(".spec.js")).sort();
const assigned = Object.values(browserLanes).flat();
assert.equal(new Set(assigned).size, assigned.length, "A browser spec has multiple release owners");
assert.deepEqual(assigned.sort(), specs, "Assign each browser spec to an explicit release lane");
console.log(`PASS: ${specs.length} browser specs assigned to ${Object.keys(browserLanes).join(', ')}`);
