import streamlit as st
import yfinance as yf
import pandas as pd
import plotly.graph_objects as go
import plotly.express as px
from datetime import datetime
from openai import OpenAI
import pdfplumber
import io
import feedparser
import urllib.parse
import re
import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import requests
from pathlib import Path

st.set_page_config(
    page_title="국내 주식 대시보드",
    page_icon="📈",
    layout="wide",
)

STOCKS = {
    "삼성전자": "005930.KS",
    "SK하이닉스": "000660.KS",
    "LG에너지솔루션": "373220.KS",
    "삼성바이오로직스": "207940.KS",
    "현대차": "005380.KS",
    "NAVER": "035420.KS",
    "카카오": "035720.KS",
    "셀트리온": "068270.KS",
    "기아": "000270.KS",
    "POSCO홀딩스": "005490.KS",
}

# DART corp_code 매핑 (stock_code → corp_code)
DART_CORP_MAP = {
    "삼성전자":      {"corp_code": "00126380", "stock_code": "005930"},
    "SK하이닉스":    {"corp_code": "00164779", "stock_code": "000660"},
    "LG에너지솔루션": {"corp_code": "01515323", "stock_code": "373220"},
    "삼성바이오로직스": {"corp_code": "00877059", "stock_code": "207940"},
    "현대차":        {"corp_code": "00164742", "stock_code": "005380"},
    "NAVER":         {"corp_code": "00266961", "stock_code": "035420"},
    "카카오":        {"corp_code": "00258801", "stock_code": "035720"},
    "셀트리온":      {"corp_code": "00413046", "stock_code": "068270"},
    "기아":          {"corp_code": "00106641", "stock_code": "000270"},
    "POSCO홀딩스":   {"corp_code": "00155319", "stock_code": "005490"},
}

DART_API_KEY = "bc3795ecf89f182de24e26c3c15706ed0136ff47"
CORPCODE_PATH = Path(__file__).parent / "corpcode.csv"

DART_REPORT_TYPES = {
    "전체": "",
    "사업보고서": "A001",
    "반기보고서": "A002",
    "분기보고서": "A003",
    "주요사항보고서": "B001",
    "공정공시": "C001",
    "수시공시": "D001",
    "외부감사관련": "F001",
    "거래소공시": "E001",
}

PERIOD_OPTIONS = {
    "1개월": "1mo",
    "3개월": "3mo",
    "6개월": "6mo",
    "1년": "1y",
    "2년": "2y",
}

# ── 세션 상태 초기화 ───────────────────────────────────────────────────────────
if "chat_history" not in st.session_state:
    st.session_state.chat_history = []
if "openai_api_key" not in st.session_state:
    st.session_state.openai_api_key = ""
if "pdf_text" not in st.session_state:
    st.session_state.pdf_text = ""
if "pdf_name" not in st.session_state:
    st.session_state.pdf_name = ""
if "email_sender" not in st.session_state:
    st.session_state.email_sender = ""
if "email_app_pw" not in st.session_state:
    st.session_state.email_app_pw = ""
if "email_recipient" not in st.session_state:
    st.session_state.email_recipient = ""
if "smtp_provider" not in st.session_state:
    st.session_state.smtp_provider = "Gmail"

# ── 사이드바 ──────────────────────────────────────────────────────────────────
with st.sidebar:
    st.header("설정")
    selected_period_label = st.selectbox("조회 기간", list(PERIOD_OPTIONS.keys()), index=2)
    selected_period = PERIOD_OPTIONS[selected_period_label]

    st.markdown("---")
    st.subheader("종목 선택")
    selected_stocks = st.multiselect(
        "비교할 종목 선택",
        list(STOCKS.keys()),
        default=list(STOCKS.keys())[:5],
    )
    if not selected_stocks:
        selected_stocks = list(STOCKS.keys())[:5]

    chart_type = st.radio("차트 유형", ["캔들차트", "라인차트"])

    st.markdown("---")
    st.subheader("🤖 AI 챗봇 설정")
    api_key_input = st.text_input(
        "OpenAI API Key",
        type="password",
        value=st.session_state.openai_api_key,
        placeholder="sk-...",
        help="GPT-4o-mini 챗봇 사용을 위해 OpenAI API 키를 입력하세요.",
    )
    if api_key_input:
        st.session_state.openai_api_key = api_key_input
        st.success("API 키가 설정되었습니다.")

    if st.button("대화 초기화", use_container_width=True):
        st.session_state.chat_history = []
        st.rerun()

    st.markdown("---")
    st.subheader("📧 이메일 설정")
    SMTP_PRESETS = {
        "Gmail":       {"host": "smtp.gmail.com",   "port": 465},
        "Naver":       {"host": "smtp.naver.com",   "port": 465},
        "Kakao":       {"host": "smtp.kakao.com",   "port": 465},
        "직접 입력":   {"host": "",                  "port": 465},
    }
    provider = st.selectbox(
        "메일 제공자",
        list(SMTP_PRESETS.keys()),
        index=list(SMTP_PRESETS.keys()).index(st.session_state.smtp_provider),
        key="smtp_provider_sel",
    )
    st.session_state.smtp_provider = provider

    if provider == "직접 입력":
        smtp_host = st.text_input("SMTP 호스트", placeholder="smtp.example.com")
        smtp_port = st.number_input("SMTP 포트", value=465, min_value=1, max_value=65535)
    else:
        smtp_host = SMTP_PRESETS[provider]["host"]
        smtp_port = SMTP_PRESETS[provider]["port"]
        st.caption(f"호스트: `{smtp_host}:{smtp_port}`")

    sender_input = st.text_input(
        "발신 이메일", value=st.session_state.email_sender, placeholder="your@email.com"
    )
    if sender_input:
        st.session_state.email_sender = sender_input

    pw_input = st.text_input(
        "앱 비밀번호", type="password",
        value=st.session_state.email_app_pw,
        placeholder="앱 비밀번호 (계정 비밀번호 X)",
        help="Gmail: Google 계정 → 보안 → 앱 비밀번호 생성",
    )
    if pw_input:
        st.session_state.email_app_pw = pw_input

    recipient_input = st.text_input(
        "수신 이메일", value=st.session_state.email_recipient,
        placeholder="recipient@email.com",
        help="여러 명은 쉼표(,)로 구분",
    )
    if recipient_input:
        st.session_state.email_recipient = recipient_input

    email_ready = all([
        st.session_state.email_sender,
        st.session_state.email_app_pw,
        st.session_state.email_recipient,
        smtp_host,
    ])
    if email_ready:
        st.success("이메일 설정 완료")
    else:
        st.caption("발신·수신 이메일과 앱 비밀번호를 입력하세요.")


