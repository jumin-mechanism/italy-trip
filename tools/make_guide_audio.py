#!/usr/bin/env python3
"""작품 가이드 해설을 자연스러운 음성(MP3)으로 만들어 guides/audio/<가이드>/ 에 저장합니다.

준비:   pip install edge-tts
실행:   python tools/make_guide_audio.py                 (앱 폴더에서)
옵션:   --voice ko-KR-InJoonNeural   목소리 바꾸기 (기본 ko-KR-SunHiNeural)
        --rate -5%                   말 빠르기 (예: -10% 느리게, +10% 빠르게)
        --list                       쓸 수 있는 한국어 목소리 보기
        --dry-run                    음성을 만들지 않고 읽을 글만 확인
        --guide colosseo             가이드 하나만 (uffizi, colosseo, roma. 쉼표로 여러 개)
        --only venus,primavera       일부 작품만 (그 작품의 '더 듣기'도 함께)
        --force                      바뀌지 않은 작품도 다시 만들기

항목마다 해설 <id>.mp3, '더 듣기'가 있으면 <id>__more.mp3, 가이드마다 출발 전 요약 __brief.mp3 를 만듭니다.
해설 글(guides/*.json)을 고친 뒤 다시 실행하면 바뀐 것만 새로 만듭니다.
음성은 Microsoft Edge의 '소리내어 읽기'와 같은 온라인 음성이라 실행할 때 인터넷이 필요합니다.
"""
import argparse, asyncio, hashlib, json, re, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GUIDES = ROOT / "guides"


