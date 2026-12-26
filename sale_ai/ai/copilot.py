"""
AI Copilot cho Sale — chay ngam ben canh cuoc tro chuyen.

Sau MOI tin nhan cua khach, backend goi analyze_conversation() de:
  1. Cap nhat "ho so nhu cau" (tieu chi da biet den thoi diem nay)
  2. Chi ra thong tin quan trong con THIEU / MO HO
  3. Canh bao yeu cau MAU THUAN / KHONG THUC TE (vd 3PN + view dep nhung ngan sach thap)
  4. Goi y 1-3 cau Sale co the nhan tiep cho khach
  5. Quyet dinh da DU THONG TIN de tim chua -> neu du, giao dien Sale hien nut "Tim phong"
     (nut nay dung lai ho so da phan tich, khong goi LLM doc lai chat)

Che do "llm": 1 structured call trich xuat tieu chi va goi y theo hoi thoai.
Code kiem tra kha thi tren kho that; canh bao kho khong do LLM suy doan.
Che do "rule" (khong co API key / LLM loi): regex + cau hoi mau, van co buoc kiem tra kho.
"""

import logging
import re
from collections import defaultdict
from typing import Literal

from db.database import get_session
from db.models import Property
from pydantic import BaseModel, Field, create_model
from sqlalchemy import select

from ai.extractor import (
    AMENITY_ALIASES,
    KNOWN_AMENITIES,
    KNOWN_DIRECTIONS,
    catalog_districts,
    city_mentions,
    extract_criteria,
    latest_customer_facts,
    mask_pii,
    transcript_from_messages,
)
from ai.geo import (
    district_key,
    match_catalog,
    mentions_place,
    nearby_districts,
    nearest_in_catalog,
    resolve_place,
    short_name,
)
from ai.llm import get_llm, llm_available
from ai.retriever import _hard_filter, group_summary, relax_plans, resolve_unit_refs
from ai.schemas import Criteria, SearchArgs
from ai_ops.runtime import traced

# Ban "long" cua SearchArgs: cung truong + mo ta (de LLM biet cach dien) nhung KHONG co validator,
# de gia tri ngoai danh sach (vd "Quan 1") khong lam hong ca lan phan tich — code se tu xu ly.
# Moi truong deu cho phep null (Groq kiem tra schema rat chat, LLM hay tra null cho list rong);
# budget_max de float de nhan ca khi LLM tra "3.5" (don vi ty) — _clean_criteria se quy doi ve VND.
CriteriaSnapshot = create_model(
    "CriteriaSnapshot",
    **{
        name: ((float | None) if name == "budget_max" else f.annotation | None, f)
        for name, f in SearchArgs.model_fields.items() if name != "unclear"
    },
)


Topic = Literal["budget", "bedrooms", "district", "household"]


class ExtractionResult(BaseModel):
    """Buoc 1: tieu chi tim nha cua khach tinh den thoi diem hien tai."""

    criteria: CriteriaSnapshot
    declined: list[Topic] | None = Field(
        default=None,
        description=(
            "Chu de khach TU CHOI / khong muon / khong the cung cap, HOAC khach that su KHONG BIET / "
            "chua ro cau tra loi (vd 'em cung chua biet ngan sach the nao', 'chua ro lam'), HOAC khach "
            "bao cu tien hanh tim luon khong can hoi/cung cap gi them (vd 'cu tim giup em di', "
            "'tim dai di', 'sao cung duoc, tim luon di'): budget = ngan sach, bedrooms = so phong ngu, "
            "district = khu vuc, household = so nguoi o / muc dich. Khach noi chung chung 'khong the "
            "cung cap them thong tin', 'chua biet gi ca', hoac bao cu tim luon thi liet ke MOI chu de "
            "con chua biet. Khach co the go tat/sai chinh ta (vd 'k muon cug cap', 'chua bit') — van "
            "phai hieu dung y, khong bo sot chi vi loi chinh ta."
        ),
    )
    household: str = Field(
        default="",
        description="So nguoi o / thanh phan gia dinh / muc dich (o hay dau tu) neu khach da noi, vd '4 nguoi, 2 con nho'.",
    )
    missing_info: list[str] = Field(
        default_factory=list,
        description="Thong tin THIET YEU con thieu hoac mo ho (tieng Viet, ngan gon).",
    )


QuestionTopic = Literal["budget", "bedrooms", "district", "household", "conflict", "confirm", "other"]
WarningTopic = Literal["no_match", "budget", "household", "district", "contradiction", "semantic", "missing", "other"]


class Question(BaseModel):
    topic: QuestionTopic = Field(
        description=(
            "Chu de chinh cua cau: budget = hoi ngan sach; bedrooms = hoi so phong ngu; district = hoi khu vuc; "
            "household = hoi so nguoi o / muc dich; conflict = neu mau thuan va de xuat noi long; "
            "confirm = xac nhan lai nhu cau; other = khac."
        )
    )
    text: str = Field(description="Tin nhan Sale gui nguyen van cho khach (Sale xung 'em', goi khach 'anh/chi').")


class Warning(BaseModel):
    topic: WarningTopic = Field(
        description=(
            "no_match = kho khong co can dat; budget = ngan sach khong du; household = so phong khong hop so nguoi; "
            "district = khu vuc kho khong co; contradiction = khach noi 2 dieu trai nguoc; "
            "semantic = ve view/yen tinh/moi truong (mong muon mo ta); "
            "missing = chi noi thong tin con thieu / khach chua cung cap; other = khac."
        )
    )
    text: str = Field(description="1 cau canh bao, kem so lieu lay tu DU KIEN.")


class AdviceResult(BaseModel):
    """Buoc 3: loi khuyen cho Sale."""

    warnings: list[Warning] = Field(
        default_factory=list,
        description="Yeu cau mau thuan / khong thuc te. Moi van de 1 canh bao.",
    )
    suggested_questions: list[Question] = Field(
        default_factory=list,
        description="1-3 tin nhan Sale gui duoc ngay.",
    )
    ready_to_search: bool = Field(description="True neu da du thong tin de tim can va khong con mau thuan lon.")
    note: str = Field(default="", description="1 cau ngan tom tat tinh hinh cho Sale.")


class ConsultationAnalysis(ExtractionResult):
    """Extract criteria and conversation-only advice in a single provider dispatch."""
    advice: AdviceResult


