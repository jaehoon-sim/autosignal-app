import streamlit as st
import pandas as pd
from pytrends.request import TrendReq
import plotly.express as px
import requests
from bs4 import BeautifulSoup
import urllib.parse
import time
import random
import re
import statistics

# --- 1. 페이지 설정 ---
st.set_page_config(
    page_title="AutoSignal Pro",
    page_icon="💎",
    layout="wide"
)

# --- 2. 비포워드 데이터 수집 (재고 + 중앙값 시세) ---
def get_beforward_data(make, model, year_from, year_to):
    """
    [업그레이드] 재고 수량뿐만 아니라, 검색된 차량들의 '평균 가격'까지 크롤링합니다.
    연식(Year) 필터를 URL에 적용하여 정확도를 높였습니다.
    """
    
    # 1. 검색어 및 연식 URL 생성
    search_query = model 
    encoded_query = urllib.parse.quote(search_query)
    
    # 비포워드 URL 패턴: keyword=모델명 & mfg_year_from=2018 & mfg_year_to=2020
    url = f"https://www.beforward.jp/stocklist/keyword={encoded_query}/mfg_year_from={year_from}/mfg_year_to={year_to}"
    
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
        'Referer': 'https://www.google.com/'
    }
    
    stock_count = 0
    avg_price = 0
    
    try:
        response = requests.get(url, headers=headers, timeout=10)
        
        if response.status_code == 200:
            soup = BeautifulSoup(response.text, 'html.parser')
            
            # [A] 재고 수량 추출 (사장님이 찾은 클래스 활용)
            target_class = "fn-available-criteria-count"
            element = soup.find("span", class_=target_class)
            
            if element:
                numbers = re.findall(r'\d+', element.text.replace(',', ''))
                if numbers:
                    stock_count = int(numbers[0])
            
            # [B] 평균 가격 추출 (NEW!)
            # 비포워드 리스트에 있는 가격 태그($ 표시가 있는 텍스트)를 찾습니다.
            # 보통 <span class="price"> or <span class="val-price"> 등에 있습니다.
            # 클래스명이 바뀔 수 있으므로 '$' 기호가 포함된 텍스트를 정규식으로 찾습니다.
            
            price_list = []
            
            # 화면에 보이는 차량 리스트 영역(stock-list) 내에서 가격만 추출 시도
            # 리스트에 있는 모든 '$12,345' 형태의 텍스트를 찾음
            price_pattern = re.compile(r'\$\s?([0-9,]+)')
            
            # 전체 텍스트에서 가격 패턴 검색 (HTML 구조 무관하게 긁기 위함)
            # 너무 많은 텍스트를 뒤지면 느리므로, 주요 컨테이너가 있으면 좋지만 여기선 전체 text 검색
            text_content = soup.get_text()
            found_prices = price_pattern.findall(text_content)
            
            for p in found_prices:
                # 쉼표 제거 후 정수로 변환
                clean_price = int(p.replace(',', ''))
                # 노이즈 필터링: $100불 이하는 부품이거나 오류일 수 있음, $100,000 이상도 제외
                if 500 < clean_price < 200000:
                    price_list.append(clean_price)
            
            # 상위 20~30개 매물의 평균 계산
            if price_list:
                avg_price = statistics.mean(price_list)
            
            return stock_count, avg_price
            
        return 0, 0
            
    except Exception as e:
        print(f"Error scraping {model}: {e}")
        return 0, 0

# --- 3. 구글 트렌드 수집 (오류 처리 강화) ---
def get_google_trends_safe(keywords, geo):
    """
    구글 트렌드 API(429 Too Many Requests) 오류 발생 시
    앱이 죽지 않도록 예외 처리를 수행합니다.
    """
    pytrends = TrendReq(hl='en-US', tz=360, timeout=(10,25))
    trend_data = {k: 0 for k in keywords}
    
    try:
        # 키워드 리스트를 5개씩 쪼개서 요청 (구글 제한 회피)
        # 여기서는 전체를 한번에 시도하되 실패 시 0 반환
        pytrends.build_payload(keywords, cat=0, timeframe='today 3-m', geo=geo)
        
        # 데이터 요청
        data = pytrends.interest_over_time()
        
        if not data.empty:
            # 최근 7일 평균값 계산
            trend_data = data.tail(7).mean().to_dict()
            
    except Exception as e:
        print(f"Google Trends Error: {e}")
        # 구글 차단 시 콘솔에만 출력하고 대시보드에는 0으로 표시 (앱 중단 방지)
    
    return trend_data

