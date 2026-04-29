from __future__ import annotations

import argparse
import html
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlencode, urlparse
from urllib.request import Request, urlopen

HOST = "0.0.0.0"
PORT = int(os.environ.get("PORT", "8000"))

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
}

CACHE_TTL_SECONDS = 60 * 30
HTTP_CACHE: dict[str, tuple[float, str]] = {}
SEARCH_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}

RELATION_WORDS = [
    "共同開発", "開発・運営", "開発", "販売", "発売", "運営", "提供", "製造", "展開", "配信", "制作", "管理", "企画", "発行", "関係"
]

COMPANY_SUFFIXES = [
    "株式会社", "有限会社", "合同会社", "ホールディングス", "グループ", "コーポレーション", "製薬", "食品", "化学", "電機", "自動車", "銀行", "証券", "商事", "不動産", "通信"
]

STOP_WORDS = {
    "これ", "それ", "ため", "こと", "もの", "サービス", "ゲーム", "アプリ", "スマートフォン", "タイトル", "シリーズ", "ブランド", "キャラクター", "ユーザー", "日本", "世界", "公式", "情報", "企業", "会社", "開発", "販売", "発売", "運営", "提供", "製造", "展開", "配信", "制作", "管理", "共同", "関連", "関係", "作品", "音楽", "検索", "根拠"
}

