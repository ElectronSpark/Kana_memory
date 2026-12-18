"""Illustrate role, branch, place and movement relationships from the catalogue."""

import math
import re

from .lesson_art import omitted_prefix_width
from .lesson_art_places import (
    BLUE, GREEN, INK, LAVENDER, MINT, MUTED, ORANGE, SKY, SKIN, WARM, WHITE,
    _book, _building, _path, _person, _station, _tree,
)
from .lesson_diagram_scene import wrapped_lines


KINDS = frozenset({"roles", "branch", "space", "route"})
GREY = "#718580"
EDGE = "#78958D"
FLOOR = "#E9E9DF"
WOOD = "#B17E56"
HAIR = ("#49352E", "#263D52", "#584537")
SHIRTS = ("#277265", "#535E96", "#A45C41")

_JAPANESE_PARTICLES = frozenset("が に を で の は と へ も から まで ね よ ば ても な か".split())
# These are complete catalogue phrases. Retain the original surface form and
# highlight known boundaries without interpreting kana inside other words.
_MARKED_PHRASES = (
    "テレビ|が|ある", "テレビ|を|見る", "ラジオ|を|つける", "ラジオ|を|聞く",
    "机|に|上がる", "値段|が|上がる", "値段|を|下げる", "頭|を|下げる",
    "車|に|注意する", "学生|に|注意する", "薬|を|飲む", "塗り薬|を|塗る",
    "魚|が|いる", "魚|を|食べる", "先生|が|怖い", "誰|が|来た？", "友達|が|来た",
    "安全|な|場所", "安全|に|運転する", "静か|な|部屋", "静か|に|話す",
    "簡単|な|テスト", "簡単|に|説明する", "何|を", "何|を|買いますか",
    "先生|は", "妹|が", "本|を", "音楽|が", "友達|と", "映画|を|見る",
    "料理|を|作る", "耳|で|聞く", "家族|に|連絡する", "店|の|名前|を|伝える",
    "お金|を|出す", "本|を|くださる", "図書館|に|行く", "お金|を|渡す",
    "野菜|を|売る", "鍵|は|ここです|よ", "一緒|に|行きません|か", "先生|に|質問する",
    "意見|を|申し上げる", "注文|を|伝える", "内容|を|報告する", "時間|を|問い合わせる",
    "映画|に|誘う", "料理|を|頼む", "友達|に|言う", "英語|で|書く", "これ|を|見る",
    "ペン|を|使う", "言葉|を|説明する", "友達|に|説明する", "料理|を|任せる",
    "鞄|を|見せる", "チーム|に|入る", "チーム|に|属する", "家族|で|テーブル|を|囲む",
    "スーパー|で|買い物|を|する", "ノート|に|書く", "会社|で|働く", "海|で|遊ぶ",
    "銀行|で|お金|を|下ろす", "公園|に|いる", "紙|に|書く", "病院|に|いる",
    "部屋|で|勉強する", "写真|を|アルバム|に|入れる", "カーペット|を|敷く",
    "椅子|を|机|に|寄せる", "地図|を|手元|に|置く", "荷物|が|鞄|に|収まる",
    "公園|は|川|に|接する", "椅子|に|鞄|を|乗せる", "買い|に|行く",
    "駅|まで|案内する", "机|を|移す", "荷物|を|運ぶ", "駅|へ|行く", "駅|を|過ぎる",
    "学校|へ|行く", "駅|に|近づく", "家族|が|来る", "兄|が|行く",
    "飲み物|を|持ち込む", "自転車|で", "服|を|取り込む", "駅|を|出発する",
    "地図|で|調べる", "電車|で|行く", "彼女|が|逃げる", "プレゼント|が|届く",
    "飛行機|で", "本|を|戻す", "旅行|に|行く", "山|を|越える", "入口|から|どく",
    "地図|を|引き出す", "会社|に|向かう", "財布|が|落ちる", "お金|を|貯める",
    "事故|を|起こしかねない", "押す|と", "椅子|から|立つ", "入口|に|立つ",
    "テーブル|を", "パーティー|に|行く", "水|だけ|飲む",
)
_TOKENS = {"".join(phrase.split("|")): phrase.split("|") for phrase in _MARKED_PHRASES}
_OMITTED_AGENTS = frozenset({
    "先生に質問する", "意見を申し上げる", "注文を伝える", "店の名前を伝える",
    "お金を渡す", "料理を任せる", "内容を報告する", "映画に誘う", "料理を頼む",
    "家族に連絡する", "友達に言う", "スーパーで買い物をする", "会社で働く",
    "チームに属する", "部屋で勉強する",
})


def _tokens(text):
    parts = _TOKENS.get(text, [text])
    return [{"text": part, "particle": True} if part in _JAPANESE_PARTICLES or part == "だけ" else part
            for part in parts]


def _phrase(art, text):
    if text:
        if text in _TOKENS or text in _JAPANESE_PARTICLES:
            tokens = _tokens(text)
            if text in _OMITTED_AGENTS:
                first = tokens[0] if isinstance(tokens[0], dict) else {"text": tokens[0]}
                tokens[0] = {**first, "omitted_subject": True, "omitted_particle": "は"}
            art.sentence(tokens, 19)
        else:
            art.label(text, 17, GREEN, True)


def _lines(art, text, width, size):
    scale = art.w / 340
    return [part for line in text.splitlines()
            for part in wrapped_lines(line, width, size, lambda s, z: art.measure(s, z*scale)/scale)]


def _text(art, text, width, size, color=INK, bold=False):
    size *= min(1.25, art.fs/14)
    return _lines(art, text, width, size), size, color, bold


def _node(art, node, width, focus=False):
    surface, separator, reading = node["text"].partition("：")
    has_reading = separator and re.fullmatch(r"[ぁ-ゖァ-ヺー]+", reading)
    return [*([_text(art, reading, width, 12, GREEN)] if has_reading else []),
            _text(art, surface if has_reading else node["text"], width, 16, GREEN if focus else INK, True),
            *([_text(art, node["detail"], width, 12, MUTED)] if node.get("detail") else [])]


def _height(block):
    return sum(len(lines)*size*1.28 for lines, size, _, _ in block)


def _write(p, x, top, block):
    for lines, size, color, bold in block:
        for line in lines:
            p.text(x, top + size, line, size, color, bold)
            top += size*1.28


_ICON_WORDS = (
    ("station", "车站|駅|到站|前一站"),
    ("school", "教室|会議室|学校|大学|图书馆|図書館"),
    ("office", "会社|银行|銀行|企业|店方|レジ"),
    ("house", "古い家|新しい家|家或|家|住处|房子|住宅|房间|部屋|店"),
    ("hospital", "病院|医院"),
    ("park", "公園|公园"),
    ("plane", "飛行機|飞机|空港|航班"),
    ("train", "電車|电车|列车"),
    ("bike", "自転車|自行车"),
    ("mountain", "山"),
    ("map", "地図|地图"),
    ("book", "この本|本を|本が|本の|书|アルバム|資料"),
    ("paper", "書類|手紙|信件|递来的纸|紙|ノート|字|写下|通知|予定|计划|規则|制度|约定|说明"),
    ("photo", "写真|照片"),
    ("parcel", "プレゼント|礼物|包裹|贈物|荷物"),
    ("money", "お金|付钱|钱|付款|価格|价格|値段"),
    ("bag", "鞄|財布|行李|钱包"),
    ("desk", "桌|テーブル|机を|机に"),
    ("chair", "椅子|座位"),
    ("door", "入口|门|ドア"),
    ("pen", "ペン|筆|钢笔"),
    ("spoon", "スプーン|汤匙|勺"),
    ("knife", "ナイフ|餐刀|切る"),
    ("computer", "コンピューター|计算机|电脑"),
    ("umbrella", "雨伞|傘"),
    ("key", "鍵|钥匙"),
    ("flower", "花"),
    ("food", "料理|菜品|食品|食物|野菜|薬|蛋糕"),
    ("fish", "魚|鱼"),
    ("shirt", "服|晾衣"),
    ("bottle", "飲み物|水"),
    ("rain", "下雨|大雨|明日は雨"),
    ("sound", "声|音|聞く"),
    ("radio", "ラジオ|广播|收音机"),
    ("screen", "映画|テレビ|节目"),
    ("person", "人|学生|先生|甲|乙|丙|说话者|行动者|学习者|使用者|听者|味方|私|自己|"
               "我|你|彼|他|对方|相手|友達|友人|朋友|父|母|兄|妹|子供|孩子|成人|儿童|医生|医者|"
               "参加者|受访者|记者|上级|顾客|店員|职员|成员|老师|孩子|听き手|聞き手|转述者"),
)
_PERSON_ROLES = ("付款者", "收款方", "接收者", "给予者", "做事者", "寄件人", "购买者", "持有者",
                 "提问者", "接替", "担当者", "说明者", "点单者", "举办者", "听话人", "收信者", "保管人",
                 "妈妈", "爸爸", "店員", "店员", "允许者", "表达者")
