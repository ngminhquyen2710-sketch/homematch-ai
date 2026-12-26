const terms = [
  ["Hồ bơi", /hồ bơi|bể bơi/i], ["Công viên", /công viên/i],
  ["Trường học", /trường học/i], ["Gym", /\bgym\b|phòng tập/i],
  ["Siêu thị", /siêu thị/i], ["Chỗ đậu xe", /đậu xe|đỗ xe|để xe/i],
  ["Khu vui chơi trẻ em", /khu vui chơi/i],
];

// Mentions can be nearby, negated or unverified: never select checkboxes from them.
export function amenityMentions(description = "") {
  return terms.filter(([, pattern]) => pattern.test(description.normalize("NFC"))).map(([label]) => label);
}