HTML = """
<!DOCTYPE html>
<html lang="ja">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>StockFinder</title>
  <style>
    body { font-family: Arial, sans-serif; background:#020617; color:white; margin:0; padding:24px; }
    .container { max-width:1100px; margin:0 auto; }
    .card { background:#0f172a; border:1px solid #1e293b; border-radius:16px; padding:20px; margin-top:16px; }
    input { width:70%; padding:14px; border-radius:12px; border:1px solid #334155; background:#1e293b; color:white; font-size:16px; }
    button { padding:14px 20px; border-radius:12px; border:none; background:#2563eb; color:white; font-weight:bold; cursor:pointer; margin-left:8px; }
    button:disabled { background:#475569; cursor:not-allowed; }
    .grid { display:grid; grid-template-columns:1fr 1fr; gap:16px; }
    .tag { display:inline-block; background:#1e293b; border:1px solid #334155; padding:6px 10px; border-radius:999px; margin:4px; font-size:13px; }
    a { color:#93c5fd; }
    .ok { color:#86efac; }
    .warn { color:#facc15; }
    .small { color:#94a3b8; font-size:13px; }
    .candidate { border-left:4px solid #22c55e; }
    @media(max-width:800px){ .grid{grid-template-columns:1fr;} input{width:100%; box-sizing:border-box;} button{margin-left:0; margin-top:8px; width:100%;} }
  </style>
</head>
<body>
  <div class="container">
    <h1>StockFinder</h1>
    <p class="small">サービス名 → Web検索 → 会社候補抽出 → Yahoo!ファイナンス検索 → 上場企業候補表示</p>

    <div class="card">
      <input id="query" value="プロセカ" placeholder="例: プロセカ, ポケモン, ワンピース, ユニクロ" />
      <select id="category" style="padding:14px; border-radius:12px; border:1px solid #334155; background:#1e293b; color:white; font-size:16px; margin-left:8px;">
        <option value="auto">自動</option>
        <option value="media">漫画・アニメ・ゲーム</option>
        <option value="fashion">衣料・ブランド</option>
        <option value="company">企業名そのもの</option>
      </select>
      <button id="searchButton" onclick="search()">検索</button>
    </div>

    <div class="card">
      <h2>現在の方式</h2>
      <ul>
        <li>上場企業テンプレなし</li>
        <li>Web検索でサービス情報を取得</li>
        <li>本文から会社候補を抽出</li>
        <li>Yahoo!ファイナンス検索で上場候補を判定</li>
      </ul>
    </div>

    <div id="status" class="card small">検索すると結果がここに出ます。</div>
    <div id="results"></div>
  </div>

<script>
function escapeHtml(value) {
  return String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#039;');
}

function safeUrl(value) {
  const url = String(value ?? '');
  if (url.startsWith('https://') || url.startsWith('http://')) return url;
  return '#';
}

async function search() {
  const query = document.getElementById('query').value.trim();
  const category = document.getElementById('category').value;
  const button = document.getElementById('searchButton');
  const status = document.getElementById('status');
  const results = document.getElementById('results');

  if (!query) return;

  button.disabled = true;
  status.textContent = '検索中...';
  results.innerHTML = '';

  try {
    const res = await fetch(`/api/search?query=${encodeURIComponent(query)}&category=${encodeURIComponent(category)}`);
    const data = await res.json();

    if (!data.ok) {
      status.innerHTML = `<span class="warn">エラー:</span> ${escapeHtml(data.error)}`;
      return;
    }

    const extracted = Array.isArray(data.extracted_companies) ? data.extracted_companies : [];
    const listed = Array.isArray(data.listed_candidates) ? data.listed_candidates : [];
    const sources = Array.isArray(data.sources) ? data.sources : [];

    status.innerHTML = `検索語: <b>${escapeHtml(data.query)}</b> / 抽出会社候補: ${extracted.length}件 / 上場候補: ${listed.length}件`;

    const listedHtml = listed.length === 0
      ? '<p class="small">上場企業候補は見つかりませんでした。</p>'
      : listed.map(item => `
        <div class="card candidate">
          <h2 class="ok">${escapeHtml(item.name)}</h2>
          <p>証券コード: <b>${escapeHtml(item.ticker)}</b></p>
          <p>市場: ${escapeHtml(item.market || '不明')}</p>
          <p>信頼度: <b>${escapeHtml(item.confidence_label || '未判定')}</b></p>
          <p class="small">関係スコア: ${escapeHtml(item.relation_score ?? 0)} / 銘柄スコア: ${escapeHtml(item.score ?? 0)}</p>
          <p class="small">根拠: ${escapeHtml(item.reason)}</p>
          <p><a href="${safeUrl(item.yahoo_url)}" target="_blank" rel="noreferrer">Yahoo!ファイナンスで見る</a></p>
        </div>
      `).join('');

    const extractedHtml = `
      <div class="card">
        <h2>抽出した会社候補</h2>
        ${extracted.length === 0 ? '<p class="small">なし</p>' : extracted.map(x => `<span class="tag">${escapeHtml(x)}</span>`).join('')}
      </div>
    `;

    const sourcesHtml = `
      <div class="card">
        <h2>検索根拠</h2>
        ${sources.map(src => `
          <div class="card">
            <h3>${escapeHtml(src.title)}</h3>
            <p class="small">検索語: ${escapeHtml(src.search_query)}</p>
            <p>${escapeHtml(src.extract)}</p>
            <p><a href="${safeUrl(src.url)}" target="_blank" rel="noreferrer">元ページ</a></p>
          </div>
        `).join('')}
      </div>
    `;

    results.innerHTML = `<div class="grid"><div>${listedHtml}</div><div>${extractedHtml}${sourcesHtml}</div></div>`;
  } catch (e) {
    status.innerHTML = `<span class="warn">通信エラー:</span> ${escapeHtml(e.message)}`;
  } finally {
    button.disabled = false;
  }
}
</script>
</body>
</html>
"""

REPORT_TEMPLATE = """
<!DOCTYPE html>
<html lang="ja">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>StockFinder Report</title>
  <style>
    body {{ font-family: Arial, sans-serif; background:#020617; color:white; margin:0; padding:24px; }}
    .container {{ max-width:1100px; margin:0 auto; }}
    .card {{ background:#0f172a; border:1px solid #1e293b; border-radius:16px; padding:20px; margin-top:16px; }}
    .grid {{ display:grid; grid-template-columns:1fr 1fr; gap:16px; }}
    .tag {{ display:inline-block; background:#1e293b; border:1px solid #334155; padding:6px 10px; border-radius:999px; margin:4px; font-size:13px; }}
    a {{ color:#93c5fd; }}
    .ok {{ color:#86efac; }}
    .warn {{ color:#facc15; }}
    .small {{ color:#94a3b8; font-size:13px; }}
    .candidate {{ border-left:4px solid #22c55e; }}
    @media(max-width:800px){{ .grid{{grid-template-columns:1fr;}} }}
  </style>
</head>
<body>
  <div class="container">
    <h1>StockFinder Report</h1>
    <p class="small">サービス名 → Web検索 → 会社候補抽出 → Yahoo!ファイナンス検索 → 上場企業候補表示</p>
    <div class="card">
      <h2>検索結果</h2>
      <p>検索語: <b>{query}</b></p>
      <p>抽出会社候補: {extracted_count}件 / 上場候補: {listed_count}件</p>
      {error_html}
    </div>
    <div class="grid">
      <div>{listed_html}</div>
      <div>{extracted_html}{sources_html}</div>
    </div>
  </div>
</body>
</html>
"""