_PEOPLE = _PERSON_ROLES + ("家族", "家人", "同伴", "その他", "各处的人")
_EXACT_ICONS = {"我": "person", "自己": "person", "汇报的人": "person", "本": "book",
                "听的人": "person", "海": "sea", "川": "sea", "木": "tree", "葉": "leaf",
                "雨": "rain", "机": "desk", "机器停止": "machine"}


def _icon_name(text):
    if text in _EXACT_ICONS:
        return _EXACT_ICONS[text]
    if text.endswith(("的人", "的人们")) or any(mark in text for mark in _PEOPLE):
        return "person"
    for icon, choices in _ICON_WORDS:
        if any(mark in text for mark in choices.split("|")):
            return icon
    return None


def _glyph(p, kind, x, y, s=1, index=0):
    """Draw an object around its visual centre in unscaled scene coordinates."""
    if not kind:
        return
    if kind == "person":
        i = index % len(SHIRTS)
        _person(p, x, y - s*14, s, SHIRTS[i], HAIR[i])
        return
    if kind in {"house", "school", "office", "hospital"}:
        _building(p, x, y + 21*s, kind, s*.7)
        return
    if kind == "station":
        _station(p, x - 36*s, y - 27*s, "駅", .39*s)
        return
    if kind == "book":
        _book(p, x, y, s*1.15)
        return
    if kind in {"park", "tree", "leaf"}:
        if kind == "park":
            p.oval(x, y + 21*s, 26*s, 5*s, "#D4E7CE")
            _tree(p, x - 10*s, y + 19*s, .65*s)
            _tree(p, x + 12*s, y + 21*s, .47*s)
        elif kind == "tree":
            _tree(p, x, y + 22*s, .95*s)
        else:
            p.oval(x, y, 16*s, 9*s, "#76A77B")
            p.line(x - 15*s, y + 3*s, x + 16*s, y - 3*s, GREEN, 1.3*s)
        return

    def rect(dx, dy, w, h, fill, stroke=None, r=0):
        p.rect(x + dx*s, y + dy*s, w*s, h*s, fill, stroke, r*s)

    def poly(points, fill, stroke=None):
        p.poly([(x + dx*s, y + dy*s) for dx, dy in points], fill, stroke)

    def line(x1, y1, x2, y2, color=INK, weight=1.5):
        p.line(x + x1*s, y + y1*s, x + x2*s, y + y2*s, color, weight*s)

    def oval(dx, dy, rx, ry, fill):
        p.oval(x + dx*s, y + dy*s, rx*s, ry*s, fill)

    if kind in {"paper", "photo", "map"}:
        rect(-21, -16, 42, 32, WHITE if kind != "map" else "#E0EDCF", GREY, 3)
        if kind == "photo":
            poly([(-17, 11), (-8, -4), (0, 4), (9, -7), (17, 11)], "#7BA888")
            oval(10, -9, 3.5, 3.5, "#E5A352")
        elif kind == "map":
            line(-18, -10, 18, 10, "#BED0B4", 3)
            line(-9, 16, 6, -12, "#A4C8D9", 3)
            poly([(8, 0), (19, 0), (13.5, 9)], ORANGE)
            oval(13.5, -1, 5.5, 5.5, ORANGE)
        else:
            for dy, end in [(-8, 13), (0, 9), (8, 1)]:
                line(-12, dy, end, dy, GREY)
    elif kind in {"parcel", "bag", "money"}:
        if kind == "money":
            rect(-21, -13, 40, 26, "#A9CFAB", GREEN, 3)
            oval(-1, 0, 7, 7, "#6B9D79")
            oval(-1, 0, 4.8, 4.8, "#D2E7BF")
            line(-14, -6, -10, -6, GREEN)
            line(10, 6, 14, 6, GREEN)
        elif kind == "parcel":
            poly([(-21, -9), (-8, -16), (21, -11), (10, -4)], "#EFC48D", WOOD)
            poly([(-21, -9), (10, -4), (10, 18), (-21, 13)], "#DAA16D", WOOD)
            poly([(10, -4), (21, -11), (21, 11), (10, 18)], "#B37E57", WOOD)
            rect(-10, -6, 7, 11, "#FFE6B2")
        else:
            rect(-8, -17, 16, 9, "#95684D", r=4)
            rect(-5, -15, 10, 5, WHITE, r=2)
            rect(-22, -9, 44, 26, "#B28869", "#775344", 5)
            line(-18, 2, 18, 2, "#E7C29E", 2)
            rect(-4, 0, 8, 6, "#F2D08B", r=1)
    elif kind in {"chair", "desk", "door", "enter", "leave", "computer", "screen", "program", "radio",
                  "machine", "switch", "airport", "platform", "clothesline"}:
        _furniture(kind, rect, poly, line, oval)
    elif kind in {"rain", "sound", "sea"}:
        _environment(kind, poly, line, oval)
    elif kind in {"bike", "plane", "train", "mountain"}:
        _transport(kind, rect, poly, line, oval)
    else:
        _handheld(kind, rect, poly, line, oval)


def _furniture(kind, rect, poly, line, oval):
    if kind == "chair":
        rect(-15, -23, 9, 28, "#D7AF83", WOOD, 2)
        poly([(-17, 0), (9, 0), (15, 7), (-10, 7)], "#E0BC92", WOOD)
        line(-11, 7, -11, 21, WOOD, 3)
        line(12, 7, 12, 21, WOOD, 3)
        line(-16, 2, -17, 15, WOOD, 2)
    elif kind == "desk":
        for x in (-20, 20):
            line(x, -2, x, 20, WOOD, 3)
        poly([(-25, -2), (-15, -11), (24, -11), (15, -2)], "#F4C995", WOOD)
        poly([(-25, -2), (15, -2), (15, 4), (-25, 4)], "#C69365", WOOD)
    elif kind in {"enter", "leave"}:
        rect(-13, -24, 30, 47, "#B6886E", "#785E53", 2)
        rect(-9, -20, 22, 43, "#C5D9D8", GREY)
        poly([(-9, -20), (6, -15), (6, 13), (-9, 23)], "#E3BF9C", WOOD)
        oval(2, 0, 1.8, 1.8, WOOD)
        start, end = (-26, 23) if kind == "enter" else (23, -26)
        wing = end - (7 if kind == "enter" else -7)
        line(start, 25, end, 25, GREEN, 2.6)
        line(wing, 21, end, 25, GREEN, 2.5)
        line(wing, 29, end, 25, GREEN, 2.5)
    elif kind == "door":
        rect(-16, -23, 32, 46, "#B6886E", "#785E53", 2)
        rect(-12, -19, 24, 42, "#E3BF9C", WOOD)
        oval(7, 3, 2, 2, "#824F31")
    elif kind == "switch":
        rect(-15, -22, 30, 44, "#EDEBE1", GREY, 4)
        rect(-9, -10, 18, 20, "#D5D8CE", "#7F9190", 3)
        poly([(-7, -7), (7, -7), (5, 3), (-5, 3)], "#FCFBF3", GREY)
        oval(0, 5, 3.3, 3.3, "#A15F45")
    elif kind == "machine":
        teeth = []
        for tooth in range(8):
            for part, radius in enumerate((16, 21, 21, 16)):
                angle = (tooth + part/4)*math.tau/8
                teeth.append((math.cos(angle)*radius, math.sin(angle)*radius))
        poly(teeth, "#96AEB4", "#48646B")
        oval(0, 0, 8, 8, "#48646B")
        oval(0, 0, 4.5, 4.5, "#E9F1F0")
        line(14, 18, 27, 18, ORANGE, 3)
    elif kind == "radio":
        line(7, -11, 18, -25, "#465F69", 2)
        rect(-24, -11, 48, 29, "#C39A73", "#755C4A", 5)
        oval(-12, 3, 8, 8, "#64574D")
        oval(-12, 3, 5, 5, "#907963")
        rect(1, -5, 17, 6, "#E8E7CA", GREY, 2)
        oval(10, 9, 4, 4, "#785A48")
    elif kind == "program":
        rect(-24, -16, 48, 32, "#45586E", INK, 3)
        rect(-15, -11, 30, 22, LAVENDER, r=2)
        poly([(-3, -7), (8, 0), (-3, 7)], BLUE)
        for x in (-21, 17):
            for y in (-10, -2, 6):
                rect(x, y, 4, 4, WHITE, r=1)
    elif kind == "airport":
        rect(-27, -5, 49, 28, "#DCEAE7", GREY, 2)
        rect(-5, -22, 12, 17, "#A7C0C1", "#58777E", 2)
        rect(-9, -27, 20, 9, "#507988", "#345866", 2)
        poly([(-27, -2), (-20, -10), (22, -10), (28, -2)], "#68949C", "#476B72")
        for x in (-21, -7, 8):
            rect(x, 3, 11, 13, "#83ADBC", "#58777E", 1)
        line(-27, 23, 27, 23, GREY, 2.4)
    elif kind == "platform":
        rect(-22, -1, 44, 22, "#EAF1EF", GREY, 2)
        rect(-10, 3, 20, 18, "#78A7AE", "#466A74", 1)
        line(0, 4, 0, 20, "#EDF5F4", 1.8)
        rect(-23, -1, 4, 23, "#466A74", r=1)
        rect(19, -1, 4, 23, "#466A74", r=1)
        poly([(-29, 1), (-18, -9), (19, -9), (28, 1)], "#67939A", "#476B72")
        rect(-10, -20, 22, 15, GREEN, WHITE, 2)
        line(-25, 22, 26, 22, "#D7A938", 2.5)
        line(-27, 25, 28, 25, GREY, 2)
    elif kind == "clothesline":
        line(-23, -15, -23, 18, WOOD, 2.7)
        line(23, -15, 23, 18, WOOD, 2.7)
        line(-23, -14, 0, -9, GREY)
        line(0, -9, 23, -14, GREY)
    else:
        rect(-23, -17, 46, 31, "#526B75", INK, 3)
        rect(-19, -13, 38, 22, "#A4D0DA" if kind == "computer" else "#D8E4F5", r=2)
        line(-10, 19, 10, 19, "#526B75", 4)
        line(0, 13, 0, 19, "#526B75", 4)
        if kind == "screen":
            poly([(-4, -9), (6, -3), (-4, 3)], BLUE)


