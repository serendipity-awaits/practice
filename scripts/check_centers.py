#!/usr/bin/env python3
"""주민센터 명단(행정안전부_읍면동 하부행정기관 현황) 새 버전 확인.

공공데이터포털(data.go.kr 15059715)의 파일데이터 오픈API(api.odcloud.kr)를 써서
1) 새 버전이 올라왔는지 확인하고 (API 문서만 보면 되므로 승인키가 필요 없음)
2) 새 버전이 있으면, 지난번에 반영한 버전과 비교해 바뀐 곳(새로 생김·없어짐·주소 변경)을 뽑아
   data/centers.json 에 지금 들어 있는 값과 함께 보고서(Markdown)로 만든다.

data/centers.json 은 이 원본에 직접 고친 주소가 섞여 있으므로 자동으로 덮어쓰지 않는다.
보고서를 보고 사람이 바뀐 곳만 골라 반영한 뒤, data/centers-source.json 의 버전을 올린다.

사용법:
  DATA_GO_KR_KEY=승인키 python3 scripts/check_centers.py [--force] [--report 보고서.md]
    --force : 새 버전이 없어도, 반영한 버전과 그 직전 버전을 비교한 보고서를 만든다 (키 시험용)
  끝나면 GitHub Actions 출력으로 new_version=true/false, latest=YYYYMMDD 를 남긴다.
"""
import argparse, json, os, re, sys, time, urllib.parse, urllib.request, urllib.error
from pathlib import Path

NAMESPACE = "15059715/v1"
DOCS_URL = f"https://infuser.odcloud.kr/oas/docs?namespace={NAMESPACE}"
API_BASE = "https://api.odcloud.kr/api"
ROOT = Path(__file__).resolve().parent.parent
SOURCE_FILE = ROOT / "data" / "centers-source.json"
CENTERS_FILE = ROOT / "data" / "centers.json"

# 시·도 전체 이름 → centers.json 키에 쓰는 짧은 이름
SIDO_SHORT = {
    "서울특별시": "서울", "부산광역시": "부산", "대구광역시": "대구", "인천광역시": "인천", "광주광역시": "광주",
    "대전광역시": "대전", "울산광역시": "울산", "세종특별자치시": "세종", "경기도": "경기",
    "강원도": "강원", "강원특별자치도": "강원", "충청북도": "충북", "충청남도": "충남",
    "전라북도": "전북", "전북특별자치도": "전북", "전라남도": "전남", "경상북도": "경북", "경상남도": "경남",
    "제주특별자치도": "제주",
}


def http_get(url, headers=None, tries=4):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "centers-update-check", **(headers or {})})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:300]
            if e.code in (401, 403):
                sys.exit(f"[오류] 승인키가 거절됐어요 (HTTP {e.code}: {body}).\n"
                         "  - GitHub 비밀값 DATA_GO_KR_KEY 에 data.go.kr 마이페이지의 '일반 인증키'를 넣었는지,\n"
                         "  - 이 데이터(15059715)의 활용신청이 승인됐는지 확인하세요. 승인 직후에는 1~2시간 뒤에 동작하기도 해요.")
            if i == tries - 1 or e.code < 500:
                sys.exit(f"[오류] {url.split('?')[0]} 요청 실패: HTTP {e.code} {body}")
        except (urllib.error.URLError, TimeoutError) as e:
            if i == tries - 1:
                sys.exit(f"[오류] {url.split('?')[0]} 접속 실패: {e}")
        time.sleep(2 ** (i + 1))


def version_date(summary):
    """'…현황_20251231' 또는 '…현황_12/31/2020' → '20251231'"""
    m = re.search(r"_(\d{8})\s*$", summary)
    if m:
        return m.group(1)
    m = re.search(r"_(\d{1,2})/(\d{1,2})/(\d{4})\s*$", summary)
    if m:
        return f"{m.group(3)}{int(m.group(1)):02d}{int(m.group(2)):02d}"
    return None