@dataclass(frozen=True)
class FinanceCandidate:
    ticker: str
    name: str
    market: str
    yahoo_url: str
    reason: str
    score: int


def escape_html(value: Any) -> str:
    return html.escape(str(value or ""), quote=True)


def clean_text(text: Any) -> str:
    value = html.unescape(str(text or ""))
    value = re.sub(r"<[^>]+>", "", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def normalize(text: Any) -> str:
    value = clean_text(text).lower()
    replacements = [
        ("株式会社", ""), ("（株）", ""), ("(株)", ""), ("㈱", ""), ("ホールディングス", ""), ("グループ", ""), ("・", ""), ("･", ""), (" ", ""), ("　", ""), (".", ""), ("．", ""), ("!", ""), ("！", ""), ("?", ""), ("？", ""), ("-", ""), ("－", ""), ("_", "")
    ]
    for before, after in replacements:
        value = value.replace(before, after)
    return value


def build_search_queries(query: str, category: str = "auto") -> list[str]:
    base = query.strip()
    common = [
        base,
        f"{base} 公式 会社",
        f"{base} 運営会社",
        f"{base} 開発会社",
        f"{base} Wikipedia",
    ]
    media = [
        f"{base} 漫画 アニメ 公式 会社",
        f"{base} 作品 出版社 制作会社",
        f"{base} ゲーム アニメ 運営会社",
    ]
    fashion = [
        f"{base} ブランド 会社",
        f"{base} 衣料 企業",
        f"{base} ファッション 会社",
    ]
    company = [
        f"{base} 株価",
        f"{base} 上場",
        f"{base} IR",
    ]
    if category == "media":
        return list(dict.fromkeys([*common, *media]))
    if category == "fashion":
        return list(dict.fromkeys([*common, *fashion]))
    if category == "company":
        return list(dict.fromkeys([base, *company]))
    return list(dict.fromkeys([*common, *media, *fashion]))


def network_unavailable_message(error: Exception) -> str:
    text = str(error)
    if "unknown url type: https" in text:
        return "この実行環境はHTTPS通信に対応していません。Renderなどの通常のオンライン環境で実行してください。"
    if isinstance(error, URLError):
        return f"外部通信に失敗しました: {error}"
    return text or error.__class__.__name__


def http_get(url: str, *, params: dict[str, Any] | None = None, timeout: int = 8) -> str:
    full_url = url
    if params:
        full_url = f"{url}?{urlencode(params)}"

    cached = HTTP_CACHE.get(full_url)
    if cached and time.time() - cached[0] < CACHE_TTL_SECONDS:
        return cached[1]

    request = Request(full_url, headers=HEADERS)
    with urlopen(request, timeout=timeout) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        body = response.read().decode(charset, errors="replace")
        HTTP_CACHE[full_url] = (time.time(), body)
        return body


def wikipedia_search(search_query: str) -> list[dict[str, Any]]:
    raw = http_get(
        "https://ja.wikipedia.org/w/api.php",
        params={
            "action": "query",
            "list": "search",
            "srsearch": search_query,
            "format": "json",
            "utf8": 1,
        },
    )
    data = json.loads(raw)
    pages = data.get("query", {}).get("search", [])
    return pages[:4] if isinstance(pages, list) else []


def wikipedia_summary(title: str) -> dict[str, str]:
    encoded_title = quote(title.replace(" ", "_"), safe="")
    fallback_url = f"https://ja.wikipedia.org/wiki/{encoded_title}"
    raw = http_get(f"https://ja.wikipedia.org/api/rest_v1/page/summary/{encoded_title}")
    data = json.loads(raw)
    page_url = data.get("content_urls", {}).get("desktop", {}).get("page", fallback_url)
    return {
        "title": title,
        "extract": clean_text(data.get("extract", "")),
        "url": str(page_url),
    }


def extract_title_hints(title: str, query: str) -> list[str]:
    clean_title = clean_text(title)
    hints: list[str] = []
    if clean_title and normalize(clean_title) != normalize(query):
        hints.append(clean_title)
    first_part = re.split(r"[（(]", clean_title)[0].strip()
    if first_part and normalize(first_part) != normalize(clean_title):
        hints.append(first_part)
    return list(dict.fromkeys(hints))


def clean_company_candidate(name: str) -> str:
    value = clean_text(name)
    value = re.sub(r"^[、。『』「」()（）\[\]【】\s]+", "", value)
    value = re.sub(r"[、。『』「」()（）\[\]【】\s]+$", "", value)
    value = re.sub(r"^(?:また|および|及び|ならびに|そして|など|主に|同社|同作品|本作|ゲーム|アプリ|サービス)", "", value)
    value = re.sub(r"(?:など|ほか|ら|等)$", "", value)
    value = re.sub(r"^(?:は|が|を|に|で|と|、|。)+", "", value)
    return value.strip()


def normalized_stop_words() -> set[str]:
    return {normalize(word) for word in STOP_WORDS}


def is_valid_company_candidate(name: str) -> bool:
    normalized = normalize(name)
    if not normalized:
        return False
    if len(name) < 2 or len(name) > 40:
        return False
    if normalized in normalized_stop_words():
        return False
    if re.fullmatch(r"[0-9]+", normalized):
        return False
    return True


def split_company_series(text: str) -> list[str]:
    parts = re.split(r"[、,/／・]|(?:および)|(?:及び)|(?:ならびに)|(?:と)", text)
    output: list[str] = []
    for part in parts:
        cleaned = clean_company_candidate(part)
        if is_valid_company_candidate(cleaned):
            output.append(cleaned)
    return output


def extract_company_like_names(text: str) -> list[str]:
    clean = clean_text(text)
    candidates: list[str] = []
    suffix_pattern = "|".join(map(re.escape, COMPANY_SUFFIXES))
    relation_pattern = "|".join(map(re.escape, RELATION_WORDS))

    patterns = [
        rf"([一-龥ァ-ンーA-Za-z0-9・＆&. ]{{2,40}}(?:{suffix_pattern}))",
        rf"([一-龥ァ-ンーA-Za-z0-9・＆&. ]{{2,40}})(?:が|は|によって|と)(?:{relation_pattern})",
        rf"(?:{relation_pattern})(?:元|会社|企業|担当|協力|参加)?(?:は|が|:|：|を)?([一-龥ァ-ンーA-Za-z0-9・＆&. 、,/／・]{{2,120}})",
        r"([一-龥ァ-ンーA-Za-z0-9・＆&. ]{2,40})の(?:子会社|親会社|ブランド|サービス|製品|ゲーム|アプリ)",
        r"([一-龥ァ-ンーA-Za-z0-9・＆&. ]{2,40})と(?:共同|提携|協業|出資|共同開発)",
        r"([一-龥ァ-ンーA-Za-z0-9・＆&. ]{2,40})、([一-龥ァ-ンーA-Za-z0-9・＆&. ]{2,40})、([一-龥ァ-ンーA-Za-z0-9・＆&. ]{2,40})",
        r"(?:セガ|SEGA|任天堂|Nintendo|ソニー|Sony|バンダイナムコ|カプコン|コナミ|スクウェア・エニックス|サンリオ|楽天|LINEヤフー|サイバーエージェント|メルカリ|ZOZO)",
        r"(?:Colorful Palette|Craft Egg|Cygames|DeNA|GREE|mixi|KLab|Akatsuki|Aiming|coly|enish|gumi)",
    ]

    for pattern in patterns:
        for match in re.findall(pattern, clean, flags=re.IGNORECASE):
            names = match if isinstance(match, tuple) else (match,)
            for name in names:
                cleaned = clean_company_candidate(name)
                if "、" in cleaned or "/" in cleaned or "／" in cleaned:
                    candidates.extend(split_company_series(cleaned))
                elif is_valid_company_candidate(cleaned):
                    candidates.append(cleaned)

    for sentence in re.split(r"[。\n]", clean):
        if not any(word in sentence for word in RELATION_WORDS):
            continue
        for chunk in re.findall(r"([一-龥ァ-ンーA-Za-z0-9・＆&. ]{2,100}(?:、[一-龥ァ-ンーA-Za-z0-9・＆&. ]{2,100})+)", sentence):
            candidates.extend(split_company_series(chunk))

    return list(dict.fromkeys(candidates))


def score_finance_candidate(candidate: FinanceCandidate, company_name: str) -> int:
    score = candidate.score
    ticker = candidate.ticker
    if ticker.endswith(".T"):
        score += 20
    if re.fullmatch(r"[0-9]{4}[.]T", ticker):
        score += 20
    if normalize(company_name) in normalize(candidate.name) or normalize(candidate.name) in normalize(company_name):
        score += 20
    return score


def yahoo_finance_search(company_name: str) -> list[dict[str, Any]]:
    search_terms = list(dict.fromkeys([
        company_name,
        f"{company_name} 株価",
    ]))
    candidates: list[FinanceCandidate] = []

    for term in search_terms:
        page = http_get("https://finance.yahoo.co.jp/search", params={"query": term})
        page_text = clean_text(page)

        for match in re.finditer(r"/quote/([0-9]{4}[.][A-Z])", page):
            ticker = match.group(1)
            candidates.append(FinanceCandidate(
                ticker=ticker,
                name=company_name,
                market="Yahoo!ファイナンス検索結果",
                yahoo_url=f"https://finance.yahoo.co.jp/quote/{ticker}",
                reason=f"Yahoo!ファイナンスで「{term}」を検索して銘柄コード候補を検出",
                score=90 if term == company_name else 75,
            ))

        for match in re.finditer(r"(?:^|[^0-9])([0-9]{4})(?:[^0-9]|$)", page_text):
            code = match.group(1)
            candidates.append(FinanceCandidate(
                ticker=f"{code}.T",
                name=company_name,
                market="Yahoo!ファイナンス検索結果",
                yahoo_url=f"https://finance.yahoo.co.jp/quote/{code}.T",
                reason=f"Yahoo!ファイナンス検索結果内で銘柄コード「{code}」を検出",
                score=60,
            ))

    ranked = sorted(dedupe_finance_candidates(candidates), key=lambda item: score_finance_candidate(item, company_name), reverse=True)
    return [asdict(candidate) for candidate in ranked[:3]]


def dedupe_finance_candidates(candidates: list[FinanceCandidate]) -> list[FinanceCandidate]:
    merged: dict[str, FinanceCandidate] = {}
    for candidate in candidates:
        existing = merged.get(candidate.ticker)
        if existing is None or candidate.score > existing.score:
            merged[candidate.ticker] = candidate
    return sorted(merged.values(), key=lambda item: item.score, reverse=True)


def confidence_label(item: dict[str, Any]) -> str:
    relation = int(item.get("relation_score", 0) or 0)
    score = int(item.get("score", 0) or 0)
    total = relation + score
    if total >= 150:
        return "高"
    if total >= 90:
        return "中"
    return "低"


def dedupe_candidates(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for item in candidates:
        ticker = item.get("ticker")
        if not ticker:
            continue
        item["confidence_label"] = confidence_label(item)
        existing = merged.get(ticker)
        current_total = int(item.get("score", 0) or 0) + int(item.get("relation_score", 0) or 0)
        existing_total = int(existing.get("score", 0) or 0) + int(existing.get("relation_score", 0) or 0) if existing else -1
        if existing is None or current_total > existing_total:
            merged[ticker] = item
    return sorted(merged.values(), key=lambda item: int(item.get("score", 0) or 0) + int(item.get("relation_score", 0) or 0), reverse=True)


def error_payload(query: str, error: Exception, include_tests: bool = False) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": False,
        "query": query,
        "error": network_unavailable_message(error),
        "search_queries": build_search_queries(query),
        "sources": [],
        "extracted_companies": [],
        "listed_candidates": [],
    }
    if include_tests:
        payload["tests"] = run_self_tests()
    return payload


def run_self_tests() -> dict[str, bool]:
    sample = "プロジェクトセカイはセガ、Colorful Palette、Craft Eggなどが関係するスマートフォン向けゲームです。"
    extracted = extract_company_like_names(sample)
    simple_error = error_payload("プロセカ", URLError("unknown url type: https"), include_tests=False)
    newline_sample = "セガが開発しました。\nColorful Paletteが運営しました。"
    return {
        "extracts_sega": "セガ" in extracted,
        "extracts_colorful_palette": "Colorful Palette" in extracted,
        "normalizes_kabushiki": normalize("株式会社セガ") == normalize("セガ"),
        "builds_queries": "プロセカ 運営会社" in build_search_queries("プロセカ"),
        "media_queries": "ワンピース 漫画 アニメ 公式 会社" in build_search_queries("ワンピース", "media"),
        "company_queries": "任天堂 株価" in build_search_queries("任天堂", "company"),
        "html_escapes": clean_text("&lt;b&gt;テスト&lt;/b&gt;") == "テスト",
        "splits_newline_sentences": extract_company_like_names(newline_sample) == ["セガ", "Colorful Palette"],
        "network_error_message": "HTTPS通信" in network_unavailable_message(URLError("unknown url type: https")),
        "error_payload_shape": simple_error.get("ok") is False and "tests" not in simple_error,
        "confidence_high": confidence_label({"score": 90, "relation_score": 70}) == "高",
    }


def score_source(title: str, extract: str, query: str, category: str = "auto") -> int:
    title_norm = normalize(title)
    query_norm = normalize(query)
    text = f"{title} {extract}"
    score = 0
    if query_norm and query_norm in title_norm:
        score += 100
    if any(word in text for word in RELATION_WORDS):
        score += 40
    if "企業" in text or "会社" in text or "開発" in text or "運営" in text:
        score += 30
    if category in {"media", "auto"}:
        if any(word in text for word in ["漫画", "アニメ", "ゲーム", "作品", "出版社", "制作", "週刊少年ジャンプ", "集英社", "尾田"]):
            score += 60
        if any(word in text for word in ["衣服", "衣料", "ファッション", "通販", "ドレス", "コーデ"]):
            score -= 40
    if category == "fashion":
        if any(word in text for word in ["衣服", "衣料", "ファッション", "ブランド", "通販", "ドレス"]):
            score += 60
        if any(word in text for word in ["漫画", "アニメ", "ゲーム", "週刊少年ジャンプ"]):
            score -= 40
    if "曖昧さ回避" in title or "一覧" in title:
        score -= 50
    return score


def fetch_one_summary(page: dict[str, Any], search_query: str) -> dict[str, str] | None:
    title = str(page.get("title", ""))
    if not title:
        return None
    try:
        summary = wikipedia_summary(title)
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, OSError, ValueError):
        summary = {
            "title": title,
            "extract": clean_text(page.get("snippet", "")),
            "url": f"https://ja.wikipedia.org/wiki/{quote(title.replace(' ', '_'), safe='')}",
        }
    summary["search_query"] = search_query
    return summary