def _environment(kind, poly, line, oval):
    if kind == "rain":
        for x, y in [(-11, -5), (-2, -11), (10, -6)]:
            oval(x, y, 12, 9, "#8DA8B9")
        for x in (-12, 0, 12):
            line(x, 7, x - 4, 16, BLUE, 2.2)
    elif kind == "sound":
        poly([(-18, -6), (-10, -6), (0, -14), (0, 14), (-10, 6), (-18, 6)], BLUE)
        for dx, dy in ((6, 6), (12, 10), (17, 14)):
            line(dx, -dy, dx + 3, 0, BLUE, 1.8)
            line(dx + 3, 0, dx, dy, BLUE, 1.8)
    else:
        poly([(-24, 7), (-13, 1), (-4, 7), (6, 1), (17, 7), (24, 4), (24, 18), (-24, 18)], "#7EBBCC")
        line(-17, 12, -7, 12, WHITE, 1.5)
        line(3, 14, 14, 14, WHITE, 1.5)


def _transport(kind, rect, poly, line, oval):
    if kind == "mountain":
        poly([(-28, 18), (-1, -22), (28, 18)], "#8FBB97", GREEN)
        poly([(-10, -8), (-1, -22), (9, -8), (0, -11), (-4, -6)], WHITE)
    elif kind == "plane":
        poly([(-26, 0), (-13, -2), (-19, -12), (-13, -12), (-1, -3), (8, -3), (5, -19),
              (12, -19), (21, -3), (28, 0), (22, 3), (11, 3), (0, 15), (-7, 15), (-2, 3),
              (-25, 3)], "#D5EAF1", BLUE)
    elif kind == "bike":
        for x in (-16, 16):
            oval(x, 7, 10, 10, BLUE)
            oval(x, 7, 7.5, 7.5, WHITE)
        for start, end in [((-16, 7), (-7, -7)), ((-7, -7), (5, 7)),
                           ((5, 7), (-16, 7)), ((5, 7), (12, -9)), ((12, -9), (16, 7))]:
            line(*start, *end, GREEN, 1.7)
        line(8, -9, 17, -9, BLUE, 1.7)
        line(-12, -9, -4, -9, BLUE, 1.7)
    else:
        line(-21, 20, 21, 20, GREY, 2)
        line(-16, 24, 16, 24, GREY, 2)
        rect(-20, -19, 40, 35, "#D8E7E8", "#4A6975", 6)
        rect(-15, -14, 30, 15, "#395B71", r=3)
        rect(-20, 3, 40, 5, "#428770")
        for x in (-11, 11):
            oval(x, 11, 2.8, 2.8, "#E3A953")


def _handheld(kind, rect, poly, line, oval):
    if kind in {"pen", "spoon", "knife"}:
        line(-13, 15, 7, -8, GREEN, 5)
        if kind == "spoon":
            oval(10, -11, 7, 8, "#A5BAC2")
        elif kind == "knife":
            poly([(3, -4), (14, -23), (18, -18), (17, -9), (8, -3)], "#C0D3D9", GREY)
        else:
            poly([(6, -9), (14, -16), (12, -6)], "#E4C28A", WOOD)
    elif kind == "umbrella":
        poly([(-24, 0), (-18, -9), (-8, -16), (0, -18), (10, -15), (19, -8), (24, 0)], "#7B9CC6", BLUE)
        line(0, -17, 0, 18, BLUE, 2.2)
        line(0, 18, 7, 18, BLUE, 2.2)
    elif kind == "key":
        oval(-11, -2, 9, 9, "#C99243")
        oval(-11, -2, 4, 4, WHITE)
        line(-3, -2, 17, 7, "#C99243", 5)
        line(8, 3, 6, 10, "#C99243", 3)
        line(15, 6, 13, 13, "#C99243", 3)
    elif kind == "flower":
        line(-5, 18, 2, -5, GREEN, 2.7)
        oval(-5, 5, 6, 3, "#75A97E")
        for x, y in [(-5, -7), (0, -14), (8, -11), (11, -3), (2, 1)]:
            oval(x, y, 5.8, 5.8, "#E7ADAC")
        oval(3, -7, 4, 4, "#E5A659")
    elif kind == "fish":
        oval(-2, 0, 16, 9, "#8AB1C6")
        poly([(10, 0), (23, -9), (23, 9)], "#5D93A8")
        oval(-11, -1, 1.6, 1.6, INK)
    elif kind == "food":
        oval(0, 6, 23, 9, "#B5C3BD")
        oval(0, 4, 20, 7, WHITE)
        for x, color in [(-9, "#93AA62"), (0, "#D99559"), (9, "#AC7C4B")]:
            oval(x, 1, 6, 4, color)
    elif kind == "shirt":
        poly([(-7, -15), (-15, -13), (-24, -3), (-17, 4), (-12, 0), (-12, 16),
              (12, 16), (12, 0), (17, 4), (24, -3), (15, -13), (7, -15)], "#8DB5A0", GREEN)
        line(-6, -14, 0, -8, WHITE, 1.7)
        line(0, -8, 6, -14, WHITE, 1.7)
    elif kind == "bottle":
        rect(-6, -19, 12, 10, "#5C88A2", r=2)
        rect(-10, -11, 20, 32, "#BFE1E6", BLUE, 4)
        rect(-9, -1, 18, 12, "#EAF2DC", r=2)
    elif kind == "ointment":
        poly([(-18, -13), (17, -8), (17, 8), (-18, 13)], "#E8F1EC", GREEN)
        rect(15, -6, 9, 12, "#6E9D88", GREEN, 2)
        poly([(-14, 4), (11, 4), (11, 8), (-14, 12)], "#77A992")
        line(-16, -11, -16, 11, GREY, 1.8)
        line(-9, -4, 8, -2, GREEN, 1.4)