# ── 공통 함수 ─────────────────────────────────────────────────────────────────
@st.cache_data(ttl=300)
def fetch_stock_data(ticker: str, period: str) -> pd.DataFrame:
    return yf.download(ticker, period=period, auto_adjust=True, progress=False)


@st.cache_data(ttl=300)
def fetch_stock_info(ticker: str) -> dict:
    try:
        info = yf.Ticker(ticker).fast_info
        return {
            "current_price": getattr(info, "last_price", None),
            "prev_close": getattr(info, "previous_close", None),
            "market_cap": getattr(info, "market_cap", None),
            "volume": getattr(info, "three_month_average_volume", None),
        }
    except Exception:
        return {}


def fmt_price(val):
    if val is None:
        return "N/A"
    return f"{val:,.0f}원"


@st.cache_data(ttl=600)
def fetch_google_news(company_name: str, max_items: int = 10) -> list[dict]:
    """Google News RSS로 한국어 뉴스 수집."""
    query = urllib.parse.quote(company_name)
    url = f"https://news.google.com/rss/search?q={query}&hl=ko&gl=KR&ceid=KR:ko"
    feed = feedparser.parse(url)
    results = []
    for entry in feed.entries[:max_items]:
        # Google News RSS source 파싱
        source = ""
        if hasattr(entry, "source") and hasattr(entry.source, "title"):
            source = entry.source.title
        elif " - " in entry.get("title", ""):
            source = entry.title.rsplit(" - ", 1)[-1]

        # 날짜 파싱
        pub = ""
        if hasattr(entry, "published_parsed") and entry.published_parsed:
            pub = datetime(*entry.published_parsed[:6]).strftime("%Y-%m-%d %H:%M")

        # 제목에서 언론사 제거
        title = entry.get("title", "")
        if " - " in title:
            title = title.rsplit(" - ", 1)[0].strip()

        results.append({
            "title": title,
            "link": entry.get("link", ""),
            "source": source,
            "published": pub,
            "summary": re.sub(r"<[^>]+>", "", entry.get("summary", "")),
        })
    return results


@st.cache_data(ttl=600)
def fetch_yf_news(ticker: str, max_items: int = 10) -> list[dict]:
    """Yahoo Finance에서 영문 뉴스 수집."""
    try:
        news_raw = yf.Ticker(ticker).news or []
    except Exception:
        return []
    results = []
    for item in news_raw[:max_items]:
        content = item.get("content", {})
        pub_raw = content.get("pubDate", "")
        pub = ""
        if pub_raw:
            try:
                pub = datetime.strptime(pub_raw, "%Y-%m-%dT%H:%M:%SZ").strftime("%Y-%m-%d %H:%M")
            except Exception:
                pub = pub_raw

        thumb = ""
        thumbnail = content.get("thumbnail", {})
        if thumbnail:
            for res in thumbnail.get("resolutions", []):
                if res.get("tag") == "170x128":
                    thumb = res.get("url", "")
                    break
            if not thumb:
                thumb = thumbnail.get("originalUrl", "")

        results.append({
            "title": content.get("title", ""),
            "link": (content.get("clickThroughUrl") or {}).get("url", ""),
            "source": (content.get("provider") or {}).get("displayName", "Yahoo Finance"),
            "published": pub,
            "summary": content.get("summary", ""),
            "thumbnail": thumb,
        })
    return results


def extract_pdf_text(uploaded_file) -> str:
    """업로드된 PDF에서 텍스트를 추출."""
    text_parts = []
    with pdfplumber.open(io.BytesIO(uploaded_file.read())) as pdf:
        for i, page in enumerate(pdf.pages):
            page_text = page.extract_text()
            if page_text:
                text_parts.append(f"[{i+1}페이지]\n{page_text}")
    return "\n\n".join(text_parts)


def build_stock_context(period: str = "3mo") -> str:
    """모든 종목의 현재 데이터를 문자열로 요약해 GPT 컨텍스트로 제공."""
    lines = [f"[국내 주식 데이터 요약 — 기준일: {datetime.now().strftime('%Y-%m-%d')}]"]
    for name, ticker in STOCKS.items():
        info = fetch_stock_info(ticker)
        df = fetch_stock_data(ticker, period)
        if df.empty:
            continue
        close = df["Close"].squeeze()
        cur = info.get("current_price") or close.iloc[-1]
        prev = info.get("prev_close") or close.iloc[-2]
        change_pct = (cur - prev) / prev * 100 if prev else 0
        ret_period = (close.iloc[-1] - close.iloc[0]) / close.iloc[0] * 100
        mktcap = info.get("market_cap")
        mktcap_str = f"{mktcap/1e12:.2f}조원" if mktcap else "N/A"
        lines.append(
            f"- {name}({ticker}): 현재가 {cur:,.0f}원 | 전일대비 {change_pct:+.2f}% | "
            f"기간수익률({period}) {ret_period:+.2f}% | "
            f"최고 {close.max():,.0f}원 | 최저 {close.min():,.0f}원 | 시가총액 {mktcap_str}"
        )
    return "\n".join(lines)


@st.cache_data(ttl=60)
def load_corpcode_df() -> pd.DataFrame:
    """corpcode.csv 로드 (검색 기능용)."""
    try:
        df = pd.read_csv(CORPCODE_PATH, dtype=str, encoding="utf-8")
    except Exception:
        df = pd.DataFrame(columns=["corp_code", "corp_name", "corp_eng_name", "stock_code"])
    df = df[df["stock_code"].notna()].reset_index(drop=True)
    return df


@st.cache_data(ttl=300)
def dart_get_disclosures(
    corp_code: str, bgn_de: str, end_de: str,
    pblntf_ty: str = "", page_count: int = 20
) -> list[dict]:
    """DART 공시목록 조회."""
    params = {
        "crtfc_key": DART_API_KEY,
        "corp_code": corp_code,
        "bgn_de": bgn_de,
        "end_de": end_de,
        "page_no": 1,
        "page_count": page_count,
    }
    if pblntf_ty:
        params["pblntf_ty"] = pblntf_ty
    try:
        resp = requests.get("https://opendart.fss.or.kr/api/list.json", params=params, timeout=10)
        data = resp.json()
        if data.get("status") == "000":
            return data.get("list", [])
    except Exception:
        pass
    return []