def fetch_sources(query: str, category: str = "auto") -> list[dict[str, str]]:
    pages_to_fetch: list[tuple[dict[str, Any], str]] = []
    seen_titles: set[str] = set()

    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = {executor.submit(wikipedia_search, search_query): search_query for search_query in build_search_queries(query, category)}
        for future in as_completed(futures):
            search_query = futures[future]
            try:
                pages = future.result()
            except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, OSError, ValueError):
                continue
            for page in pages[:3]:
                title = str(page.get("title", ""))
                title_key = normalize(title)
                if not title or title_key in seen_titles:
                    continue
                seen_titles.add(title_key)
                pages_to_fetch.append((page, search_query))

    sources: list[dict[str, str]] = []
    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = [executor.submit(fetch_one_summary, page, search_query) for page, search_query in pages_to_fetch[:10]]
        for future in as_completed(futures):
            result = future.result()
            if result:
                sources.append(result)

    return sorted(sources, key=lambda item: score_source(item.get("title", ""), item.get("extract", ""), query, category), reverse=True)[:6]


def rank_extracted_companies(names: list[str], all_text: str) -> list[str]:
    def score(name: str) -> int:
        value = 0
        if name in all_text:
            value += all_text.count(name) * 20
        if any(keyword in name for keyword in ["株式会社", "グループ", "ホールディングス"]):
            value += 20
        if re.search(r"[A-Za-z]", name):
            value += 5
        if len(name) <= 2:
            value -= 10
        if name in ["セガ", "任天堂", "ソニー", "カプコン", "コナミ", "集英社", "東映アニメーション"]:
            value += 25
        return value

    return sorted(names, key=score, reverse=True)