_TRANSFERS = {
    "付钱的方向": ("money",),
    "礼物从给予者传向接收者": ("parcel",),
    "尊长把东西给我": ("book",),
    "别人给我方": ("book",),
    "从上一代传到下一代": ("office",),
    "把交来的东西接到手中": ("paper",),
    "从给出一方看": ("flower",),
    "去图书馆借书": ("book", None),
    "把包裹寄向对方": ("parcel",),
    "东西从自己移向对方": ("money",),
    "付钱购买": ("money", "parcel"),
    "东西从卖方到买方": ("food",),
    "从收到一方看": ("book",),
    "东西交到保管人手里": ("key",),
    "信件传向对方": ("paper",),
    "让对方看": ("bag",),
}
_DIALOGUE = frozenset({
    "邀请听者共同确认", "把信息主动给听者", "谦让动作朝向谁", "动作对象受到尊重",
    "邀请对方共同参与", "先询问，再获得许可", "郑重表达面向听者", "请求指向对方行动",
    "谁说哪一句", "提供与接受建议", "同一采访的两方", "谁给许可，谁得到许可",
    "把疑问提出给对方", "谦让：向上陈述", "称呼老师", "把所需商品或菜品告诉店方",
    "向谁汇报", "询问与答复", "说明这是朋友", "邀请发向对方", "请求发向对方",
    "双方交换想法", "和朋友交谈", "说话人、听的人与内容", "出门时的一来一回",
    "消息传向对方", "向对方联络", "把自己的感受传达出去",
})
_SPEECH_PATHS = frozenset({
    "把来源中的消息转述", "消息经转述到听者", "信息经由中间渠道", "消息从来源传到听者",
    "引用信息的传递", "谁发出的声音", "环境中的声响",
})
_UNCERTAIN = ("可能", "风险", "反事实", "预期", "假设", "不直接", "未保证", "受限制",
              "无余裕", "放弃", "无效", "不能直接", "危うく", "无法进行", "不可行", "仍未排除")
_BRANCH_OBJECTS = {
    "操作触发规律性结果": ("switch", "door"),
    "按典型存在对象分流": (None, "desk", "person"),
    "一份份发给多人": ("person", "person", "person", "person"),
    "起身与站在某处": (None, "chair", "door"),
    "进门与离开都说": (None, "enter", "leave"),
    "看搭配分清所指": (None, "screen", "program"),
    "设备与广播内容": (None, "radio", "sound"),
    "剂型决定服用动作": (None, "bottle", "ointment"),
    "同一词在两个场景中": (None, "fish", "food"),
    "同一汉字在不同词中": ("mountain", None, None),
}


def _nodes_block(art, nodes, width, focus):
    return [_node(art, node, width, index == focus) for index, node in enumerate(nodes)]


def _edge_spec(art, edge, width, size=13):
    text = edge.get("text")
    return [_text(art, text, width, size, INK, True)] if text else []


def _speech_cells(art, text):
    size = 13*min(1.25, art.fs/14)
    scale = art.w/340
    groups = []
    for item in _tokens(text):
        is_particle = isinstance(item, dict)
        word = item["text"] if is_particle else item
        width = art.measure(word, size*scale)/scale + (size*.44 + 3 if is_particle else 0)
        if is_particle and groups:
            groups[-1].append((word, width, is_particle))
        else:
            groups.append([(word, width, is_particle)])
    if text in _OMITTED_AGENTS:
        groups[0].insert(0, ("", omitted_prefix_width(size, "は"), False))
    rows = [[]]
    for group in groups:
        if rows[-1] and sum(cell[1] for cell in rows[-1] + group) > 118:
            rows.append([])
        rows[-1].extend(group)
    return rows, size


def _write_speech(p, x, top, speech):
    rows, size = speech
    for row in rows:
        left = x - sum(cell[1] for cell in row)/2
        for word, width, particle in row:
            center = left + width/2
            if not word:
                p.omitted_subject(center, top + size, size, "は")
            elif particle:
                p.badge(center, top + size*.68, word, size, strong=False)
            else:
                p.text(center, top + size, word, size, INK, True)
            left += width
        top += size*1.28


def _uncertain(edge):
    return edge.get("dashed") or any(word in edge.get("text", "") for word in _UNCERTAIN)


def _edge_line(p, edge, a, b, tone=GREEN):
    p.line(*a, *b, tone, 2.4, dashed=_uncertain(edge), arrow=True)


def _symbol(p, icon, x, y, index, focus=False, scale=1):
    if focus:
        p.oval(x, y, 31*scale, 28*scale, MINT)
    if icon:
        _glyph(p, icon, x, y, scale, index)
    else:
        p.dot(x, y, 6 if focus else 4, GREEN if focus else EDGE)


def _pair(art, diagram, icons, mode="relation", cargo=()):
    nodes, edges = diagram["nodes"], diagram["edges"]
    focus = diagram.get("focus")
    if not edges:
        edges = [{"from": 0, "to": 1}]
    term = edges[0].get("text", "") if len(edges) == 1 else ""
    marked = term in _TOKENS or term in _JAPANESE_PARTICLES
    speeches = [
        _speech_cells(art, text) if mode == "dialogue" and (text in _TOKENS or text in _JAPANESE_PARTICLES)
        else None
        for text in (edge.get("text", "") for edge in edges)
    ]
    labels = [
        _edge_spec(art, edge, 118 if mode == "dialogue" else 148) if not (marked or speech) else []
        for edge, speech in zip(edges, speeches)
    ]
    blocks = _nodes_block(art, nodes, 136, focus)
    label_heights = [
        len(speech[0])*speech[1]*1.28 if speech else _height(label)
        for label, speech in zip(labels, speeches)
    ]
    lane_heights = [max(43, height + (49 if index < len(cargo) and cargo[index] else 19))
                    for index, height in enumerate(label_heights)]
    body_height = max(75, sum(lane_heights) + 10)
    p = art.panel(body_height + max(map(_height, blocks)) + 21)
    positions = (59, 281)
    p.rect(9, 5, 322, body_height, "#F7FAF8", r=13)
    for index, x in enumerate(positions):
        _symbol(p, icons[index], x, body_height/2 + 3, index, focus == index, .97)
        _write(p, x + (12, -12)[index], body_height + 9, blocks[index])
    y = 13
    for index, (edge, lane, label, speech) in enumerate(zip(edges, lane_heights, labels, speeches)):
        forward = edge["from"] == 0
        left, right = 98, 242
        start, end = (left, right) if forward else (right, left)
        color = GREEN if index == 0 else BLUE
        center = y + (body_height-sum(lane_heights)-10)/2
        if mode == "dialogue" and (label or speech):
            bubble_h = max(22, label_heights[index] + 7)
            p.rect(105, center, 130, bubble_h, MINT if forward else LAVENDER, r=8)
            dx = 1 if forward else -1
            tail = 111 if forward else 229
            p.poly([(tail, center + 12), (tail, center + 20), (tail - 10*dx, center + 20)],
                   MINT if forward else LAVENDER)
            if speech:
                _write_speech(p, 170, center + 3, speech)
            else:
                _write(p, 170, center + 3, label)
            _edge_line(p, edge, (start, center + lane - 6), (end, center + lane - 6), color)
        else:
            item = cargo[index] if index < len(cargo) else None
            axis = center + (18 if item else max(10, lane - 12))
            if item:
                p.line(start, axis, 147 if forward else 193, axis, color, 2.35)
                _edge_line(p, edge, (193 if forward else 147, axis), (end, axis), color)
                _glyph(p, item, 170, axis, .78, index)
                _write(p, 170, axis + 20, label)
            else:
                _edge_line(p, edge, (start, axis), (end, axis), color)
                _write(p, 170, center, label)
        y += lane
    if marked and mode != "dialogue":
        _phrase(art, term)


def _linked_row(art, nodes, edges, icons, focus=None, *, sound=False):
    """Keep a chain's intermediate stop visible between its separate links."""
    count = len(nodes)
    step = 320/count
    xs = [10 + (index + .5)*step for index in range(count)]
    blocks = _nodes_block(art, nodes, step - 13, focus)
    labels = [_edge_spec(art, edge, step - 10, 12) for edge in edges]
    label_height = max(map(_height, labels), default=0)
    marked = any(icon for icon in icons)
    axis = max(39, label_height + 17)
    glyph_y = axis + (22 if marked else 4)
    labels_y = glyph_y + (31 if marked else 14)
    p = art.panel(labels_y + max(map(_height, blocks)) + 12)
    if marked:
        p.rect(8, axis - 16, 324, 72, "#F7FAF8", r=10)
    for edge, label in zip(edges, labels):
        source, target = edge["from"], edge["to"]
        x1, x2 = xs[source], xs[target]
        direction = 1 if x2 > x1 else -1
        axis_y = axis + (9 if abs(source - target) > 1 else 0)
        _write(p, (x1+x2)/2, axis_y - _height(label) - 8, label)
        _edge_line(p, edge, (x1 + 18*direction, axis_y), (x2 - 18*direction, axis_y),
                   BLUE if sound else GREEN)
    for index, (x, block, icon) in enumerate(zip(xs, blocks, icons)):
        _symbol(p, icon, x, glyph_y, index, focus == index, .82)
        _write(p, x, labels_y, block)