@st.cache_data(ttl=300)
def dart_get_company_info(corp_code: str) -> dict:
    """DART 기업 기본정보 조회."""
    try:
        resp = requests.get(
            "https://opendart.fss.or.kr/api/company.json",
            params={"crtfc_key": DART_API_KEY, "corp_code": corp_code},
            timeout=10,
        )
        data = resp.json()
        if data.get("status") == "000":
            return data
    except Exception:
        pass
    return {}


@st.cache_data(ttl=300)
def dart_get_financial(corp_code: str, bsns_year: str, reprt_code: str = "11011") -> list[dict]:
    """DART 단일 재무제표 주요 계정 조회."""
    try:
        resp = requests.get(
            "https://opendart.fss.or.kr/api/fnlttSinglAcnt.json",
            params={
                "crtfc_key": DART_API_KEY,
                "corp_code": corp_code,
                "bsns_year": bsns_year,
                "reprt_code": reprt_code,
            },
            timeout=10,
        )
        data = resp.json()
        if data.get("status") == "000":
            return data.get("list", [])
    except Exception:
        pass
    return []


def build_dart_context(
    selected_names: list,
    include_disclosures: bool,
    include_financial: bool,
    disc_months: int = 3,
    fin_year: str = "",
) -> str:
    """선택된 종목의 DART 공시 + 재무정보를 텍스트로 요약."""
    if not fin_year:
        fin_year = str(datetime.now().year - 1)
    bgn_de = (datetime.now() - pd.DateOffset(months=disc_months)).strftime("%Y%m%d")
    end_de = datetime.now().strftime("%Y%m%d")

    sections = [f"[DART 공시 정보 — 기준일: {datetime.now().strftime('%Y-%m-%d')}]"]

    for name in selected_names:
        info = DART_CORP_MAP.get(name)
        if not info:
            continue
        corp_code = info["corp_code"]
        block = [f"\n▶ {name} (corp_code: {corp_code})"]

        # 기업 기본정보
        ci = dart_get_company_info(corp_code)
        if ci.get("status") == "000":
            cls_map = {"Y": "KOSPI", "K": "KOSDAQ", "N": "KONEX", "E": "기타"}
            block.append(
                f"  대표자: {ci.get('ceo_nm','-')} | 설립일: {ci.get('est_dt','-')} "
                f"| 결산월: {ci.get('acc_mt','-')}월 | 시장: {cls_map.get(ci.get('corp_cls',''),'-')}"
            )

        # 공시 목록
        if include_disclosures:
            disclosures = dart_get_disclosures(corp_code, bgn_de, end_de, "", 10)
            if disclosures:
                block.append(f"  [최근 {disc_months}개월 주요 공시 {len(disclosures)}건]")
                for d in disclosures[:10]:
                    block.append(
                        f"    - [{d.get('rcept_dt','')}] {d.get('report_nm','')} "
                        f"({d.get('pblntf_ty_nm','')})"
                    )
            else:
                block.append(f"  [최근 {disc_months}개월 공시 없음]")

        # 재무정보 (주요 계정 요약)
        if include_financial:
            fin_list = dart_get_financial(corp_code, fin_year, "11011")
            if fin_list:
                key_accounts = {"매출액", "영업이익", "당기순이익", "자산총계", "부채총계", "자본총계"}
                block.append(f"  [{fin_year}년 사업보고서 주요 재무지표 (단위: 원)]")
                for row in fin_list:
                    if row.get("account_nm") in key_accounts and row.get("sj_nm") in ("손익계산서", "재무상태표"):
                        amt = row.get("thstrm_amount", "-")
                        block.append(f"    - {row['account_nm']}: {amt}")
            else:
                block.append(f"  [{fin_year}년 재무정보 없음]")

        sections.append("\n".join(block))

    return "\n".join(sections)


def build_report_html(report_stocks: list, period: str, period_label: str, include_news: bool) -> str:
    """주식 데이터 + 뉴스를 기반으로 HTML 보고서 생성."""
    now_str = datetime.now().strftime("%Y년 %m월 %d일 %H:%M")

    rows = ""
    for name in report_stocks:
        ticker = STOCKS[name]
        info = fetch_stock_info(ticker)
        df = fetch_stock_data(ticker, period)
        if df.empty:
            continue
        close = df["Close"].squeeze()
        cur = info.get("current_price") or close.iloc[-1]
        prev = info.get("prev_close") or close.iloc[-2]
        change_pct = (cur - prev) / prev * 100 if prev else 0
        ret = (close.iloc[-1] - close.iloc[0]) / close.iloc[0] * 100
        mktcap = info.get("market_cap")
        mktcap_str = f"{mktcap/1e12:.2f}조원" if mktcap else "-"
        chg_color = "#e74c3c" if change_pct >= 0 else "#3498db"
        ret_color = "#e74c3c" if ret >= 0 else "#3498db"
        rows += f"""
        <tr>
          <td><b>{name}</b><br><small style="color:#888">{ticker}</small></td>
          <td style="text-align:right">{cur:,.0f}원</td>
          <td style="text-align:right;color:{chg_color}">{change_pct:+.2f}%</td>
          <td style="text-align:right">{close.max():,.0f}원</td>
          <td style="text-align:right">{close.min():,.0f}원</td>
          <td style="text-align:right;color:{ret_color}">{ret:+.2f}%</td>
          <td style="text-align:right">{mktcap_str}</td>
        </tr>"""

    news_section = ""
    if include_news:
        news_blocks = ""
        for name in report_stocks[:5]:  # 상위 5개 종목만
            articles = fetch_google_news(name, max_items=3)
            if not articles:
                continue
            items_html = "".join(
                f'<li style="margin-bottom:6px"><a href="{a["link"]}" style="color:#2c7be5;text-decoration:none">{a["title"]}</a>'
                f'<span style="color:#aaa;font-size:11px"> — {a["source"]} {a["published"]}</span></li>'
                for a in articles
            )
            news_blocks += f"""
            <div style="margin-bottom:18px">
              <h4 style="margin:0 0 6px;color:#333">{name}</h4>
              <ul style="margin:0;padding-left:18px;line-height:1.7">{items_html}</ul>
            </div>"""

        news_section = f"""
        <h2 style="color:#1a1a2e;border-bottom:2px solid #e0e0e0;padding-bottom:8px;margin-top:36px">
          📰 관련 최신 뉴스
        </h2>
        {news_blocks}"""

    return f"""<!DOCTYPE html>
<html lang="ko">
<head><meta charset="UTF-8">
<style>
  body{{font-family:'Apple SD Gothic Neo',Arial,sans-serif;color:#333;max-width:800px;margin:0 auto;padding:24px;background:#f9f9f9}}
  .header{{background:linear-gradient(135deg,#1a1a2e,#16213e);color:#fff;padding:28px;border-radius:12px;margin-bottom:28px}}
  .header h1{{margin:0 0 6px;font-size:22px}}
  .header p{{margin:0;opacity:.75;font-size:13px}}
  table{{width:100%;border-collapse:collapse;background:#fff;border-radius:10px;overflow:hidden;box-shadow:0 2px 8px rgba(0,0,0,.06)}}
  th{{background:#1a1a2e;color:#fff;padding:11px 14px;text-align:right;font-size:13px;font-weight:600}}
  th:first-child{{text-align:left}}
  td{{padding:10px 14px;border-bottom:1px solid #f0f0f0;font-size:13px;vertical-align:middle}}
  tr:last-child td{{border-bottom:none}}
  tr:hover td{{background:#f5f8ff}}
  .footer{{margin-top:28px;font-size:11px;color:#aaa;text-align:center}}
</style>
</head>
<body>
  <div class="header">
    <h1>📈 국내 주식 시장 보고서</h1>
    <p>기준일: {now_str} &nbsp;|&nbsp; 조회 기간: {period_label} &nbsp;|&nbsp; 종목 수: {len(report_stocks)}개</p>
  </div>

  <h2 style="color:#1a1a2e;border-bottom:2px solid #e0e0e0;padding-bottom:8px">📊 종목별 현황</h2>
  <table>
    <thead><tr>
      <th style="text-align:left">종목</th>
      <th>현재가</th><th>전일대비</th><th>기간 최고</th><th>기간 최저</th>
      <th>기간 수익률</th><th>시가총액</th>
    </tr></thead>
    <tbody>{rows}</tbody>
  </table>

  {news_section}

  <div class="footer">
    본 보고서는 참고용이며 투자 판단의 책임은 투자자 본인에게 있습니다.<br>
    데이터 출처: Yahoo Finance &amp; Google News | 생성: {now_str}
  </div>
</body></html>"""


