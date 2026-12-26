"""Explicit synthetic inventory for isolated tests only; never deployed as a seed."""
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb

from src.core.database import db, settings


def seed():
    if not conninfo_to_dict(settings.database_url)["dbname"].endswith("_test"):
        raise ValueError("Synthetic fixtures require an explicitly named *_test database")
    with db(write=True) as c:
        for n, district in enumerate(("Binh Thanh", "Thu Duc", "Binh Chanh"), 1):
            c.execute(
                "INSERT INTO projects(id,name,district,developer,legal_status,description) VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (
                    "P" + str(n),
                    "HomeMatch Demo " + str(n),
                    district,
                    "Đơn vị giả lập",
                    "Dữ liệu giả lập, không xác nhận pháp lý",
                    "Dự án giả lập dùng để kiểm thử và trình diễn",
                ),
            )
            for j in range(1, 26):
                c.execute(
                    "INSERT INTO properties(id,project_id,price,bedrooms,area,floor,balcony,view,amenities,availability) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                    (
                        f"P{n}-{j:02d}",
                        f"P{n}",
                        1_500_000_000 + n * 200_000_000 + j * 50_000_000,
                        1 + j % 3,
                        45 + j * 2,
                        j,
                        None if j % 5 == 0 else ("N", "S", "E", "W")[j % 4],
                        None if j % 4 == 0 else "city",
                        None if j % 6 == 0 else Jsonb(["park"] + (["pool"] if j % 2 == 0 else ["school"])),
                        "SOLD" if j % 11 == 0 else "HELD" if j % 7 == 0 else "AVAILABLE",
                    ),
                )
        c.execute("UPDATE properties u SET title=p.name || ' · ' || u.id, district=p.district, city='TP. Hồ Chí Minh' FROM projects p WHERE p.id=u.project_id")