def _branch_two(art, nodes, edges, icons, hub, focus, *, alternatives=False):
    leaves = [index for index in range(len(nodes)) if index != hub]
    positions = (83, 257)
    blocks = [_node(art, nodes[i], 143, i == focus) for i in leaves]
    root = _node(art, nodes[hub], 213, hub == focus)
    labels = [_edge_spec(art, edge, 137) for edge in edges]
    root_top = 55 if icons[hub] else 14
    split = root_top + _height(root) + 13
    leaf_icon = any(icons[index] for index in leaves)
    y_leaf = split + max(map(_height, labels), default=0) + 32
    end = y_leaf + (54 if leaf_icon else 10)
    p = art.panel(end + max(map(_height, blocks)) + 15)
    p.rect(49, 4, 242, split - 8, MINT, r=11)
    if icons[hub]:
        _symbol(p, icons[hub], 170, 30, hub, hub == focus, .67)
    _write(p, 170, root_top, root)
    p.line(170, split - 4, 170, split + 5, GREEN, 2.7)
    p.dot(170, split + 5, 3.4, GREEN)
    for x, leaf, block in zip(positions, leaves, blocks):
        match = next(((edge, label) for edge, label in zip(edges, labels)
                      if leaf in (edge["from"], edge["to"])), ({}, []))
        edge, label = match
        forward = edge.get("from") == hub
        color = BLUE if _uncertain(edge) else GREEN
        p.line(170, split + 5, x, split + 5, color, 1.9, dashed=_uncertain(edge))
        if label:
            p.line(x, split + 5, x, split + 10, color, 1.9)
            _write(p, x, split + 11, label)
        upper = y_leaf - 12 if label else split + 5
        lower = y_leaf - 3
        p.line(x, upper if forward else lower, x, lower if forward else upper, color, 2,
               dashed=_uncertain(edge), arrow=not alternatives)
        p.rect(x - 78, y_leaf, 156, end - y_leaf + _height(block) + 6,
               LAVENDER if _uncertain(edge) else "#F1F7F3", GREEN if focus == leaf else None, 11)
        if leaf_icon:
            _symbol(p, icons[leaf], x, y_leaf + 27, leaf, focus == leaf, .76)
        _write(p, x, end, block)


def _branch_rows(art, nodes, edges, icons, hub, focus, *, alternatives=False):
    children = [i for i in range(len(nodes)) if i != hub]
    root = _node(art, nodes[hub], 246, focus == hub)
    visual = any(icons[index] for index in children)
    blocks = [_node(art, nodes[i], 178 if visual else 236, focus == i) for i in children]
    labels = []
    for index in children:
        edge = next((edge for edge in edges if index in (edge["from"], edge["to"])), {})
        tag = [] if edge.get("text") == nodes[index]["text"] else _edge_spec(art, edge, 179 if visual else 236, 12)
        labels.append((edge, tag))
    root_top = 52 if icons[hub] else 13
    first = root_top + _height(root) + 13
    heights = [max(56 if visual else 36, _height(block) + _height(label) + 18)
               for block, (_, label) in zip(blocks, labels)]
    p = art.panel(first + sum(heights) + 14)
    p.rect(14, 5, 312, first - 9, MINT, r=12)
    if icons[hub]:
        _symbol(p, icons[hub], 170, 27, hub, focus == hub, .65)
    _write(p, 170, root_top, root)
    p.line(26, first - 4, 26, first + sum(heights) - heights[-1]/2, GREEN, 2)
    top = first
    for child, block, (edge, label), row in zip(children, blocks, labels, heights):
        center = top + row/2
        uncertain = _uncertain(edge)
        arrow_start, arrow_end = (26, 55) if edge.get("from") == hub else (55, 26)
        p.line(arrow_start, center, arrow_end, center, BLUE if uncertain else GREEN, 2,
               dashed=uncertain, arrow=not alternatives and bool(edge))
        p.rect(57, top + 3, 270, row - 6, LAVENDER if uncertain else "#F1F7F3",
               GREEN if focus == child else None, 8)
        if visual:
            _symbol(p, icons[child], 92, center, child, focus == child, .66)
        start = center - (_height(block) + _height(label))/2
        x = 224 if visual else 192
        _write(p, x, start, label)
        _write(p, x, start + _height(label), block)
        top += row


def _hub_index(edges, count):
    if len(edges) != count - 1:
        return None
    for index in range(count):
        pairs = [edge["to"] if edge["from"] == index else edge["from"] for edge in edges
                 if index in (edge["from"], edge["to"])]
        if len(set(pairs)) == count - 1:
            if count == 3 and any(edge["from"] == index for edge in edges) and any(
                edge["to"] == index for edge in edges
            ):
                return None
            return index
    return None


def _relations(art, diagram):
    nodes, edges, label = diagram["nodes"], diagram["edges"], diagram["label"]
    icons = [_icon_name(node["text"]) for node in nodes]
    focus = diagram.get("focus")
    if label == "后面的人赶上前面的人":
        _pursuit(art, diagram)
    elif label == "问句留出需要回答的位置" and len(nodes) == 3 and len(edges) == 2:
        _question_slots(art, nodes, edges)
    elif len(nodes) == 2:
        if label in _TRANSFERS:
            _pair(art, diagram, icons, "transfer", _TRANSFERS[label])
        else:
            _pair(art, diagram, icons, "dialogue" if label in _DIALOGUE else "relation")
    elif len(nodes) == 4 and all(edge["to"] == edge["from"] + 1 for edge in edges) and len(edges) == 2:
        for edge in edges:
            source, target = edge["from"], edge["to"]
            _pair(art, {"nodes": [nodes[source], nodes[target]], "edges": [{**edge, "from": 0, "to": 1}]},
                  [None, None])
    elif len(nodes) == 3 and (hub := _hub_index(edges, len(nodes))) is not None:
        _branch_two(art, nodes, edges, icons, hub, focus)
    else:
        _linked_row(art, nodes, edges, icons, focus, sound=label in _SPEECH_PATHS)


def _pursuit(art, diagram):
    nodes = diagram["nodes"]
    blocks = _nodes_block(art, nodes, 136, diagram.get("focus"))
    p = art.panel(114 + max(map(_height, blocks)))
    p.rect(9, 7, 322, 82, "#E6F1E4", r=14)
    p.line(21, 74, 319, 74, "#9DB3A6", 8)
    _person(p, 91, 34, .86, SHIRTS[0], HAIR[0], walking=True)
    _person(p, 248, 34, .86, SHIRTS[1], HAIR[1], walking=True)
    p.line(118, 62, 216, 62, GREEN, 3, arrow=True)
    _write(p, 91, 94, blocks[0])
    _write(p, 248, 94, blocks[1])
    _phrase(art, diagram["edges"][0].get("text"))


def _question_slots(art, nodes, edges):
    question, ending, answer = _nodes_block(art, nodes, 132, 0)
    question_h = max(_height(question), _height(ending)) + 18
    answer_y = 67 + question_h
    p = art.panel(answer_y + _height(answer) + 24)
    p.rect(8, 7, 324, question_h, "#EFF6F2", r=12)
    p.rect(17, 12, 139, question_h - 10, MINT, GREEN, 8)
    _write(p, 87, 16, question)
    _write(p, 254, 16, ending)
    p.line(165, 31, 185, 31, GREEN, 2.4, arrow=True)
    y = 7 + question_h
    p.line(87, answer_y, 87, y + 4, BLUE, 2.5, arrow=True)
    p.rect(101, y + 18, 72, 22, LAVENDER, r=5)
    p.text(137, y + 34, edges[1]["text"], 13, BLUE, True)
    p.rect(14, answer_y, 146, _height(answer) + 16, LAVENDER, r=9)
    _write(p, 87, answer_y + 8, answer)