def send_email(
    smtp_host: str, smtp_port: int,
    sender: str, app_password: str,
    recipients: list[str], subject: str, html_body: str
) -> None:
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = ", ".join(recipients)
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    ctx = ssl.create_default_context()
    with smtplib.SMTP_SSL(smtp_host, smtp_port, context=ctx) as server:
        server.login(sender, app_password)
        server.sendmail(sender, recipients, msg.as_string())


def chat_with_gpt(
    user_message: str,
    api_key: str,
    stock_context: str,
    pdf_text: str = "",
    dart_context: str = "",
) -> str:
    client = OpenAI(api_key=api_key)

    context_parts = [stock_context]
    active_sources = ["실시간 주식 데이터"]

    if dart_context:
        context_parts.append(dart_context)
        active_sources.append("DART 공시 정보")

    if pdf_text:
        truncated = pdf_text[:6000] + ("\n...(이하 생략)" if len(pdf_text) > 6000 else "")
        context_parts.append(f"[업로드된 PDF 문서 내용]\n{truncated}")
        active_sources.append("PDF 문서")

    sources_str = ", ".join(active_sources)
    system_prompt = (
        "당신은 한국 주식 시장 전문 AI 어시스턴트입니다. "
        f"아래 제공된 [{sources_str}]를 바탕으로 사용자 질문에 한국어로 친절하고 전문적으로 답변하세요. "
        "DART 공시·재무 데이터가 있으면 수치를 구체적으로 인용하세요. "
        "투자 조언은 참고용임을 반드시 명시하세요.\n\n"
        + "\n\n---\n\n".join(context_parts)
    )
    messages = [{"role": "system", "content": system_prompt}]
    for msg in st.session_state.chat_history[-10:]:
        messages.append({"role": msg["role"], "content": msg["content"]})
    messages.append({"role": "user", "content": user_message})

    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=messages,
        temperature=0.7,
        max_tokens=1500,
    )
    return response.choices[0].message.content


# ── 탭 레이아웃 ───────────────────────────────────────────────────────────────
tab_dashboard, tab_news, tab_dart, tab_report, tab_chat = st.tabs(
    ["📊 주식 대시보드", "📰 기업 뉴스", "🏛️ DART 공시", "📧 보고서 메일", "🤖 AI 챗봇"]
)