EXTRACT_PROMPT = """Ban trich xuat nhu cau mua can ho hoac nha o tu cuoc chat giua Sale va khach hang.

- Doc TOAN BO hoi thoai. Khach doi y thi lay gia tri MOI NHAT. Khach chua noi thi de null/rong, KHONG bia.
  QUAN TRONG: khach bao "cu tim di"/"khong can hoi them" CHI co nghia la bo qua cac truong CON THIEU
  (chua tung nhac toi) — TUYET DOI KHONG duoc xoa/bo qua nhung gia tri khach DA noi ro tu truoc trong
  cung hoi thoai (vd da noi "4 ty" o tin truoc thi budget_max van phai la 4 ty, khong duoc de null).
- Phan loai bat buoc/uu tien theo cach khach noi: "can, phai, chi, toi da, it nhat" = bat buoc (hard=true);
  "thich, uu tien, neu duoc, tam" = uu tien (hard=false).
- budget_max la SO VND DAY DU: 3 ty = 3000000000, 2 ty ruoi = 2500000000.
- property_type: APARTMENT cho can ho/chung cu; HOUSE cho nha rieng/nha pho/biet thu. Khong nhac thi null.
- So tang cua ca nha rieng dung storeys_min, khong dung floor_min. Floor la tang can ho trong toa nha.
- Khu vuc / tien ich / huong: dung ten khach noi; neu trung danh sach hop le thi viet dung nhu danh sach.
  Thanh pho (vd Ha Noi) dung cities, KHONG dung districts. Thanh pho da la pham vi tim hop le;
  "o Ha Noi gan Bac Ninh" => cities chi co Ha Noi; Bac Ninh la moc gan, dung location_intents
  voi reference_place="Bắc Ninh", relation="near". Khong dua moc gan vao cities/districts.
  location_intents ghi quan he in/near; strict=true chi khi khach nhat dinh/chi chap nhan vi tri do.
  "gan ranh gioi Bac Ninh" la uu tien gan bien gioi tinh, khong phai tim nha trong Bac Ninh.
  Khong tu bia khoang cach den ranh gioi khi kho khong co du lieu ban do/khoang cach.
  khong bat buoc khach phai chon them quan/huyen. Household/muc dich la thong tin tuy chon:
  khach chua biet/tu choi thi khong hoi lai va khong chan tim khi da co tieu chi chinh.
  QUAN TRONG: khach nhac toi BAT KY dia diem/khu vuc nao (ke ca ngoai danh sach, ngoai TP.HCM, hoac
  ro rang khong lien quan nhu 1 thanh pho nuoc ngoai) DEU PHAI ghi nguyen van vao cities (thanh pho)
  hoac districts (quan/huyen/dia diem) — KHONG duoc
  bo qua/de trong chi vi no khong hop le, de code kiem tra va bao Sale tu choi/goi y neu can.
  KHU VUC hop le: {districts}
  TIEN ICH hop le: {amenities}
  HUONG hop le: {directions}
- semantic_query CHI gom mong muon KHONG co truong rieng (view song, yen tinh, thoang mat, gan metro...).
  KHONG dua gia, so phong, khu vuc, tien ich, tang, huong, dien tich vao semantic_query.
- missing_info: chi thong tin THIET YEU con thieu, theo thu tu: ngan sach > so phong ngu > khu vuc.
  Them so nguoi o / muc dich khi can de danh gia so phong. KHONG liet ke tang, huong, dien tich, tien ich
  neu khach chua nhac (do la tuy chon). Khach tra loi mo ho ("tam tam", "gia hop ly") thi ghi can lam ro gi.
  Khach noi "khu vuc nao cung duoc", "sao cung duoc"... tuc la DA TRA LOI (khong gioi han) -> KHONG con thieu.
- declined: chu de khach TU CHOI cung cap ("khong muon noi", "khong the cung cap them thong tin", "bi mat"...)
  HOAC khach that su KHONG BIET / chua ro ("em cung khong biet", "chua ro lam", "khong chac"...)
  HOAC khach bao cu tim luon khong can hoi them ("cu tim giup em di", "tim dai di", "sao cung duoc,
  tim luon di"). Khach co the go tat/sai chinh ta, van phai hieu dung y.
  Chu de da tu choi/khong biet/bao tim luon KHONG dua vao missing_info.
"""

QUESTION_VOICE_PROMPT = """Quy tắc cho suggested_questions: đây là tin nhắn của Sale gửi trực tiếp cho khách,
không phải lời AI nói với Sale. Sale xưng "em", gọi khách "anh/chị".
Mở đầu bằng "Dạ", "Anh/chị" hoặc đi thẳng vào câu hỏi.
Không gọi khách là "em": không dùng "Em ơi", "Em à", "Em ạ", "Em có thể cho anh biết...".
Không viết lời dẫn như "Em muốn hỏi..." hay "Em có thể hỏi anh/chị...".
Ví dụ đúng: "Dạ, anh/chị dự tính ngân sách tối đa khoảng bao nhiêu ạ?".
"""