def _condition_pair(art, nodes, edge, icons, focus):
    order = edge["from"], edge["to"]
    first, second = [_node(art, nodes[index], 217, index == focus) for index in order]
    steps = [_edge_spec(art, edge, 223, 14)]
    top = 7
    first_h = max(47, _height(first) + 16)
    connector = max(34, _height(steps[0]) + 20)
    second_h = max(47, _height(second) + 16)
    end = top + first_h + connector
    p = art.panel(end + second_h + 8)
    color = BLUE if _uncertain(edge) else GREEN
    p.rect(29, top, 282, first_h, MINT, r=12)
    p.rect(29, end, 282, second_h, LAVENDER if _uncertain(edge) else "#F4F8F5", r=12)
    for offset, height, block, index in [(top, first_h, first, order[0]), (end, second_h, second, order[1])]:
        icon = icons[index]
        if icon:
            _glyph(p, icon, 63, offset + height/2, .72, index)
        _write(p, 176 if icon else 170, offset + (height - _height(block))/2, block)
    p.line(170, top + first_h, 170, end, color, 2, dashed=_uncertain(edge), arrow=True)
    if steps[0]:
        p.rect(87, top + first_h + 5, 166, _height(steps[0]) + 1, WHITE, r=5)
        _write(p, 170, top + first_h + 5, steps[0])


def _family_tree(art, nodes, focus):
    row = _nodes_block(art, nodes, 141, focus)
    second = 94 + _height(row[0])
    third = second + 77 + max(_height(row[1]), _height(row[2]))
    p = art.panel(third + 63 + max(_height(row[3]), _height(row[4])))
    positions = [(170, 30), (83, second), (257, second), (83, third), (257, third)]
    for x in (83, 257):
        _path(p, [(170, second - 40), (x, second - 40), (x, second - 27)], EDGE, 2, arrow=True)
        p.line(x, third - 42, x, third - 25, GREEN, 2, arrow=True)
    for index, ((x, y), block) in enumerate(zip(positions, row)):
        _symbol(p, "person", x, y, index, focus == index or index >= 3, .73)
        _write(p, x, y + 26, block)


def _road_fork(art, nodes, focus):
    row = _nodes_block(art, nodes, 139, focus)
    p = art.panel(147 + max(map(_height, row)))
    p.rect(8, 8, 324, 98, "#E8F0E0", r=14)
    segments = [[(170, 95), (170, 68)], [(170, 68), (147, 45), (86, 25)],
                [(170, 68), (193, 45), (254, 25)]]
    for points in segments:
        _path(p, points, "#A4ADB0", 16)
    for points in segments:
        _path(p, points, WHITE, 2, dashed=True)
    for y, x, block in [(107, 170, row[0]), (126, 84, row[1]), (126, 256, row[2])]:
        _write(p, x, y, block)


def _branches(art, diagram):
    nodes, edges, label = diagram["nodes"], diagram.get("edges", []), diagram["label"]
    focus = diagram.get("focus")
    icons = _BRANCH_OBJECTS.get(label, (None,)*len(nodes))
    if label == "父系和母系都包括" and len(nodes) == 5:
        _family_tree(art, nodes, focus)
    elif label == "一条路分成两条":
        _road_fork(art, nodes, focus)
    elif len(nodes) == 2 and edges:
        _condition_pair(art, nodes, edges[0], icons, focus)
    elif (hub := _hub_index(edges, len(nodes))) is not None:
        alternatives = not any(edge.get("text") for edge in edges) or "读法" in label or "读音" in label
        if len(nodes) == 3:
            _branch_two(art, nodes, edges, icons, hub, focus, alternatives=alternatives)
        else:
            _branch_rows(art, nodes, edges, icons, hub, focus, alternatives=alternatives)
    else:
        _linked_row(art, nodes, edges, icons, focus)


_SPACE_CASES = {
    "只在已核实的范围内判断": "verified",
    "在指定能力领域内评价": "skill",
    "代表项属于更大的群体": "representative",
    "把所选范围圈在前项": "restricted",
    "成为团队的一员": "join",
    "成员在团体之中": "team",
    "大量分布在同一对象上": "scratches",
    "四周的人围着中心": "around",
    "事件位于指定场所": "meeting",
    "购物发生在超市": "shopping",
    "写在笔记本上": "notebook",
    "在公司工作": "office",
    "在海里玩": "sea",
    "取款发生的地点": "bank",
    "人在公园里": "park",
    "把文字写在纸面上": "paper",
    "聚会的地点": "party",
    "就诊的地点": "hospital",
    "在房间里面做事": "study",
    "把照片收入相册": "album",
    "铺在房间地面上": "carpet",
    "挪到目标旁边": "chair",
    "就在伸手可及处": "reach",
    "正好装在里面": "packed",
    "两处紧挨着": "river",
    "叶子与树的位置关系": "leaf",
    "放到上面": "on_chair",
}
_INDOORS = frozenset({"meeting", "shopping", "office", "bank", "party", "hospital", "study"})
_SCOPES = frozenset({"verified", "skill", "representative", "restricted", "join", "team"})


def _scope(p, setting):
    p.rect(50, 12, 240, 112, "#F1F8F4", GREEN, 15)
    if setting in {"representative", "join", "team"}:
        for index, x in enumerate((121, 169, 217)):
            if index == 0:
                p.oval(x, 70, 23, 32, "#C6E6D5")
            _glyph(p, "person", x, 68, .8, index)
        if setting == "join":
            _glyph(p, "person", 24, 68, .62)
            p.line(42, 68, 79, 68, GREEN, 2.5, arrow=True)
        return (121, 96), (288, 84)
    if setting == "restricted":
        _glyph(p, "bottle", 166, 68, 1.38)
        return (166, 98), (288, 84)
    if setting == "skill":
        _glyph(p, "food", 166, 63, 1.7)
        p.line(157, 88, 163, 94, GREEN, 3)
        p.line(163, 94, 175, 82, GREEN, 3)
        return (163, 94), (288, 84)
    p.rect(123, 30, 85, 76, WHITE, EDGE, 5)
    for y in (49, 67, 85):
        _path(p, [(136, y), (140, y + 4), (145, y - 3)], GREEN, 2)
        p.line(153, y + 2, 191, y + 2, "#A5B7AE", 1.5)
    return (145, 87), (288, 84)


def _floor(p):
    p.rect(18, 12, 304, 114, "#F5ECE1", "#BBAF9E", 12)
    p.poly([(19, 96), (100, 69), (237, 69), (321, 96), (321, 114), (309, 125), (31, 125),
            (19, 114)], "#E9DDCF")
    p.line(100, 69, 237, 69, "#CBB5A1", 1.4)
    p.line(100, 69, 88, 12, "#DBCCBA", 1.2)
    p.line(237, 69, 247, 12, "#DBCCBA", 1.2)


def _inside_room(p, setting):
    _floor(p)
    p.rect(42, 34, 66, 36, "#D3E7EB", "#8BAEAF", 2)
    p.line(75, 34, 75, 69, WHITE, 2)
    p.line(43, 51, 107, 51, WHITE, 2)
    if setting in {"meeting", "party"}:
        for index, x in enumerate((116, 169, 222)):
            _glyph(p, "person", x, 67 if index != 1 else 59, .68, index)
        p.oval(169, 96, 74, 19, "#B18565")
        p.oval(170, 92, 73, 15, "#D8B18D")
        _glyph(p, "food" if setting == "party" else "paper", 169, 91, .62)
        return (169, 100), (302, 51)
    if setting == "shopping":
        p.rect(224, 30, 73, 67, "#CAB49C", WOOD, 2)
        for y in (53, 73, 94):
            p.line(225, y, 296, y, WOOD, 2)
            for x, color in ((237, "#9DBC99"), (253, "#C1B173"), (270, "#AAC7CE"), (285, "#D48364")):
                p.rect(x, y - 13, 7, 12, color, r=1)
        _glyph(p, "person", 132, 76, .88)
        p.poly([(155, 68), (194, 68), (189, 89), (161, 89)], "#ACC8C1", GREEN)
        p.dot(164, 96, 3.5, GREEN)
        p.dot(186, 96, 3.5, GREEN)
        return (166, 88), (301, 53)
    if setting == "bank":
        p.rect(185, 30, 65, 77, "#D1DFE0", "#647A86", 5)
        p.rect(195, 41, 45, 25, "#6896A9", "#395D6D", 2)
        p.rect(199, 78, 36, 5, "#4F6B72", r=2)
        p.rect(206, 79, 21, 11, "#B0CF94", GREEN, 1)
        _glyph(p, "person", 151, 76, .89)
        return (213, 87), (301, 53)
    if setting == "hospital":
        p.rect(224, 33, 38, 38, WHITE, BLUE, 4)
        p.rect(238, 39, 10, 26, BLUE)
        p.rect(230, 47, 26, 10, BLUE)
        _glyph(p, "person", 131, 78, .88)
        _glyph(p, "person", 190, 70, .77, 1)
        return (130, 100), (302, 53)
    _glyph(p, "person", 149, 61, .86)
    p.rect(100, 82, 135, 10, "#B88A63", WOOD, 2)
    p.line(107, 91, 107, 110, WOOD, 3)
    p.line(227, 91, 227, 110, WOOD, 3)
    _glyph(p, "computer" if setting == "office" else "book", 188, 72, .83)
    return (151, 89), (301, 53)