# ════════════════════════════════════════════════════════════════════════════════
# 탭 1: 대시보드
# ════════════════════════════════════════════════════════════════════════════════
with tab_dashboard:
    st.title("📈 국내 주식 대시보드")
    st.markdown("KOSPI 주요 종목 10개의 실시간 데이터를 확인하세요.")

    # 상단 지표 카드
    st.subheader("주요 종목 현황")
    cols = st.columns(5)
    for i, name in enumerate(list(STOCKS.keys())[:10]):
        ticker = STOCKS[name]
        info = fetch_stock_info(ticker)
        cur = info.get("current_price")
        prev = info.get("prev_close")

        if cur and prev and prev != 0:
            change = cur - prev
            change_pct = change / prev * 100
            delta_str = f"{change:+,.0f} ({change_pct:+.2f}%)"
            delta_color = "normal"
        else:
            delta_str = "N/A"
            delta_color = "off"

        with cols[i % 5]:
            st.metric(label=name, value=fmt_price(cur), delta=delta_str, delta_color=delta_color)
        if i == 4:
            cols = st.columns(5)

    st.markdown("---")

    # 개별 종목 차트
    st.subheader(f"종목별 주가 차트 ({selected_period_label})")
    for name in selected_stocks:
        ticker = STOCKS[name]
        df = fetch_stock_data(ticker, selected_period)
        if df.empty:
            st.warning(f"{name} 데이터를 불러오지 못했습니다.")
            continue

        with st.expander(f"📊 {name} ({ticker})", expanded=(name == selected_stocks[0])):
            col1, col2 = st.columns([3, 1])
            with col1:
                if chart_type == "캔들차트":
                    fig = go.Figure(data=[go.Candlestick(
                        x=df.index,
                        open=df["Open"].squeeze(), high=df["High"].squeeze(),
                        close=df["Close"].squeeze(), low=df["Low"].squeeze(),
                        name=name,
                        increasing_line_color="#e74c3c",
                        decreasing_line_color="#3498db",
                    )])
                else:
                    fig = go.Figure(data=[go.Scatter(
                        x=df.index, y=df["Close"].squeeze(),
                        mode="lines", name=name,
                        line=dict(color="#e74c3c", width=2),
                    )])
                fig.update_layout(
                    title=f"{name} 주가", xaxis_title="날짜", yaxis_title="주가 (원)",
                    height=400, xaxis_rangeslider_visible=False,
                    template="plotly_dark", margin=dict(l=0, r=0, t=40, b=0),
                )
                st.plotly_chart(fig, use_container_width=True)

            with col2:
                close_series = df["Close"].squeeze()
                vol_series = df["Volume"].squeeze()
                st.markdown("**기간 통계**")
                st.dataframe(
                    pd.DataFrame({
                        "항목": ["최고가", "최저가", "시작가", "현재가", "평균거래량"],
                        "값": [
                            fmt_price(close_series.max()), fmt_price(close_series.min()),
                            fmt_price(close_series.iloc[0]), fmt_price(close_series.iloc[-1]),
                            f"{vol_series.mean():,.0f}",
                        ],
                    }).set_index("항목"),
                    use_container_width=True,
                )
                ret = (close_series.iloc[-1] - close_series.iloc[0]) / close_series.iloc[0] * 100
                color = "🔴" if ret >= 0 else "🔵"
                st.markdown(f"**기간 수익률:** {color} `{ret:+.2f}%`")

    st.markdown("---")

    # 수익률 비교
    st.subheader(f"선택 종목 수익률 비교 ({selected_period_label})")
    returns_data = []
    for name in selected_stocks:
        df = fetch_stock_data(STOCKS[name], selected_period)
        if df.empty:
            continue
        close = df["Close"].squeeze()
        returns_data.append((close / close.iloc[0] * 100).rename(name))

    if returns_data:
        returns_df = pd.concat(returns_data, axis=1)
        fig_compare = px.line(
            returns_df, title="기준가(100) 대비 상대 수익률",
            labels={"value": "수익률 지수", "variable": "종목"},
            template="plotly_dark", height=400,
        )
        fig_compare.add_hline(y=100, line_dash="dash", line_color="gray")
        fig_compare.update_layout(margin=dict(l=0, r=0, t=40, b=0))
        st.plotly_chart(fig_compare, use_container_width=True)

    # 거래량 비교
    st.subheader("최근 거래량 비교")
    vol_data = []
    for name in selected_stocks:
        df = fetch_stock_data(STOCKS[name], "1mo")
        if df.empty:
            continue
        vol_data.append({"종목": name, "평균 거래량": df["Volume"].squeeze().mean()})

    if vol_data:
        vol_df = pd.DataFrame(vol_data).sort_values("평균 거래량", ascending=True)
        fig_vol = px.bar(
            vol_df, x="평균 거래량", y="종목", orientation="h",
            title="최근 1개월 평균 거래량", template="plotly_dark",
            color="평균 거래량", color_continuous_scale="Reds", height=350,
        )
        fig_vol.update_layout(margin=dict(l=0, r=0, t=40, b=0), coloraxis_showscale=False)
        st.plotly_chart(fig_vol, use_container_width=True)

    st.caption(
        f"데이터 출처: Yahoo Finance  |  마지막 갱신: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  |  캐시 TTL: 5분"
    )

# ════════════════════════════════════════════════════════════════════════════════
# 탭 2: 기업 뉴스
# ════════════════════════════════════════════════════════════════════════════════
with tab_news:
    st.title("📰 기업 뉴스")
    st.markdown("종목을 선택하면 최신 뉴스를 수집해 보여줍니다.")

    col_sel, col_src, col_cnt = st.columns([2, 2, 1])
    with col_sel:
        news_stock = st.selectbox("종목 선택", list(STOCKS.keys()), key="news_stock_sel")
    with col_src:
        news_source = st.radio(
            "뉴스 출처",
            ["한국어 뉴스 (Google)", "영문 뉴스 (Yahoo Finance)", "전체"],
            horizontal=True,
            key="news_src_radio",
        )
    with col_cnt:
        news_count = st.slider("최대 건수", 5, 20, 10, key="news_count_slider")

    if st.button("🔄 뉴스 새로고침", use_container_width=False, key="news_refresh"):
        st.cache_data.clear()

    st.markdown("---")
    ticker = STOCKS[news_stock]

    # 뉴스 수집
    ko_news, en_news = [], []
    with st.spinner("뉴스 수집 중..."):
        if news_source in ("한국어 뉴스 (Google)", "전체"):
            ko_news = fetch_google_news(news_stock, news_count)
        if news_source in ("영문 뉴스 (Yahoo Finance)", "전체"):
            en_news = fetch_yf_news(ticker, news_count)

    # 한국어 뉴스 렌더링
    if ko_news:
        st.subheader(f"🇰🇷 한국어 뉴스 — {news_stock}")
        for item in ko_news:
            with st.container(border=True):
                c1, c2 = st.columns([5, 1])
                with c1:
                    title_md = f"[{item['title']}]({item['link']})" if item["link"] else item["title"]
                    st.markdown(f"##### {title_md}")
                    if item["summary"] and item["summary"] != item["title"]:
                        st.caption(item["summary"][:200] + ("…" if len(item["summary"]) > 200 else ""))
                with c2:
                    st.caption(item["published"])
                    if item["source"]:
                        st.caption(f"📌 {item['source']}")

    elif news_source in ("한국어 뉴스 (Google)", "전체"):
        st.info("한국어 뉴스를 불러오지 못했습니다.")

    # 영문 뉴스 렌더링
    if en_news:
        st.subheader(f"🌐 영문 뉴스 — {news_stock}")
        for item in en_news:
            with st.container(border=True):
                c1, c2 = st.columns([5, 1])
                with c1:
                    title_md = f"[{item['title']}]({item['link']})" if item["link"] else item["title"]
                    st.markdown(f"##### {title_md}")
                    if item["summary"]:
                        st.caption(item["summary"][:200] + ("…" if len(item["summary"]) > 200 else ""))
                with c2:
                    st.caption(item["published"])
                    st.caption(f"📌 {item['source']}")
                    if item.get("thumbnail"):
                        st.image(item["thumbnail"], use_container_width=True)

    elif news_source in ("영문 뉴스 (Yahoo Finance)", "전체"):
        st.info("영문 뉴스를 불러오지 못했습니다.")

    if not ko_news and not en_news:
        st.warning("뉴스를 불러오지 못했습니다. 잠시 후 다시 시도해주세요.")

    st.caption("한국어 뉴스: Google News RSS | 영문 뉴스: Yahoo Finance | 캐시 TTL: 10분")


