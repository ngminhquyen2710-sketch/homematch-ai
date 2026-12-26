# Schema dữ liệu căn hộ — `apartments.json`

Tài liệu này mô tả đầy đủ cấu trúc dữ liệu căn hộ đang dùng cho Sale AI
(`sale_ai/data/apartments.json`, 60 bản ghi hiện có, khớp 1-1 với model DB ở
`sale_ai/db/models.py`). Dùng file này để nhờ AI (Claude) generate thêm dữ
liệu **cùng cấu trúc và cùng whitelist** với data hiện tại.

## Yêu cầu khi generate thêm data

> Hãy generate thêm N căn hộ theo đúng schema và các ràng buộc bên dưới,
> xuất ra JSON array, mỗi phần tử có đủ 13 trường, không thêm/bớt trường,
> không dùng giá trị ngoài whitelist đã liệt kê (trừ `id`, `project`,
> `price`, `area_m2`, `floor`, `description` là có thể sáng tạo trong
> phạm vi cho phép).

## Danh sách 13 trường

| # | Trường | Kiểu | Bắt buộc | Giá trị hợp lệ / phạm vi | Ví dụ |
|---|--------|------|----------|--------------------------|-------|
| 1 | `id` | string | ✓ | Định dạng `APT` + số 3 chữ số, tăng dần, không trùng (hiện có APT001–APT060, căn mới nên tiếp `APT061`, `APT062`, ...) | `"APT061"` |
| 2 | `project` | string | ✓ | Tên dự án — hiện có đúng 3 dự án: `Saigon Riverside Heights`, `Celesta Park Residence`, `Metropole Garden City` (có thể thêm dự án mới nếu teammate muốn mở rộng, nhưng cần thống nhất trước vì code không validate trường này) | `"Saigon Riverside Heights"` |
| 3 | `district` | string | ✓ | **Whitelist cứng, chỉ 1 trong 6 giá trị** (validate bởi code, sai sẽ bị từ chối): `Thủ Đức`, `Quận 9`, `Quận 2`, `Quận 7`, `Bình Thạnh`, `Nhà Bè` | `"Thủ Đức"` |
| 4 | `bedrooms` | int | ✓ | 1–4 (theo data hiện tại) | `2` |
| 5 | `area_m2` | float | ✓ | 38.0–115.0 (theo data hiện tại), nên tỉ lệ thuận với `bedrooms` | `63.0` |
| 6 | `price` | int (VND) | ✓ | 1.700.000.000–6.950.000.000 (theo data hiện tại) | `2850000000` |
| 7 | `floor` | int | ✓ | 4–33 (theo data hiện tại) | `25` |
| 8 | `direction` | string | ✓ | **Whitelist cứng, 8 giá trị** (data hiện chỉ dùng 6/8, 2 giá trị còn lại vẫn hợp lệ để dùng thêm): `Đông`, `Tây`, `Nam`, `Bắc`, `Đông Nam`, `Đông Bắc`, `Tây Nam`, `Tây Bắc` | `"Nam"` |
| 9 | `amenities` | list[string] | ✓ | Mỗi căn có 3–4 phần tử, chỉ chọn từ **whitelist 8 giá trị**: `hồ bơi`, `gym`, `chỗ đậu xe` (alias hợp lệ: `chỗ đậu ô tô`), `công viên`, `siêu thị`, `khu vui chơi trẻ em`, `gần trường học` | `["hồ bơi", "gym", "chỗ đậu xe"]` |
| 10 | `description` | string (tự do) | ✓ | Văn bản mô tả tự nhiên, dài ~95–178 ký tự. Văn phong: đặc điểm căn hộ + hướng nắng/gió + view + đối tượng phù hợp + 1 điểm trừ nhỏ (tiếng ồn, tầng thấp, view bị che...) | `"Căn 2 phòng ngủ tầng 25, hướng Nam, tầm nhìn rộng về phía sông Sài Gòn..."` |
| 11 | `status` | string | ✓ | Chỉ 3 giá trị: `available` (~87% data hiện tại), `reserved` (~8%), `sold` (~5%) | `"available"` |
| 12 | `verified_info` | list[string] | ✓ | Hiện tại **luôn cố định 4 phần tử giống nhau** ở mọi bản ghi: `["giá", "diện tích", "số phòng ngủ", "tầng"]` — có thể giữ nguyên hoặc làm biến thiên nếu teammate muốn field này thực tế hơn | `["giá", "diện tích", "số phòng ngủ", "tầng"]` |
| 13 | `unverified_info` | list[string] | ✓ (có thể rỗng `[]`) | 0–2 phần tử, chọn từ: `view thực tế`, `tiếng ồn` (có thể bổ sung nhãn khác nếu cần, nhưng nên thống nhất trước vì chưa có whitelist cứng cho field này) | `["view thực tế"]` |

## Ví dụ 1 bản ghi đầy đủ

```json
{
  "id": "APT001",
  "project": "Saigon Riverside Heights",
  "district": "Thủ Đức",
  "bedrooms": 1,
  "area_m2": 38.0,
  "price": 1700000000,
  "floor": 11,
  "direction": "Đông",
  "amenities": ["hồ bơi", "gym", "chỗ đậu xe"],
  "description": "Căn studio 1 phòng ngủ nhỏ gọn, hướng Đông đón nắng sáng dịu, cửa sổ nhìn ra khoảng sân nội khu. Phù hợp người độc thân hoặc cặp đôi trẻ mới đi làm, cần chỗ ở tiện đi lại.",
  "status": "available",
  "verified_info": ["giá", "diện tích", "số phòng ngủ", "tầng"],
  "unverified_info": ["view thực tế"]
}
```

## Vì sao có whitelist cứng cho `district` / `direction` / `amenities`

Ba trường này được đối chiếu (validate) trong code trích xuất tiêu chí khách
hàng và bộ lọc tìm kiếm:

- `sale_ai/ai/extractor.py` — biến `KNOWN_DISTRICTS`, `KNOWN_DIRECTIONS`,
  `KNOWN_AMENITIES`, `AMENITY_ALIASES`
- `sale_ai/ai/schemas.py` — validator `_normalize_choices` áp dụng cho
  `Criteria.districts`, `Criteria.amenities`, `Criteria.directions`

Nếu data generate thêm dùng giá trị ngoài whitelist (ví dụ thêm quận mới,
hướng mới, tiện ích mới), AI tìm kiếm sẽ **không match được** căn hộ đó cho
tới khi các danh sách trên cũng được cập nhật tương ứng. Nếu teammate cần mở
rộng whitelist, nên báo trước để đồng bộ code.

## Phân bố hiện tại (60 bản ghi) — tham khảo để giữ tỉ lệ tương tự

- `district`: đều nhau, mỗi giá trị đúng 10 căn / 6 giá trị
- `direction`: đều nhau, mỗi giá trị đúng 10 căn / 6 giá trị đang dùng
- `status`: `available` 52, `reserved` 5, `sold` 3
- `amenities`: `hồ bơi` và `gym` xuất hiện ở 100% bản ghi; `chỗ đậu xe` và
  `công viên` ở 50%; `siêu thị`, `khu vui chơi trẻ em`, `gần trường học`
  ở 25%
- `unverified_info`: `view thực tế` ở ~87% bản ghi, `tiếng ồn` ở ~30%,
  phần còn lại rỗng
