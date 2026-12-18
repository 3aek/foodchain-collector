"""FoodChain AI - 데이터 수집 도우미 (한 번만 쓰는 앱)

Streamlit Secrets 에 넣을 것:
  password = "kmis"
  DATA_GO_KR_KEY = "공공데이터포털 일반 인증키(Decoding)"
"""
import io
import time
import zipfile
from datetime import date, timedelta

import pandas as pd
import requests
import streamlit as st

PRICE_URL = "https://apis.data.go.kr/B552845/perDay/price"
ASOS_URL = "https://apis.data.go.kr/1360000/AsosDalyInfoService/getWthrDataList"

# 찾을 품목 (KAMIS 품목명에 들어가는 글자)
TARGETS = ["양상추", "토마토", "양파", "오이", "감자", "배추", "무", "파",
           "마늘", "건고추", "호박", "풋고추", "당근"]
# 코드 찾기 범위: 부류 100(식량작물), 200(채소류)
CODE_RANGES = {"100": range(141, 161), "200": range(211, 281)}

STATIONS = {100: "대관령", 101: "춘천", 131: "청주", 140: "군산", 165: "목포",
            172: "고창", 184: "제주", 185: "고산", 192: "진주", 212: "홍천",
            221: "제천", 236: "부여", 261: "해남", 272: "영주", 288: "밀양"}


# ── 공통 함수 ────────────────────────────────────────────
def find_rows(obj):
    """응답 JSON 안에서 '딕셔너리들의 리스트'를 찾아 돌려줌 (응답 구조가 달라도 동작)."""
    if isinstance(obj, list):
        if obj and all(isinstance(x, dict) for x in obj):
            return obj
        for x in obj:
            r = find_rows(x)
            if r:
                return r
    elif isinstance(obj, dict):
        for k in ("item", "items", "data", "body", "response"):
            if k in obj:
                r = find_rows(obj[k])
                if r:
                    return r
        if obj and all(not isinstance(v, (dict, list)) for v in obj.values()) and len(obj) > 5:
            return [obj]  # 결과가 1건이면 리스트가 아니라 딕셔너리 하나로 오기도 함
        for v in obj.values():
            r = find_rows(v)
            if r:
                return r
    return []