# ════════════════════════════════════════════════════════════════════════════════
# 탭 3: DART 공시
# ════════════════════════════════════════════════════════════════════════════════
with tab_dart:
    st.title("🏛️ DART 공시 정보")
    st.markdown("금융감독원 전자공시시스템(DART) API를 통해 기업 공시 및 재무정보를 조회합니다.")

    # ── 검색 옵션 ─────────────────────────────────────────────────────────────
    d_col1, d_col2, d_col3 = st.columns([2, 2, 2])
    with d_col1:
        dart_search_mode = st.radio(
            "종목 선택 방식",
            ["주요 10개 종목", "직접 검색"],
            horizontal=True, key="dart_mode",
        )
    with d_col2:
        dart_report_type_label = st.selectbox(
            "공시 유형", list(DART_REPORT_TYPES.keys()), key="dart_rpt_type"
        )
        dart_report_type = DART_REPORT_TYPES[dart_report_type_label]
    with d_col3:
        dart_page_count = st.slider("조회 건수", 5, 100, 20, step=5, key="dart_cnt")

    # 날짜 범위
    dt_col1, dt_col2 = st.columns(2)
    with dt_col1:
        bgn_date = st.date_input(
            "시작일", value=pd.Timestamp.now() - pd.DateOffset(months=3), key="dart_bgn"
        )
    with dt_col2:
        end_date = st.date_input("종료일", value=pd.Timestamp.now(), key="dart_end")

    bgn_de = bgn_date.strftime("%Y%m%d")
    end_de = end_date.strftime("%Y%m%d")

    # 종목 선택
    if dart_search_mode == "주요 10개 종목":
        dart_company = st.selectbox("종목", list(DART_CORP_MAP.keys()), key="dart_company_sel")
        corp_code = DART_CORP_MAP[dart_company]["corp_code"]
        corp_name_display = dart_company
    else:
        st.markdown("**기업 검색** (corpcode.csv 기반)")
        search_col1, search_col2 = st.columns([3, 1])
        with search_col1:
            search_keyword = st.text_input("기업명 검색", placeholder="예: 삼성, 현대, LG...", key="dart_kw")
        with search_col2:
            st.markdown("<br>", unsafe_allow_html=True)

        corp_code = None
        corp_name_display = ""
        if search_keyword:
            corp_df = load_corpcode_df()
            results = corp_df[corp_df["corp_name"].str.contains(search_keyword, na=False, case=False)]
            if results.empty:
                st.warning("검색 결과가 없습니다.")
            else:
                options = [
                    f"{r['corp_name']} (종목코드: {r['stock_code'] or '-'})"
                    for _, r in results.head(30).iterrows()
                ]
                chosen = st.selectbox("검색 결과", options, key="dart_search_result")
                idx = options.index(chosen)
                row = results.iloc[idx]
                corp_code = row["corp_code"]
                corp_name_display = row["corp_name"]
        else:
            st.info("기업명을 입력하면 corpcode.csv에서 검색합니다.")

    st.markdown("---")

    if corp_code:
        # ── 탭 내 서브 탭 ─────────────────────────────────────────────────────
        sub_tab1, sub_tab2, sub_tab3 = st.tabs(["📋 공시 목록", "🏢 기업 기본정보", "💰 재무정보"])

        # ── 공시 목록 ─────────────────────────────────────────────────────────
        with sub_tab1:
            st.subheader(f"📋 {corp_name_display} 공시 목록")
            st.caption(f"기간: {bgn_date} ~ {end_date}  |  유형: {dart_report_type_label}  |  최대 {dart_page_count}건")

            if st.button("🔍 공시 조회", key="dart_fetch_btn", type="primary"):
                st.session_state._dart_list = dart_get_disclosures(
                    corp_code, bgn_de, end_de, dart_report_type, dart_page_count
                )

            disclosures = st.session_state.get("_dart_list", None)
            if disclosures is None:
                st.info("'공시 조회' 버튼을 클릭하면 공시 목록을 불러옵니다.")
            elif len(disclosures) == 0:
                st.warning("해당 기간에 조회된 공시가 없습니다.")
            else:
                st.success(f"총 {len(disclosures)}건 조회됨")

                # 유형 필터 (조회 결과 내)
                types_found = sorted(set(d.get("pblntf_ty_nm", "") for d in disclosures))
                filter_type = st.multiselect(
                    "결과 내 유형 필터", types_found, default=types_found, key="dart_filter"
                )
                filtered = [d for d in disclosures if d.get("pblntf_ty_nm", "") in filter_type]

                for item in filtered:
                    rcept_no = item.get("rcept_no", "")
                    dart_url = f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept_no}"
                    with st.container(border=True):
                        c1, c2, c3 = st.columns([5, 1, 1])
                        with c1:
                            st.markdown(
                                f"**[{item.get('report_nm', '')}]({dart_url})**  "
                                f"<span style='color:#888;font-size:12px'>↗ DART 원문 보기</span>",
                                unsafe_allow_html=True,
                            )
                            sub_info = item.get("flr_nm", "")
                            if sub_info:
                                st.caption(f"제출인: {sub_info}")
                        with c2:
                            st.caption(item.get("rcept_dt", ""))
                            ptype = item.get("pblntf_ty_nm", "")
                            if ptype:
                                st.caption(f"🏷 {ptype}")
                        with c3:
                            rmk = item.get("rm", "")
                            if rmk:
                                badge = {"유": "🔵", "코": "🟢", "넥": "🟡"}.get(rmk, "⚫")
                                st.caption(f"{badge} {rmk}")

        # ── 기업 기본정보 ──────────────────────────────────────────────────────
        with sub_tab2:
            st.subheader(f"🏢 {corp_name_display} 기업 기본정보")
            with st.spinner("기업정보 조회 중..."):
                corp_info = dart_get_company_info(corp_code)

            if not corp_info or corp_info.get("status") != "000":
                st.warning("기업 기본정보를 불러오지 못했습니다.")
            else:
                ci1, ci2 = st.columns(2)
                fields_left = [
                    ("법인명", "corp_name"), ("법인명(영문)", "corp_name_eng"),
                    ("종목명", "stock_name"), ("종목코드", "stock_code"),
                    ("대표자명", "ceo_nm"), ("법인구분", "corp_cls"),
                ]
                fields_right = [
                    ("설립일", "est_dt"), ("결산월", "acc_mt"),
                    ("홈페이지", "hm_url"), ("전화번호", "phn_no"),
                    ("주소", "adres"), ("IR URL", "ir_url"),
                ]
                with ci1:
                    for label, key in fields_left:
                        val = corp_info.get(key, "-") or "-"
                        if key == "corp_cls":
                            val = {"Y": "유가증권시장(KOSPI)", "K": "코스닥", "N": "코넥스", "E": "기타"}.get(val, val)
                        st.markdown(f"**{label}:** {val}")
                with ci2:
                    for label, key in fields_right:
                        val = corp_info.get(key, "-") or "-"
                        if key in ("hm_url", "ir_url") and val.startswith("http"):
                            st.markdown(f"**{label}:** [{val}]({val})")
                        else:
                            st.markdown(f"**{label}:** {val}")

        # ── 재무정보 ───────────────────────────────────────────────────────────
        with sub_tab3:
            st.subheader(f"💰 {corp_name_display} 재무정보")
            fin_col1, fin_col2 = st.columns(2)
            with fin_col1:
                bsns_year = st.selectbox(
                    "사업연도",
                    [str(y) for y in range(datetime.now().year - 1, datetime.now().year - 6, -1)],
                    key="dart_fin_year",
                )
            with fin_col2:
                reprt_map = {
                    "사업보고서(연간)": "11011",
                    "반기보고서": "11012",
                    "1분기보고서": "11013",
                    "3분기보고서": "11014",
                }
                reprt_label = st.selectbox("보고서 유형", list(reprt_map.keys()), key="dart_fin_reprt")
                reprt_code = reprt_map[reprt_label]

            if st.button("💰 재무정보 조회", key="dart_fin_btn", type="primary"):
                with st.spinner("재무정보 조회 중..."):
                    fin_list = dart_get_financial(corp_code, bsns_year, reprt_code)
                    st.session_state._dart_fin = fin_list

            fin_data = st.session_state.get("_dart_fin", None)
            if fin_data is None:
                st.info("'재무정보 조회' 버튼을 클릭하세요.")
            elif len(fin_data) == 0:
                st.warning("재무정보를 찾을 수 없습니다. 사업연도 또는 보고서 유형을 확인하세요.")
            else:
                # 재무제표 구분 필터
                sj_types = sorted(set(r.get("sj_nm", "") for r in fin_data))
                chosen_sj = st.selectbox("재무제표 구분", sj_types, key="dart_sj_sel")
                filtered_fin = [r for r in fin_data if r.get("sj_nm") == chosen_sj]

                fin_df = pd.DataFrame(filtered_fin)[
                    ["account_nm", "thstrm_nm", "thstrm_amount", "frmtrm_nm", "frmtrm_amount"]
                ].rename(columns={
                    "account_nm": "계정명",
                    "thstrm_nm": "당기",
                    "thstrm_amount": "당기금액",
                    "frmtrm_nm": "전기",
                    "frmtrm_amount": "전기금액",
                })

                def fmt_amount(val):
                    try:
                        v = int(str(val).replace(",", "").replace("-", "0") or 0)
                        return f"{v:,}" if v != 0 else val
                    except Exception:
                        return val

                fin_df["당기금액"] = fin_df["당기금액"].apply(fmt_amount)
                fin_df["전기금액"] = fin_df["전기금액"].apply(fmt_amount)
                st.dataframe(fin_df.set_index("계정명"), use_container_width=True, height=500)
                st.caption("단위: 원 (또는 보고서 원문 단위)")

    else:
        st.info("왼쪽에서 종목을 선택하거나 기업명을 검색하세요.")


