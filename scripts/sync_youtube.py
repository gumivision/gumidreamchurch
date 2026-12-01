"""유튜브 채널의 내용을 홈페이지로 옮긴다. GitHub Actions 가 30분마다 실행한다.

1) '게시물' 탭의 새 글 → posts/*.md (교회 소식)
   - 이미 옮긴 글은 .md 의 `source:` 줄(유튜브 게시물 주소)로 알아보고 건너뛴다.
   - 사진은 images/ 에 저장한다. 첫 장은 대표 사진, 나머지는 본문에 넣는다.
   - 날짜는 유튜브가 '3일 전'처럼 대략만 알려 주므로 그 기준으로 어림잡는다.
2) '라이브' 탭과 'Shorts' 탭 → data/youtube.json
   - 홈페이지의 '예배 영상'은 라이브 방송만, '짧은 영상'은 쇼츠만 보여 준다.
   - 목록이 바뀌었을 때만 파일을 다시 쓴다 (쓸데없는 커밋을 막는다).

사용법:
  python scripts/sync_youtube.py            # 실제로 파일을 만든다
  python scripts/sync_youtube.py --dry-run  # 무엇을 만들지 보여 주기만 한다
"""
import io, json, os, re, sys, urllib.request
from datetime import datetime, timedelta, timezone

CHANNEL_ID = 'UCHCcttgFDXkLClVeuQxNaMw'
TAB_URL = 'https://www.youtube.com/channel/' + CHANNEL_ID + '/{tab}?hl=ko&gl=KR'
POST_LINK = 'https://www.youtube.com/post/'
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POSTS_DIR = os.path.join(ROOT, 'posts')
IMAGES_DIR = os.path.join(ROOT, 'images')
DATA_FILE = os.path.join(ROOT, 'data', 'youtube.json')
KST = timezone(timedelta(hours=9))
DEFAULT_TITLE = '구미꿈이있는교회 소식'
MAX_VIDEOS = 12
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36',
    'Accept-Language': 'ko-KR,ko;q=0.9',
    'Cookie': 'CONSENT=YES+1; SOCS=CAI',  # 해외 서버에서 쿠키 동의 화면이 뜨는 것을 막는다
}

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass


def fetch(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def initial_data(tab):
    html = fetch(TAB_URL.format(tab=tab)).decode('utf-8', 'replace')
    m = re.search(r'var ytInitialData = (\{.*?\});</script>', html, re.S)
    if not m:
        raise RuntimeError(f"'{tab}' 탭에서 데이터를 찾지 못했습니다 (페이지 구조가 바뀌었을 수 있음).")
    return json.loads(m.group(1))


def find_all(obj, key):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == key:
                yield v
            yield from find_all(v, key)
    elif isinstance(obj, list):
        for v in obj:
            yield from find_all(v, key)


def runs_text(t):
    if not t:
        return ''
    if 'runs' in t:
        return ''.join(r.get('text', '') for r in t['runs'])
    return t.get('simpleText', '')


def ago_to_time(text, now):
    """'3일 전', '1주 전(수정됨)', '2개월 전' → 대략의 시각."""
    m = re.search(r'(\d+)\s*(초|분|시간|일|주|개월|달|년)', text or '')
    if not m:
        return now
    n, unit = int(m.group(1)), m.group(2)
    days = {'초': 0, '분': 0, '시간': 0, '일': n, '주': 7 * n, '개월': 30 * n, '달': 30 * n, '년': 365 * n}[unit]
    hours = n if unit == '시간' else 0
    minutes = n if unit == '분' else 0
    return now - timedelta(days=days, hours=hours, minutes=minutes)


# ---------------------------------------------------------------- 게시물 → 교회 소식
def read_posts():
    data = initial_data('posts')
    posts, seen = [], set()
    for p in find_all(data, 'backstagePostRenderer'):
        pid = p.get('postId')
        if not pid or pid in seen:
            continue
        seen.add(pid)
        images = []
        for img in find_all(p.get('backstageAttachment') or {}, 'backstageImageRenderer'):
            th = img.get('image', {}).get('thumbnails', [])
            if th:
                images.append(re.sub(r'=s\d+.*$', '=s2048', th[-1]['url']))
        posts.append({
            'id': pid,
            'text': runs_text(p.get('contentText')).strip(),
            'images': images,
            'ago': runs_text(p.get('publishedTimeText')),
        })
    return posts


def known_post_ids():
    ids = set()
    for name in os.listdir(POSTS_DIR):
        if name.endswith('.md'):
            text = open(os.path.join(POSTS_DIR, name), encoding='utf-8').read()
            ids.update(re.findall(r'youtube\.com/post/([\w-]+)', text))
    return ids


def make_title(text):
    first = next((ln.strip() for ln in text.splitlines() if ln.strip()), '')
    # "#환우를 위한 기도 #구미꿈이있는교회" → "환우를 위한 기도"
    cut_from = 1 if first.startswith('#') else 0
    pos = [m.start() for m in re.finditer(r'#', first)]
    if len(pos) > cut_from:
        first = first[:pos[cut_from]]
    clean = re.sub(r'\s+', ' ', first.replace('#', '')).strip()
    if not clean:
        return DEFAULT_TITLE
    return clean if len(clean) <= 60 else clean[:58].rstrip() + '…'


def save_image(url, out_name):
    raw = fetch(url)
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(raw)).convert('RGB')
        if im.height > 1920:
            im = im.resize((round(im.width * 1920 / im.height), 1920), Image.LANCZOS)
        im.save(os.path.join(IMAGES_DIR, out_name), 'JPEG', quality=86, optimize=True)
    except ImportError:
        open(os.path.join(IMAGES_DIR, out_name), 'wb').write(raw)


