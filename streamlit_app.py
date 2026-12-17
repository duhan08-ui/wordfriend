# 단어친구 웹 (WordFriend Web)
# - 학습/퀴즈: 아이용. 저장소 안의 words.csv + audio/*.mp3 를 그대로 사용
# - 관리: 보호자용. 단어 목록 저장 시 새 단어의 원어민 MP3(edge-tts)를 자동 생성해
#   words.csv 와 함께 GitHub 에 한 번의 커밋으로 반영 → 웹/안드로이드 앱 모두에 적용됨

import asyncio
import base64
import csv
import hashlib
import html
import hmac
import io
import os
import random
import re
import struct
import tempfile
import time
import zipfile

import requests
import streamlit as st

import importlib

import gemini_helper

# 웹 서버는 앱 파일이 바뀌면 다시 읽지만, 따로 불러온 도우미 파일은 예전 것을 계속 쓴다 → 매번 새로 읽기
gemini_helper = importlib.reload(gemini_helper)

st.set_page_config(page_title="단어친구", page_icon="🦓", layout="centered")

PRAISES = ["Good job!", "Excellent!", "Great!", "Perfect!", "Wonderful!"]

SUPA_URL = "https://mztadmbkbrsvqmsqojcp.supabase.co"
SUPA_KEY = "sb_publishable_Za91TlCA4yg1crtS2-VHHg_r6BOi0an"

VOICES = [
    "en-US-JennyNeural",   # 여성, 또렷하고 자연스러움 (기본)
    "en-US-AnaNeural",     # 어린이 목소리
    "en-US-GuyNeural",     # 남성
    "en-GB-SoniaNeural",   # 영국식
]


# ---------- 공통 ----------