def clean(t: str) -> str:
    """화면용 글을 귀로 듣기 좋게 다듬는다 (앱의 ttsClean과 같은 규칙)."""
    t = str(t)
    t = re.sub(r"[A-Z][A-Z ]{11,}", " ", t)                      # 긴 라틴어 대문자 문구
    t = re.sub(r"\s*[(（][^)）]*[)）](?=[가-힣])", "", t)          # 조사 앞에 붙은 괄호 설명
    t = re.sub(r"\s*~\s*", "에서 ", t)
    t = re.sub(r"\s*[·→]\s*", ", ", t)
    t = re.sub(r"\s*[(（]\s*", ", ", t)
    t = re.sub(r"\s*[)）]\s*", ", ", t)
    t = re.sub(r":\s*", ", ", t)
    t = re.sub(r"['\"‘’“”]", "", t)
    t = re.sub(r"(,\s*)+", ", ", t)
    t = re.sub(r",\s*([.?!])", r"\1", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip(", ")


def sentences(t: str):
    return [x.strip() for x in re.findall(r"[^.?!]+[.?!]+|[^.?!]+$", clean(t)) if x.strip()]


def script(w: dict, room_label: str = "전시실") -> str:
    """한 항목을 읽을 글. 줄마다 한 문장. (앱의 ttsParts와 같은 규칙)"""
    lines = [clean(w["title"]) + "."]
    who = ", ".join(x for x in (w.get("artist"), w.get("year")) if x)
    if who:
        lines.append(clean(who) + ".")
    if room_label and w.get("room"):
        room = clean(re.sub(r"^([A-Z])(\d+)$", r"\1 \2", w["room"]))
        lines.append(f"{room_label} {room}.")
    if w.get("way"):
        lines.append("찾아가는 길.")
        lines += sentences(w["way"])
    if w.get("note"):
        lines += sentences(w["note"])
    lines += sentences(w["say"])          # '볼 포인트' 목록은 화면에만 둔다 (해설이 이미 눈길을 이끌어 줌)
    return "\n".join(lines)


MORE, BRIEF = "__more", "__brief"         # 앱(index.html)의 이름과 같아야 한다


def items(g: dict):
    """한 가이드에서 만들 음성 목록: (파일 이름, 읽을 글, --only 로 고를 때 쓰는 항목 id)"""
    out = []
    if g.get("brief"):
        out.append((BRIEF, "\n".join(["출발 전 요약."] + sentences(g["brief"])), BRIEF))
    for w in g["works"]:
        out.append((w["id"], script(w, g.get("roomLabel", "전시실")), w["id"]))
        if w.get("more"):
            out.append((w["id"] + MORE, "\n".join([clean(w["title"]) + ", 뒷이야기."] + sentences(w["more"])), w["id"]))
    return out


async def make(text: str, voice: str, rate: str, out: Path):
    import edge_tts
    last = None
    for attempt in range(3):
        try:
            await edge_tts.Communicate(text, voice, rate=rate).save(str(out))
            if out.exists() and out.stat().st_size > 2000:
                return
            last = RuntimeError("빈 파일이 만들어졌어요")
        except Exception as e:  # 네트워크 오류 등
            last = e
        await asyncio.sleep(2 * (attempt + 1))
    raise last


async def list_voices():
    import edge_tts
    for v in await edge_tts.list_voices():
        if v["Locale"].startswith("ko"):
            print(f'{v["ShortName"]:34} {v["Gender"]}')


async def main():
    ap = argparse.ArgumentParser(description="작품 가이드 음성 만들기")
    ap.add_argument("--voice", default="ko-KR-SunHiNeural")
    ap.add_argument("--rate", default="+0%")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--guide", default="")
    ap.add_argument("--only", default="")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()

    if not a.dry_run:
        try:
            import edge_tts  # noqa: F401
        except ImportError:
            sys.exit("edge-tts가 없어요. 먼저 실행하세요:  pip install edge-tts")
    if a.list:
        await list_voices()
        return
    if not re.fullmatch(r"[+-]\d+%", a.rate):
        sys.exit("--rate 는 +0%, -10%, +15% 같은 모양으로 적어 주세요")

    only = {x.strip() for x in a.only.split(",") if x.strip()}
    files = sorted(p for p in GUIDES.glob("*.json"))
    if not files:
        sys.exit(f"{GUIDES} 에 가이드 파일이 없어요")
    want_guides = {x.strip() for x in a.guide.split(",") if x.strip()}
    seen_guides = []
    for gf in files:
        g = json.loads(gf.read_text(encoding="utf-8"))
        if "works" not in g:
            continue
        gid = g.get("id") or gf.stem
        seen_guides.append(gid)
        if want_guides and gid not in want_guides:
            continue
        outdir = GUIDES / "audio" / gid
        mf = outdir / "index.json"
        old = {}
        if mf.exists():
            try:
                old = json.loads(mf.read_text(encoding="utf-8")).get("files", {})
            except Exception:
                old = {}
        new, made, kept, failed, chars = {}, 0, 0, [], 0
        todo = items(g)
        print(f"\n[{gid}] 항목 {len(g['works'])}개 · 음성 파일 {len(todo)}개 · 목소리 {a.voice} · 빠르기 {a.rate}")
        for wid, text, base in todo:
            chars += len(text)
            h = hashlib.sha1(f"{a.voice}|{a.rate}|{text}".encode("utf-8")).hexdigest()[:10]
            out = outdir / f"{wid}.mp3"
            if a.dry_run:
                if not only or base in only:
                    print(f"\n--- {wid} ({len(text)}자) ---\n{text}")
                continue
            keep = out.exists() and old.get(wid, {}).get("h") == h
            if (only and base not in only) or (keep and not a.force):
                if out.exists() and wid in old:
                    new[wid] = old[wid]
                    kept += 1
                continue
            outdir.mkdir(parents=True, exist_ok=True)
            try:
                await make(text, a.voice, a.rate, out)
                new[wid] = {"h": h, "bytes": out.stat().st_size}
                made += 1
                print(f"  만듦  {wid}.mp3  {out.stat().st_size // 1024} KB")
            except Exception as e:
                failed.append(wid)
                if out.exists() and wid in old:
                    new[wid] = old[wid]
                print(f"  실패  {wid}: {e}")
        if a.dry_run:
            print(f"\n[{gid}] 모두 {chars}자")
            continue
        if not new:
            print(f"[{gid}] 만든 음성이 없어요. 인터넷 연결을 확인하고 다시 실행해 주세요.")
            continue
        if outdir.exists():
            for p in outdir.glob("*.mp3"):          # 가이드에서 빠진 작품의 음성은 지움
                if p.stem not in new:
                    p.unlink()
            mf.write_text(json.dumps({"voice": a.voice, "rate": a.rate, "made": time.strftime("%Y-%m-%d"),
                                      "files": new}, ensure_ascii=False, indent=1), encoding="utf-8")
        total = sum(v["bytes"] for v in new.values())
        print(f"[{gid}] 새로 만듦 {made} · 그대로 {kept} · 실패 {len(failed)} · 전체 {len(new)}개 {total / 1e6:.1f} MB")
        if failed:
            print("  실패한 작품은 인터넷을 확인하고 다시 실행하면 그것만 다시 만듭니다:", ", ".join(failed))
        else:
            print(f"  → guides/audio/{gid} 폴더를 깃허브에 올리면 앱에서 '녹음 음성'을 쓸 수 있어요.")

    missing = want_guides - set(seen_guides)
    if missing:
        print(f"\n없는 가이드 이름: {', '.join(sorted(missing))}  (쓸 수 있는 이름: {', '.join(seen_guides)})")


if __name__ == "__main__":
    asyncio.run(main())