def list_versions():
    docs = http_get(DOCS_URL)
    out = []
    for path, spec in docs.get("paths", {}).items():
        summary = spec.get("get", {}).get("summary", "")
        date = version_date(summary)
        if date:
            out.append({"date": date, "path": path, "title": summary})
    if not out:
        sys.exit("[오류] API 문서에서 버전 목록을 찾지 못했어요. 공공데이터포털 화면이 바뀌었는지 확인하세요.")
    return sorted(out, key=lambda v: v["date"])


def service_key():
    key = os.environ.get("DATA_GO_KR_KEY", "").strip()
    if not key:
        sys.exit("[오류] 승인키가 없어요. GitHub 저장소 Settings → Secrets and variables → Actions 에 "
                 "DATA_GO_KR_KEY 를 등록하세요.")
    # 포털은 Encoding 키(%가 들어 있음)와 Decoding 키를 둘 다 보여 줌. 어느 쪽을 넣어도 되게 처리.
    return key if "%" in key else urllib.parse.quote(key, safe="")


def fetch_rows(version, key):
    rows, page, per = [], 1, 1000
    while True:
        url = f"{API_BASE}{version['path']}?page={page}&perPage={per}&returnType=JSON&serviceKey={key}"
        data = http_get(url)
        rows += data.get("data", [])
        if len(rows) >= int(data.get("totalCount", 0)) or not data.get("data"):
            break
        page += 1
    return rows


def clean(s):
    return re.sub(r"\s+", " ", str(s or "")).strip()


def row_key(r):
    return (clean(r.get("시도")), clean(r.get("시군구")), clean(r.get("읍면동")))


def index_rows(rows):
    out = {}
    for r in rows:
        z = str(r.get("우편번호") or "").strip()
        out[row_key(r)] = {"주소": clean(r.get("주소")), "우편번호": z.zfill(5) if z.isdigit() else z}   # 숫자로 와서 앞의 0이 빠짐
    return out


def dong_norm(s):
    """'남가좌제1동' / '남가좌1동' / '상계3·4동' / '상계34동' 을 같게 보기 위한 비교용 이름"""
    s = re.sub(r"[\s·.,ㆍ\-]", "", s)
    return re.sub(r"제(?=\d)", "", s)


def site_value(centers, sido, sgg, dong):
    """centers.json 에서 같은 시·도/시·군·구에 있는 같은 이름의 행정동을 찾아 '키 → 주소' 로 돌려줌 (참고용)"""
    short = SIDO_SHORT.get(sido, sido[:2])
    want = dong_norm(dong)
    sgg_n = sgg.replace(" ", "")
    for k, (name, addr) in centers.items():
        s, g, d = k.split("|")
        if s == short and g.replace(" ", "") == sgg_n and dong_norm(d) == want:
            return f"`{k}` → {addr}"
    return "사이트 명단에 없음"


def md_escape(s):
    return str(s).replace("|", "\\|")


