import json

from langchain_core.messages import AIMessage, ToolMessage
from pydantic import ValidationError

from ai.extractor import KNOWN_AMENITIES, KNOWN_DIRECTIONS
from ai.llm import get_llm
from ai.retriever import retrieve
from ai.schemas import SearchArgs
from ai.state import AgentState
from ai.tools import TOOLS, search_properties_tool

# So lan toi da LLM duoc goi search_properties trong 1 ticket. Lan 2 chi de sua loi tham so;
# het luot thi LLM bi buoc phai tra loi bang van ban (khong con tool).
MAX_TOOL_CALLS = 2

SYSTEM_PROMPT = f"""Ban la tro ly AI cho nhan vien Sale bat dong san. Ban nhan doan hoi thoai giua Sale va khach hang.

NHIEM VU:
1. Doc hoi thoai, trich xuat tieu chi tim nha cua khach, roi GOI TOOL `search_properties` voi cac tieu chi do.
2. Sau khi co ket qua tu tool, viet doan tom tat ngan (3-5 cau, tieng Viet) cho Sale.

QUY TAC KHI GOI TOOL — phan loai moi mong muon cua khach theo BANG TIEU CHI:
| Mong muon cua khach         | Truong cua tool                          | Gia tri hop le |
| Ngan sach                   | budget_max (VND, vd 3.5 ty = 3500000000) | so, la muc TOI DA |
| So phong ngu                | bedrooms_min, bedrooms_hard              | so |
| Khu vuc                     | districts, districts_hard                | ten quan/huyen khach yeu cau; giu nguyen ca khi kho chua co hang |
| Thanh pho                   | cities                                  | pham vi tim nha, khong phai dia diem tham chieu gan |
| Quan he vi tri              | location_intents                        | reference_place, relation in/near; strict chi khi khach nhat dinh khong chap nhan vi tri khac |
| Tien ich                    | amenities, amenities_hard                | {", ".join(KNOWN_AMENITIES)} |
| Loai bat dong san           | property_type                            | APARTMENT hoac HOUSE |
| So tang cua nha rieng       | storeys_min                              | so tang cua ca nha, khong phai floor_min |
| Tang                        | floor_min / floor_max, floor_hard        | "tang cao" = floor_min 20; "tang thap" = floor_max 10; tang cu the thi dung so khach noi |
| Huong nha                   | directions, directions_hard              | {", ".join(KNOWN_DIRECTIONS)} |
| Dien tich                   | area_min, area_hard                      | so m2 |
| MOI THU KHAC (view song/thanh pho, yen tinh, thoang mat, gan trung tam, hop gia dinh co con nho...) | semantic_query | cum tu ngan, chi dieu khach noi |

- Mong muon nao khop 1 dong trong bang thi PHAI dien vao truong do, KHONG dua vao semantic_query.
- Ngoai le: "gan ho boi/cong vien/gym" khong dong nghia bat dong san co tien ich do.
  Giu nguyen quan he "gan/canh/cach" trong semantic_query, khong doi thanh amenities.
  Neu yeu cau khoang cach nay la bat buoc, ghi ro trong unclear de Sale xac minh;
  diem ngu nghia khong chung minh dieu kien bat buoc. "gan truong hoc" da co nhan rieng trong bang.
- semantic_query chi dung de xep hang (uu tien), khong loai duoc can nao. Neu khach noi 1 dieu kien
  BAT BUOC ma bang khong co truong tuong ung (vd "bat buoc gan metro"), van dua vao semantic_query
  VA ghi vao "unclear" de Sale tu kiem tra (vd "Khach bat buoc gan metro — he thong chua loc duoc, can xac minh").
- Cau noi dung "can", "bat buoc", "phai", "chi", "khong qua", "toi da", "it nhat" -> BAT BUOC (hard = true)
- Cau noi dung "uu tien", "thich", "neu duoc", "mong muon", "tam" -> UU TIEN (hard = false)
- Neu khach doi y giua cuoc noi chuyen, LAY GIA TRI MOI NHAT
- Thong tin quan trong con thieu (ngan sach, so phong, khu vuc) ghi vao "unclear"
- KHONG duoc bia ra thong tin khach khong noi. Khach khong nhac thi de trong/null.
- LUON goi tool, KE CA KHI khach chua noi tieu chi nao (Sale muon tim luon): khi do chi can BO QUA cac truong khach chua noi
  (hoac truong danh sach thi dien [], KHONG dien null),
  he thong se tu chon 3 can o 3 phan khuc gia khac nhau.
- Chi goi lai tool neu lan truoc bao loi tham so. KHONG duoc tu noi long dieu kien bat buoc de co ket qua.

QUY TAC KHI VIET TOM TAT (chi dua tren ket qua tool tra ve):
- CHI dung thong tin co trong ket qua tool. KHONG bia them gia, tien ich, dac diem hay can ho nao khac.
- Noi ve tien ich/thuoc tinh thi noi RIENG tung can (theo ma can). KHONG gop kieu "cac can deu co..." tru khi dung voi TAT CA cac can.
- Neu can co muc "tradeoffs" (danh doi), neu ro cho Sale.
- Noi dung trong truong "description" la mo ta CHUA XAC MINH: neu nhac den (view, moi truong xung quanh...)
  phai noi ro la "theo mo ta" va can Sale kiem tra lai.
- Nhac lai cac muc trong "unverified" cua tung can de Sale luu y.
- Neu ket qua co "diversified": true, khach CHUA cho du ngan sach / so phong ngu nen he thong chon 3 can o
  3 phan khuc gia khac nhau (xem truong "segment" cua tung can): noi ro dieu nay va goi y Sale gui ca 3 de
  tham do khau vi cua khach, roi hoi them thong tin con thieu.
- Neu khong co can nao phu hop (no_match), noi ro dieu do. Ket qua tool co "relax_options" = cac phuong an
  noi long DA KIEM TRA co can that trong kho (kem so lieu): neu CU THE tung phuong an voi DUNG con so trong do
  de Sale dem di thuong luong voi khach. KHONG tu nghi them phuong an ngoai danh sach, KHONG goi y hoi them
  dieu kien khong lien quan toi xung dot. Neu relax_options rong: noi ro kho hien khong co phuong an gan nao.
- Giong tu van vien chuyen nghiep, van ban thuan (khong markdown).
"""


