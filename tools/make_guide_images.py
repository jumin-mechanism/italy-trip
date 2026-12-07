#!/usr/bin/env python3
"""가이드 항목마다 사진을 위키미디어 공용(Wikimedia Commons)에서 받아 guides/img/<가이드>/ 에 저장합니다.

준비:   없음 (파이썬만 있으면 됩니다)
실행:   python tools/make_guide_images.py                 (앱 폴더에서)
옵션:   --guide colosseo        가이드 하나만 (uffizi 또는 colosseo, 쉼표로 여러 개)
        --only venus,doni       일부 항목만
        --width 960             사진 가로 크기(픽셀). 기본 960 (위키미디어 표준 크기: 500, 960, 1280)
        --contact 메일주소      위키미디어에 알릴 연락처. 적으면 요청이 막힐 가능성이 줄어요
        --force                 이미 받은 사진도 다시 받기
        --dry-run               받지 않고 어떤 사진을 고르는지만 확인

사진 고르는 순서 (guides/*.json 의 항목마다):
  1. "img":  위키미디어 공용 파일 이름을 직접 지정 (예: "File:Sandro Botticelli - La nascita di Venere.jpg")
  2. "wiki": 영어 위키백과 문서 제목 → 그 문서의 대표 사진
  3. 문서를 못 찾으면 같은 말로 위키백과를 검색해 첫 문서의 대표 사진
  4. "cq":   위키미디어 공용에서 이 말로 사진을 검색해 첫 결과
자유 이용 허락(퍼블릭 도메인, CC BY, CC BY-SA 등)이 확인된 사진만 받고,
작가와 라이선스를 index.json 에 적어 앱에서 사진 아래에 표시합니다.

끝나면 guides/img/<가이드>/report.txt 에 항목별로 고른 사진이 정리됩니다.
3, 4번(검색)으로 고른 사진은 엉뚱할 수 있으니 report.txt 에서 '검색' 표시가 있는 줄을 확인하세요.
잘못된 사진은 해당 항목에 "img" 를 직접 적고 다시 실행하면 그 항목만 바뀝니다.
"""
import argparse, hashlib, html, json, re, sys, time
import urllib.error, urllib.parse, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GUIDES = ROOT / "guides"
WP = "https://en.wikipedia.org/w/api.php"
CM = "https://commons.wikimedia.org/w/api.php"
UA = "italy-trip-guide/1.1 (personal offline trip guide; one-off image fetch) python-urllib"
GAP = 1.2  # 요청 사이 간격(초). 위키미디어 서버에 부담을 주지 않기 위한 값
OK_MIME = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
BAD_LICENSE = ("fair use", "non-free", "nonfree", "copyrighted")


_last = [0.0]


def http(url: str, binary=False, tries=6):
    """요청 사이를 1초 이상 띄우고, 서버가 너무 잦다고(429) 하면 기다렸다가 다시 시도한다."""
    wait = 8.0
    last = None
    for i in range(tries):
        gap = GAP - (time.time() - _last[0])
        if gap > 0:
            time.sleep(gap)
        _last[0] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
            return data if binary else json.loads(data.decode("utf-8"))
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (429, 500, 502, 503, 504) and i < tries - 1:
                ra = e.headers.get("Retry-After") if e.headers else None
                pause = min(float(ra), 120.0) if ra and ra.isdigit() else wait
                print(f"    서버가 잠시 기다리라고 해요 ({e.code}). {int(pause)}초 뒤 다시 시도…")
                time.sleep(pause)
                wait = min(wait * 2, 90.0)
                continue
            raise
        except Exception as e:  # 네트워크 끊김 등
            last = e
            time.sleep(3 * (i + 1))
    raise last


def api(base: str, **params):
    params.update(format="json", formatversion="2")
    data = http(base + "?" + urllib.parse.urlencode(params))
    if isinstance(data, dict) and data.get("error"):
        raise RuntimeError(f"위키미디어 응답 오류: {data['error'].get('code')} {data['error'].get('info', '')[:80]}")
    return data


def chunks(items, n=40):
    items = list(items)
    for i in range(0, len(items), n):
        yield items[i:i + n]