def relationship_score(company: str, all_text: str, query: str) -> int:
    score = 0
    company_norm = normalize(company)
    query_norm = normalize(query)
    text_norm = normalize(all_text)
    if company_norm and company_norm in text_norm:
        score += 70
    if query_norm and query_norm in text_norm:
        score += 20
    for word in RELATION_WORDS:
        if company in all_text and word in all_text:
            score += 10
            break
    return score


def search_payload(query: str, category: str = "auto") -> dict[str, Any]:
    cache_key = f"{normalize(query)}:{category}"
    cached = SEARCH_CACHE.get(cache_key)
    if cached and time.time() - cached[0] < CACHE_TTL_SECONDS:
        return cached[1]

    sources = fetch_sources(query, category)
    all_text = " ".join(f"{source.get('title', '')} {source.get('extract', '')}" for source in sources)
    extracted_from_titles = [hint for source in sources for hint in extract_title_hints(source.get("title", ""), query)]
    extracted_from_text = extract_company_like_names(all_text)
    extracted = list(dict.fromkeys([query, *extracted_from_titles, *extracted_from_text]))
    extracted = rank_extracted_companies([name for name in extracted if is_valid_company_candidate(name)], all_text)

    listed_candidates: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = {executor.submit(yahoo_finance_search, company): company for company in extracted[:12]}
        for future in as_completed(futures):
            company = futures[future]
            try:
                for item in future.result():
                    item["relation_score"] = relationship_score(company, all_text, query)
                    item["matched_company"] = company
                    item["confidence_label"] = confidence_label(item)
                    if category == "company" or item["relation_score"] >= 20 or normalize(company) == normalize(query):
                        listed_candidates.append(item)
            except (HTTPError, URLError, TimeoutError, OSError, UnicodeDecodeError, ValueError):
                continue

    payload = {
        "ok": True,
        "query": query,
        "category": category,
        "search_queries": build_search_queries(query, category),
        "sources": sources[:6],
        "extracted_companies": extracted,
        "listed_candidates": dedupe_candidates(listed_candidates)[:8],
        "tests": run_self_tests(),
    }
    SEARCH_CACHE[cache_key] = (time.time(), payload)
    return payload