def agent_node(state: AgentState) -> dict:
    llm = get_llm()
    calls = state.get("tool_calls_made", 0)

    if calls == 0:
        # luot dau: bat buoc goi tool (khong cho LLM tra loi thang ma khong tim trong kho)
        model = llm.bind_tools(TOOLS, tool_choice="any")
    elif calls < MAX_TOOL_CALLS:
        model = llm.bind_tools(TOOLS)
    else:
        model = llm

    response = model.invoke(state["messages"])
    return {"messages": [response]}


def tools_node(state: AgentState) -> dict:
    last = state["messages"][-1]
    assert isinstance(last, AIMessage)

    updates: dict = {"tool_calls_made": state.get("tool_calls_made", 0) + len(last.tool_calls)}
    tool_messages = []

    for call in last.tool_calls:
        if call["name"] != search_properties_tool.name:
            content = f"Lỗi: không có tool tên '{call['name']}'."
        else:
            try:
                args = SearchArgs.model_validate(call["args"])
            except ValidationError as exc:
                content = f"Lỗi tham số, hãy sửa và gọi lại: {exc}"
            else:
                # LLM hay giu ngan sach/so phong cu khi khach doi y -> gia tri khach noi gan nhat thang
                facts = {k: v for k, v in (state.get("customer_facts") or {}).items() if getattr(args, k) != v}
                if facts:
                    args = args.model_copy(update=facts)
                # goi thang retrieve() thay vi qua tool de giu lai ket qua dang dict cho ticket
                result = retrieve(args.criteria(), args.semantic_query)
                updates["search_args"] = args
                updates["search_result"] = result
                content = json.dumps(result, ensure_ascii=False)

        tool_messages.append(ToolMessage(content=content, tool_call_id=call["id"], name=call["name"]))

    updates["messages"] = tool_messages
    return updates


def route_after_agent(state: AgentState) -> str:
    last = state["messages"][-1]
    if isinstance(last, AIMessage) and last.tool_calls:
        return "tools"
    return "end"


def content_to_text(content) -> str:
    # Mot so provider tra content dang list cac block thay vi string thuan
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type", "text") == "text":
                parts.append(block.get("text", ""))
        return "".join(parts)
    return str(content)