def page_images(titles):
    """영어 위키백과 문서 제목 여러 개 → {요청한 제목: ('File:...', 실제 문서 제목)} (한 번에 40개씩 묻는다)"""
    out = {}
    for part in chunks(dict.fromkeys(titles)):
        q = api(WP, action="query", redirects="1", prop="pageimages", piprop="name", pilimit="50", titles="|".join(part)).get("query", {})
        norm = {x["from"]: x["to"] for x in q.get("normalized", [])}
        redir = {x["from"]: x["to"] for x in q.get("redirects", [])}
        pages = {pg["title"]: pg for pg in q.get("pages", [])}
        for t in part:
            final = norm.get(t, t)
            final = redir.get(final, final)
            pg = pages.get(final)
            if pg and not pg.get("missing") and pg.get("pageimage"):
                out[t] = ("File:" + pg["pageimage"], pg["title"])
    return out


def search_page(text: str):
    q = api(WP, action="query", list="search", srsearch=text, srlimit="1", srnamespace="0")
    hits = q.get("query", {}).get("search", [])
    return hits[0]["title"] if hits else None


def clean(text: str, limit=70) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = re.sub(r"\s+", " ", html.unescape(text)).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def describe(pg: dict, width: int):
    """imageinfo 가 붙은 page → 내려받을 정보. 자유 라이선스가 아니거나 형식이 맞지 않으면 (None, 이유)"""
    ii = (pg.get("imageinfo") or [None])[0]
    if not ii:
        return None, "사진 정보 없음"
    meta = ii.get("extmetadata") or {}
    lic = clean((meta.get("LicenseShortName") or {}).get("value", ""), 40)
    if not lic:
        return None, "라이선스 정보 없음"
    if any(b in lic.lower() for b in BAD_LICENSE) or (meta.get("NonFree") or {}).get("value") == "true":
        return None, f"자유 이용 사진이 아님 ({lic})"
    url = ii.get("thumburl") or ii.get("url")
    mime = ii.get("thumbmime") or ii.get("mime") or ""
    ext = OK_MIME.get(mime) or OK_MIME.get({".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}.get(Path(urllib.parse.urlparse(url).path).suffix.lower(), ""))
    if not ext:
        return None, f"지원하지 않는 형식 ({mime})"
    return {
        "title": pg["title"], "url": url, "ext": ext,
        "w": ii.get("thumbwidth") or ii.get("width"), "hgt": ii.get("thumbheight") or ii.get("height"),
        "by": clean((meta.get("Artist") or {}).get("value", "")), "lic": lic,
        "src": ii.get("descriptionurl") or "https://commons.wikimedia.org/wiki/" + urllib.parse.quote(pg["title"].replace(" ", "_")),
    }, ""


def file_infos(file_titles, width: int):
    """파일 이름 여러 개 → {파일 이름: (정보 또는 None, 이유)}. 공용에서 먼저 찾고, 없으면 영어 위키백과에서 찾는다."""
    out = {t: (None, "파일을 찾지 못함") for t in dict.fromkeys(file_titles)}
    todo = list(out)
    for base in (CM, WP):
        left = []
        for part in chunks(todo):
            q = api(base, action="query", titles="|".join(part), prop="imageinfo", iiprop="url|size|mime|extmetadata",
                    iiurlwidth=str(width), iiextmetadatafilter="LicenseShortName|Artist|NonFree").get("query", {})
            norm = {x["from"]: x["to"] for x in q.get("normalized", [])}
            pages = {pg["title"]: pg for pg in q.get("pages", [])}
            for t in part:
                pg = pages.get(norm.get(t, t))
                if pg and pg.get("imageinfo"):
                    info, why = describe(pg, width)
                    out[t] = (info, why)
                    if not info and base is CM and "자유 이용" not in why:
                        left.append(t)
                else:
                    left.append(t)
        todo = left
        if not todo:
            break
    return out


def commons_search(text: str, width: int):
    q = api(CM, action="query", generator="search", gsrsearch=text + " filetype:bitmap", gsrnamespace="6", gsrlimit="8",
            prop="imageinfo", iiprop="url|size|mime|extmetadata", iiurlwidth=str(width), iiextmetadatafilter="LicenseShortName|Artist|NonFree")
    pages = sorted(q.get("query", {}).get("pages", []), key=lambda p: p.get("index", 99))
    last = "검색 결과 없음"
    for pg in pages:
        ii = (pg.get("imageinfo") or [{}])[0]
        if (ii.get("width") or 0) < 600:
            continue
        info, why = describe(pg, width)
        if info:
            return info, ""
        last = why
    return None, last


def resolve(works, width: int):
    """항목 여러 개의 사진을 한꺼번에 고른다 → {id: (정보 또는 None, 고른 방법, 메모)}"""
    res, notes = {}, {w["id"]: [] for w in works}
    want = {}  # id -> (파일 이름, 고른 방법, 메모)
    fname = lambda v: v if v.lower().startswith("file:") else "File:" + v
    # 1) 직접 지정
    pinned = {w["id"]: fname(w["img"]) for w in works if w.get("img")}
    pin_infos = file_infos(pinned.values(), width) if pinned else {}
    for wid, ft in pinned.items():
        info, why = pin_infos[ft]
        if info:
            res[wid] = (info, "지정", "")
        else:
            notes[wid].append(f"지정한 파일: {why}")
    # 2) 위키백과 문서 → 3) 검색
    rest = [w for w in works if w["id"] not in res and w.get("wiki")]
    hits = page_images([w["wiki"] for w in rest]) if rest else {}
    for w in rest:
        if w["wiki"] in hits:
            want[w["id"]] = (hits[w["wiki"]][0], "문서", f"위키백과 '{hits[w['wiki']][1]}'")
    for w in rest:
        if w["id"] in want:
            continue
        found = search_page(w["wiki"])
        hit = page_images([found]).get(found) if found else None
        if hit:
            want[w["id"]] = (hit[0], "검색(문서)", f"위키백과 '{hit[1]}'")
        else:
            notes[w["id"]].append(f"위키백과에서 '{w['wiki']}' 문서나 대표 사진을 찾지 못함")
    infos = file_infos([v[0] for v in want.values()], width) if want else {}
    for wid, (ft, how, memo) in want.items():
        info, why = infos[ft]
        if info:
            res[wid] = (info, how, memo)
        else:
            notes[wid].append(f"{memo} 대표 사진: {why}")
    # 4) 공용 검색
    for w in works:
        if w["id"] in res or not w.get("cq"):
            continue
        info, why = commons_search(w["cq"], width)
        if info:
            res[w["id"]] = (info, "검색(사진)", f"공용 검색 '{w['cq']}'")
        else:
            notes[w["id"]].append(f"공용 검색 '{w['cq']}': {why}")
    for w in works:
        if w["id"] not in res:
            res[w["id"]] = (None, "", "; ".join(notes[w["id"]]) or "wiki, cq, img 가 없음")
    return res


def main():
    ap = argparse.ArgumentParser(description="가이드 사진 받기")
    ap.add_argument("--guide", default="")
    ap.add_argument("--only", default="")
    ap.add_argument("--width", type=int, default=960)
    ap.add_argument("--contact", default="", help="위키미디어에 알릴 연락처(이메일이나 웹 주소). 적으면 차단될 가능성이 줄어요")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if not 300 <= a.width <= 2000:
        sys.exit("--width 는 300~2000 사이로 적어 주세요")
    if a.contact:
        globals()["UA"] = f"italy-trip-guide/1.1 ({a.contact}; personal offline trip guide) python-urllib"
    want = {x.strip() for x in a.guide.split(",") if x.strip()}
    only = {x.strip() for x in a.only.split(",") if x.strip()}
    seen = []
    for gf in sorted(GUIDES.glob("*.json")):
        g = json.loads(gf.read_text(encoding="utf-8"))
        if "works" not in g:
            continue
        gid = g.get("id") or gf.stem
        seen.append(gid)
        if want and gid not in want:
            continue
        outdir = GUIDES / "img" / gid
        mf = outdir / "index.json"
        old = {}
        if mf.exists():
            try:
                old = json.loads(mf.read_text(encoding="utf-8")).get("files", {})
            except Exception:
                old = {}
        new, report, made, kept, none = {}, [], 0, 0, []
        print(f"\n[{gid}] 항목 {len(g['works'])}개 · 가로 {a.width}px")
        todo = []
        for w in g["works"]:
            wid = w["id"]
            if only and wid not in only:
                if wid in old and (outdir / old[wid]["f"]).exists():
                    new[wid] = old[wid]
                continue
            if not (w.get("img") or w.get("wiki") or w.get("cq")):
                report.append(f"{wid:16} 없음      {w['title']} (사진을 지정하지 않은 항목)")
                continue
            todo.append(w)
        print(f"  사진 고르는 중… ({len(todo)}개, 1~2분 걸려요)")
        try:
            picked = resolve(todo, a.width)
        except Exception as e:
            print(f"[{gid}] 위키미디어에 물어보는 중 오류가 났어요: {e}\n  몇 분 뒤 다시 실행해 주세요. 이미 받은 사진은 그대로 있어요.")
            continue
        for w in todo:
            wid = w["id"]
            info, how, memo = picked[wid]
            if not info:
                none.append(wid)
                if wid in old and (outdir / old[wid]["f"]).exists():
                    new[wid] = old[wid]
                report.append(f"{wid:16} 못 찾음   {w['title']}  ← {memo}")
                print(f"  못 찾음  {wid}: {memo}")
                continue
            h = hashlib.sha1(f"{info['title']}|{a.width}".encode("utf-8")).hexdigest()[:10]
            fname = wid + info["ext"]
            entry = {"f": fname, "h": h, "w": info["w"], "hgt": info["hgt"], "by": info["by"], "lic": info["lic"],
                     "src": info["src"], "title": info["title"], "how": how}
            flag = "  ★확인" if how.startswith("검색") else ""
            report.append(f"{wid:16} {how:9} {w['title']}  →  {info['title']}  [{info['lic']}] {memo}{flag}")
            if a.dry_run:
                print(f"  {how:9} {wid}: {info['title']} [{info['lic']}]{flag}")
                continue
            prev = old.get(wid, {})
            if not a.force and prev.get("title") == info["title"] and (outdir / prev.get("f", "?")).exists():
                new[wid] = dict(entry, f=prev["f"], h=prev["h"], w=prev.get("w"), hgt=prev.get("hgt"))   # 같은 사진이면 다시 받지 않음
                kept += 1
                continue
            outdir.mkdir(parents=True, exist_ok=True)
            try:
                data = http(info["url"], binary=True)
                if len(data) < 2000:
                    raise RuntimeError("받은 파일이 너무 작아요")
                (outdir / fname).write_bytes(data)
                new[wid] = entry
                made += 1
                print(f"  받음  {fname}  {len(data) // 1024} KB  ({how}){flag}")
            except Exception as e:
                none.append(wid)
                if wid in old and (outdir / old[wid]["f"]).exists():
                    new[wid] = old[wid]
                report.append(f"{wid:16} 실패      내려받기 오류: {e}")
                print(f"  실패  {wid}: {e}")
        if a.dry_run:
            print("\n".join(["", f"[{gid}] 고른 결과"] + report))
            continue
        if not new:
            print(f"[{gid}] 받은 사진이 없어요. 인터넷 연결을 확인하고 다시 실행해 주세요.")
            continue
        for p in outdir.glob("*"):  # 가이드에서 빠졌거나 형식이 바뀐 사진은 지움
            if p.suffix.lower() in (".jpg", ".png", ".webp") and p.name not in {v["f"] for v in new.values()}:
                p.unlink()
        mf.write_text(json.dumps({"made": time.strftime("%Y-%m-%d"), "width": a.width, "source": "Wikimedia Commons",
                                  "files": new}, ensure_ascii=False, indent=1), encoding="utf-8")
        (outdir / "report.txt").write_text("\n".join(report) + "\n", encoding="utf-8")
        total = sum((outdir / v["f"]).stat().st_size for v in new.values() if (outdir / v["f"]).exists())
        print(f"[{gid}] 새로 받음 {made} · 그대로 {kept} · 못 찾음 {len(none)} · 전체 {len(new)}장 {total / 1e6:.1f} MB")
        print(f"  → guides/img/{gid}/report.txt 에서 '★확인' 표시가 있는 사진을 한 번 봐 주세요.")
    missing = want - set(seen)
    if missing:
        print(f"\n없는 가이드 이름: {', '.join(sorted(missing))}  (쓸 수 있는 이름: {', '.join(seen)})")


if __name__ == "__main__":
    main()