# ════════════════════════════════════════════════════════════════════════════════
# 탭 4: 보고서 메일
# ════════════════════════════════════════════════════════════════════════════════
with tab_report:
    st.title("📧 보고서 작성 및 이메일 발송")
    st.markdown("주식 데이터와 최신 뉴스를 기반으로 HTML 보고서를 생성하고 이메일로 발송합니다.")

    # ── 보고서 옵션 ───────────────────────────────────────────────────────────
    with st.expander("⚙️ 보고서 옵션", expanded=True):
        rc1, rc2, rc3 = st.columns([3, 2, 1])
        with rc1:
            report_stocks = st.multiselect(
                "포함할 종목",
                list(STOCKS.keys()),
                default=list(STOCKS.keys()),
                key="report_stocks_sel",
            )
        with rc2:
            report_period_label = st.selectbox(
                "조회 기간", list(PERIOD_OPTIONS.keys()), index=2, key="report_period_sel"
            )
            report_period = PERIOD_OPTIONS[report_period_label]
        with rc3:
            include_news = st.checkbox("뉴스 포함", value=True, key="report_news_chk")

        report_subject = st.text_input(
            "메일 제목",
            value=f"📈 주식 시장 보고서 — {datetime.now().strftime('%Y-%m-%d')}",
            key="report_subject_input",
        )

    if not report_stocks:
        st.warning("보고서에 포함할 종목을 하나 이상 선택하세요.")
    else:
        # ── 미리보기 ──────────────────────────────────────────────────────────
        col_preview, col_send = st.columns([3, 1])
        with col_preview:
            st.subheader("📄 보고서 미리보기")
            if st.button("🔄 보고서 생성", use_container_width=True, key="gen_report_btn"):
                with st.spinner("보고서 생성 중..."):
                    st.session_state._report_html = build_report_html(
                        report_stocks, report_period, report_period_label, include_news
                    )

            if "_report_html" in st.session_state and st.session_state._report_html:
                st.components.v1.html(st.session_state._report_html, height=600, scrolling=True)
            else:
                st.info("위 '보고서 생성' 버튼을 눌러 미리보기를 확인하세요.")

        # ── 발송 ──────────────────────────────────────────────────────────────
        with col_send:
            st.subheader("📤 발송")
            if not email_ready:
                st.warning("사이드바에서 이메일 설정을 먼저 완료해주세요.")
            else:
                st.markdown(f"**발신:** `{st.session_state.email_sender}`")
                st.markdown(f"**수신:** `{st.session_state.email_recipient}`")
                st.markdown(f"**서버:** `{smtp_host}:{smtp_port}`")

                st.markdown("---")
                send_clicked = st.button(
                    "📨 메일 발송", use_container_width=True,
                    type="primary", key="send_email_btn",
                    disabled=("_report_html" not in st.session_state or not st.session_state.get("_report_html")),
                )
                if send_clicked:
                    recipients = [r.strip() for r in st.session_state.email_recipient.split(",") if r.strip()]
                    with st.spinner("메일 발송 중..."):
                        try:
                            send_email(
                                smtp_host=smtp_host,
                                smtp_port=int(smtp_port),
                                sender=st.session_state.email_sender,
                                app_password=st.session_state.email_app_pw,
                                recipients=recipients,
                                subject=report_subject,
                                html_body=st.session_state._report_html,
                            )
                            st.success(f"✅ 발송 완료!\n\n수신: {', '.join(recipients)}")
                        except smtplib.SMTPAuthenticationError:
                            st.error("인증 실패: 이메일 주소와 앱 비밀번호를 확인하세요.")
                        except smtplib.SMTPConnectError:
                            st.error("SMTP 연결 실패: 호스트/포트를 확인하세요.")
                        except Exception as e:
                            st.error(f"발송 실패: {e}")

                st.markdown("---")
                st.caption(
                    "Gmail 앱 비밀번호 발급:\n"
                    "Google 계정 → 보안 → 2단계 인증 활성화 → 앱 비밀번호 생성"
                )