def build_report(old_v, new_v, old_rows, new_rows, centers):
    old, new = index_rows(old_rows), index_rows(new_rows)
    added = sorted(set(new) - set(old))
    removed = sorted(set(old) - set(new))
    changed = sorted(k for k in set(old) & set(new) if old[k]["주소"] != new[k]["주소"])
    zip_only = sorted(k for k in set(old) & set(new) if old[k]["주소"] == new[k]["주소"] and old[k]["우편번호"] != new[k]["우편번호"])

    # 같은 시·군·구에서 하나는 없어지고 하나는 새로 생겼는데 주소가 같으면 '이름만 바뀜'으로 묶기
    renamed = []
    for rk in list(removed):
        for ak in list(added):
            if rk[:2] == ak[:2] and old[rk]["주소"] and old[rk]["주소"] == new[ak]["주소"]:
                renamed.append((rk, ak)); removed.remove(rk); added.remove(ak); break

    L = [f"## 주민센터 명단 새 버전: {new_v['date']}",
         "",
         f"- 비교: **{old_v['title']}** → **{new_v['title']}**",
         f"- 전체: {len(old_rows):,}곳 → {len(new_rows):,}곳",
         f"- 새로 생김 {len(added)} · 없어짐 {len(removed)} · 이름 바뀜 {len(renamed)} · 주소 바뀜 {len(changed)} · 우편번호만 바뀜 {len(zip_only)}",
         "",
         "> `data/centers.json` 에는 원본에 직접 고친 주소가 섞여 있어서 자동으로 덮어쓰지 않아요.",
         "> 아래 '지금 사이트 값'을 보고 필요한 곳만 고친 뒤, `data/centers-source.json` 의 버전을 "
         f"`{new_v['date']}` 로 바꿔 주세요. 사이트 안내 문구의 '주민센터 주소 기준일'도 함께 바꿔야 해요.",
         ""]

    def table(title, head, rows):
        L.append(f"### {title} ({len(rows)})")
        if not rows:
            L.extend(["없음", ""]); return
        L.append("| " + " | ".join(head) + " |")
        L.append("|" + "---|" * len(head))
        for r in rows:
            L.append("| " + " | ".join(md_escape(c) for c in r) + " |")
        L.append("")

    table("주소 바뀜", ["시·도 시·군·구", "읍면동", "예전 주소", "새 주소", "지금 사이트 값"],
          [(f"{k[0]} {k[1]}", k[2], old[k]["주소"], new[k]["주소"], site_value(centers, *k)) for k in changed])
    table("새로 생김", ["시·도 시·군·구", "읍면동", "주소", "지금 사이트 값"],
          [(f"{k[0]} {k[1]}", k[2], new[k]["주소"], site_value(centers, *k)) for k in added])
    table("없어짐", ["시·도 시·군·구", "읍면동", "예전 주소", "지금 사이트 값"],
          [(f"{k[0]} {k[1]}", k[2], old[k]["주소"], site_value(centers, *k)) for k in removed])
    table("이름 바뀜 (주소는 같음)", ["시·도 시·군·구", "예전 이름", "새 이름", "주소", "지금 사이트 값"],
          [(f"{a[0]} {a[1]}", r[2], a[2], new[a]["주소"], site_value(centers, *r)) for r, a in renamed])
    table("우편번호만 바뀜", ["시·도 시·군·구", "읍면동", "예전", "새"],
          [(f"{k[0]} {k[1]}", k[2], old[k]["우편번호"], new[k]["우편번호"]) for k in zip_only])
    return "\n".join(L)


def gh_output(**kv):
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            for k, v in kv.items():
                f.write(f"{k}={v}\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="새 버전이 없어도 반영한 버전과 직전 버전을 비교")
    ap.add_argument("--report", default="centers-report.md")
    a = ap.parse_args()

    applied = json.loads(SOURCE_FILE.read_text(encoding="utf-8"))["version"]
    versions = list_versions()
    latest = versions[-1]
    print(f"반영한 버전: {applied} / 포털 최신 버전: {latest['date']} ({latest['title']})")

    is_new = latest["date"] > applied
    gh_output(new_version=str(is_new).lower(), latest=latest["date"])
    if not is_new and not a.force:
        print("새 버전이 없어요.")
        return

    by_date = {v["date"]: v for v in versions}
    if is_new:
        old_v, new_v = by_date.get(applied), latest
        if not old_v:
            sys.exit(f"[오류] 반영한 버전 {applied} 를 API에서 찾지 못했어요. data/centers-source.json 을 확인하세요.")
    else:   # --force: 반영한 버전과 그 직전 버전 비교 (키·보고서 시험용)
        older = [v for v in versions if v["date"] < applied]
        if not older:
            sys.exit("[오류] 비교할 직전 버전이 없어요.")
        old_v, new_v = older[-1], by_date[applied]

    key = service_key()
    old_rows, new_rows = fetch_rows(old_v, key), fetch_rows(new_v, key)
    centers = json.loads(CENTERS_FILE.read_text(encoding="utf-8"))
    report = build_report(old_v, new_v, old_rows, new_rows, centers)
    if not is_new:
        report = report.replace("## 주민센터 명단 새 버전:", "## [시험 실행] 지금 반영된 버전 비교:", 1)
    Path(a.report).write_text(report + "\n", encoding="utf-8")
    print(f"보고서: {a.report} ({len(report):,}자)")


if __name__ == "__main__":
    main()