ADVICE_PROMPT = """Ban la AI copilot ngoi canh nhan vien Sale bat dong san, theo doi cuoc chat giua Sale va khach.
Khach KHONG nhin thay ban; ban chi tu van rieng cho Sale.

Ban duoc cung cap: hoi thoai, ho so nhu cau da trich xuat, DU KIEN KIEM TRA KHO (do code tinh tren database that)
va BANG KHO CAN. Hay:
1. warnings: yeu cau mau thuan / khong thuc te. Vd: kho khong co can nao dat dieu kien (xem DU KIEN); so phong
   qua it so voi so nguoi o (6 nguoi ma 1 phong ngu); khach noi 2 dieu trai nguoc nhau. Moi van de 1 canh bao,
   ngan gon. Thong tin con THIEU khong phai canh bao (da hien rieng, neu co thi topic = missing). Mong muon trong semantic_query (view, yen tinh...)
   se duoc xep hang theo MO TA can ho luc tim — bang kho khong the hien, KHONG phai mau thuan, khong canh bao.
   Khong co van de thi de rong.
2. suggested_questions: 1-3 tin nhan Sale gui duoc ngay, tu nhien, lich su, moi tin toi da 1-2 y.
   - Sale LUON xung "em", goi khach "anh/chi" (hoac "anh"/"chi" neu khach da tu xung).
     Dung: "Anh/chị cho em xin ngân sách dự kiến ạ?"  SAI: "Em có thể cho anh biết..." (dao vai),
     "Em có thể hỏi anh/chị...", "Em muốn hỏi..." (loi dan, khong phai loi Sale noi), "Em ạ, ..." (sai ngu phap).
     Mo dau tu nhien bang "Dạ", "Anh/chị" hoac vao thang y chinh.
   - Khach da noi "khu vuc nao cung duoc" / "sao cung duoc" thi KHONG hoi lai dieu do.
   - Thong tin danh dau "KHÁCH TỪ CHỐI" trong ho so: TUYET DOI KHONG hoi lai va KHONG canh bao ve no. Neu khach
     tu choi ngan sach hoac so phong ngu: goi y 1 tin moi khach xem truoc vai can o cac muc gia khac nhau
     (topic other), va note nhac Sale bam "Tim luon" de lay 3 can o 3 phan khuc gia.
   - Neu co canh bao: tin dau tien kheo leo neu thuc te va de xuat 1-2 PHUONG AN NOI LONG lay tu DU KIEN
     (khong phan xet khach). Neu DU KIEN khong co phuong an nao, hoi khach uu tien giu dieu gi.
   - Neu con thieu thong tin: hoi thong tin quan trong nhat truoc.
   - Neu da du thong tin va khong co canh bao: CHI 1 cau xac nhan ngan lai nhu cau (ngan sach, so phong, khu vuc)
     truoc khi gui can. Khong hoi them tang/huong/tien ich khach chua nhac.
3. ready_to_search: true khi da biet ngan sach VA so phong ngu, va kho CO can dat dieu kien.
4. note: 1 cau tom tat cho Sale.

QUY TAC SO LIEU (quan trong nhat): moi con so, khu vuc, muc gia, so can trong warnings va suggested_questions
PHAI lay nguyen tu DU KIEN KIEM TRA KHO hoac BANG KHO CAN. Khong suy dien, khong lam tron len/xuong,
khong de xuat khu vuc/so phong ma du kien khong cho thay la co can phu hop.

BANG KHO CAN (chi can dang mo ban):
{inventory}
""" + "\n" + QUESTION_VOICE_PROMPT


# ---------------------------------------------------------------- du lieu kho that

# ngan sach < 70% gia can re nhat dat cac dieu kien con lai -> coi la khong thuc te, noi thang voi khach
UNREALISTIC_BUDGET_RATIO = 0.7


def _fmt_ty(vnd: float) -> str:
    return f"{vnd / 1e9:.2f}".rstrip("0").rstrip(".") + " tỷ"


def inventory_summary() -> str:
    """Bang gia theo khu vuc x so phong ngu — de LLM noi co can cu thay vi doan."""
    session = get_session()
    try:
        apartments = list(session.scalars(select(Property).where(Property.searchable())))
    finally:
        session.close()

    cells: dict[tuple[str, int], list[Property]] = defaultdict(list)
    for apt in apartments:
        cells[(apt.district, apt.bedrooms)].append(apt)

    lines = [f"Tong {len(apartments)} can. Dong: khu vuc | so PN | so can | gia | dien tich | tang | tien ich (so can co)"]
    for (district, bedrooms), apts in sorted(cells.items(), key=lambda item: (item[0][0], item[0][1] if item[0][1] is not None else -1)):
        prices = [a.price for a in apts]
        areas = [a.area_m2 for a in apts]
        floors = [a.floor for a in apts if a.floor is not None]
        amenity_counts: dict[str, int] = defaultdict(int)
        for a in apts:
            for x in a.amenities:
                amenity_counts[x] += 1
        amenities = ", ".join(f"{x} {n}" for x, n in sorted(amenity_counts.items()))
        lines.append(
            f"- {district} | {bedrooms}PN | {len(apts)} can | {_fmt_ty(min(prices))}–{_fmt_ty(max(prices))} "
            f"| {min(areas):g}–{max(areas):g} m2 | tang {min(floors) if floors else '?'}–{max(floors) if floors else '?'} | {amenities}"
        )
    return "\n".join(lines)


# ---------------------------------------------------------------- kiem tra kha thi (deterministic)

def feasibility_check(criteria: Criteria) -> dict:
    """Dem so can qua bo loc cung (dung logic cua retriever); neu = 0, thu noi long tung dieu kien
    (dung chung relax_plans voi ket qua tim can, nen so lieu 2 noi luon khop nhau)."""
    session = get_session()
    try:
        matched = _hard_filter(session, criteria)
        result = {"matches": len(matched), "summary": group_summary(matched), "relax_options": [],
                  "cheapest_without_budget": None,
                  "matching_districts": sorted({a.district for a in matched if a.district})}
        if not matched:
            result["relax_options"] = [f"{p['label']} → {p['summary']}" for p in relax_plans(session, criteria)]
            if criteria.budget_max is not None:
                others = _hard_filter(session, criteria.model_copy(update={"budget_max": None}))
                result["cheapest_without_budget"] = min((a.price for a in others), default=None)
        return result
    finally:
        session.close()


def _facts_text(criteria: Criteria, feasibility: dict) -> str:
    if feasibility["matches"]:
        return (f"Kho co {feasibility['matches']} can dat moi dieu kien bat buoc hien tai "
                f"(re nhat: {feasibility['summary']}).")
    text = "Kho KHONG co can nao dat du cac dieu kien bat buoc hien tai."
    if feasibility["relax_options"]:
        text += " Cac phuong an noi long CO can that:\n" + "\n".join(f"- {o}" for o in feasibility["relax_options"])
    else:
        text += " Noi long rieng tung dieu kien cung khong co can nao."
    return text


# ---------------------------------------------------------------- chuan hoa ket qua LLM

def _split_known(values: list[str], allowed: list[str]) -> tuple[list[str], list[str]]:
    lookup = {a.lower(): a for a in allowed}
    known, unknown = [], []
    for v in values:
        canonical = lookup.get(v.strip().lower())
        (known if canonical else unknown).append(canonical or v.strip())
    return list(dict.fromkeys(known)), unknown