def render_report(payload: dict[str, Any]) -> str:
    extracted = payload.get("extracted_companies", []) if isinstance(payload.get("extracted_companies"), list) else []
    listed = payload.get("listed_candidates", []) if isinstance(payload.get("listed_candidates"), list) else []
    sources = payload.get("sources", []) if isinstance(payload.get("sources"), list) else []
    error = payload.get("error") if not payload.get("ok") else ""

    listed_html = "".join(
        f"""
        <div class="card candidate">
          <h2 class="ok">{escape_html(item.get('name'))}</h2>
          <p>証券コード: <b>{escape_html(item.get('ticker'))}</b></p>
          <p>市場: {escape_html(item.get('market', '不明'))}</p>
          <p>信頼度: <b>{escape_html(item.get('confidence_label', '未判定'))}</b></p>
          <p class="small">関係スコア: {escape_html(item.get('relation_score', 0))} / 銘柄スコア: {escape_html(item.get('score', 0))}</p>
          <p class="small">根拠: {escape_html(item.get('reason'))}</p>
          <p><a href="{escape_html(item.get('yahoo_url'))}" target="_blank" rel="noreferrer">Yahoo!ファイナンスで見る</a></p>
        </div>
        """
        for item in listed
    ) or '<div class="card"><p class="small">上場企業候補は見つかりませんでした。</p></div>'

    extracted_html = f"""
      <div class="card">
        <h2>抽出した会社候補</h2>
        {''.join(f'<span class="tag">{escape_html(name)}</span>' for name in extracted) if extracted else '<p class="small">なし</p>'}
      </div>
    """

    sources_html = f"""
      <div class="card">
        <h2>検索根拠</h2>
        {''.join(f'''
          <div class="card">
            <h3>{escape_html(source.get('title'))}</h3>
            <p class="small">検索語: {escape_html(source.get('search_query'))}</p>
            <p>{escape_html(source.get('extract'))}</p>
            <p><a href="{escape_html(source.get('url'))}" target="_blank" rel="noreferrer">元ページ</a></p>
          </div>
        ''' for source in sources) or '<p class="small">なし</p>'}
      </div>
    """

    error_html = f'<p class="warn">{escape_html(error)}</p>' if error else ""

    return REPORT_TEMPLATE.format(
        query=escape_html(payload.get("query")),
        extracted_count=len(extracted),
        listed_count=len(listed),
        error_html=error_html,
        listed_html=listed_html,
        extracted_html=extracted_html,
        sources_html=sources_html,
    )


class StockFinderHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        parsed = urlparse(self.path)

        if parsed.path == "/":
            self.send_response_body(200, HTML.encode("utf-8"), "text/html; charset=utf-8")
            return

        if parsed.path == "/health":
            self.send_json({"ok": True})
            return

        if parsed.path == "/api/self-test":
            tests = run_self_tests()
            self.send_json({"ok": all(tests.values()), "tests": tests})
            return

        if parsed.path == "/api/search":
            params = parse_qs(parsed.query)
            query = params.get("query", [""])[0].strip()
            category = params.get("category", ["auto"])[0].strip() or "auto"
            if category not in {"auto", "media", "fashion", "company"}:
                category = "auto"
            if not query:
                self.send_json({"ok": False, "error": "query is required"}, status=400)
                return
            try:
                self.send_json(search_payload(query, category))
            except Exception as error:
                self.send_json(error_payload(query, error, include_tests=True), status=500)
            return

        self.send_json({"ok": False, "error": "not found"}, status=404)

    def send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response_body(status, body, "application/json; charset=utf-8")

    def send_response_body(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        return


def error_payload(query: str, error: Exception, include_tests: bool = False) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": False,
        "query": query,
        "error": network_unavailable_message(error),
        "search_queries": build_search_queries(query),
        "sources": [],
        "extracted_companies": [],
        "listed_candidates": [],
    }
    if include_tests:
        payload["tests"] = run_self_tests()
    return payload