# ════════════════════════════════════════════════════════════════════════════════
# 탭 4: AI 챗봇
# ════════════════════════════════════════════════════════════════════════════════
with tab_chat:
    st.title("🤖 주식 AI 챗봇")
    st.markdown("주식 데이터 · DART 공시 · PDF 문서를 통합 분석하여 GPT-4o-mini가 답변합니다.")

    if not st.session_state.openai_api_key:
        st.warning("사이드바에서 OpenAI API 키를 먼저 입력해주세요.")
    else:
        # ── 데이터 소스 설정 패널 ─────────────────────────────────────────────
        with st.expander("⚙️ 데이터 소스 설정", expanded=True):
            src_col1, src_col2, src_col3 = st.columns(3)

            with src_col1:
                st.markdown("**📊 주식 데이터**")
                st.caption("항상 포함 (자동)")
                st.success("✅ 활성화됨")

            with src_col2:
                st.markdown("**🏛️ DART 공시 연동**")
                use_dart = st.checkbox("DART 공시 포함", value=True, key="chat_use_dart")
                if use_dart:
                    dart_chat_stocks = st.multiselect(
                        "조회 종목",
                        list(DART_CORP_MAP.keys()),
                        default=list(DART_CORP_MAP.keys())[:3],
                        key="chat_dart_stocks",
                    )
                    dart_chat_disc = st.checkbox("공시 목록", value=True, key="chat_dart_disc")
                    dart_chat_fin  = st.checkbox("재무정보", value=True, key="chat_dart_fin")
                    dart_chat_months = st.slider("공시 기간(개월)", 1, 12, 3, key="chat_dart_months")
                    dart_chat_year = st.selectbox(
                        "재무 연도",
                        [str(y) for y in range(datetime.now().year - 1, datetime.now().year - 4, -1)],
                        key="chat_dart_year",
                    )

            with src_col3:
                st.markdown("**📄 PDF 문서**")
                uploaded_pdf = st.file_uploader(
                    "PDF 업로드 (선택)", type=["pdf"], key="pdf_uploader",
                    label_visibility="collapsed",
                )
                if uploaded_pdf is not None and uploaded_pdf.name != st.session_state.pdf_name:
                    with st.spinner("PDF 추출 중..."):
                        try:
                            st.session_state.pdf_text = extract_pdf_text(uploaded_pdf)
                            st.session_state.pdf_name = uploaded_pdf.name
                            st.session_state.chat_history = []
                        except Exception as e:
                            st.error(f"PDF 오류: {e}")
                if st.session_state.pdf_name:
                    st.success(f"✅ {st.session_state.pdf_name[:20]}…\n({len(st.session_state.pdf_text):,}자)")
                    if st.button("PDF 제거", key="pdf_remove_btn"):
                        st.session_state.pdf_text = ""
                        st.session_state.pdf_name = ""
                        st.rerun()
                else:
                    st.caption("PDF 없음")

        # 현재 활성 소스 배지 표시
        active_badges = ["📊 주식"]
        if use_dart and dart_chat_stocks:
            active_badges.append(f"🏛️ DART({len(dart_chat_stocks)}개 종목)")
        if st.session_state.pdf_name:
            active_badges.append("📄 PDF")
        st.markdown("**활성 소스:** " + "  &nbsp;|&nbsp;  ".join(active_badges), unsafe_allow_html=True)

        st.markdown("---")

        # ── 추천 질문 ─────────────────────────────────────────────────────────
        st.markdown("**💡 추천 질문**")
        example_questions = [
            "현재 가장 수익률이 높은 종목은?",
            "삼성전자 최근 공시 내용 요약해줘",
            "SK하이닉스 재무상태 분석해줘",
            "반도체 종목들의 주가·공시 종합 분석",
        ]
        q_cols = st.columns(4)
        for i, q in enumerate(example_questions):
            with q_cols[i]:
                if st.button(q, use_container_width=True, key=f"example_{i}"):
                    st.session_state._pending_question = q

        st.markdown("---")

        # ── 대화 내용 표시 ────────────────────────────────────────────────────
        chat_container = st.container(height=430)
        with chat_container:
            if not st.session_state.chat_history:
                st.info(
                    "안녕하세요! 주식 데이터와 DART 공시 정보를 바탕으로 답변해드립니다.\n\n"
                    "예) '삼성전자 최근 공시와 주가 흐름을 같이 분석해줘'"
                )
            for msg in st.session_state.chat_history:
                with st.chat_message(msg["role"]):
                    st.markdown(msg["content"])

        # ── 입력창 ────────────────────────────────────────────────────────────
        pending = st.session_state.pop("_pending_question", None)
        user_input = st.chat_input("질문을 입력하세요... (예: 삼성전자 공시와 주가 흐름 분석해줘)")
        question = pending or user_input

        if question:
            st.session_state.chat_history.append({"role": "user", "content": question})

            spinner_msg = "주식 데이터"
            if use_dart and dart_chat_stocks:
                spinner_msg += " + DART 공시"
            if st.session_state.pdf_text:
                spinner_msg += " + PDF"
            spinner_msg += " 분석 중..."

            with st.spinner(spinner_msg):
                try:
                    stock_context = build_stock_context(selected_period)

                    # DART 컨텍스트 빌드
                    dart_ctx = ""
                    if use_dart and dart_chat_stocks:
                        dart_ctx = build_dart_context(
                            selected_names=dart_chat_stocks,
                            include_disclosures=dart_chat_disc,
                            include_financial=dart_chat_fin,
                            disc_months=dart_chat_months,
                            fin_year=dart_chat_year,
                        )

                    answer = chat_with_gpt(
                        user_message=question,
                        api_key=st.session_state.openai_api_key,
                        stock_context=stock_context,
                        pdf_text=st.session_state.pdf_text,
                        dart_context=dart_ctx,
                    )
                    st.session_state.chat_history.append({"role": "assistant", "content": answer})
                except Exception as e:
                    st.session_state.chat_history.append(
                        {"role": "assistant", "content": f"오류가 발생했습니다: {str(e)}"}
                    )

            st.rerun()