def catalog_cities() -> list[str]:
    session = get_session()
    try:
        return sorted(c for c in session.scalars(select(Property.city).where(Property.searchable()).distinct()) if c)
    finally:
        session.close()


def assess_places(bad_places: list[str], catalog: list[str]) -> list[dict]:
    """Phan loai tung noi khach nhac ma kho khong co hang — dung chung cho Copilot va tro ly khach:
      near    : trong Ha Noi, co quan dang ban giap ranh / trong ban kinh FAR_KM -> goi y lan can
      far     : trong Ha Noi nhung xa cac can dang ban (vd ngoai thanh Ba Vi) -> noi thang la xa, kem km
      outside : tinh/thanh khac -> noi thang la chua ban o do
      unknown : khong nhan ra dia danh -> hoi lai vi tri, KHONG liet ke ca kho"""
    out = []
    for label in bad_places:
        place = resolve_place(label)
        district = place["district"]
        item = {"label": label, "district": district, "near": [], "nearest": []}
        if place["kind"] == "province":
            item["verdict"] = "outside"
        elif district:
            item["near"] = nearby_districts([district], catalog)
            item["nearest"] = nearest_in_catalog(district, catalog)
            item["verdict"] = "near" if item["near"] else "far" if item["nearest"] else "outside"
        else:
            item["verdict"] = "unknown"
        out.append(item)
    return out


def _place_name(item: dict) -> str:
    label = short_name(item["label"])
    district = item.get("district")
    # dia danh -> ghi kem quan de khach biet he thong hieu dung ("Hồ Gươm (Hoàn Kiếm)")
    return f"{label} ({district})" if district and district_key(district) != district_key(label) else label


def _district_rejection_message(places: list[dict]) -> str | None:
    """Tin nhan Sale co the bam gui thang cho khach khi khach hoi khu vuc kho khong co hang.
    AI chi GOI Y, khong tu quyet dinh gui — Sale la nguoi bam chon."""
    if not places:
        return None
    by = {v: [p for p in places if p["verdict"] == v] for v in ("near", "far", "outside", "unknown")}
    parts = []
    if by["outside"]:
        cities = ", ".join(catalog_cities()) or "khu vực hiện có"
        parts.append(f"Dạ hiện bên em chỉ bán nhà ở {cities}, chưa có căn ở "
                     f"{', '.join(_place_name(p) for p in by['outside'])} nên em chưa hỗ trợ được khu vực này ạ.")
    if by["near"]:
        near = list(dict.fromkeys(d for p in by["near"] for d in p["near"]))[:3]
        parts.append(f"Dạ khu vực {', '.join(_place_name(p) for p in by['near'])} hiện bên em chưa có căn phù hợp ạ, "
                     f"nhưng bên em đang có căn ở khu vực lân cận như {', '.join(short_name(d) for d in near)}, "
                     "anh/chị có muốn em gửi tham khảo không ạ?")
    for p in by["far"]:
        name, km = p["nearest"][0]
        parts.append(f"Dạ khu vực {_place_name(p)} khá xa so với các căn bên em đang bán ạ, gần nhất là "
                     f"{short_name(name)} (cách khoảng {km:g} km). Anh/chị có muốn tham khảo căn ở đó không ạ?")
    if by["unknown"]:
        parts.append(f"Dạ em chưa xác định được vị trí {', '.join(_place_name(p) for p in by['unknown'])}, "
                     "anh/chị cho em xin tên quận hoặc một địa điểm gần đó để em tìm căn gần nhất ạ.")
    return " ".join(parts)


def _place_warning(places: list[dict]) -> str:
    text = {"near": lambda p: f"{_place_name(p)} chưa có căn — lân cận có: {', '.join(short_name(d) for d in p['near'])}",
            "far": lambda p: f"{_place_name(p)} xa các căn đang bán (gần nhất {short_name(p['nearest'][0][0])}, "
                             f"~{p['nearest'][0][1]:g} km)",
            "outside": lambda p: f"{_place_name(p)} nằm ngoài khu vực đang bán",
            "unknown": lambda p: f"chưa nhận ra vị trí {_place_name(p)} — cần hỏi lại"}
    return "Khách nhắc " + "; ".join(text[p["verdict"]](p) for p in places) + "."


# khach bo dieu kien khu vuc: "o dau cung duoc", "khu nao cung dc", "khong quan trong khu vuc"
_ANY_PLACE_RE = re.compile(
    r"(?:\bở\s+|\bchỗ\s+|khu vực\s+|\bkhu\s+|\bnơi\s+|vị trí\s+|địa điểm\s+)?đâu\s+cũng\s+(?:được|đc|dc|ok|đươc)"
    r"|(?:khu vực|\bkhu|\bquận|vị trí|địa điểm|\bchỗ)\s+(?:nào|gì)\s+cũng\s+(?:được|đc|dc|ok)"
    r"|không\s+(?:quan trọng|cần)\s+(?:khu vực|vị trí|ở đâu|chỗ nào|quận nào)"
    r"|(?:khu vực|vị trí)\s+không\s+quan trọng",
    re.IGNORECASE,
)


def location_released(messages: list[dict]) -> bool:
    """Khach da noi "o dau cung duoc" SAU lan cuoi chi dinh khu vuc -> bo dieu kien khu vuc."""
    released = False
    for m in messages:
        if m["role"] != "customer":
            continue
        if _ANY_PLACE_RE.search(m["text"]):
            released = True
        elif mentions_place(m["text"]):
            released = False
    return released


def _budget_reality(args: SearchArgs, feasibility: dict) -> tuple[list[str], list[str]]:
    """Ngan sach thap hon han gia can re nhat dat cac dieu kien con lai -> noi thang (canh bao + cau hoi)."""
    budget, cheapest = args.budget_max, feasibility.get("cheapest_without_budget")
    if feasibility["matches"] or not budget or not cheapest or budget >= cheapest * UNREALISTIC_BUDGET_RATIO:
        return [], []
    return (
        [f"Ngân sách {_fmt_ty(budget)} thấp hơn nhiều so với căn rẻ nhất đáp ứng các điều kiện còn lại "
         f"({_fmt_ty(cheapest)})."],
        [f"Dạ với ngân sách {_fmt_ty(budget)} thì hiện bên em chưa có căn nào đáp ứng các yêu cầu này ạ, căn phù hợp "
         f"có giá thấp nhất đang khoảng {_fmt_ty(cheapest)}. Anh/chị có thể cân nhắc mức ngân sách này, hoặc "
         "giảm bớt yêu cầu để em tìm căn vừa ngân sách hơn không ạ?"],
    )