def _outdoors(p, setting):
    p.rect(18, 12, 304, 113, SKY, r=13)
    if setting == "sea":
        p.poly([(19, 59), (100, 72), (186, 56), (320, 55), (320, 111), (309, 124),
                (32, 124), (19, 112)], "#84C3D4")
        for x, y in [(46, 87), (96, 101), (190, 95), (237, 84), (285, 105)]:
            p.line(x, y, x + 18, y - 3, "#D9F1F5", 2)
        _glyph(p, "person", 156, 77, .79)
        p.rect(132, 84, 51, 20, "#84C3D4", r=3)
        p.line(143, 88, 171, 88, "#D9F1F5", 2)
        return (154, 88), (286, 91)
    if setting == "river":
        p.poly([(19, 47), (100, 53), (179, 29), (215, 67), (202, 124), (31, 124),
                (19, 112)], "#BBDAB2", GREEN)
        p.poly([(179, 29), (219, 25), (268, 69), (256, 124), (202, 124), (215, 67)], "#79B9D0")
        _tree(p, 73, 105, .9)
        _tree(p, 132, 89, .65)
        p.line(217, 96, 241, 96, WHITE, 1.7)
        p.line(232, 73, 249, 73, WHITE, 1.7)
        return (114, 109), (237, 103)
    p.oval(166, 104, 132, 22, "#C5E0BA")
    p.poly([(111, 124), (143, 95), (174, 79), (197, 83), (172, 110), (165, 124)], "#F2E4C2")
    _tree(p, 70, 103, .9)
    _tree(p, 252, 98, 1.0)
    _glyph(p, "person", 143, 80, .95)
    return (142, 103), (263, 107)


def _spatial_objects(p, setting):
    p.rect(18, 12, 304, 113, "#F6F3EB", r=12)
    if setting == "scratches":
        p.poly([(51, 50), (261, 33), (292, 106), (75, 116)], "#D8BF9D", WOOD)
        for x, y, dx in [(99, 83, 27), (148, 62, 18), (173, 92, 28), (218, 60, 24), (229, 94, 16)]:
            _path(p, [(x, y), (x + dx/2, y - 7), (x + dx, y - 11)], "#946B51", 2)
        return (179, 88), (260, 103)
    if setting == "around":
        for index, (x, y) in enumerate(((103, 61), (166, 40), (233, 59))):
            _glyph(p, "person", x, y, .7, index)
        p.oval(169, 86, 72, 25, WOOD)
        p.oval(169, 82, 70, 20, "#E2BA8E")
        for x, y in [(130, 83), (167, 73), (204, 83)]:
            p.oval(x, y, 9, 5, WHITE)
        _glyph(p, "person", 165, 106, .53, 2)
        return (158, 111), (201, 91)
    if setting in {"notebook", "paper", "album"}:
        if setting == "album":
            _book(p, 168, 68, 4, BLUE)
            _glyph(p, "photo", 130, 68, 1.18)
            _glyph(p, "photo", 201, 68, .9)
            return (128, 85), (217, 93)
        if setting == "notebook":
            _book(p, 155, 64, 3.9)
        else:
            p.poly([(81, 25), (232, 25), (249, 109), (100, 109)], WHITE, EDGE)
        for dy in (0, 12, 24):
            _path(p, [(119, 50 + dy), (144, 48 + dy), (157, 51 + dy), (167, 49 + dy)], BLUE, 2)
        _glyph(p, "pen", 201, 78, 1.7)
        return (149, 72), (224, 100)
    if setting == "carpet":
        _floor(p)
        p.poly([(103, 86), (228, 86), (265, 119), (71, 119)], "#B86C57", "#865445")
        p.poly([(108, 91), (223, 91), (246, 114), (88, 114)], "#EDBD90", "#FCE5BB")
        p.line(110, 104, 230, 104, "#B86C57", 3)
        return (141, 102), (286, 117)
    if setting == "chair":
        _glyph(p, "chair", 127, 67, 1.48)
        _glyph(p, "desk", 200, 69, 1.6)
        return (125, 82), (229, 74)
    if setting == "reach":
        _glyph(p, "desk", 162, 82, 2.04)
        _glyph(p, "map", 158, 63, .83)
        _glyph(p, "person", 237, 73, 1.04)
        p.line(224, 72, 194, 69, SHIRTS[0], 5.5)
        p.dot(193, 69, 4, SKIN)
        return (153, 71), (235, 93)
    if setting == "packed":
        p.rect(108, 34, 124, 73, "#A48066", WOOD, 11)
        p.rect(115, 43, 110, 54, "#E7CDB3", r=8)
        _glyph(p, "parcel", 170, 68, 1.39)
        p.rect(119, 88, 103, 17, "#BD9A7B", WOOD, 3)
        return (155, 79), (216, 101)
    if setting == "leaf":
        _tree(p, 169, 115, 2.03)
        p.line(169, 82, 221, 53, WOOD, 3)
        _glyph(p, "leaf", 218, 55, .74)
        return (218, 55), (170, 104)
    if setting == "on_chair":
        _glyph(p, "chair", 174, 86, 1.72)
        _glyph(p, "bag", 173, 63, 1.24)
        return (157, 72), (190, 98)
    return None


def _space(art, diagram):
    nodes = diagram["nodes"]
    setting = _SPACE_CASES.get(diagram["label"])
    if setting == "meeting":
        labels = [{"text": nodes[0]["text"]}, nodes[1]]
    elif setting == "album":
        labels = [{"text": node.get("detail") or node["text"]} for node in nodes]
    elif setting == "carpet":
        labels = [{"text": nodes[0].get("detail") or nodes[0]["text"]}, nodes[1]]
    else:
        labels = nodes
    blocks = _nodes_block(art, labels, 142, 0)
    p = art.panel(148 + max(map(_height, blocks)))
    if setting in _SCOPES:
        anchors = _scope(p, setting)
    elif setting in _INDOORS:
        anchors = _inside_room(p, setting)
    elif setting in {"sea", "park", "river"}:
        anchors = _outdoors(p, setting)
    else:
        anchors = _spatial_objects(p, setting)
    if anchors is None:
        icons = [_icon_name(node["text"]) for node in nodes]
        inside = diagram["relation"] == "inside"
        p.rect(97 if inside else 180, 15, 216 if inside else 145, 111, "#F0F6F3", BLUE, 12)
        anchors = ((137 if inside else 86, 83), (246, 83))
        for index, (x, y) in enumerate(anchors):
            _symbol(p, icons[index], x, y - 16, index, index == 0)
    label_positions = (254, 86) if setting == "leaf" else (86, 254)
    for index, ((px, py), x, block) in enumerate(zip(anchors, label_positions, blocks)):
        color = GREEN if index == 0 else BLUE
        points = [(px, py), (px, 132), (x, 132), (x, 140)]
        # The white halo separates a label's leader from scene outlines.
        _path(p, points, WHITE, 4.5)
        _path(p, points, color, 1.65)
        p.dot(px, py, 4.2, WHITE)
        p.dot(px, py, 2.7, color)
        _write(p, x, 143, block)
    if setting != "meeting":
        _phrase(art, diagram.get("action"))