def yaml_str(s):
    return '"' + s.replace('\\', '\\\\').replace('"', '\\"') + '"'


def sync_posts(dry):
    posts = read_posts()
    known = known_post_ids()
    new = [p for p in posts if p['id'] not in known]
    print(f'[게시물] {len(posts)}개 확인, 이미 있는 글 {len(posts) - len(new)}개, 새 글 {len(new)}개')
    now = datetime.now(KST).replace(microsecond=0)
    # 화면에는 최신 글이 위에 있다. 같은 '며칠 전'끼리도 순서가 유지되도록 몇 분씩 당긴다.
    for i, p in enumerate(new):
        when = ago_to_time(p['ago'], now) - timedelta(minutes=i)
        short = p['id'][-8:]
        title = make_title(p['text'])
        print(f"  + {when:%Y-%m-%d} {title} (사진 {len(p['images'])}장)")
        if dry:
            continue
        names = []
        for k, url in enumerate(p['images']):
            name = f"yt-{when:%Y-%m-%d}-{short}{'' if k == 0 else f'-{k + 1}'}.jpg"
            save_image(url, name)
            names.append(name)
        body = (p['text'] or '').replace('<', '&lt;').replace('>', '&gt;')
        lines = ['---', f'title: {yaml_str(title)}', f'date: {when.isoformat()}']
        if names:
            lines.append(f'image: /images/{names[0]}')
        lines += [f"source: {POST_LINK}{p['id']}", '---', body, '']
        for name in names[1:]:
            lines += [f'![](/images/{name})', '']
        lines += [f"[유튜브 게시물 원문 보기]({POST_LINK}{p['id']})", '']
        fname = f"{when:%Y-%m-%d}-yt-{short}.md"
        open(os.path.join(POSTS_DIR, fname), 'w', encoding='utf-8', newline='\n').write('\n'.join(lines))


# ---------------------------------------------------------------- 라이브·쇼츠 → data/youtube.json
def read_lives():
    data = initial_data('streams')
    out, seen = [], set()
    for lk in find_all(data, 'lockupViewModel'):
        vid = lk.get('contentId')
        if not vid or vid in seen:
            continue
        meta = lk.get('metadata', {}).get('lockupMetadataViewModel', {})
        title = (meta.get('title') or {}).get('content', '').strip()
        parts = [p.get('text', {}).get('content', '') for rows in find_all(meta, 'metadataRows')
                 for row in rows for p in row.get('metadataParts', [])]
        info = ' '.join(parts)
        if re.search(r'예정|Scheduled|Premieres', info):
            continue  # 아직 시작하지 않은 예약 방송은 빼다
        seen.add(vid)
        live_now = bool(re.search(r'시청 중|watching', info))
        ago = next((p for p in parts if '전' in p), '')
        out.append({'id': vid, 'title': title, 'live': live_now, 'ago': re.sub(r'^스트리밍 시간:\s*', '', ago)})
        if len(out) >= MAX_VIDEOS:
            break
    return out


def read_shorts():
    data = initial_data('shorts')
    out, seen = [], set()
    for s in find_all(data, 'shortsLockupViewModel'):
        m = re.search(r'"videoId":\s*"([\w-]{11})"', json.dumps(s))
        if not m or m.group(1) in seen:
            continue
        seen.add(m.group(1))
        title = ((s.get('overlayMetadata') or {}).get('primaryText') or {}).get('content', '').strip()
        out.append({'id': m.group(1), 'title': title})
        if len(out) >= MAX_VIDEOS:
            break
    return out


def sync_videos(dry):
    lives, shorts = read_lives(), read_shorts()
    print(f'[영상] 라이브 {len(lives)}개, 쇼츠 {len(shorts)}개')
    if not lives and not shorts:
        print('  가져온 영상이 없어 파일을 바꾸지 않습니다.')
        return
    old = {}
    if os.path.exists(DATA_FILE):
        try:
            old = json.load(open(DATA_FILE, encoding='utf-8'))
        except Exception:
            old = {}
    # '3시간 전' 같은 글자는 매번 바뀌므로 비교에서 뺀다.
    key = lambda items: [(i['id'], i.get('title'), i.get('live')) for i in items]
    if key(old.get('lives', [])) == key(lives) and key(old.get('shorts', [])) == key(shorts):
        print('  바뀐 것 없음')
        return
    if dry:
        print('  data/youtube.json 을 새로 씁니다 (dry-run 이라 쓰지 않음)')
        return
    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    out = {'updated': datetime.now(KST).isoformat(timespec='seconds'), 'lives': lives, 'shorts': shorts}
    with open(DATA_FILE, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
        f.write('\n')
    print('  data/youtube.json 을 새로 썼습니다')


def main():
    dry = '--dry-run' in sys.argv
    failed = False
    for step in (sync_posts, sync_videos):
        try:
            step(dry)
        except Exception as e:  # 한쪽이 실패해도 다른 쪽은 계속한다
            failed = True
            print(f'!! {step.__name__} 실패: {e}')
    if failed:
        sys.exit(1)


if __name__ == '__main__':
    main()