def find_total(obj):
    """totalCount 값을 찾음 (없으면 None)."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k.lower() == "totalcount":
                try:
                    return int(v)
                except (TypeError, ValueError):
                    return None
            r = find_total(v)
            if r is not None:
                return r
    return None


def get_json(url, params, tries=3):
    for i in range(tries):
        try:
            r = requests.get(url, params=params, timeout=30)
            r.raise_for_status()
            return r.json()
        except Exception as e:
            last = e
            time.sleep(1.5)
    raise RuntimeError(f"요청 실패: {last}")


def price_params(key, ctgry, item, start, end, page=1, rows=1000):
    return {
        "serviceKey": key,
        "pageNo": page,
        "numOfRows": rows,
        "returnType": "JSON",
        "cond[exmn_ymd::GTE]": start,
        "cond[exmn_ymd::LTE]": end,
        "cond[ctgry_cd::EQ]": ctgry,
        "cond[item_cd::EQ]": item,
    }


def item_name_of(row):
    for k, v in row.items():
        if "item" in k.lower() and "nm" in k.lower():
            return v
    for k in ("품목명", "itemName", "item_name"):
        if k in row:
            return row[k]
    # 필드 이름을 모를 때: 글자로 된 값들 중 이름(_nm)으로 끝나는 것들을 이어 붙임
    names = [str(v) for k, v in row.items() if k.lower().endswith("nm") and isinstance(v, str)]
    return " / ".join(names) if names else str(list(row.values())[:6])


def fetch_all_pages(url, base_params, rows=1000, progress=None):
    out, page = [], 1
    while True:
        p = dict(base_params, pageNo=page, numOfRows=rows)
        body = get_json(url, p)
        items = find_rows(body)
        out += items
        total = find_total(body)
        if not items or len(items) < rows or (total is not None and page * rows >= total):
            return out
        page += 1
        time.sleep(0.15)


def to_zip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, df in files.items():
            z.writestr(name, df.to_csv(index=False).encode("utf-8-sig"))
    return buf.getvalue()


# ── 화면 ────────────────────────────────────────────────
def main():
    st.set_page_config(page_title="FoodChain 데이터 수집", layout="centered")
    st.title("데이터 수집 도우미")

    if not st.session_state.get("ok"):
        pw = st.text_input("비밀번호", type="password")
        if st.button("들어가기", use_container_width=True):
            st.session_state.ok = pw == st.secrets.get("password", "")
            if not st.session_state.ok:
                st.error("비밀번호가 맞지 않아요.")
            st.rerun()
        return

    key = st.secrets.get("DATA_GO_KR_KEY", "")
    if not key:
        st.error("Secrets 에 DATA_GO_KR_KEY 가 없어요.")
        return

    yesterday = date.today() - timedelta(days=1)
    start = st.date_input("가격 시작일", date(2026, 7, 1))
    end = st.date_input("가격 종료일", yesterday)
    s, e = start.strftime("%Y%m%d"), end.strftime("%Y%m%d")

    # 1단계: 품목 코드 찾기
    st.subheader("1. 품목 코드 찾기")
    if st.button("코드 찾기 시작", use_container_width=True):
        probe_s = (end - timedelta(days=7)).strftime("%Y%m%d")
        found, bar = [], st.progress(0.0)
        pairs = [(c, i) for c, r in CODE_RANGES.items() for i in r]
        for n, (c, i) in enumerate(pairs):
            try:
                rows = find_rows(get_json(PRICE_URL, price_params(key, c, i, probe_s, e, rows=5)))
            except RuntimeError as err:
                st.error(f"{c}/{i}: {err}")
                rows = []
            if rows:
                found.append({"ctgry_cd": c, "item_cd": str(i), "품목명": item_name_of(rows[0])})
            bar.progress((n + 1) / len(pairs))
        codes = pd.DataFrame(found)
        if codes.empty:
            st.error("하나도 못 찾았어요. 인증키 또는 활용신청 상태를 확인해 주세요.")
            st.write("첫 응답 예시:", get_json(PRICE_URL, price_params(key, "200", 211, probe_s, e, rows=5)))
            return
        codes["우리품목"] = codes["품목명"].apply(
            lambda x: next((t for t in TARGETS if t in str(x)), ""))
        st.session_state.codes = codes
    if "codes" in st.session_state:
        st.dataframe(st.session_state.codes, use_container_width=True, hide_index=True)

    # 2단계: 가격 받기
    st.subheader("2. 가격 데이터 받기 (도매·소매)")
    if st.button("가격 받기 시작", use_container_width=True, disabled="codes" not in st.session_state):
        codes = st.session_state.codes
        mine = codes[codes["우리품목"] != ""]
        allrows, bar, msg = [], st.progress(0.0), st.empty()
        for n, r in enumerate(mine.itertuples()):
            msg.write(f"{r.품목명} 받는 중…")
            try:
                rows = fetch_all_pages(PRICE_URL, price_params(key, r.ctgry_cd, r.item_cd, s, e))
            except RuntimeError as err:
                st.warning(f"{r.품목명}: {err}")
                rows = []
            for x in rows:
                x["_우리품목"] = r.우리품목
            allrows += rows
            bar.progress((n + 1) / len(mine))
        st.session_state.prices = pd.DataFrame(allrows)
        msg.write(f"완료: {len(allrows):,}행")

    # 3단계: 날씨 받기
    st.subheader("3. 주산지 날씨 받기")
    st.caption("공공데이터포털에서 '기상청_지상(종관, ASOS) 일자료 조회서비스'도 활용신청해야 해요.")
    w_start = st.date_input("날씨 시작일", date(2024, 7, 1))
    if st.button("날씨 받기 시작", use_container_width=True):
        out, bar = [], st.progress(0.0)
        for n, (stn, name) in enumerate(STATIONS.items()):
            y = w_start.year
            while y <= end.year:
                ys = max(date(y, 1, 1), w_start).strftime("%Y%m%d")
                ye = min(date(y, 12, 31), end).strftime("%Y%m%d")
                params = {"serviceKey": key, "dataType": "JSON", "dataCd": "ASOS",
                          "dateCd": "DAY", "startDt": ys, "endDt": ye, "stnIds": stn}
                try:
                    rows = fetch_all_pages(ASOS_URL, params, rows=400)
                except RuntimeError as err:
                    st.warning(f"{name} {y}: {err}")
                    rows = []
                for x in rows:
                    x["관측소"] = name
                out += rows
                y += 1
            bar.progress((n + 1) / len(STATIONS))
        st.session_state.weather = pd.DataFrame(out)
        st.write(f"완료: {len(out):,}행")

    # 내려받기
    files = {}
    if "codes" in st.session_state:
        files["codes.csv"] = st.session_state.codes
    if "prices" in st.session_state:
        files["prices_raw.csv"] = st.session_state.prices
    if "weather" in st.session_state:
        files["weather_raw.csv"] = st.session_state.weather
    if files:
        st.subheader("4. 내려받기")
        st.download_button("받은 데이터 내려받기 (zip)", to_zip(files),
                           file_name="foodchain_data.zip", mime="application/zip",
                           type="primary", use_container_width=True)


if __name__ == "__main__":
    main()