# Each concrete route anchors the traveller or carried object separately
# from the starting point, any intermediate point, and the destination.
_MOVEMENTS = {
    "移动是为了到那里做事": ((None, "book"), "person"),
    "领人到某处": (("person", "station"), "person"),
    "从原处换到新位置": (("house", "school"), "desk"),
    "住处的迁移": (("house", "house"), "parcel"),
    "把东西搬到别处": ((None, "house"), "parcel"),
    "去车站": ((None, "station"), "person"),
    "经过而不停留": ((None, "platform", None), "train"),
    "朝学校移动": ((None, "school"), "person"),
    "返回原处": ((None, "house"), "person"),
    "距离逐渐缩短": ((None, "station"), "train"),
    "来人到达，自己迎接": ((None, "airport"), "person"),
    "对方离开，自己送行": (("airport", None), "person"),
    "带着东西进入场所": ((None, "school"), "bottle"),
    "骑车到公园": ((None, "park"), "bike"),
    "从外面收进里面": (("clothesline", "house"), "shirt"),
    "从各处聚到一处": (("person", "park"), "person"),
    "从起点出发": (("station", None), "train"),
    "用地图找路线": ((None, None), "map"),
    "重点在抵达端点": ((None, "station"), None),
    "途经一处再往前": (("house", "park", "station"), "person"),
    "把交通工具放在移动线上": ((None, None), "train"),
    "离开危险的一方": (("person", None), "person"),
    "东西送到收件处": (("person", "house"), "parcel"),
    "从里面猛地冲出": (("house", None), "person"),
    "乘飞机移动": (("airport", "office"), "plane"),
    "回到原来的位置": ((None, "desk"), "book"),
    "朝基准地点移动": ((None, "school"), "person"),
    "离开原处去旅行": ((None, None), "bag"),
    "前往目的地": ((None, "school"), "person"),
    "从这一侧到另一侧": ((None, "mountain", None), "person"),
    "离开挡路的位置": (("door", None), "person"),
    "从里面拉到外面": (("bag", None), "map"),
    "正在前往的途中": (("house", "office"), "person"),
}
_GOALS = {
    "行动沿既定方向推进": ("paper", None, None),
    "为目标安排前面的行动": (None, None),
    "行动指向有意识的目标": ("money", "bag"),
    "努力争取目标状态": (None, "book"),
    "风险是可能的坏结果": (None, None),
    "通知风险而非报告结果": ("paper", None),
    "想实现的目标": ("bag", "person"),
}


def _route_fall(art, diagram):
    blocks = _nodes_block(art, diagram["nodes"], 130, diagram.get("focus"))
    p = art.panel(150 + max(map(_height, blocks)))
    p.rect(8, 7, 324, 125, "#ECF4F1", r=15)
    p.poly([(9, 110), (331, 110), (331, 122), (320, 131), (20, 131), (9, 122)], "#A9B2B5")
    p.line(18, 121, 322, 121, WHITE, 1.7, dashed=True)
    _glyph(p, "bag", 80, 40, 1.33)
    p.line(111, 52, 217, 100, WHITE, 8)
    p.line(111, 52, 217, 100, GREEN, 3.5, arrow=True)
    p.dot(111, 52, 4, GREEN)
    p.poly([(222, 92), (245, 102), (237, 115), (213, 105)], "#A67B5F", "#79543D")
    p.line(224, 98, 239, 105, "#E1C59C", 2)
    _write(p, 85, 141, blocks[0])
    _write(p, 255, 141, blocks[1])
    _phrase(art, diagram["edges"][0].get("text"))


def _converge(art, diagram):
    blocks = _nodes_block(art, diagram["nodes"], 131, diagram.get("focus"))
    p = art.panel(147 + max(map(_height, blocks)))
    p.rect(8, 7, 324, 126, "#EDF4E6", r=15)
    p.oval(255, 67, 62, 50, "#D2E5C8")
    _tree(p, 280, 64, .69)
    _tree(p, 280, 99, .62)
    for index, (x, y, target) in enumerate(((42, 30, 54), (76, 68, 68), (42, 103, 84))):
        _glyph(p, "person", x, y, .53, index)
        p.line(x + 19, y, 221, target, GREEN, 2.3, arrow=True)
    _glyph(p, "person", 244, 66, .68)
    _write(p, 81, 139, blocks[0])
    _write(p, 256, 139, blocks[1])
    _phrase(art, diagram["edges"][0].get("text"))


def _possible_goal(art, diagram):
    nodes = diagram["nodes"]
    edges = diagram.get("edges") or [{"from": index, "to": index + 1} for index in range(len(nodes) - 1)]
    icons = _GOALS[diagram["label"]]
    if len(nodes) == 2:
        _condition_pair(art, nodes, edges[0], icons, diagram.get("focus"))
    else:
        _linked_row(art, nodes, edges, icons, diagram.get("focus"))


def _travel_line(p, centers, edges, icon, *, map_view=False, terrain=False, focus=None):
    y = 94
    start, finish = centers[0], centers[-1]
    if map_view:
        p.poly([(16, 41), (80, 26), (150, 38), (226, 24), (323, 35), (323, 106),
                (231, 118), (155, 106), (81, 119), (16, 108)], "#E2EDCE", "#A7BCA2")
        for top, bottom in [(80, 81), (150, 155), (225, 231)]:
            p.line(top, 31, bottom, 112, "#BDCFB1", 1.35)
        p.line(175, 40, 199, 110, "#9EC9D8", 8)
    else:
        p.rect(8, 7, 324, 112, "#EDF4E9", r=14)
    if terrain:
        p.poly([(start - 19, y), (102, 77), (168, 26), (222, 74), (finish + 18, y)], "#A6CB9C", GREY)
        p.poly([(143, 46), (168, 26), (195, 49), (177, 45), (164, 50), (156, 44)], WHITE)
        trace = [(start, y), (96, 84), (123, 67), (168, 44), (211, 74), (finish, y)]
        _path(p, trace, WHITE, 7)
        _path(p, trace, GREEN, 3.1, arrow=True)
    else:
        p.line(start, y, finish, y, "#CBD3D1", 11)
        p.line(start, y, finish, y, WHITE, 2, dashed=True)
        for index, edge in enumerate(edges):
            source, target = edge["from"], edge["to"]
            x1, x2 = centers[source], centers[target]
            _edge_line(p, edge, (x1 + (4 if x2 > x1 else -4), y),
                       (x2 - (4 if x2 > x1 else -4), y), GREEN if index == 0 else "#267866")
    for index, x in enumerate(centers):
        color = ORANGE if focus == index else GREEN
        p.dot(x, y, 6, WHITE)
        p.dot(x, y, 4.25, color)
    if icon:
        x = (centers[0]+centers[1])/2 if len(centers) > 2 else 170
        _glyph(p, icon, x, 68 if not terrain else 53, .8)


def _route(art, diagram):
    label, nodes = diagram["label"], diagram["nodes"]
    if label == "从高处落下":
        _route_fall(art, diagram)
        return
    if label == "从各处聚到一处":
        _converge(art, diagram)
        return
    if label in _GOALS:
        _possible_goal(art, diagram)
        return
    if label == "消息传到对方":
        _pair(art, diagram, ["paper", "person"], "transfer", ("sound",))
        return
    icons, actor = _MOVEMENTS.get(label, (tuple(_icon_name(node["text"]) for node in nodes), None))
    focus = diagram.get("focus")
    edges = diagram.get("edges") or [{"from": i, "to": i + 1} for i in range(len(nodes) - 1)]
    centers = (60, 280) if len(nodes) == 2 else (55, 170, 285)
    if len(nodes) > 3:
        _linked_row(art, nodes, edges, icons, focus)
        return
    texts = _nodes_block(art, nodes, 137 if len(nodes) == 2 else 103, focus)
    terrain = label == "从这一侧到另一侧"
    p = art.panel(132 + max(map(_height, texts)))
    _travel_line(p, centers, edges, actor, map_view=label == "用地图找路线",
                 terrain=terrain, focus=focus)
    for index, (x, icon, block) in enumerate(zip(centers, icons, texts)):
        if icon and not (terrain and index == 1):
            if icon == "station":
                _station(p, x - 41, 14, "駅", .44)
            else:
                _glyph(p, icon, x, 56, .92, index)
            if icon == "platform":
                p.text(x + 1, 48, nodes[index]["text"], 12, WHITE, True)
            if icon == "airport" and label in {"来人到达，自己迎接", "对方离开，自己送行"}:
                _glyph(p, "person", x + (42 if index == 0 else -42), 57, .71, 1)
        _write(p, x, 124, block)
    for edge in edges:
        _phrase(art, edge.get("text"))


def render(art, diagram):
    """Render one supported catalogue diagram and leave its caption to the caller."""
    kind = diagram["kind"]
    if kind == "roles":
        _relations(art, diagram)
    elif kind == "branch":
        _branches(art, diagram)
    elif kind == "space":
        _space(art, diagram)
    elif kind == "route":
        _route(art, diagram)
    else:
        return False
    return True