def _clean_districts(data: dict, released: bool) -> tuple[list[str], str | None, list[dict]]:
    """Chuan hoa khu vuc trong `data` (sua tai cho). Tra ve (canh bao, tin nhan cho khach, danh gia tung noi)."""
    if released:
        # khach vua noi "o dau cung duoc" -> bo han dieu kien khu vuc (ke ca noi kho khong co hang)
        data["districts"], data["districts_hard"], data["cities"], data['location_intents'] = [], False, [], []
        return [], None, []
    # khop ten khu vuc voi kho bo qua dau/tien to ("Tây Hồ" == "Quận Tây Hồ"); dia danh -> quan chua no
    # ("gần Hồ Gươm" -> Hoàn Kiếm) de bo loc SQL va goi y lan can dung
    catalog = catalog_districts()
    raw_locations = data.get("districts") or []
    city_catalog = catalog_cities() if raw_locations or data.get("cities") else []

    def city_match(name):
        key = re.sub(r"^(?:thanh pho|tp\.?)\s*", "", district_key(name))
        return next((city for city in [*city_catalog, *city_mentions(name)] if district_key(city) == key), None)

    cities = [city_match(name) or name for name in data.get("cities") or []]
    districts, bad, warnings = [], [], []
    for name in raw_locations:
        city = city_match(name)
        if city:
            cities.append(city)
            continue
        canonical = match_catalog(name, catalog)
        place = resolve_place(name)
        if not canonical and place["kind"] == "landmark":
            canonical = match_catalog(place["district"], catalog)
            if canonical:
                warnings.append(f"Khách nói {name.strip()} → lọc theo {short_name(canonical)}.")
        (districts if canonical else bad).append(canonical or name.strip())
    districts, bad = list(dict.fromkeys(districts)), list(dict.fromkeys(bad))
    places = assess_places(bad, catalog)
    # noi khong ban (tinh khac) / khong nhan ra khong dua vao bo loc SQL — chi giu ten quan HN de goi y lan can
    data["districts"] = districts + [p["district"] for p in places if p["verdict"] in ("near", "far")]
    data["cities"] = list(dict.fromkeys(cities))
    if places:
        warnings.append(_place_warning(places))
    return warnings, _district_rejection_message(places), places


def _clean_criteria(snapshot: BaseModel, released: bool = False) -> tuple[SearchArgs, list[str], str | None, list[dict]]:
    """Loc gia tri ngoai danh sach hop le; tra ve canh bao + goi y tin nhan cho khu vuc kho khong co."""
    # bo cac gia tri null -> SearchArgs dung mac dinh (list rong, hard=False...)
    data = {k: v for k, v in snapshot.model_dump().items() if v is not None}
    warnings, district_message, places = _clean_districts(data, released)

    amenities, bad = _split_known(data.get("amenities") or [], KNOWN_AMENITIES)
    data["amenities"] = list(dict.fromkeys(AMENITY_ALIASES.get(a, a) for a in amenities))
    if bad:
        # tien ich khong co cot rieng -> chuyen sang semantic_query de van xep hang duoc
        data["semantic_query"] = ", ".join(filter(None, [data.get("semantic_query", ""), *bad]))

    data["directions"], _ = _split_known(data.get("directions") or [], KNOWN_DIRECTIONS)

    # LLM doi khi tra ngan sach theo don vi "ty" (3 thay vi 3000000000)
    budget = data.get("budget_max")
    if budget is not None and 0 < budget < 1_000_000:
        data["budget_max"] = int(budget * 1_000_000_000)
    return SearchArgs.model_validate(data), warnings, district_message, places


def _finalize(args: SearchArgs, feasibility: dict, missing: list[str], warnings: list[str],
              questions: list[str], ready: bool, note: str, mode: str, declined: set[str] = frozenset()) -> dict:
    criteria = args.criteria()
    # dieu kien toi thieu do code dam bao, khong phu thuoc hoan toan vao LLM
    has_basics = criteria.budget_max is not None and criteria.bedrooms_min is not None
    # khach tu choi ngan sach / so phong va AI khong con gi de hoi -> goi y moi xem can o nhieu muc gia
    # (di kem nut "Tim luon" -> 3 can o 3 phan khuc)
    if not questions and declined & {"budget", "bedrooms"}:
        questions = [_DECLINED_FOLLOW_UP]
    return {
        "status": "done",
        "mode": mode,
        "criteria": criteria.model_dump(),
        "semantic_query": args.semantic_query,
        "missing_info": missing,
        "warnings": warnings,
        "suggested_questions": questions[:3],
        "ready_to_search": bool(ready and has_basics and feasibility["matches"] > 0),
        "feasibility": feasibility,  # so lieu that, giao dien hien rieng
        "note": note,
        "declined_info": [_TOPIC_LABELS[t] for t in _TOPIC_ORDER if t in declined],
        # danh sach ma chu de (khong dich) de frontend hien "Chua ro" dung truong, phan biet voi
        # truong khach chua tung nhac toi (de trong, khong ghi gi)
        "declined_topics": [t for t in _TOPIC_ORDER if t in declined],
    }


# ---------------------------------------------------------------- 2 che do

_TOPIC_KEYWORDS = {
    "budget": ["ngân sách", "giá", "tài chính", "budget"],
    "bedrooms": ["phòng ngủ", "số phòng", "phòng", "pn", "bedrooms"],
    "district": ["khu vực", "quận", "vị trí", "thành phố", "district", "cities"],
    "household": ["số người", "mấy người", "bao nhiêu người", "sinh hoạt", "mục đích", "gia đình", "household"],
}


_TOPIC_ORDER = ["budget", "bedrooms", "district", "household"]
_TOPIC_LABELS = {"budget": "ngân sách", "bedrooms": "số phòng ngủ", "district": "khu vực",
                 "household": "số người ở / mục đích"}


def _topics_in(text: str) -> set[str]:
    low = text.lower()
    return {t for t in _TOPIC_ORDER if any(kw in low for kw in _TOPIC_KEYWORDS[t])}