def slug(en: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", en.lower()).strip("_")


def load_words():
    words = []
    if not os.path.exists("words.csv"):
        return words
    with open("words.csv", encoding="utf-8") as f:
        for row in csv.reader(f):
            if not row or row[0].strip() in ("", "en"):
                continue
            row = [c.strip() for c in row] + ["", "", ""]
            words.append({"en": row[0], "ko": row[1], "emoji": row[2], "group": row[3]})
    return words


def audio_path(en: str):
    p = os.path.join("audio", slug(en) + ".mp3")
    return p if os.path.exists(p) else None


def play(en: str, autoplay=False):
    p = audio_path(en)
    if p:
        st.audio(p, autoplay=autoplay)
    else:
        st.caption("🔇 아직 발음 파일이 없어요 (관리 페이지에서 저장하면 생성됩니다)")


def big_card(word):
    st.markdown(
        f"""
        <div style="background:#fff;border-radius:28px;padding:36px 16px;text-align:center;
                    box-shadow:0 4px 14px rgba(0,0,0,.08);margin-bottom:12px;">
          <div style="font-size:64px;line-height:1.1;">{word['emoji']}</div>
          <div style="font-size:52px;font-weight:800;color:#3E3A39;">{word['en']}</div>
          <div style="font-size:26px;color:#8A8580;margin-top:6px;">{word['ko']}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _just_done(key: str, sec: float = 2.0) -> bool:
    """제미나이로 만드는 단추를 연달아 누르면 앞 작업이 끝나자마자 두 번째가 또 돈다 (스트림릿은 누름을 쌓아 둠).
    끝난 지 sec 초 안에 들어온 같은 단추 누름은 무시한다."""
    import time as _t
    return _t.time() - st.session_state.get(f"_done_{key}", 0) < sec


def _mark_done(key: str):
    import time as _t
    st.session_state[f"_done_{key}"] = _t.time()


def _quiz_cheer(score: int, total: int) -> str:
    """점수에 맞는 결과 문구 (0점에도 '참 잘했어요'가 나오던 것 고침)"""
    if total and score == total:
        return "완벽해요! 🏆"
    r = score / total if total else 0
    if r >= 0.8:
        return "거의 다 맞았어요! 🌟"
    if r >= 0.5:
        return "잘했어요! 조금만 더 해 봐요 💪"
    if score > 0:
        return "괜찮아요, 틀린 단어를 한 번 더 보고 다시 해 봐요 🙂"
    return "처음엔 어려울 수 있어요. 틀린 단어를 보고 다시 도전! 🙂"


# ---------- 학습 ----------

def page_learn(words):
    st.subheader("📖 단어 배우기")
    seen = []
    for w in words:
        if w["group"] and w["group"] not in seen:
            seen.append(w["group"])
    groups = ["🌈 전체"] + seen
    g = st.selectbox("범위", groups)
    cur = [w for w in words if g == "🌈 전체" or w["group"] == g]
    if not cur:
        st.info("단어가 없어요.")
        return

    key = f"learn_idx_{g}"
    idx = st.session_state.get(key, 0) % len(cur)
    w = cur[idx]

    st.caption(f"{idx + 1} / {len(cur)}")
    big_card(w)
    play(w["en"], autoplay=True)
    _ex = _load_examples().get(w["en"].lower())
    if _ex:   # 앱 배우기 카드와 같은 예문 (관리 웹에서 제미나이로 만든 것)
        st.markdown(
            f"<div style='background:#EAF7FD;border:2px solid #4FC3F7;border-radius:18px;padding:10px 14px;margin:4px 0 6px;'>"
            f"<div style='font-size:19px;font-weight:700;color:#3E3A39'>{html.escape(_ex['en'])}</div>"
            f"<div style='font-size:15px;color:#8A8580'>{html.escape(_ex['ko'])}</div></div>",
            unsafe_allow_html=True)
        if audio_path(_ex["en"]):
            st.caption("🔊 예문 듣기")
            play(_ex["en"])

    c1, c2 = st.columns(2)
    if c1.button("◀ 이전", use_container_width=True):
        st.session_state[key] = (idx - 1) % len(cur)
        st.rerun()
    if c2.button("다음 ▶", use_container_width=True, type="primary"):
        st.session_state[key] = (idx + 1) % len(cur)
        st.rerun()


# ---------- 퀴즈 ----------

def make_questions(words, mode):
    pool = random.sample(words, min(10, len(words)))
    qs = []
    for w in pool:
        m = mode if mode != "MIX" else random.choice(["LISTEN", "EN_KO", "KO_EN"])
        use_en = m == "KO_EN"
        answer = w["en"] if use_en else w["ko"]
        wrong = list({(x["en"] if use_en else x["ko"]) for x in words} - {answer})
        choices = random.sample(wrong, min(3, len(wrong))) + [answer]
        random.shuffle(choices)
        qs.append({"w": w, "mode": m, "choices": choices, "answer": answer})
    return qs


def page_quiz(words):
    st.subheader("🎯 퀴즈 놀이")
    if len(words) < 4:
        st.info("퀴즈를 하려면 단어가 4개 이상 필요해요.")
        return

    ss = st.session_state
    if "quiz" not in ss:
        mode = st.radio(
            "어떤 퀴즈로 할까?",
            ["LISTEN", "EN_KO", "KO_EN", "MIX"],
            format_func=lambda m: {
                "LISTEN": "🎧 듣고 뜻 고르기",
                "EN_KO": "👀 영어 보고 뜻 고르기",
                "KO_EN": "🇰🇷 한글 보고 영어 고르기",
                "MIX": "🌈 섞어서!",
            }[m],
        )
        if st.button("시작! 🚀", type="primary", use_container_width=True):
            ss.quiz = {"qs": make_questions(words, mode), "i": 0, "score": 0,
                       "wrong": [], "picked": None}
            st.rerun()
        return

    q = ss.quiz
    if q["i"] >= len(q["qs"]):
        st.markdown(f"## {q['score']} / {len(q['qs'])}")
        st.markdown(_quiz_cheer(q["score"], len(q["qs"])))
        _wrong = list({x["en"]: x for x in q["wrong"]}.values())
        _tips = _load_tips() if _wrong else {}
        for w in _wrong:
            st.write(f"🔍 **{w['en']}** — {w['ko']}")
            if _tips.get(w["en"].lower()):
                st.caption("💡 " + _tips[w["en"].lower()])
        if _wrong:   # 소리 막대가 단어마다 붙어 휴대폰에서 화면이 길어지던 것 → 한 칸에 접어 둠
            with st.expander(f"🔊 틀린 단어 {len(_wrong)}개 소리 다시 듣기"):
                for w in _wrong:
                    st.caption(w["en"])
                    play(w["en"])
        if st.button("한 번 더! 🔁", type="primary", use_container_width=True):
            del ss.quiz
            st.rerun()
        return

    item = q["qs"][q["i"]]
    w = item["w"]
    st.caption(f"{q['i'] + 1} / {len(q['qs'])}")

    if item["mode"] == "LISTEN":
        st.markdown("### 🔊 잘 듣고 뜻을 골라요")
        play(w["en"], autoplay=q["picked"] is None)
    elif item["mode"] == "EN_KO":
        st.markdown(f"### {w['en']}  <span style='font-size:16px;color:#8A8580'>무슨 뜻일까요?</span>", unsafe_allow_html=True)
        play(w["en"], autoplay=q["picked"] is None)
    else:
        st.markdown(f"### {w['ko']}  <span style='font-size:16px;color:#8A8580'>영어로 뭘까요?</span>", unsafe_allow_html=True)

    if q["picked"] is None:
        for c in item["choices"]:
            if st.button(c, use_container_width=True, key=f"c_{q['i']}_{c}"):
                q["picked"] = c
                if c == item["answer"]:
                    q["score"] += 1
                else:
                    q["wrong"].append(w)
                st.rerun()
    else:
        ok = q["picked"] == item["answer"]
        if ok:
            st.success(f"⭕ 정답! **{item['answer']}**")
            p = audio_path(random.choice(PRAISES))
            if p:
                st.audio(p, autoplay=True)
        else:
            st.error(f"❌ 정답: **{item['answer']}**")
            _tip = _load_tips().get(w["en"].lower())
            if _tip:
                st.info("💡 " + _tip)
        if not ok:
            play(w["en"], autoplay=True)
        if st.button("다음 문제 ▶", type="primary", use_container_width=True):
            q["i"] += 1
            q["picked"] = None
            st.rerun()


# ---------- 관리 (보호자) ----------

def gh(path, method="GET", **kw):
    """GitHub API 호출. 일시적 오류(5xx·429·시간 초과)는 잠깐 쉬었다가 최대 5번까지 다시 시도
    (발음 파일 수백 개를 올리다 한 번 504가 나도 그동안 만든 게 날아가지 않게).
    오류에는 GitHub 가 알려 준 이유를 붙인다 (토큰은 담지 않음)."""
    import time as _time
    last = None
    for attempt in range(5):
        try:
            r = requests.request(
                method,
                f"https://api.github.com/repos/{st.secrets['GH_REPO']}/{path}",
                headers={
                    "Authorization": f"Bearer {st.secrets['GH_TOKEN']}",
                    "Accept": "application/vnd.github+json",
                },
                timeout=60,
                **kw,
            )
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            last = e
            _time.sleep(2 * (attempt + 1))
            continue
        if r.status_code >= 500 or r.status_code == 429:
            last = requests.HTTPError(f"{r.status_code} {r.reason}", response=r)
            _time.sleep(2 * (attempt + 1))
            continue
        if r.status_code >= 400:
            try:
                why = str(r.json().get("message", ""))[:200]
            except Exception:
                why = ""
            e = requests.HTTPError(f"{r.status_code} {why} ({'/'.join(path.split('/')[:2])})", response=r)
            e.status = r.status_code
            raise e
        return r.json()
    raise last


def _gh_retry(path, method, **kw):
    """방금 만든 조각·트리를 GitHub 가 바로 못 찾아 422 가 날 때가 있어(파일이 많을 때) → 잠깐 쉬고 다시"""
    for wait in (0, 2, 5, 10, 20, 30):
        if wait:
            time.sleep(wait)
        try:
            return gh(path, method, **kw)
        except requests.HTTPError as e:
            if getattr(e, "status", 0) != 422 or wait == 30:
                raise


def commit_files(files: dict, message: str, chunk: int = 80):
    """여러 파일(경로→bytes)을 GitHub에 커밋. 파일이 많으면 chunk 개씩 나눠 여러 커밋으로 올린다
    (한 번에 수백 개를 묶으면 GitHub 가 방금 만든 조각을 못 찾아 실패하는 일이 있어서).
    .json 처럼 앱이 읽는 목록 파일은 마지막 커밋에 넣어, 발음 파일이 먼저 올라가게 한다.
    같은 내용을 1분 안에 또 저장하면(버튼 연속 누름) 커밋을 다시 만들지 않음"""
    digest = hashlib.sha256(
        b"".join(k.encode() + b"\0" + v for k, v in sorted(files.items()))).hexdigest()
    last = st.session_state.get("_last_commit")
    if last and last[0] == digest and time.time() - last[1] < 60:
        return
    branch = st.secrets.get("GH_BRANCH", "main")
    items = sorted(files.items(), key=lambda kv: (not kv[0].startswith("audio/"), kv[0]))
    groups = [items[i:i + chunk] for i in range(0, len(items), chunk)] or [[]]
    for n, group in enumerate(groups, 1):
        head = gh(f"git/ref/heads/{branch}")["object"]["sha"]
        base_tree = gh(f"git/commits/{head}")["tree"]["sha"]
        tree = []
        for path, data in group:
            blob = gh("git/blobs", "POST",
                      json={"content": base64.b64encode(data).decode(), "encoding": "base64"})
            tree.append({"path": path, "mode": "100644", "type": "blob", "sha": blob["sha"]})
        new_tree = _gh_retry("git/trees", "POST", json={"base_tree": base_tree, "tree": tree})
        msg = message if len(groups) == 1 else f"{message} ({n}/{len(groups)})"
        commit = _gh_retry("git/commits", "POST",
                           json={"message": msg, "tree": new_tree["sha"], "parents": [head]})
        _gh_retry(f"git/refs/heads/{branch}", "PATCH", json={"sha": commit["sha"]})
    st.session_state["_last_commit"] = (digest, time.time())


def apk_info(data: bytes):
    """APK(zip) 안 AndroidManifest.xml(이진 XML)에서 package·versionCode·versionName 을 읽음.
    APK가 아니거나 읽을 수 없으면 None."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            axml = z.read("AndroidManifest.xml")
    except Exception:
        return None
    try:
        if struct.unpack_from("<HHI", axml, 0)[0] != 0x0003:
            return None
        pos = struct.unpack_from("<HHI", axml, 0)[1]
        strings = []
        res_ids = []
        while pos + 8 <= len(axml):
            ctype, hsize, csize = struct.unpack_from("<HHI", axml, pos)
            if csize <= 0:
                break
            if ctype == 0x0001:  # 문자열 풀
                count, _styles, flags, str_start, _ = struct.unpack_from("<IIIII", axml, pos + 8)
                utf8 = bool(flags & 0x100)
                offs = struct.unpack_from(f"<{count}I", axml, pos + 28)
                base = pos + str_start
                for o in offs:
                    p = base + o
                    if utf8:
                        n = axml[p]; p += 2 if n & 0x80 else 1
                        n = axml[p]
                        if n & 0x80:
                            n = ((n & 0x7F) << 8) | axml[p + 1]; p += 2
                        else:
                            p += 1
                        strings.append(axml[p:p + n].decode("utf-8", "replace"))
                    else:
                        n = struct.unpack_from("<H", axml, p)[0]; p += 2
                        if n & 0x8000:
                            n = ((n & 0x7FFF) << 16) | struct.unpack_from("<H", axml, p)[0]; p += 2
                        strings.append(axml[p:p + n * 2].decode("utf-16-le", "replace"))
            elif ctype == 0x0180:  # 리소스 ID 표
                res_ids = list(struct.unpack_from(f"<{(csize - hsize) // 4}I", axml, pos + hsize))
            elif ctype == 0x0102:  # 시작 태그
                name_i = struct.unpack_from("<I", axml, pos + 20)[0]
                if strings[name_i] == "manifest":
                    attr_start, attr_size, attr_count = struct.unpack_from("<HHH", axml, pos + 24)
                    out = {}
                    for k in range(attr_count):
                        a = pos + 16 + attr_start + k * attr_size
                        _ns, nm, raw, _sz, _r, dtype, dval = struct.unpack_from("<IIIHBBI", axml, a)
                        key = strings[nm] if nm < len(strings) else ""
                        rid = res_ids[nm] if nm < len(res_ids) else 0
                        if rid == 0x0101021B: key = "versionCode"
                        if rid == 0x0101021C: key = "versionName"
                        if dtype == 0x03 or raw != 0xFFFFFFFF:
                            val = strings[raw] if raw != 0xFFFFFFFF else strings[dval]
                        else:
                            val = dval
                        out[key] = val
                    code = out.get("versionCode")
                    return {"package": str(out.get("package", "")),
                            "versionCode": int(code) if code is not None else None,
                            "versionName": str(out.get("versionName", ""))}
            pos += csize
    except Exception:
        return None
    return None


def gen_mp3(text: str, voice: str) -> bytes:
    import edge_tts

    async def _run(path):
        await edge_tts.Communicate(text, voice).save(path)

    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
        path = f.name
    try:
        asyncio.run(_run(path))
        with open(path, "rb") as f:
            return f.read()
    finally:
        os.unlink(path)


@st.cache_resource
def _login_fails():
    """서버 전체에서 공유하는 비밀번호 실패 기록 (최근 실패 시각 목록)"""
    return {"times": []}


def check_admin() -> bool:
    if st.session_state.get("auth"):
        return True
    secret = str(st.secrets.get("ADMIN_PASSWORD", "") or "")
    if not secret:
        st.error("관리자 비밀번호가 설정되지 않아 관리 화면을 잠가 두었어요. "
                 "Streamlit 설정(Secrets)에 ADMIN_PASSWORD 를 넣어 주세요.")
        return False
    fails = _login_fails()
    now = time.time()
    fails["times"] = [t for t in fails["times"] if now - t < 600]
    if len(fails["times"]) >= 5:
        wait = int(600 - (now - min(fails["times"]))) // 60 + 1
        st.error(f"비밀번호가 여러 번 틀려서 잠시 잠갔어요. 약 {wait}분 뒤에 다시 해 주세요.")
        return False
    pw = st.text_input("비밀번호", type="password", key="admin_pw")
    if st.button("확인", key="admin_ok"):
        if pw and hmac.compare_digest(pw.encode(), secret.encode()):
            fails["times"].clear()
            st.session_state.auth = True
            st.rerun()
        fails["times"].append(now)
        st.error("비밀번호가 달라요")
    return False


def kst(iso: str) -> str:
    """서버 UTC 시각을 한국 시간 문자열로"""
    try:
        from datetime import datetime, timedelta, timezone
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone(timedelta(hours=9))).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return iso[:16].replace("T", " ")


# 리포트에서 골라 볼 기록 (읽기 전용). 이 목록은 초등판 관리 페이지에만 있음.
# 중등판 관리 페이지(wordmid0518)는 자기 테이블(wf_stats_mid)만 읽으므로 초등 기록을 볼 수 없음.
REPORT_SOURCES = {
    "🧒 초등 (단어친구)": {"table": "wf_stats", "words_repo": None},
    "🧑‍🎓 중등 (단어친구 중등)": {"table": "wf_stats_mid", "words_repo": "duhan08-ui/wordfriend-mid"},
}


@st.cache_data(ttl=600, show_spinner=False)
def load_remote_words(repo: str):
    """다른 저장소의 words.csv (많이 틀린 단어의 뜻 표시용). 실패하면 빈 목록"""
    try:
        r = requests.get(f"https://raw.githubusercontent.com/{repo}/main/words.csv", timeout=10)
        r.raise_for_status()
        out = []
        for row in csv.reader(io.StringIO(r.content.decode("utf-8"))):
            if not row or row[0].strip() in ("", "en"):
                continue
            row = [c.strip() for c in row] + ["", "", ""]
            out.append({"en": row[0], "ko": row[1], "emoji": row[2], "group": row[3]})
        return out
    except Exception:
        return []


def page_report(words):
    st.subheader("📊 학습 리포트")
    if not check_admin():
        return

    src_name = st.radio("누구 기록을 볼까요?", list(REPORT_SOURCES.keys()), horizontal=True)
    src = REPORT_SOURCES[src_name]
    if src["words_repo"]:
        words = load_remote_words(src["words_repo"])
        if not words:
            st.caption("⚠ 중등 단어장을 못 불러와서 '많이 틀린 단어'의 뜻이 비어 보일 수 있어요")

    try:
        r = requests.get(
            f"{SUPA_URL}/rest/v1/{src['table']}?select=*&order=updated_at.desc",
            headers={"apikey": SUPA_KEY, "Authorization": f"Bearer {SUPA_KEY}"},
            timeout=10,
        )
        r.raise_for_status()
        rows = r.json()
    except Exception as e:
        st.error(f"서버에서 기록을 불러오지 못했어요: {e}")
        return

    if not rows:
        st.info("아직 올라온 기록이 없어요. 아이 폰에서 학습하면 자동으로 올라옵니다.")
        return

    labels = {f"{x.get('child_name') or '기기'} ({x['device_id'][:6]}…)": x for x in rows}
    pick = st.selectbox("기기", list(labels.keys()))
    row = labels[pick]
    st.caption(f"마지막 기록: {kst(row.get('updated_at', ''))} (한국 시간)")

    stats = row.get("stats") or {}
    meta = stats.get("meta") or {}
    if meta:
        st.caption(
            f"📲 이 폰 적용 상태: 앱 v{meta.get('appVer','?')} · 단어 {meta.get('words',0)}개 · "
            f"배움 {meta.get('seen',0)}개 · 발음 {meta.get('audio',0)}개 · 마지막 동기화 {meta.get('lastSync','-')}"
        )
    days = stats.get("days") or {}
    keys = sorted(days.keys(), reverse=True)[:14]

    # ---- 주간 요약: 최근 7일 vs 그 전 7일 ----
    from datetime import datetime, timedelta, timezone
    def day_val(d0, field):
        return (days.get(d0.isoformat()) or {}).get(field, 0)
    # 서버는 UTC로 돌아서 date.today()를 쓰면 한국 새벽(0~9시)에 날짜가 하루 밀림 → KST 기준 오늘
    t = (datetime.now(timezone.utc) + timedelta(hours=9)).date()
    wk = [t - timedelta(days=i) for i in range(7)]
    prev = [t - timedelta(days=i) for i in range(7, 14)]
    def summary(ds):
        play = sum(day_val(d, "playSec") for d in ds)
        r = sum(day_val(d, "right") for d in ds)
        w = sum(day_val(d, "wrong") for d in ds)
        rate = round(r / (r + w) * 100) if (r + w) else 0
        return play // 60, rate, r + w
    p1, rate1, n1 = summary(wk)
    p0, rate0, n0 = summary(prev)

    c1, c2, c3 = st.columns(3)
    c1.metric("최근 7일 학습", f"{p1}분", delta=f"{p1 - p0:+d}분")
    c2.metric("최근 7일 정답률", f"{rate1}%" if n1 else "-",
              delta=(f"{rate1 - rate0:+d}%p" if n1 and n0 else None))
    c3.metric("최근 7일 문제 수", n1, delta=n1 - n0)

    # ---- 그래프 ----
    import pandas as pd
    ordered = sorted(days.keys())[-14:]
    if ordered:
        df = pd.DataFrame({
            "날짜": [k[5:] for k in ordered],
            "학습(분)": [round(days[k].get("playSec", 0) / 60, 1) for k in ordered],
        }).set_index("날짜")
        st.markdown("##### ⏱ 학습 시간 (최근 14일)")
        st.bar_chart(df, height=220)

        rated = [k for k in ordered
                 if days[k].get("right", 0) + days[k].get("wrong", 0) > 0]
        if rated:
            df2 = pd.DataFrame({
                "날짜": [k[5:] for k in rated],
                "정답률(%)": [
                    round(days[k]["right"] / (days[k]["right"] + days[k].get("wrong", 0)) * 100)
                    if (days[k].get("right", 0) + days[k].get("wrong", 0)) else 0
                    for k in rated
                ],
            }).set_index("날짜")
            st.markdown("##### 🎯 정답률 추이")
            st.line_chart(df2, height=220)

    # ---- 라이트너 상자 분포 ----
    wstats_all = stats.get("words") or {}
    tried = [s for s in wstats_all.values() if s.get("right", 0) + s.get("wrong", 0) > 0]
    if tried:
        dist = {f"상자{b}": sum(1 for s in tried if s.get("box", 0) == b) for b in range(5)}
        weak_n = dist["상자0"] + dist["상자1"]
        st.markdown(f"##### 📦 단어 상태 (약한 단어 {weak_n}개)")
        st.bar_chart(pd.DataFrame([dist]).T.rename(columns={0: "단어 수"}), height=200)
        st.caption("상자0~1 = 자주 나오게 되는 약한 단어 · 상자4 = 완전히 익힌 단어")

    # ===== 이번 주(월~일) 요약 =====
    from datetime import datetime, timedelta, timezone
    _kst = timezone(timedelta(hours=9))
    _today = datetime.now(_kst).date()
    _monday = _today - timedelta(days=(_today.weekday()))  # 월=0
    _wk_play = _wk_star = _wk_days = _wk_r = _wk_w = 0
    _wk_bar = []
    _dow_names = ["월","화","수","목","금","토","일"]
    for _i in range(7):
        _d = _monday + timedelta(days=_i)
        _key = _d.strftime("%Y-%m-%d")
        _o = days.get(_key) or {}
        _p = _o.get("playSec", 0); _r = _o.get("right", 0); _w = _o.get("wrong", 0)
        if _p > 0 or _r > 0 or _w > 0: _wk_days += 1
        _wk_play += _p; _wk_star += _o.get("stars", 0); _wk_r += _r; _wk_w += _w
        _wk_bar.append({"요일": _dow_names[_i], "공부(분)": round(_p/60, 1)})
    # 지금까지 모은 별 (전체 누적) — 앱 홈의 '이번 주 별'은 월요일에 0으로 리셋되므로 여기서만 볼 수 있음
    _star_all = sum((_o or {}).get("stars", 0) for _o in days.values())
    _star_today = (days.get(_today.isoformat()) or {}).get("stars", 0)

    st.markdown("##### ⭐ 모은 별")
    _sc1, _sc2, _sc3 = st.columns(3)
    _sc1.metric("오늘", f"⭐{_star_today}")
    _sc2.metric("이번 주 (월~일)", f"⭐{_wk_star}")
    _sc3.metric("지금까지 모두", f"⭐{_star_all}")

    st.markdown("##### 📅 이번 주 요약 (월~일)")
    _wc1, _wc2, _wc3, _wc4 = st.columns(4)
    _wc1.metric("공부 시간", f"{_wk_play//60}분")
    _wc2.metric("받은 별", f"⭐{_wk_star}")
    _wc3.metric("학습한 날", f"{_wk_days}일")
    _wc4.metric("정답/오답", f"{_wk_r}/{_wk_w}")
    import pandas as _pd
    st.bar_chart(_pd.DataFrame(_wk_bar).set_index("요일"), height=200)

    # ===== 세션(시각별) — 머문/공부 둘 다 =====
    _sess_rows = []
    for k in sorted(days.keys(), reverse=True)[:7]:
        for s in (days[k].get("sessions") or []):
            _elapsed = max(0, int((s.get("endMs", 0) - s.get("startMs", 0)) / 1000))
            _sess_rows.append({
                "날짜": k[5:],
                "시작": s.get("start", ""),
                "종료": s.get("end", ""),
                "머문(분)": round(_elapsed / 60, 1),
                "공부(분)": round(s.get("playSec", 0) / 60, 1),
                "⭕": s.get("right", 0),
                "❌": s.get("wrong", 0),
                "🎤": s.get("speak", 0),
            })
    if _sess_rows:
        st.markdown("##### ⏰ 학습 시간대 (세션별 · 머문/공부)")
        st.dataframe(_sess_rows, use_container_width=True, hide_index=True)

    st.markdown("##### 📅 일자별 기록")
    st.dataframe(
        [
            {
                "날짜": k,
                "접속(분)": round(days[k].get("appSec", 0) / 60, 1),
                "학습(분)": round(days[k].get("playSec", 0) / 60, 1),
                "⭕": days[k].get("right", 0),
                "❌": days[k].get("wrong", 0),
                "🎤": days[k].get("speak", 0),
                "⭐": days[k].get("stars", 0),
            }
            for k in keys
        ],
        use_container_width=True, hide_index=True,
    )

    wmap = {w["en"]: w for w in words}
    wstats = stats.get("words") or {}
    # 상태 우선: 🔴(box 낮음) 먼저 → 그 안에서 틀린 횟수 많은 순 (위에서부터 도와줄 순서)
    weak = sorted(
        ((en, s) for en, s in wstats.items() if s.get("wrong", 0) > 0),
        key=lambda x: (x[1].get("box", 0), -x[1].get("wrong", 0)),
    )[:15]
    def _box_label(b):
        return {0: "🔴 아직 어려워요", 1: "🔴 조금 어려워요", 2: "🟡 외우는 중",
                3: "🟢 거의 외웠어요"}.get(int(b or 0), "🟢 다 외웠어요")

    st.markdown("##### ❗ 많이 틀린 단어 TOP")
    st.caption("위에서부터 지금 도와주면 좋은 순서예요. 🔴 = 아직 어려운 단어, 🟢 = 다 외운 단어.")
    if not weak:
        st.caption("틀린 단어가 아직 없어요 👍")
    else:
        st.dataframe(
            [
                {
                    "단어": en,
                    "뜻": wmap.get(en, {}).get("ko", ""),
                    "상태": _box_label(s.get("box", 0)),
                    "틀림": s.get("wrong", 0),
                    "맞힘": s.get("right", 0),
                    "최근": s.get("last", ""),
                }
                for en, s in weak
            ],
            use_container_width=True, hide_index=True,
        )


def _gemini_key():
    try:
        return (st.secrets.get("GEMINI_API_KEY", "") or "").strip()
    except Exception:
        return ""


def _fill_with_gemini(new_words, old_words) -> bool:
    """뜻이 빈 단어, 그리고 새로 넣은 단어의 빈 이모지를 제미나이로 채운다.
    (원래 있던 단어의 빈 이모지는 일부러 비워 둔 것이라 건드리지 않는다)
    뜻을 못 채운 단어가 남으면 저장하지 않는다(False)."""
    old = {w["en"].lower() for w in old_words}
    need = [w for w in new_words if not w["ko"] or (not w["emoji"] and w["en"].lower() not in old)]
    if not need:
        return True
    no_ko = [w["en"] for w in new_words if not w["ko"]]
    key = _gemini_key()
    if not key:
        if no_ko:
            st.error("뜻이 비어 있는 단어가 있어 저장하지 않았어요 (제미나이 키가 없어 자동으로 채울 수 없음): "
                     + ", ".join(no_ko[:20]))
            return False
        return True
    try:
        with st.spinner(f"✨ 제미나이가 단어 {len(need)}개의 뜻·이모지를 채우는 중…"):
            got, model = gemini_helper.fill([w["en"] for w in need], "elem", key,
                                            st.session_state.get("gemini_model"))
        st.session_state["gemini_model"] = model
    except Exception as e:
        if no_ko:
            st.error(f"제미나이 연결 실패라 저장하지 않았어요: {e}")
            return False
        st.warning(f"제미나이 연결 실패 — 이모지는 비운 채로 저장해요: {e}")
        return True
    filled = []
    for w in need:
        g = got.get(w["en"].lower())
        if not g:
            continue
        changed = False
        if not w["ko"]:
            w["ko"] = g["ko"]
            changed = True
        if not w["emoji"] and g["emoji"]:
            w["emoji"] = g["emoji"]
            changed = True
        if changed:
            filled.append(f"{w['en']} {w['ko']} {w['emoji']}".strip())
    still = [w["en"] for w in new_words if not w["ko"]]
    if still:
        st.error("제미나이가 뜻을 정하지 못한 단어가 있어 저장하지 않았어요 — 직접 뜻을 적어 주세요: "
                 + ", ".join(still[:20]))
        return False
    if filled:
        st.info(f"✨ 제미나이가 채운 단어 {len(filled)}개 ({model}): " + " · ".join(filled[:40])
                + (" …" if len(filled) > 40 else ""))
    return True


def _load_tips() -> dict:
    """기억 요령 tips.json → {영어(소문자): 한 줄}"""
    import json as _tj
    try:
        return dict(_tj.load(open("tips.json", encoding="utf-8")).get("tips", {}))
    except Exception:
        return {}


def _tips_bytes(tips: dict, words_now) -> bytes:
    """지금 단어장에 있는 단어의 요령만 남겨 tips.json 으로"""
    import json as _tj
    keep = {w["en"].lower() for w in words_now}
    body = {"version": 1, "tips": {k: v for k, v in sorted(tips.items()) if k in keep}}
    return _tj.dumps(body, ensure_ascii=False, indent=0).encode("utf-8")


def _make_tips(words_list, tips: dict) -> int:
    """요령이 없는 단어만 제미나이로 만들어 tips 에 더한다. 만든 개수 반환 (키가 없거나 실패면 0)"""
    key = _gemini_key()
    need = [(w["en"], w["ko"]) for w in words_list if w["en"].lower() not in tips and w["ko"]]
    if not key or not need:
        return 0
    try:
        with st.spinner(f"💡 제미나이가 기억 요령 {len(need)}개를 만드는 중…"):
            got, model = gemini_helper.tips(need, "elem", key, st.session_state.get("gemini_model"))
        st.session_state["gemini_model"] = model
    except Exception as e:
        st.warning(f"기억 요령 만들기 실패 (단어 저장에는 영향 없음): {e}")
        return 0
    tips.update(got)
    return len(got)


def _load_examples() -> dict:
    """예문 examples.json → {영어(소문자): {"en": 예문, "ko": 해석}}"""
    import json as _tj
    try:
        return dict(_tj.load(open("examples.json", encoding="utf-8")).get("examples", {}))
    except Exception:
        return {}


def _examples_bytes(ex: dict, words_now) -> bytes:
    import json as _tj
    keep = {w["en"].lower() for w in words_now}
    body = {"version": 1, "examples": {k: v for k, v in sorted(ex.items()) if k in keep}}
    return _tj.dumps(body, ensure_ascii=False, indent=0).encode("utf-8")


def _make_examples(words_list, ex: dict, files: dict, audio: bool = True) -> int:
    """예문이 없는 단어만 제미나이로 만들고, audio 면 예문 발음 MP3 도 files 에 넣는다. 만든 개수 반환"""
    key = _gemini_key()
    need = [(w["en"], w["ko"]) for w in words_list if w["en"].lower() not in ex and w["ko"]]
    if not key or not need:
        return 0
    # 지난번에 만들고 저장만 실패한 예문은 다시 묻지 않고 그대로 쓴다 (제미나이 사용량 아끼기)
    kept = st.session_state.setdefault("_ex_made", {})
    got = {w.lower(): kept[w.lower()] for w, _ in need if w.lower() in kept}
    ask = [(w, k) for w, k in need if w.lower() not in got]
    if ask:
        try:
            with st.spinner(f"📝 제미나이가 예문 {len(ask)}개를 만드는 중…"):
                more, model = gemini_helper.examples(ask, key, st.session_state.get("gemini_model"),
                                                     vocab=[w["en"] for w in load_words()] + [w for w, _ in need])
            st.session_state["gemini_model"] = model
            kept.update(more)
            got.update(more)
        except Exception as e:
            if not got:
                st.warning(f"예문 만들기 실패 (단어 저장에는 영향 없음): {e}")
                return 0
            st.warning(f"일부 예문 만들기 실패: {e}")
    if audio:
        _example_audio([v["en"] for v in got.values()], files)
    ex.update(got)
    return len(got)


def _example_audio(texts, files: dict):
    """예문 발음 MP3 를 만들어 files 에 넣는다 (이미 있는 건 건너뜀)"""
    from concurrent.futures import ThreadPoolExecutor
    todo = [t for t in texts if not audio_path(t)]
    if not todo:
        return
    prog = st.progress(0.0, text="예문 발음 만드는 중…")
    done = [0]

    def one(t):
        try:
            return t, gen_mp3(t, VOICES[0])
        except Exception:
            return t, None
    with ThreadPoolExecutor(max_workers=6) as pool:
        for t, data in pool.map(one, todo):
            if data:
                files[f"audio/{slug(t)}.mp3"] = data
            done[0] += 1
            prog.progress(done[0] / len(todo), text=f"예문 발음: {done[0]}/{len(todo)}")
    prog.empty()


def page_admin(words):
    st.subheader("⚙️ 단어 관리 (보호자)")

    if not check_admin():
        return

    if _gemini_key() and st.button("✨ 제미나이 연결 시험 (저장 안 함)", key="gem_test"):
        try:
            with st.spinner("제미나이에게 물어보는 중…"):
                _got, _model = gemini_helper.fill(["giraffe", "umbrella"], "elem", _gemini_key(),
                                                  st.session_state.get("gemini_model"))
            st.session_state["gemini_model"] = _model
            st.success(f"연결 성공 ({_model}): " + " · ".join(f"{k} {v['ko']} {v['emoji']}" for k, v in _got.items()))
        except Exception as e:
            st.error(f"제미나이 연결 실패: {e}")
    if _gemini_key():
        _tips_now = _load_tips()
        _no_tip = [w for w in words if w["en"].lower() not in _tips_now]
        st.caption(f"💡 기억 요령(틀린 단어 아래에 보이는 한 줄): {len(words) - len(_no_tip)}/{len(words)}개 준비됨")
        if _no_tip and st.button(f"💡 기억 요령 채우기 (없는 {len(_no_tip)}개만)", key="tips_fill") \
                and not _just_done("tips_fill"):
            _n = _make_tips(_no_tip, _tips_now)
            if _n:
                try:
                    commit_files({"tips.json": _tips_bytes(_tips_now, words)}, f"tips: 기억 요령 {_n}개 추가")
                    st.success(f"기억 요령 {_n}개를 만들어 저장했어요. 앱은 다음에 열 때 받아 가요.")
                    if _n < len(_no_tip):
                        st.info(f"나머지 {len(_no_tip) - _n}개는 이번에 못 만들었어요 (제미나이가 바쁘거나 형식이 안 맞음). "
                                "단추를 다시 누르면 없는 것만 다시 만들어요.")
                except Exception as e:
                    st.error(f"GitHub 저장 실패: {e}")
            else:
                st.warning("만든 기억 요령이 없어요")
            _mark_done("tips_fill")
        _ex_now = _load_examples()
        _no_ex = [w for w in words if w["en"].lower() not in _ex_now]
        st.caption(f"📝 예문(배우기 카드 아래 쉬운 문장): {len(words) - len(_no_ex)}/{len(words)}개 준비됨")
        if _no_ex and st.button(f"📝 예문 채우기 (없는 {len(_no_ex)}개만)", key="ex_fill") \
                and not _just_done("ex_fill"):
            # 글만 먼저 저장 (발음은 아래에서 조금씩 나눠 저장 — 한 번에 하면 오래 걸려 중간에 끊길 수 있음)
            _n = _make_examples(_no_ex, _ex_now, {}, audio=False)
            if _n:
                try:
                    commit_files({"examples.json": _examples_bytes(_ex_now, words)}, f"examples: 예문 {_n}개 추가")
                    st.session_state["_ex_saved"] = dict(_ex_now)   # 서버 파일이 새로 받아지기 전에도 발음 단계가 쓰게
                    st.session_state["_ex_audio_run"] = True
                    st.success(f"예문 {_n}개를 저장했어요. 이어서 예문 발음을 나눠서 만들어요.")
                    if _n < len(_no_ex):
                        st.info(f"나머지 {len(_no_ex) - _n}개는 이번에 못 만들었어요 (제미나이가 바쁘거나 형식이 안 맞음). "
                                "단추를 다시 누르면 없는 것만 다시 만들어요.")
                except Exception as e:
                    st.error(f"GitHub 저장 실패: {e}")
            else:
                st.warning("만든 예문이 없어요")
            _mark_done("ex_fill")
        # 예문 발음: 40개씩 만들고 그때마다 저장 → 끊겨도 만든 만큼은 남고, 다시 누르면 남은 것만
        _ex_all = {**st.session_state.get("_ex_saved", {}), **_ex_now}   # 서버 파일(고친 것)이 우선
        _sent = st.session_state.setdefault("_ex_audio_done", set())
        _need = sorted({v["en"] for v in _ex_all.values()
                        if v["en"] not in _sent and not audio_path(v["en"])})
        if _ex_all:
            st.caption(f"🔈 예문 발음: {len(_ex_all) - len(_need)}/{len(_ex_all)}개 준비됨")
        if _need and (st.session_state.get("_ex_audio_run")
                      or st.button(f"🔈 예문 발음 만들기 (남은 {len(_need)}개)", key="ex_audio")):
            st.session_state["_ex_audio_run"] = True
            _part = _need[:40]
            _files = {}
            _example_audio(_part, _files)
            try:
                if _files:
                    commit_files(_files, f"audio: 예문 발음 {len(_files)}개 ({len(_ex_all) - len(_need) + len(_files)}/{len(_ex_all)})")
                _sent.update(_part)
                st.rerun()
            except Exception as e:
                st.session_state["_ex_audio_run"] = False
                st.error(f"예문 발음 저장 실패: {e} — 단추를 다시 누르면 남은 것만 이어서 만들어요.")
        elif not _need and st.session_state.pop("_ex_audio_run", False):
            st.success("예문 발음까지 모두 저장했어요 ✅")
    st.markdown("✨ **영어 단어만 적어도 돼요** — 뜻·이모지가 비어 있으면 저장할 때 제미나이가 채워서 바로 저장해요 (그룹을 비우면 바로 위 단어와 같은 그룹).")
    st.markdown("한 줄에 한 단어씩 · 형식: `영어,뜻,이모지,그룹` — 그룹은 아이 화면에 그대로 보이니 읽기 쉬운 이름으로 (예: 파닉스 1단계, 동물 단어)")
    cur_text = "\n".join(
        ",".join([w["en"], w["ko"], w["emoji"], w["group"]]).rstrip(",") for w in words)
    text = st.text_area("단어 목록 (이 내용 전체가 그대로 저장됩니다)", cur_text, height=320)

    # 현재 입력칸 기준 단어 수 (저장 전 검증용)
    parsed = []
    for _line in text.splitlines():
        _p = [x.strip() for x in re.split(r"[,\t]", _line.strip(), maxsplit=3)]
        if _p and _p[0] and _p[0] != "en":
            parsed.append(_p + ["", "", ""])
    if parsed:
        from collections import Counter
        _g = Counter((p[3] or "그룹없음") for p in parsed)
        _detail = " · ".join(f"{k} {v}" for k, v in _g.items())
        st.caption(f"📚 지금 목록: **{len(parsed)}개** — {_detail}")
        _nofill = [p[0] for p in parsed if not p[1]]
        # 그룹을 비운 새 단어가 저장 때 들어갈 그룹 (저장 규칙과 같은 계산: 바로 위 단어의 그룹)
        _old = {w["en"].lower() for w in words}
        _lg, _auto = "", []
        for _p in parsed:
            _grp = _p[3]
            if not _grp and _p[0].lower() not in _old:
                _grp = _lg
                _auto.append((_p[0], _grp))
            if _grp:
                _lg = _grp
        if _auto:
            from itertools import groupby
            _txt = " · ".join(f"**{g or '그룹없음'}** ← " + ", ".join(e for e, _ in grp)
                              for g, grp in groupby(_auto, key=lambda x: x[1]))
            st.info(f"📁 그룹을 비운 새 단어 {len(_auto)}개는 바로 위 단어의 그룹으로 들어가요: {_txt}  \n"
                    "다른 그룹에 넣으려면 `영어,,,그룹이름` 처럼 그룹을 적어 주세요.")
        if _nofill:
            if _gemini_key():
                st.info(f"✨ 뜻이 비어 있는 단어 {len(_nofill)}개 — 저장하면 제미나이가 뜻·이모지를 채워서 바로 저장해요: "
                        + ", ".join(_nofill[:15]) + (" …" if len(_nofill) > 15 else ""))
            else:
                st.warning(f"뜻이 비어 있는 단어 {len(_nofill)}개 — 제미나이 키(GEMINI_API_KEY)가 없어서 자동으로 채울 수 없어요")
    else:
        st.caption("📚 지금 목록: 0개")

    # 서버 발음 파일 상태 — 저장 후 페이지가 새로고침돼도 여기서 항상 확인 가능
    _targets = [p[0] for p in parsed] + PRAISES
    _have = sum(1 for t in _targets if audio_path(t))
    _miss = len(_targets) - _have
    if _miss == 0 and _targets:
        st.success(f"🔊 발음 파일: 전부 준비됨 ✅ ({_have}/{len(_targets)})")
    else:
        st.info(f"🔊 발음 파일: {_have}/{len(_targets)} · 부족 {_miss}개 — 저장을 누르면 부족분만 자동 생성돼요")

    voice = st.selectbox("발음 목소리", VOICES)
    regen = st.checkbox("모든 발음을 이 목소리로 다시 생성 (목소리를 바꿨을 때 체크)")
    if regen:
        st.warning(f"⚠ 전체 {len(_targets)}개를 처음부터 다시 만듭니다 (10분 이상 소요). "
                   "새 단어만 추가하는 경우라면 체크를 해제하세요!")

    if st.button("💾 저장 → 웹/앱에 적용", type="primary", use_container_width=True):
        new_words = []
        _last_group = ""
        _old_en = {w["en"].lower() for w in words}
        for line in text.splitlines():
            parts = [p.strip() for p in re.split(r"[,\t]", line.strip(), maxsplit=3)]
            if parts and parts[0] and parts[0] != "en":
                parts += ["", "", ""]
                w = {"en": parts[0], "ko": parts[1], "emoji": parts[2], "group": parts[3]}
                if not w["group"] and w["en"].lower() not in _old_en:
                    w["group"] = _last_group   # 그룹 없이 적은 새 단어는 바로 위 단어와 같은 그룹으로
                if w["group"]:
                    _last_group = w["group"]
                new_words.append(w)
        if not new_words:
            st.error("저장할 단어가 없어요. 형식: 영어,뜻 (뜻은 비워 두면 제미나이가 채워요)")
            return
        _bad = [ln.strip() for ln in text.splitlines()
                if ln.strip() and len(re.split(r"[,\t]", ln.strip())) > 4]
        if _bad:
            st.error("쉼표가 너무 많은 줄이 있어 저장하지 않았어요 — 뜻 안의 쉼표는 · 로 바꿔 주세요:\n\n"
                     + "\n".join(f"- {b}" for b in _bad[:10]))
            return
        from collections import Counter as _C
        _dup = [k for k, v in _C(w["en"].lower() for w in new_words).items() if v > 1]
        if _dup:
            st.error("같은 영어 단어가 두 번 이상 있어 저장하지 않았어요: " + ", ".join(_dup[:20]))
            return

        if not _fill_with_gemini(new_words, words):
            return
        _tips = _load_tips()
        _made_tips = _make_tips([w for w in new_words if w["en"].lower() not in _old_en], _tips)   # 새 단어만 (나머지는 '기억 요령 채우기' 단추로)

        buf = io.StringIO()
        buf.write("en,ko,emoji,group\n")
        for w in new_words:
            buf.write(",".join([w["en"], w["ko"], w["emoji"], w["group"]]) + "\n")
        files = {"words.csv": buf.getvalue().encode("utf-8")}
        if _made_tips or os.path.exists("tips.json"):
            files["tips.json"] = _tips_bytes(_tips, new_words)   # 지운 단어의 요령도 같이 정리
        _ex = _load_examples()
        if _gemini_key():
            _make_examples([w for w in new_words if w["en"].lower() not in _old_en], _ex, files)   # 새 단어만
        if _ex or os.path.exists("examples.json"):
            files["examples.json"] = _examples_bytes(_ex, new_words)

        texts = [w["en"] for w in new_words] + PRAISES
        todo = [t for t in texts if regen or not audio_path(t)]
        if regen:
            import time as _time
            files["audio/_v.txt"] = str(int(_time.time())).encode("utf-8")
        prog = st.progress(0.0, text="원어민 발음 생성 중…")
        for i, t in enumerate(todo):
            try:
                files[f"audio/{slug(t)}.mp3"] = gen_mp3(t, voice)
            except Exception as e:
                st.warning(f"{t} 발음 생성 실패: {e}")
            prog.progress((i + 1) / max(len(todo), 1), text=f"발음 생성: {t}")
        prog.empty()

        try:
            commit_files(files, f"words: {len(new_words)}개 저장 (신규 발음 {len(todo)}개)")
        except Exception as e:
            st.error(f"GitHub 저장 실패: {e}")
            return

        st.success(
            f"저장 완료! 단어 {len(new_words)}개 · 발음 {len(todo)}개 생성. "
            "웹은 1~2분 안에 자동 재시작되며, 앱은 다음 실행(또는 단어 관리의 서버 동기화) 때 반영됩니다.")

    st.divider()
    st.markdown("#### ⚙️ 앱 원격 설정 — 재빌드 없이 즉시 반영")
    import json as _cjson
    _cfg = {}
    if os.path.exists("config.json"):
        try:
            _cfg = _cjson.load(open("config.json", encoding="utf-8"))
        except Exception:
            pass
    st.markdown("**학습 흐름 (새 단어 묶음제)**")
    st.caption("새 단어 N개 배우기 → 그 N개 섞어서 퀴즈 → 다 맞으면 ⭐ 지급 · "
               "틀리면 틀린 단어 배우고 다시 → 하루 상한까지")
    bc1, bc2 = st.columns(2)
    _batch = bc1.number_input("새 단어 묶음 크기 (= 퀴즈 문제 수)", 3, 50,
                              int(_cfg.get("batchSize", 10)))
    _cap = bc2.number_input("하루 별 상한 (0=무제한)", 0, 200, int(_cfg.get("dailyStarCap", 10)))
    _bstar = int(_cfg.get("batchStar", 5))  # (미사용 · 모드별 1개 고정)
    st.caption("퀴즈는 5가지(듣기·영어·한글·섞어서·철자)이고 각 만점마다 ⭐1개 → 한 묶음에서 최대 ⭐5개. "
               f"하루 상한 {int(_cap)}개면 하루 최대 {int(_cap)//5 if _cap else '∞'}묶음까지 별을 받아요 (그 뒤엔 공부만).")

    _stage = st.checkbox("📘 단원제 (단원을 순서대로 · 한 단원 익히면 다음 단원 해금)",
                         value=bool(_cfg.get("stageMode", 1)))
    if _stage:
        _ratio = st.slider("다음 단원 열리는 기준 (현재 단원 마스터 비율)",
                           50, 100, int(float(_cfg.get("stageUnlockRatio", 0.7)) * 100), step=5,
                           format="%d%%")
    else:
        _ratio = int(float(_cfg.get("stageUnlockRatio", 0.7)) * 100)
        st.caption("단원제를 끄면 배운 단어 전체에서 묶음이 나와요.")
    cc4, cc5, cc6 = st.columns(3)
    _retry = cc4.number_input("따라 말하기 재시도", 1, 9, int(_cfg.get("speakRetries", 3)))
    _slow = cc5.number_input("느린 발음 속도", 0.4, 1.0, float(_cfg.get("slowSpeed", 0.65)), step=0.05)
    _len = cc6.selectbox("말하기 판정 관대함", [0, 1, 2, 3],
        index=int(_cfg.get("speakLeniency", 2)),
        format_func=lambda v: {0:"0 엄격", 1:"1 보통", 2:"2 관대(기본)", 3:"3 매우 관대"}[v])
    st.caption("말하기 인식이 자꾸 실패하면 관대함을 3으로 올려보세요. 아무 소리나 통과되면 1로 낮추세요.")
    st.markdown("**별·철자 규칙** (앱 v6.4부터 적용)")
    _rstar = st.checkbox("'틀린 것만 다시'를 다 맞혀도 ⭐ 주기 (끄면 첫 판 만점일 때만 ⭐)",
                         value=bool(int(_cfg.get("retryStar", 1))))
    _smax = st.number_input("철자 퀴즈를 이 횟수만큼 못 맞히면 ⭐ 없이 다음으로 넘어가기 (0=넘어가지 않음)",
                            0, 20, int(_cfg.get("spellMaxTries", 3)))
    _child = st.text_input("아이 이름 (리포트에 표시, 비우면 폰 모델명)", value=str(_cfg.get("childName", "")),
                           max_chars=20)
    st.caption("저장하면 아이 폰이 다음에 앱을 열 때 조용히 자동 적용돼요 (아이 화면에 안내 없음). "
               "적용 확인은 각 폰의 관리자 대시보드 상단에서.")
    if st.button("⚙️ 설정 저장 → 앱에 적용", use_container_width=True):
        # 이 화면에 없는 키도 그대로 보존 → 저장할 때 다른 설정이 사라지지 않게
        body = _cjson.dumps({
            **_cfg,
            "retryStar": 1 if _rstar else 0,
            "spellMaxTries": int(_smax),
            "childName": _child.strip(),
            "batchSize": int(_batch),
            "batchStar": int(_bstar),
            "dailyStarCap": int(_cap),
            "stageMode": 1 if _stage else 0,
            "stageUnlockRatio": round(_ratio / 100, 2),
            "speakRetries": int(_retry),
            "speakLeniency": int(_len),
            "slowSpeed": round(float(_slow), 2),
            "ttsSlow": float(_cfg.get("ttsSlow", 0.45)),
            "ttsNormal": float(_cfg.get("ttsNormal", 0.8)),
            "weakFirst": int(_cfg.get("weakFirst", 7)),
        }).encode("utf-8")
        try:
            commit_files({"config.json": body}, "config: 원격 설정 변경")
            st.success("설정 저장 완료! 폰은 다음에 앱을 열 때 자동 적용됩니다.")
        except Exception as e:
            st.error(f"저장 실패: {e}")

    st.divider()
    st.markdown("#### 📲 앱 업데이트 배포")
    st.caption("앱은 소스를 올리면 GitHub 가 자동으로 만들어 배포해요 (초등·중등·관리자 3개). "
               "아래는 자동 배포가 고장 났을 때만 쓰는 비상용이에요.")
    with st.expander("📦 APK 직접 올리기 (비상용)", expanded=False):
        cur_v, cur_code = "없음", 0
        if os.path.exists("app/version.json"):
            try:
                import json as _json
                v = _json.load(open("app/version.json", encoding="utf-8"))
                cur_code = int(v.get("versionCode") or 0)
                cur_v = f"v{v.get('versionName')} (code {cur_code})"
            except Exception:
                pass
        st.caption(f"서버에 올라온 버전: {cur_v} · 버전 번호는 APK 안에서 자동으로 읽어요")

        apk = st.file_uploader("서명된 APK 파일", type=["apk"])
        info = None
        if apk:
            info = apk_info(apk.getvalue())
            if not info:
                st.error("APK 파일을 읽지 못했어요. 빌드된 .apk 파일이 맞는지 확인해 주세요.")
            else:
                st.info(f"📦 APK 안 정보: {info['package']} · v{info['versionName']} (code {info['versionCode']})")
        problem = None
        if info:
            if info["package"] != "com.wordfriend.app":
                problem = f"이 웹은 초등 앱(com.wordfriend.app) 전용이에요. 올린 APK: {info['package']}"
            elif not info["versionCode"] or info["versionCode"] <= cur_code:
                problem = (f"APK 버전 코드({info['versionCode']})가 서버({cur_code})보다 커야 폰에서 업데이트가 떠요. "
                           "build.gradle의 versionCode를 올려서 다시 빌드해 주세요.")
            if problem:
                st.error(problem)

        if st.button("📲 APK 업로드", use_container_width=True, disabled=not info or bool(problem)):
            import json as _json
            data = apk.getvalue()
            vname, vcode = info["versionName"], int(info["versionCode"])
            meta = _json.dumps({"versionCode": vcode, "versionName": vname,
                                "size": len(data)}).encode("utf-8")
            try:
                with st.spinner(f"업로드 중… ({len(data)//1024} KB)"):
                    commit_files({"app/wordfriend.apk": data, "app/version.json": meta},
                                 f"app: v{vname} (code {vcode})")
                st.success(f"업로드 완료! v{vname} (code {vcode}) — 앱에서 [관리자 → 🔄 앱 업데이트] 로 설치할 수 있어요")
            except Exception as e:
                st.error(f"GitHub 저장 실패: {e}")


# ---------- 메인 ----------

words = load_words()
st.markdown("## 🦓 단어친구")
# 휴대폰에서 옆 메뉴가 본문을 가리지 않게 위쪽 가로 메뉴로
tab = st.radio("메뉴", ["📖 단어 배우기", "🎯 퀴즈 놀이", "📊 학습 리포트", "⚙️ 단어 관리"],
               horizontal=True, label_visibility="collapsed", key="menu")
if tab.startswith("📖"):
    page_learn(words)
elif tab.startswith("🎯"):
    page_quiz(words)
elif tab.startswith("📊"):
    page_report(words)
else:
    page_admin(words)
