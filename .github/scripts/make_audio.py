"""빠진 발음 MP3 만들기 (GitHub Actions 에서 실행).
단어(words.csv) · 칭찬(PRAISES) · 예문(examples.json) 중 audio/<slug>.mp3 가 없는 것만 edge-tts 로 만든다.
파일 이름 규칙(slug)과 목소리(VOICES[0])는 streamlit_app.py 에 있는 것을 그대로 읽어 써서, 관리 웹과 어긋나지 않게 한다."""
import ast, asyncio, csv, json, os, re, sys

SRC = open("streamlit_app.py", encoding="utf-8").read()
tree = ast.parse(SRC)
ns = {"re": re}
for node in tree.body:
    if isinstance(node, ast.FunctionDef) and node.name == "slug":
        exec(compile(ast.Module([node], []), "slug", "exec"), ns)
    if isinstance(node, ast.Assign) and any(getattr(t, "id", "") in ("VOICES", "PRAISES") for t in node.targets):
        exec(compile(ast.Module([node], []), "const", "exec"), ns)
slug, VOICE, PRAISES = ns["slug"], ns["VOICES"][0], ns["PRAISES"]

texts = []
with open("words.csv", encoding="utf-8") as f:
    for row in csv.reader(f):
        if row and row[0].strip() and row[0].strip() != "en":
            texts.append(row[0].strip())
texts += PRAISES
if os.path.exists("examples.json"):
    for v in json.load(open("examples.json", encoding="utf-8")).get("examples", {}).values():
        if v.get("en"):
            texts.append(v["en"])

todo = sorted({t for t in texts if t and not os.path.exists(f"audio/{slug(t)}.mp3")})
print(f"발음 파일이 없는 것: {len(todo)}개")
if not todo:
    sys.exit(0)

import edge_tts
os.makedirs("audio", exist_ok=True)


async def one(t, sem):
    async with sem:
        for attempt in range(3):
            try:
                await edge_tts.Communicate(t, VOICE).save(f"audio/{slug(t)}.mp3")
                if os.path.getsize(f"audio/{slug(t)}.mp3") > 500:
                    return True
            except Exception as e:
                print("다시 시도:", t, type(e).__name__)
                await asyncio.sleep(2 * (attempt + 1))
        if os.path.exists(f"audio/{slug(t)}.mp3"):
            os.remove(f"audio/{slug(t)}.mp3")
        print("실패:", t)
        return False


async def main():
    sem = asyncio.Semaphore(6)
    ok = await asyncio.gather(*(one(t, sem) for t in todo))
    print(f"만든 것: {sum(ok)}/{len(todo)}")

asyncio.run(main())