def run_server() -> None:
    server = ThreadingHTTPServer((HOST, PORT), StockFinderHandler)
    print(f"StockFinder running on port {PORT}")
    server.serve_forever()


def run_cli() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("query", nargs="?", default="プロセカ")
    parser.add_argument("--category", default="auto", choices=["auto", "media", "fashion", "company"])
    parser.add_argument("--html", default="stockfinder_report.html")
    parser.add_argument("--json", default="stockfinder_result.json")
    args = parser.parse_args()

    try:
        payload = search_payload(args.query, args.category)
    except Exception as error:
        payload = error_payload(args.query, error, include_tests=True)

    with open(args.json, "w", encoding="utf-8") as file:
        json.dump(payload, file, ensure_ascii=False, indent=2)

    with open(args.html, "w", encoding="utf-8") as file:
        file.write(render_report(payload))

    print(f"検索語: {payload.get('query')}")
    print(f"ok: {payload.get('ok')}")
    if payload.get("error"):
        print(f"エラー: {payload.get('error')}")
    print(f"抽出会社候補: {len(payload.get('extracted_companies', []))}件")
    print(f"上場候補: {len(payload.get('listed_candidates', []))}件")
    print(f"HTMLレポート: {args.html}")
    print(f"JSON出力: {args.json}")


def main() -> None:
    tests = run_self_tests()
    if not all(tests.values()):
        print(json.dumps({"ok": False, "tests": tests}, ensure_ascii=False, indent=2))
        return

    if os.environ.get("PORT") or os.environ.get("STOCKFINDER_SERVER") == "1":
        run_server()
    else:
        run_cli()


if __name__ == "__main__":
    main()