def _normalize_declined(declined_items: list[str] | None) -> set[str]:
    """Chuan hoa danh sach declined tu LLM ve tap hop cac topic hop le thuoc _TOPIC_ORDER.
    Chi tra ve tap con cua {'budget', 'bedrooms', 'district', 'household'}, loai bo chuoi khong hop le."""
    if not declined_items:
        return set()
    result = set()
    for item in declined_items:
        s = str(item).strip().lower()
        if s in _TOPIC_ORDER:
            result.add(s)
        else:
            matched = _topics_in(s)
            result |= (matched & set(_TOPIC_ORDER))
    return result


# "khong the cung cap", "ko muon noi", "chua tien chia se", "bi mat", "khong biet", "chua ro"...
# Chi doi hoi "khong/k/chua + muon/the/tien/biet/ro/chac" — KHONG bat buoc dung nguyen tu tiep
# theo (vd "cung cap") vi khach hay go tat/sai chinh ta ("k muon cug cap"). An toan vi ket qua
# luon duoc giao voi `unknown` (chi ap dung cho truong con thieu that su) o _declined_by_rule.
# Ca 2 nhom deu dan den cung 1 ket qua hien thi: khach KHONG con cau tra loi de cho, du la vi
# tu choi chia se hay vi that su khong biet — Sale khong nen hoi lai trong ca 2 truong hop.
_REFUSAL = re.compile(
    r"\b(không|ko|k|chưa)\s+(thể|muốn|tiện|biết|rõ|chắc)\b"
    r"|bí mật"
)
_DECLINED_FOLLOW_UP = ("Dạ vâng ạ, em gửi anh/chị tham khảo vài căn ở các mức giá khác nhau, "
                       "anh/chị thấy căn nào ưng ý thì em tư vấn kỹ hơn nhé.")

# tu choi chung chung (khong gan voi 1 chu de) -> moi chu de con chua biet
_GENERIC_REFUSAL = re.compile(r"thêm|thông tin|gì nữa|gì cả|hết")

# khach bao cu tien hanh tim luon, khong can hoi/cung cap gi them nua ("cu tim di", "tim giup em
# luon", "tim dai di", "sao cung duoc, tim luon di"...) -> coi nhu tu choi TOAN BO chu de con thieu
_PROCEED_ANYWAY = re.compile(
    r"cứ\s+(tìm|kiếm|chọn)"
    r"|tìm\s*(giúp|hộ|dùm)?\s*(em|anh|chị)?\s*(luôn|đại)"
    r"|khỏi\s+cần\s+hỏi"
    r"|(sao\s+cũng\s+được|gì\s+cũng\s+được).{0,15}tìm"
    r"|\btìm\s+(?:nhà|căn(?:\s+hộ)?)\s+(?:đi|luôn)\b"
)


def _declined_by_rule(messages: list[dict], criteria: Criteria) -> set[str]:
    """Chot chan bang code: chu de khach da tu choi cung cap (LLM doi khi bo sot, van hoi lai)."""
    unknown = set()
    if criteria.budget_max is None:
        unknown.add("budget")
    if criteria.bedrooms_min is None:
        unknown.add("bedrooms")
    if not criteria.districts and not criteria.cities and not criteria.location_intents:
        unknown.add("district")
    unknown.add("household")

    declined = set()
    last_sale_topics: set[str] = set()
    for m in messages:
        if m["role"] == "sale":
            last_sale_topics = _topics_in(m["text"])
            continue
        text = m["text"].lower()
        if _PROCEED_ANYWAY.search(text):
            declined |= unknown
            continue
        if not _REFUSAL.search(text):
            continue
        named = _topics_in(text)
        if named:
            declined |= named
        elif _GENERIC_REFUSAL.search(text) or not last_sale_topics:
            declined |= unknown
        else:
            declined |= last_sale_topics
    # khach tu choi nhung sau do lai noi (vd ngan sach) -> da biet, khong con la "tu choi"
    return declined & unknown


# LLM doi khi tra ten truong thay vi tieng Viet trong missing_info
_FIELD_LABELS = {
    "budget": "ngân sách", "budget_max": "ngân sách",
    "bedrooms": "số phòng ngủ", "bedrooms_min": "số phòng ngủ",
    "district": "khu vực", "districts": "khu vực",
    "household": "số người ở / mục đích",
}


def _known_topics(criteria: Criteria, extraction: ExtractionResult) -> set[str]:
    """Nhung chu de khach DA tra loi -> khong duoc goi y hoi lai."""
    known = set()
    if criteria.budget_max is not None:
        known.add("budget")
    if criteria.bedrooms_min is not None:
        known.add("bedrooms")
    # khu vuc: da co gia tri, hoac buoc trich xuat khong coi la thieu (vd khach noi "khu vuc nao cung duoc")
    if criteria.districts or criteria.cities or criteria.location_intents or not any(
            kw in m.lower() for m in extraction.missing_info for kw in _TOPIC_KEYWORDS["district"]):
        known.add("district")
    if extraction.household.strip():
        known.add("household")
    return known


def _mentions_known(missing_item: str, known: set[str]) -> bool:
    low = missing_item.lower()
    return any(kw in low for topic in known for kw in _TOPIC_KEYWORDS[topic])


def _profile_text(args: SearchArgs, extraction: ExtractionResult, known: set[str],
                  declined: set[str] = frozenset()) -> str:
    """Ho so doc duoc cho LLM, danh dau ro dieu da biet (LLM hay bo qua dict tho)."""
    c = args.criteria()

    def line(label: str, topic: str, value: str | None) -> str:
        if topic in declined:
            return f"- {label}: KHÁCH TỪ CHỐI CUNG CẤP — KHÔNG hỏi lại, KHÔNG cảnh báo"
        status = "ĐÃ BIẾT — KHÔNG hỏi lại" if topic in known else "CHƯA BIẾT"
        return f"- {label}: {value or 'chưa rõ'} ({status})"

    lines = [
        line("Ngân sách tối đa", "budget", _fmt_ty(c.budget_max) if c.budget_max else None),
        line("Số phòng ngủ", "bedrooms",
             f"{c.bedrooms_min} ({'bắt buộc' if c.bedrooms_hard else 'ưu tiên'})" if c.bedrooms_min else None),
        line("Khu vực", "district", ", ".join([*c.cities, *c.districts]) or ("không giới hạn" if "district" in known else None)),
        line("Gia đình / mục đích", "household", extraction.household or None),
    ]
    extras = {
        "Tiện ích": ", ".join(c.amenities),
        "Tầng": " – ".join(str(x) for x in (c.floor_min, c.floor_max) if x is not None),
        "Hướng": ", ".join(c.directions),
        "Diện tích từ": f"{c.area_min:g} m²" if c.area_min else "",
        "Mong muốn mô tả (xếp hạng theo mô tả căn khi tìm, KHÔNG cảnh báo)": args.semantic_query,
    }
    lines += [f"- {k}: {v}" for k, v in extras.items() if v]
    return "\n".join(lines)


