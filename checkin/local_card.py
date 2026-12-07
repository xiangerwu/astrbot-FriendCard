"""Draw both sides locally, in the original 800 x 504 layout coordinates."""
import base64
from functools import lru_cache
from html import unescape
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

from PIL import Image, ImageDraw, ImageFont, ImageOps

ASSETS = Path(__file__).resolve().parents[1] / "templates/checkin_themes/default"
NAVY, BLUE, MUTED = "#244b65", "#285e7c", "#53788e"


def decode(value):
    with Image.open(BytesIO(base64.b64decode(value.split(",", 1)[1]))) as im:
        return ImageOps.exif_transpose(im).convert("RGBA")


def render_card(data, size):
    width, height = size
    dark = data.get("background_dark", False)
    navy, blue, muted = ("#f1f5fa", "#e7d4a2", "#c1d1df") if dark else (NAVY, BLUE, MUTED)
    scale = height / 504
    def px(n):
        return round(n * scale)

    @lru_cache(None)
    def font(n):
        return ImageFont.truetype(str(ASSETS / "fonts/NotoSansTC-banner.woff2"), px(n))

    def box(*coords):
        return tuple(map(px, coords))

    def label(x, y, value, n, color=navy, anchor="lm", limit=0):
        value = unescape(str(value))
        face = font(n)
        if limit and face.getlength(value) > px(limit):
            while value and face.getlength(value + "…") > px(limit):
                value = value[:-1]
            value += "…"
        draw.text(box(x,y), value, font=face, fill=color, anchor=anchor)

    def panel(x,y,w,h):
        layer = Image.new("RGBA",box(w,h))
        ImageDraw.Draw(layer).rounded_rectangle((0,0,layer.width-1,layer.height-1), px(14),
            fill=(20,29,40,220) if dark else (255,255,255,200),outline="#bad9e9",width=px(2))
        card.alpha_composite(layer,box(x,y))

    side = round(width * 1500 / 3080)
    dims = (side,height)
    canvas = Image.new("RGBA",size)
    bg = decode(data["artwork_url"]) if data.get("artwork_url") else Image.open(ASSETS/"ocean-banner.webp").convert("RGBA")
    ocean = ImageOps.fit(bg,dims,centering=(1,.5))
    mask = Image.new("L",dims)
    bounds = (0,0,side-1,height-1)
    ImageDraw.Draw(mask).rounded_rectangle(bounds,px(30),fill=255)
    def finish(offset):
        draw.rounded_rectangle(bounds,px(30),outline="#a4c7da",width=px(2))
        card.putalpha(mask)
        canvas.paste(card,(offset,0))

    white = Image.new("RGBA",dims,"#101923" if dark else "white")
    gradient = Image.linear_gradient("L").rotate(90).resize(dims)
    card = Image.composite(white,ocean,gradient.point(lambda v: (140-v*.35) if dark else (209-v*.37)))
    draw = ImageDraw.Draw(card)
    label(30,39,"小鯨魚朋友卡",24,blue)
    label(194,42,"FRIEND CARD",12,muted)
    label(772,40,data["date_label"],19,muted,"rm")
    draw.line(box(28,63,772,63),fill="#aacbdd",width=px(1))
    draw.ellipse(box(26,86,266,326),fill="#d9ecf7",outline="white",width=px(6))
    if data.get("avatar_url"):
        avatar = ImageOps.fit(decode(data["avatar_url"]),box(228,228))
        circle = Image.new("L",avatar.size)
        ImageDraw.Draw(circle).ellipse((0,0,avatar.width-1,avatar.height-1),fill=255)
        avatar.putalpha(Image.composite(avatar.getchannel("A"), Image.new("L", avatar.size), circle))
        card.alpha_composite(avatar,box(32,92))
    else:
        draw.ellipse(box(113,136,179,202),fill="#789db4")
        draw.rounded_rectangle(box(83,205,209,278),px(35),fill="#789db4")
    label(292,103,data["username"],32,limit=480)
    signed = data["checkin_state"] in ("signed","duplicate")
    rice = ("+" if signed else "") + str(data["coins_reward"])
    for x,title,value,note in [(292,"累積天數",str(data["total_days"])+" 天",f"連續 {data['streak_days']} 天"),
                               (524,"白飯",rice,f"總共 {data['coins_total']}")]:
        panel(x,144,218,112)
        for y,v,n,c in [(167,title,24,navy),(204,value,32,navy),(238,note,18,muted)]:
            label(x+109,y,v,n,c,"mm",206)
    label(292,294,"好感",27)
    label(366,294,data["affection_level_label"],28,blue if dark else "#347a9d")
    label(772,294,data["affection_level"],19,muted,"rm",205)
    draw.rounded_rectangle(box(292,319,774,337),px(9),fill="#dcebf3",outline="#a7c9dc")
    fill = round(480*data["affection_progress"]/100)
    if fill:
        draw.rounded_rectangle(box(293,320,293+fill,336),px(8),fill="#549ec5")
    panel(26,362,500,124)
    label(44,384,"今日問候",18,muted)
    msg = unescape(data["greeting"]).replace("\n"," ")
    split = 0
    while split<len(msg) and font(25).getlength(msg[:split+1])<=px(462):
        split += 1
    label(44,419,msg[:split],25)
    label(44,453,msg[split:],25,limit=462)
    panel(544,362,230,124)
    if data.get("checkin_stamp"):
        stamp = Image.new("RGBA",box(190,60))
        ink = ImageDraw.Draw(stamp)
        red = "#ffaaa0" if dark else "#b3443e"
        for margin in (3,6):
            ink.rounded_rectangle(box(margin,margin,190-margin,60-margin),px(5),outline=red,width=px(1.5))
        ink.text(box(95,29),data["checkin_stamp"],fill=red,font=font(28),anchor="mm")
        rotated = stamp.rotate(6,Image.Resampling.BICUBIC,expand=True)
        card.alpha_composite(rotated,(px(659)-rotated.width//2,px(405)-rotated.height//2))
        label(659,460,"今日好感 +"+data["affection_reward_label"] if signed else "請稍後再試",20,muted,"mm")
    finish(0)
    card = Image.new("RGBA",dims,"#101923" if dark else "#eef8ff")
    card.alpha_composite(ocean,(0,px(65)))
    card = Image.composite(white,card,Image.linear_gradient("L").resize(dims).point(lambda v:max(20,166-v*.88)))
    draw = ImageDraw.Draw(card)
    label(34,42,"成就",26,blue)
    badges = data.get("friend_achievements") or []
    from math import sqrt
    slot_size = px(126)
    blank = Image.new("RGBA", (1024, 1024))
    outline = ImageDraw.Draw(blank)
    r = 418 / sqrt(3)
    points = [(0,-r),(209,-r/2),(209,r/2),(0,r),(-209,r/2),(-209,-r/2)]
    for (a,b),(c,d) in zip(points,points[1:]+points[:1]):
        for j in range(6):
            start = j / 6
            end = (j + 0.65) / 6
            outline.line([(512+2*(a+(c-a)*t),512+2*(b+(d-b)*t)) for t in (start,end)],
                         fill=blue,width=8)
    for i in range(5):
        icon = decode(badges[i]["image"]) if i<len(badges) and badges[i].get("image") else blank
        badge = ImageOps.contain(icon,(slot_size,slot_size),Image.Resampling.LANCZOS)
        card.alpha_composite(badge,(side//2+(i-2)*px(156)-badge.width//2,px(141)-badge.height//2))
    panel(30,250,370,232)
    label(49,281,"每日白飯產量",26,blue)
    label(215,376,f"{data['daily_rice_production']}/日",54,navy,"mm")
    label(768,441,"背景階級｜"+data.get("background_tier", "基礎款"),27,blue,"rm")
    finish(width-side)
    with NamedTemporaryFile(suffix=".png",delete=False) as out:
        canvas.save(out,format="PNG",compress_level=3)
        return out.name