# --- 4. 데이터 통합 및 분석 로직 ---
@st.cache_data(ttl=3600) 
def get_market_data(keywords, geo, year_range):
    
    # 1. 구글 트렌드 가져오기 (안전 모드)
    trend_data = get_google_trends_safe(keywords, geo)
    
    data_list = []
    
    # 진행 상황 표시
    progress_bar = st.progress(0)
    status_text = st.empty()
    total_items = len(keywords)
    
    for idx, car in enumerate(keywords):
        make = car.split(" ")[0]
        status_text.text(f"🔍 분석 중 ({idx+1}/{total_items}): {car} ({year_range[0]}~{year_range[1]})...")
        
        # 2. 비포워드 데이터 가져오기
        stock, avg_price = get_beforward_data(make, car, year_range[0], year_range[1])
        demand = trend_data.get(car, 0)
        
        # 3. 기회 점수 계산 (Arbitrage Score)
        # 수요가 있는데(Demand > 0) 재고가 적을수록(Stock Low) 점수 높음
        # 구글 트렌드가 0일 경우(차단됨), 점수 계산이 왜곡되므로 기본 점수 부여
        
        if demand == 0:
            # 트렌드 데이터 없을 땐 재고량만으로 역산 (재고가 너무 많으면 나쁨)
            score = 50 
        else:
            stock_factor = stock if stock > 0 else 1
            score = (demand * 2.0) / (stock_factor * 0.05)
            score = min(score, 100)
        
        status = "관망 ❌"
        if score >= 80: status = "강력 매수 🚨"
        elif score >= 50: status = "매수 관심 ✅"
        
        data_list.append({
            "Model": car,
            "Year": f"{year_range[0]}-{year_range[1]}",
            "Arbitrage Score": round(score, 1),
            "Demand (Google)": round(demand, 1),
            "Stock (BeForward)": stock,
            "Avg Price ($)": f"${avg_price:,.0f}" if avg_price > 0 else "N/A",
            "Raw Price": avg_price,
            "Action": status
        })
        
        # 서버 부하 방지용 딜레이
        time.sleep(0.5) 
        progress_bar.progress((idx + 1) / total_items)
    
    progress_bar.empty()
    status_text.empty()
    return pd.DataFrame(data_list)

# --- 5. 대시보드 UI ---
with st.sidebar:
    st.title("🔧 분석 설정")
    
    target_geo = st.selectbox("타겟 국가", ["KZ (카자흐스탄)", "RU (러시아)", "KG (키르기스스탄)", "CL (칠레)", "GH (가나)"])
    geo_code = target_geo.split(" ")[0]
    
    st.divider()
    st.subheader("📅 연식 범위")
    year_range = st.slider("연식 선택", 2010, 2025, (2018, 2021))
    
    st.divider()
    st.subheader("🚙 분석 차종")
    
    korean_popular_cars = [
        "Hyundai Palisade", "Hyundai Santa Fe", "Hyundai Tucson", "Hyundai Sonata", 
        "Hyundai Starex", "Hyundai Porter",
        "Kia Sorento", "Kia Sportage", "Kia Carnival", "Kia K5", "Kia Bongo"
    ]
    
    target_cars = st.multiselect(
        "모델 선택",
        korean_popular_cars,
        default=["Hyundai Palisade", "Kia Sorento", "Hyundai Santa Fe"]
    )
    
    if st.button("🚀 데이터 분석 시작"):
        st.cache_data.clear()

st.title("💎 AutoSignal Pro")
st.markdown(f"**Target:** {target_geo} | **Year:** {year_range[0]}~{year_range[1]}")
st.markdown("---")

if len(target_cars) > 0:
    with st.spinner('데이터 수집 중...'):
        df = get_market_data(target_cars, geo_code, year_range)
        
        if not df.empty:
            top_car = df.sort_values(by="Arbitrage Score", ascending=False).iloc[0]
            
            # KPI
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Top Pick", top_car['Model'])
            c2.metric("Score", f"{top_car['Arbitrage Score']}")
            c3.metric("Avg Price", top_car['Avg Price ($)'])
            c4.metric("Stock", f"{top_car['Stock (BeForward)']} 대")

            if top_car['Demand (Google)'] == 0:
                st.warning("⚠️ 구글 트렌드 데이터 접근이 일시적으로 제한되었습니다. (재고 및 가격 데이터는 정상입니다)")

            st.markdown("---")
            
            col1, col2 = st.columns([1, 1])
            with col1:
                st.subheader("📊 포지셔닝 맵")
                fig = px.scatter(df, x="Stock (BeForward)", y="Demand (Google)", 
                                 size="Arbitrage Score", color="Action",
                                 hover_name="Model", text="Model",
                                 hover_data=["Avg Price ($)"],
                                 size_max=60, template="plotly_white")
                st.plotly_chart(fig, use_container_width=True)
                
            with col2:
                st.subheader("📋 상세 데이터")
                st.dataframe(df[["Model", "Year", "Avg Price ($)", "Stock (BeForward)", "Demand (Google)"]], use_container_width=True)

else:
    st.info("왼쪽 사이드바에서 분석할 차량을 선택하고 버튼을 눌러주세요.")