@traced('copilot.structured',service='sale-ai')
def _invoke_structured(schema: type[BaseModel], system: str, user: str):
    from langchain_core.messages import HumanMessage, SystemMessage

    from ai_ops import runtime
    from src.core.tenant_context import current_tenant
    from src.services.entitlement_service import presentation_instruction
    instruction=''
    if current_tenant() is not None:
        with runtime.connection() as c:
            instruction=presentation_instruction(c)
    if instruction:
        system+='\n'+instruction

    model = get_llm().with_structured_output(schema, method="function_calling")
    # One dispatch per snapshot; invalid output follows the explicit rule fallback.
    return model.invoke([SystemMessage(content=system), HumanMessage(content=user)])


def _apply_customer_facts(args, messages: list[dict], declined: set[str]):
    """Ngan sach / so phong khach noi GAN NHAT luon thang gia tri LLM tra ve: LLM hay giu gia tri cu
    khi khach doi y giua chung (da tai hien: 2/3 lan "doi sang can 5 ti" van ra 10 ty)."""
    facts = latest_customer_facts(messages)
    from src.core.location_intent import latest_location_patch
    patch = latest_location_patch(messages, args.districts)
    if location_released(messages):
        patch.update(districts=[], cities=[], districts_hard=False, location_intents=[])
    if "budget_max" in facts and "budget" not in declined and args.budget_max != facts["budget_max"]:
        patch["budget_max"] = facts["budget_max"]
    if "bedrooms_min" in facts and "bedrooms" not in declined and args.bedrooms_min != facts["bedrooms_min"]:
        patch["bedrooms_min"] = facts["bedrooms_min"]
    if "cities" in facts and not patch.get('location_intents'):
        patch["cities"] = ([] if location_released(messages)
                           else [match_catalog(city, args.cities) or city for city in facts["cities"]])
    if "property_type" in facts:
        patch["property_type"] = facts["property_type"]
    # Validate nested intent payloads rather than leaving dicts in a model_copy.
    return type(args).model_validate({**args.model_dump(), **patch}) if patch else args


def _analyze_llm(messages: list[dict], refs: dict) -> dict:
    # Che SDT/email/CCCD/ten TRUOC khi dua vao prompt goi LLM ben ngoai (Groq) — chi anh huong
    # ban gui di, khong anh huong du lieu goc luu trong Postgres hay hien thi cho Sale.
    transcript = mask_pii(transcript_from_messages(messages), keep=refs["keep"])

    # Buoc 1: trich xuat
    extraction: ConsultationAnalysis = _invoke_structured(
        ConsultationAnalysis,
        EXTRACT_PROMPT.format(
            districts=", ".join(catalog_districts()),
            amenities=", ".join(KNOWN_AMENITIES),
            directions=", ".join(KNOWN_DIRECTIONS),
        ) + "\n" + QUESTION_VOICE_PROMPT + "\nĐồng thời đưa advice: câu hỏi ngắn cho Sale (xưng em, gọi anh/chị), "
        "mâu thuẫn trong hội thoại và note. Không suy đoán số căn, tính khả thi kho, "
        "giá giỏ hàng hay phương án nới lỏng: code kiểm tra kho sau extraction. "
        "Không hỏi lại điều đã biết hoặc khách từ chối cung cấp.",
        f"Hội thoại đến hiện tại:\n{transcript}",
    )
    released = location_released(messages)
    from src.core.location_intent import latest_location_patch
    location_patch = latest_location_patch(messages, catalog_districts())
    snapshot = CriteriaSnapshot.model_validate({**extraction.criteria.model_dump(), **location_patch})
    args, code_warnings, district_message, places = _clean_criteria(snapshot, released)

    # Tap hop tat ca cac chu de khach da tu choi / chua muon cung cap (ca bang heuristic rule lan LLM)
    declined_topics = _declined_by_rule(messages, args.criteria()) | _normalize_declined(extraction.declined)
    if extraction.household.strip():
        declined_topics.discard("household")
    if released:
        declined_topics.add("district")

    # LLM doi khi "quen" gia tri da noi ro tu truoc (dac biet khi hoi thoai co tin "cu tim luon" /
    # "khong can hoi them" — hay bi hieu lam la xoa luon ca cac truong da tra loi). Bu bang ket qua
    # rule-based (regex chac chan cho mau cau ro rang "X ty", "X phong ngu") neu LLM de trong
    # VA khach KHONG chu y tu choi/rut lai tieu chi do (declined).
    rule_based = extract_criteria(transcript)
    patch = {}
    if args.budget_max is None and rule_based.budget_max is not None and "budget" not in declined_topics:
        patch["budget_max"] = int(rule_based.budget_max)
    if args.bedrooms_min is None and rule_based.bedrooms_min is not None and "bedrooms" not in declined_topics:
        patch["bedrooms_min"] = rule_based.bedrooms_min
        patch["bedrooms_hard"] = rule_based.bedrooms_hard
    if not args.cities and getattr(rule_based, "cities", []) and not released:
        patch["cities"] = rule_based.cities
    if not args.semantic_query and getattr(rule_based, "semantic_query", ""):
        patch["semantic_query"] = rule_based.semantic_query
    if patch:
        args = args.model_copy(update=patch)
    args = _apply_customer_facts(args, messages, declined_topics)

    # Buoc 2: kiem tra kho that
    feasibility = feasibility_check(args.criteria())

    # Buoc 3: loi khuyen dua tren du kien
    declined = declined_topics
    # chu de khach tu choi coi nhu da tra loi: khong hoi lai, khong vao "con thieu"
    known = _known_topics(args.criteria(), extraction) | declined
    advice = extraction.advice
    # Inventory claims come from actual SQL, not a second transcript-reading LLM call.
    if feasibility["matches"] == 0:
        code_warnings.append("Kho hiện không có căn đáp ứng tất cả điều kiện bắt buộc.")
    budget_warnings, budget_questions = _budget_reality(args, feasibility)
    code_warnings += budget_warnings

    # Chot chan bang code: LLM doi khi van hoi lai dieu khach da noi ro (vd da noi "2 phong ngu" van hoi
    # "may phong ngu?") -> loai cau hoi co chu de da biet; loai canh bao ve mong muon mo ta (view, yen tinh...)
    # vi phan do duoc xep hang bang mo ta can ho luc tim, khong phai mau thuan.
    # cau "xac nhan lai nhu cau" chi co y nghia khi da du thong tin
    # khach da bo khu vuc ("o dau cung duoc") -> LLM van hay nhac lai noi cu (Ho Guom): loai cau co ten dia diem
    questions = [_safe_suggested_question(q) for q in advice.suggested_questions
                 if q.topic not in known and (q.topic != "confirm" or advice.ready_to_search)
                 and not (released and mentions_place(q.text))]
    questions = [question for question in questions if question]
    if district_message:
        questions.insert(0, district_message)
    questions = budget_questions + questions
    # thong tin con thieu da hien rieng; chu de khach tu choi thi khong canh bao nua
    warnings = [w.text for w in advice.warnings
                if w.topic in ("household", "contradiction") and w.topic not in declined
                and not (released and mentions_place(w.text))]
    missing = [_FIELD_LABELS.get(m.strip().lower(), m) for m in extraction.missing_info]
    missing = [m for m in missing if not _mentions_known(m, known)]

    result = _finalize(
        args,
        feasibility,
        missing=missing,
        warnings=[*code_warnings, *warnings],
        questions=questions,
        ready=advice.ready_to_search,
        note=advice.note,
        mode="llm",
        declined=declined,
    )
    result["places"] = places
    result["blocking_warnings"] = [*warnings, *budget_warnings, *([_place_warning(places)] if places else [])]
    return result


