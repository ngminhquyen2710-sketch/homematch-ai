import { test } from "node:test";
import assert from "node:assert/strict";
import { amenityMentions } from "../lib/property-description.js";

test("negated and nearby amenity mentions are hints, never confirmed facts", () => {
  assert.deepEqual(amenityMentions("Không có hồ bơi; gần công viên."), ["Hồ bơi", "Công viên"]);
  assert.deepEqual(amenityMentions("Nhà yên tĩnh."), []);
});