_RULE_QUESTIONS = {
    "budget": "Dạ để em lọc căn sát nhất, anh/chị dự tính ngân sách tối đa khoảng bao nhiêu ạ?",
    "bedrooms": "Nhà mình dự định ở mấy người, anh/chị cần khoảng mấy phòng ngủ ạ?",
    "districts": "Anh/chị ưu tiên khu vực nào ạ?",
}

_UNSAFE_QUESTION_OPENING = re.compile(
    r"^(?:dạ\s*[,!:.]?\s*)?em\s+(?:ơi\b|à\b|ạ\b|"
    r"(?:có\s+thể\s+)?(?:cho|cung\s+cấp|chia\s+sẻ)\s+(?:anh|chị)\b|"
    # loi dan noi VE cau hoi: "Em (cũng) muốn biết/hỏi", "Em xin phép hỏi", "Em cần biết"
    r"(?:cũng\s+)?(?:muốn|có\s+thể|xin\s+phép|xin|cần)\s+(?:được\s+)?(?:hỏi|biết)\b)"
    # goi khach la "em" chen giua cau ("..., em ơi?") hoac goi khach la "bạn"
    r"|,\s*em\s+(?:ơi|à)\b|\bbạn\b(?!\s*bè)",
    re.IGNORECASE,
)


def _safe_suggested_question(question: Question) -> str | None:
    """Keep ready-to-send wording; replace role errors only with factual-free templates."""
    text = question.text.strip()
    if not _UNSAFE_QUESTION_OPENING.search(text):
        return text or None
    logging.getLogger(__name__).warning("copilot_question_role_fallback topic=%s", question.topic)
    if question.topic == "household":
        return "Anh/chị dự định mua để ở hay đầu tư, và nhà mình có khoảng mấy người ạ?"
    key = "districts" if question.topic == "district" else question.topic
    return _RULE_QUESTIONS.get(key)


def _analyze_rule(messages: list[dict]) -> dict:
    extracted = extract_criteria(transcript_from_messages(messages))
    data = extracted.to_dict()
    data.pop("unclear")
    from src.core.location_intent import latest_location_patch
    data.update(latest_location_patch(messages, catalog_districts()))
    released = location_released(messages)
    warnings, district_message, places = _clean_districts(data, released)
    args = SearchArgs.model_validate(data)
    declined = _declined_by_rule(messages, args.criteria())
    if released:
        declined.add("district")
    args = _apply_customer_facts(args, messages, declined)
    feasibility = feasibility_check(args.criteria())
    budget_warnings, questions = _budget_reality(args, feasibility)
    if district_message:
        questions.append(district_message)
    if extracted.budget_max is None and "budget" not in declined:
        questions.append(_RULE_QUESTIONS["budget"])
    if extracted.bedrooms_min is None and "bedrooms" not in declined:
        questions.append(_RULE_QUESTIONS["bedrooms"])
    if not args.districts and not args.cities and not args.location_intents and "district" not in declined:
        questions.append(_RULE_QUESTIONS["districts"])

    result = _finalize(
        args,
        feasibility,
        missing=[m for m in extracted.unclear if not _mentions_known(m, declined)],
        warnings=[*warnings, *budget_warnings],
        questions=questions,
        ready=True,  # _finalize van yeu cau du ngan sach + so phong + co can dat
        note="",
        mode="rule",
        declined=declined,
    )
    result["places"] = places
    result["blocking_warnings"] = [*budget_warnings, *([_place_warning(places)] if places else [])]
    return result


@traced('copilot.analyze',service='sale-ai')
def analyze_conversation(messages: list[dict]) -> dict:
    refs = resolve_unit_refs(messages)
    if not llm_available():
        result = _analyze_rule(messages)
    else:
        try:
            result = _analyze_llm(messages, refs)
        except Exception as exc:  # LLM loi/cham -> van co goi y co ban cho Sale
            logging.getLogger(__name__).warning('copilot_analysis_fallback error_category=%s', type(exc).__name__)
            result = _analyze_rule(messages)
            result["llm_error"] = type(exc).__name__
    result["referenced_units"] = refs["units"]
    result["missing_unit_refs"] = refs["missing"]
    return result
