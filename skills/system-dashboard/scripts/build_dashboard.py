#!/usr/bin/env python3
"""dashboard.md → dashboard.html 빌더.

사용:   python3 build_dashboard.py <dashboard.md> [-o <출력.html>] [--force] [--dynamic] [--browser <실행 파일>]
        출력 경로를 안 주면 같은 폴더에 같은 이름의 .html 을 만든다.
        기본은 정적 빌드 — 헤드리스 브라우저(Edge·Chrome·Chromium)로 그림을 미리 그려 HTML 안에 넣는다.
        그러면 스크립트·CDN 을 막는 뷰어(Teams 미리보기·메일)에서도 그림이 보인다. 브라우저가 없으면
        열 때 CDN 의 mermaid.js 로 그리는 동적 페이지를 만들고 그 사실을 알린다. --dynamic 은 처음부터 동적으로.
종료:   0 = 빌드함 · 1 = 검사 FAIL 로 멈춤(--force 면 그래도 빌드) · 2 = 파일/인자 오류

빌드 전에 check_diagrams.py 와 같은 검사를 돌린다. 화면 틀은 assets/dashboard.template.html,
AS IS ▶ TO BE 가 있으면 첫 화면(히어로)에 둔다(references/layout.md). 표준 라이브러리만 쓴다.
"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_diagrams import (  # noqa: E402
    OP_NAMES, SHAPE_NAMES, STRUCT_SHAPES, TAB_NAMES, Doc, View, parse_document, report,
    utf8_stdio,
)

TEMPLATE = Path(__file__).resolve().parent.parent / "assets" / "dashboard.template.html"

ARROW_SVG = {
    "request": '<line x1="1" y1="5" x2="27" y2="5" stroke="currentColor" stroke-width="1.5"/>',
    "event": '<line x1="1" y1="5" x2="27" y2="5" stroke="currentColor" stroke-width="1.5" stroke-dasharray="4 3"/>',
    "data": '<line x1="1" y1="5" x2="27" y2="5" stroke="currentColor" stroke-width="3.5"/>',
}

esc = html.escape


def inline(text: str) -> str:
    """본문 한 줄 — 이스케이프 뒤 `코드` 와 **굵게** 만 푼다."""
    s = esc(text)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    return re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)


def blocks(text: str) -> str:
    """AS IS / TO BE 본문 — 이어진 줄은 한 문단, `- ` 줄은 목록."""
    out: List[str] = []
    para: List[str] = []
    items: List[str] = []

    def flush() -> None:
        if para:
            out.append(f"<p>{inline(' '.join(para))}</p>")
            para.clear()
        if items:
            out.append("<ul>" + "".join(f"<li>{inline(i)}</li>" for i in items) + "</ul>")
            items.clear()

    for ln in text.split("\n"):
        s = ln.strip()
        m = re.match(r"[-*]\s+(.*)", s)
        if m:
            if para:
                flush()
            items.append(m.group(1))
        elif s:
            if items:
                flush()
            para.append(s)
        else:
            flush()
    flush()
    return "".join(out)


def md_inline(text: str) -> str:
    """답 원문 한 줄 — 이스케이프 뒤 `코드`·**굵게**·*기울임*·[링크](http…) 만 푼다(원문 HTML 은 글자로 보인다)."""
    codes: List[str] = []

    def keep(m: "re.Match[str]") -> str:
        codes.append(f"<code>{m.group(1)}</code>")
        return f"\x00{len(codes) - 1}\x00"

    s = re.sub(r"`([^`]+)`", keep, esc(text))
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<![\w*])\*(?!\s)([^*]+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", s)
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2" target="_blank" rel="noopener">\1</a>', s)
    return re.sub(r"\x00(\d+)\x00", lambda m: codes[int(m.group(1))], s)


TABLE_SEP_RE = re.compile(r"\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
LIST_RE = re.compile(r"(\s*)([-*+]|\d+[.)])\s+(.*)$")


def _cells(row: str) -> List[str]:
    row = row.strip()
    if row.startswith("|"):
        row = row[1:]
    if row.endswith("|"):
        row = row[:-1]
    return [c.strip() for c in row.split("|")]


def md_to_html(text: str) -> str:
    """답 원문(마크다운)의 일부 — 제목·문단·목록(한 단 중첩)·표·인용·구분선·코드 블록 — 를 HTML 로. 표준 라이브러리만."""
    lines = text.split("\n")
    out: List[str] = []
    para: List[str] = []
    i = 0

    def flush() -> None:
        if para:
            out.append(f"<p>{md_inline(' '.join(para))}</p>")
            para.clear()

    while i < len(lines):
        ln = lines[i]
        s = ln.strip()
        fence = re.match(r"(`{3,})", s)
        if fence:
            flush()
            n, body = len(fence.group(1)), []
            i += 1
            while i < len(lines) and not re.fullmatch(r"\s*`{%d,}\s*" % n, lines[i]):
                body.append(lines[i])
                i += 1
            out.append(f"<pre><code>{esc(chr(10).join(body))}</code></pre>")
            i += 1
            continue
        if not s:
            flush()
            i += 1
            continue
        head = re.match(r"(#{1,6})\s+(.*)$", s)
        if head:
            flush()
            level = min(6, max(4, len(head.group(1)) + 3))
            out.append(f"<h{level}>{md_inline(head.group(2).rstrip('#').strip())}</h{level}>")
            i += 1
            continue
        if re.fullmatch(r"(-\s*){3,}|(\*\s*){3,}|(_\s*){3,}", s):
            flush()
            out.append("<hr>")
            i += 1
            continue
        if "|" in s and i + 1 < len(lines) and TABLE_SEP_RE.fullmatch(lines[i + 1]):
            flush()
            head_cells = _cells(s)
            rows = []
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append(_cells(lines[i]))
                i += 1
            th = "".join(f"<th>{md_inline(c)}</th>" for c in head_cells)
            trs = "".join("<tr>" + "".join(f"<td>{md_inline(c)}</td>" for c in r) + "</tr>" for r in rows)
            out.append(f'<div class="md-tbl"><table><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table></div>')
            continue
        if s.startswith(">"):
            flush()
            quote = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(re.sub(r"^\s*>\s?", "", lines[i]))
                i += 1
            out.append(f"<blockquote>{md_to_html(chr(10).join(quote))}</blockquote>")
            continue
        item = LIST_RE.match(ln)
        if item:
            flush()
            ordered = item.group(2)[0].isdigit()
            base = len(item.group(1))
            lis: List[str] = []
            while i < len(lines):
                m = LIST_RE.match(lines[i])
                if not m:
                    if lines[i].strip() and lines[i].startswith(" " * (base + 2)) and lis:
                        lis[-1] += " " + md_inline(lines[i].strip())   # 이어진 줄
                        i += 1
                        continue
                    break
                if len(m.group(1)) > base and lis:   # 한 단 중첩
                    sub = []
                    while i < len(lines):
                        mm = LIST_RE.match(lines[i])
                        if not mm or len(mm.group(1)) <= base:
                            break
                        sub.append(f"<li>{md_inline(mm.group(3))}</li>")
                        i += 1
                    tag = "ol" if m.group(2)[0].isdigit() else "ul"
                    lis[-1] += f"<{tag}>{''.join(sub)}</{tag}>"
                    continue
                if len(m.group(1)) < base:
                    break
                lis.append(md_inline(m.group(3)))
                i += 1
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>" + "".join(f"<li>{x}</li>" for x in lis) + f"</{tag}>")
            continue
        para.append(s)
        i += 1
    flush()
    return "".join(out)


# ── 조각 ─────────────────────────────────────────────────────────────────────

def tabs(doc: Doc) -> str:
    """탭은 차트 이름만(시스템 아키텍처 · 플로우차트 …). 같은 종류가 둘이면 번호를 붙인다."""
    names = [TAB_NAMES[v.kind] for v in doc.views]
    seen: dict = {}
    out = []
    for v, name in zip(doc.views, names):
        seen[name] = seen.get(name, 0) + 1
        label = name if names.count(name) == 1 else f"{name} {seen[name]}"
        out.append(f'<button role="tab" id="tab-{esc(v.id)}" aria-controls="panel-{esc(v.id)}" '
                   f'aria-selected="false" tabindex="-1">{esc(label)}</button>')
    return "".join(out)


# 구조도 카드의 타입 아이콘(24×24, currentColor). 아이콘이 타입을, 굵은 글자가 이름을 말한다
ICONS = {
    "terminal": '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4.4 3.6-7 8-7s8 2.6 8 7"/>',
    "process": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M7 6.5h.01M10 6.5h.01"/>',
    "predefined": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3.2 3 14.8 0 18M12 3c-3 3.2-3 14.8 0 18"/>',
    "db": '<ellipse cx="12" cy="5.5" rx="8" ry="2.8"/><path d="M4 5.5v13c0 1.6 3.6 2.8 8 2.8s8-1.2 8-2.8v-13M4 12c0 1.6 3.6 2.8 8 2.8s8-1.2 8-2.8"/>',
}


def _icon(shape: str) -> str:
    return ('<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
            f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{ICONS.get(shape, ICONS["process"])}</svg>')


def arch(view: View) -> str:
    """구조도 → 계층 띠 + 카드. 화살표는 화면에서 카드 위치를 재서 그린다(템플릿 drawArch)."""
    titles = dict(view.groups)
    nodes = [n for n in view.nodes.values() if n.shape in STRUCT_SHAPES]
    tiers = [(t, [n for n in nodes if n.group == g]) for g, t in view.groups]
    tiers = [(t, ms) for t, ms in tiers if ms]
    loose = [n for n in nodes if n.group not in titles]
    if loose:
        tiers.append(("기타", loose))
    bands = []
    for ti, (title, members) in enumerate(tiers):
        cards = []
        for n in members:
            name, sep, typ = n.label.partition(" · ")
            cls = f"card shape-{n.shape}" + (" added" if "added" in n.classes else "")
            # 카드는 링크하지 않는다(0.2.0) — 원본의 `click` 줄은 읽기만 하고 화면에 쓰지 않는다
            cards.append(f'<div class="{cls}" data-id="{esc(n.id)}" data-tier="{ti}">{_icon(n.shape)}'
                         f'<span class="nm">{esc(name)}</span>'
                         + (f'<span class="ty">{esc(typ)}</span>' if sep else "")
                         + f'<span class="kd">{STRUCT_SHAPES[n.shape]}</span></div>')
        bands.append(f'<div class="tier"><div class="tier-name">{esc(title)}</div>'
                     f'<div class="tier-cards">{"".join(cards)}</div></div>')
    edges = [{"s": e.src, "t": e.dst, "k": e.kind, "l": e.label} for e in view.edges]
    return (f'<figure class="dia arch" data-edges="{esc(json.dumps(edges, ensure_ascii=False))}">'
            f'<div class="arch-canvas">{"".join(bands)}<svg class="arch-wires" aria-hidden="true"></svg>'
            '<div class="arch-labels"></div></div></figure>')


def legend(view: View) -> str:
    items: List[str] = []
    if view.structural:
        used = {n.shape for n in view.nodes.values()}
        for key, name in STRUCT_SHAPES.items():
            if key in used:
                items.append(f'<span class="it"><span class="lg-card shape-{key}">{_icon(key)}</span>{name}</span>')
        if any("added" in n.classes for n in view.nodes.values()):
            items.append('<span class="it"><span class="lg-card added"></span>새로 넣거나 바꾸는 부분</span>')
        for key, name in OP_NAMES.items():
            if key in {e.kind for e in view.edges}:
                items.append(
                    f'<span class="it"><svg class="ar" viewBox="0 0 34 10" aria-hidden="true">{ARROW_SVG[key]}'
                    f'<path d="M26 1 L33 5 L26 9 Z" fill="currentColor"/></svg>{name} (부르는 쪽 → 받는 쪽)</span>'
                )
    elif view.diagram == "er":
        items = ['<span class="it"><span class="lg-er"></span>엔티티(위 이름 · 아래 필드)</span>',
                 '<span class="it"><svg class="ar" viewBox="0 0 34 10" aria-hidden="true">'
                 '<line x1="1" y1="5" x2="33" y2="5" stroke="currentColor" stroke-width="1.5"/>'
                 '<path d="M27 1 L33 5 L27 9 M27 5 L33 1 M27 5 L33 9" fill="none" stroke="currentColor" stroke-width="1.2"/>'
                 '</svg>관계 (갈라진 쪽이 여러 건)</span>']
        if view.er_added:
            items.append('<span class="it"><span class="lg-card added"></span>새로 넣는 엔티티·필드</span>')
    elif view.diagram == "sequence":
        items = [
            f'<span class="it"><svg class="ar" viewBox="0 0 34 10" aria-hidden="true">{ARROW_SVG["request"]}'
            '<path d="M26 1 L33 5 L26 9 Z" fill="currentColor"/></svg>요청</span>',
            f'<span class="it"><svg class="ar" viewBox="0 0 34 10" aria-hidden="true">{ARROW_SVG["event"]}'
            '<path d="M26 1 L33 5 L26 9 Z" fill="currentColor"/></svg>응답</span>',
            '<span class="it"><svg class="ar" viewBox="0 0 34 10" aria-hidden="true">'
            f'{ARROW_SVG["request"]}<path d="M26 1 L33 5 L26 9" fill="none" stroke="currentColor" '
            'stroke-width="1.5"/></svg>비동기</span>',
        ]
    else:
        used = {n.shape for n in view.nodes.values()}
        for key, name in SHAPE_NAMES.items():
            if key in used:
                items.append(f'<span class="it"><span class="sh {key}" aria-hidden="true"></span>{name}</span>')
        kinds = {e.kind for e in view.edges}
        for key, name in OP_NAMES.items():
            if key in kinds:
                items.append(
                    f'<span class="it"><svg class="ar" viewBox="0 0 34 10" aria-hidden="true">{ARROW_SVG[key]}'
                    f'<path d="M26 1 L33 5 L26 9 Z" fill="currentColor"/></svg>{name}</span>'
                )
    return f'<div class="legend" aria-label="범례">{"".join(items)}</div>' if items else ""


CASE_RE = re.compile(r'\*\*(.+?)\*\*\s*(.*?)\s+—\s+"(.+?)"\s*→\s*(.+)$')


def cases(view: View) -> str:
    """`### 예시` → 경로별 사례 카드. `- **A** 경로 — "질문" → 결과` 형식이면 나눠 그리고, 아니면 한 줄로."""
    if not view.examples:
        return ""
    cards = []
    for _, text in view.examples:
        m = CASE_RE.match(text)
        if m:
            badge, path, q, result = m.groups()
            cards.append(f'<li class="case"><p class="path"><span class="badge">{esc(badge)}</span>{inline(path)}</p>'
                         f'<p class="q">“{inline(q)}”</p><p class="r">{inline(result)}</p></li>')
        else:
            cards.append(f'<li class="case"><p class="r">{inline(text)}</p></li>')
    return ('<div class="cases"><h3>예시 — 실제로 이렇게 흘러간다</h3><ul class="case-list">'
            + "".join(cards) + "</ul></div>")


ER_CLASS_LINE = re.compile(r"^\s*class\s+.*\badded\s*;?\s*$")


def er_figure_attrs(view: View) -> "tuple[str, str]":
    """ER 관점 — mermaid 로 넘길 소스(`class … added` 줄은 뺀다)와, 그린 뒤 파랗게 칠할 대상 목록.
    대상은 `엔티티 이름` 또는 `엔티티 이름.속성` — 그림에는 별칭이 찍히므로 별칭으로도 함께 넣는다."""
    code = "\n".join(ln for ln in v_lines(view) if not ER_CLASS_LINE.match(ln))
    marks: List[str] = []
    for ref in view.er_added:
        ent, dot, attr = ref.partition(".")
        names = {ent}
        if ent in view.nodes:
            names.add(view.nodes[ent].label)
        marks.extend(sorted(n + dot + attr for n in names))
    return code, json.dumps(marks, ensure_ascii=False)


def v_lines(view: View) -> List[str]:
    return view.code.strip().split("\n")


def panels(doc: Doc) -> str:
    out = []
    total = len(doc.views)
    for i, v in enumerate(doc.views, 1):
        # 구조도는 계층 띠 + 카드로 직접 그리고, 흐름도·시퀀스·ER 은 Mermaid 로 그린다
        fig_cls, fig_attr, code = "dia", "", v.code.strip()
        if v.diagram == "er":
            code, marks = er_figure_attrs(v)
            fig_cls, fig_attr = "dia er", f' data-added="{esc(marks)}"'
        figure = arch(v) if v.structural else (
            f'<figure class="{fig_cls}"{fig_attr}><pre class="mermaid">{esc(code)}</pre>\n'
            '        <p class="dia-note" hidden>다이어그램 라이브러리(mermaid.js)를 불러오지 못해 소스를 그대로 보여 줍니다. '
            '인터넷 연결을 확인하세요.</p></figure>')
        # 흐름도에 예시가 있으면 그림은 왼쪽, 경로별 예시는 오른쪽에 나란히 둔다
        ex = cases(v)
        # 패널에 제목 글자는 두지 않는다 — 탭(차트 이름)과 그림이 말한다. 관점 제목은 보조기술용 설명으로만
        aria = f' aria-description="{esc(v.title)}"' if v.title else ""
        body = f'<div class="flow-split">{figure}{ex}</div>' if ex and v.kind == "flow" else figure + ex
        out.append(f"""    <div class="panel" role="tabpanel" id="panel-{esc(v.id)}" aria-labelledby="tab-{esc(v.id)}"{aria} tabindex="0">
      {body}
      {legend(v)}
    </div>""")
    return "\n".join(out)


def asis_tobe(doc: Doc) -> str:
    if not (doc.asis or doc.tobe):
        return ""
    return f"""  <section class="ab-wrap" aria-label="{esc(doc.ab_title)}">
    <div class="ab">
      <section class="as"><h2>AS IS</h2><div class="body">{blocks(doc.asis)}</div></section>
      <section class="to"><h2>TO BE</h2><div class="body">{blocks(doc.tobe)}</div></section>
    </div>
  </section>"""


def compare(doc: Doc) -> str:
    """`## compare` 성능 표 — TO BE 열은 파란 강조, 변화 열은 칩."""
    if not doc.cmp_rows:
        return ""
    head = doc.cmp_head
    kinds = ["tobe" if re.search(r"to\s*-?\s*be", h, re.I) else "asis" if re.search(r"as\s*-?\s*is", h, re.I)
             else "delta" if re.search(r"변화|차이|증감|delta", h, re.I)
             else "note" if re.search(r"예시|사례|설명|비고|note|example", h, re.I) else "" for h in head]   # note = 글자 열(줄바꿈·왼쪽 정렬)
    th = "".join(f'<th class="{k}">{inline(h)}</th>' for h, k in zip(head, kinds))
    trs = []
    for row in doc.cmp_rows:
        tds = []
        for i, (cell, k) in enumerate(zip(row, kinds)):
            if i == 0:
                tds.append(f'<th scope="row">{inline(cell)}</th>')
            elif k == "delta":
                tds.append(f'<td class="delta"><span class="chip">{inline(cell)}</span></td>')
            else:
                tds.append(f'<td class="{k}">{inline(cell)}</td>')
        trs.append("<tr>" + "".join(tds) + "</tr>")
    src = f'<p class="perf-src">출처: {inline(doc.cmp_source)}</p>' if doc.cmp_source else ""
    return (f'  <section class="perf" aria-label="{esc(doc.cmp_title)}"><h2>{esc(doc.cmp_title)}</h2>'
            f'<div class="tbl"><table><thead><tr>{th}</tr></thead><tbody>{"".join(trs)}</tbody></table></div>{src}</section>')


MOVE_KEEP = {"유지", "폐기"}


def move(doc: Doc) -> str:
    """`## move` 이관 안내 — 좌우 대응 지도. 왼쪽 AS IS 카드 ─[이동 방식]▶ 오른쪽 TO BE 카드, 옮기지 않으면 점선 빈 카드."""
    if not doc.move_rows:
        return ""
    head = ('<div class="mv-row mv-head">'
            f'<p class="mv-side as"><span class="tag">AS IS</span>{inline(doc.move_from)}</p><span></span>'
            f'<p class="mv-side to"><span class="tag">TO BE</span>{inline(doc.move_to)}</p></div>')
    rows = []
    for r in doc.move_rows:
        keep = r["kind"] in MOVE_KEEP
        to_cls = "mv-card to" + (" keep" if keep else "")
        to_body = (f'<span class="mv-loc">{inline(r["tobe"])}</span>' if r["tobe"] else "") + \
                  (f'<span class="mv-note">{inline(r["note"])}</span>' if r["note"] else "")
        rows.append('<li class="mv-row">'
                    f'<div class="mv-card as"><span class="mv-item">{inline(r["item"])}</span>'
                    f'<span class="mv-loc">{inline(r["asis"])}</span></div>'
                    f'<div class="mv-link{" keep" if keep else ""}"><span class="mv-kind">{inline(r["kind"])}</span></div>'
                    f'<div class="{to_cls}">{to_body}</div></li>')
    note = f'<p class="perf-src">참고: {inline(doc.move_note)}</p>' if doc.move_note else ""
    return (f'  <section class="move" aria-label="{esc(doc.move_title)}"><h2>{esc(doc.move_title)}</h2>'
            f'{head}<ol class="mv-list">{"".join(rows)}</ol>{note}</section>')


TABLE_KIND_CLS = {"신규": "new", "변경": "chg", "유지": "keep", "삭제": "del"}


def tables(doc: Doc) -> str:
    """`## tables` 테이블별 변경 사항 — 테이블마다 탭 하나(관점 탭처럼 눌러서 넘겨 본다). 줄마다 필드 · 타입 · 변경 칩 · 설명, 바뀌는 줄만 색이 다르다.
    전부 신규면 '신규 테이블', 바뀌는 줄이 하나라도 있으면 '변경', 없으면 '변경 없음' 을 카드 머리에 붙인다."""
    if not doc.tables:
        return ""
    tabs_html, panels_html = [], []
    for i, tb in enumerate(doc.tables):
        rows = tb["rows"]   # type: ignore[index]
        kinds = [r["kind"] for r in rows]   # type: ignore[union-attr]
        if kinds and all(k == "신규" for k in kinds):
            state, state_cls = "신규 테이블", "new"
        elif any(k != "유지" for k in kinds):
            n = sum(1 for k in kinds if k != "유지")
            state, state_cls = f"변경 {n}건", "chg"
        else:
            state, state_cls = "변경 없음", "keep"
        trs = []
        for r in rows:   # type: ignore[union-attr]
            cls = TABLE_KIND_CLS.get(r["kind"], "keep")
            chip = f'<span class="tb-chip {cls}">{esc(r["kind"])}</span>'
            trs.append(f'<tr class="{cls}"><th scope="row"><code>{esc(r["field"])}</code></th>'
                       f'<td class="ty">{esc(r["type"])}</td><td class="kd">{chip}</td>'
                       f'<td class="nt">{inline(r["note"])}'
                       + (f'<span class="tb-ref">→ <code>{esc(r["ref"])}</code></span>' if r.get("ref") else "")
                       + '</td></tr>')
        desc = f'<span class="tb-desc">{inline(str(tb["desc"]))}</span>' if tb["desc"] else ""
        name = esc(str(tb["name"]))
        # 탭은 테이블 이름 + 상태(신규 테이블 · 변경 n건 · 변경 없음) — 어느 테이블이 바뀌는지 탭 줄에서 먼저 읽힌다
        tabs_html.append(f'<button role="tab" id="tbtab-{i}" aria-controls="tbpanel-{i}" aria-selected="false" tabindex="-1">'
                         f'{name}<span class="tb-tab-st {state_cls}">{state}</span></button>')
        panels_html.append(f'<div class="tb-panel" role="tabpanel" id="tbpanel-{i}" aria-labelledby="tbtab-{i}" tabindex="0">'
                           f'<article class="tb-card {state_cls}"><header><span class="tb-name">{name}</span>'
                           f'{desc}<span class="tb-state {state_cls}">{state}</span></header>'
                           f'<table><tbody>{"".join(trs)}</tbody></table></article></div>')
    return (f'  <section class="tables" aria-label="{esc(doc.tables_title)}"><h2>{esc(doc.tables_title)}</h2>'
            f'<div class="tabs tb-tabs" role="tablist" aria-label="테이블 선택">{"".join(tabs_html)}</div>'
            f'{"".join(panels_html)}</section>')


ANSWER_SIDES = (("as-is", "AS IS", "as"), ("to-be", "TO BE", "to"))


def answers(doc: Doc) -> str:
    """`## answers` 질문별 답 전문 — 질문마다 접는 카드, 안에 AS IS(왼쪽)·TO BE(오른쪽) 답 원문과 메타 줄."""
    if not doc.answers:
        return ""
    items = []
    for n, it in enumerate(doc.answers, 1):
        texts, metas = it["text"], it["meta"]
        sides = []
        for key, label, cls in ANSWER_SIDES:
            if key not in texts:   # type: ignore[operator]
                continue
            meta = f'<span class="ans-meta">{inline(metas[key])}</span>' if key in metas else ""   # type: ignore[index,operator]
            sides.append(f'<article class="ans-side {cls}"><header><span class="tag">{label}</span>{meta}</header>'
                         f'<div class="md">{md_to_html(texts[key])}</div></article>')   # type: ignore[index]
        pair_cls = "ans-pair" + (" one" if len(sides) == 1 else "")
        items.append(f'<details class="ans"><summary><span class="ans-n">#{n}</span>'
                     f'<span class="ans-q">{inline(str(it["question"]))}</span></summary>'
                     f'<div class="{pair_cls}">{"".join(sides)}</div></details>')
    return (f'  <section class="answers" aria-label="{esc(doc.answers_title)}">'
            f'<h2><span>{esc(doc.answers_title)}</span>'
            f'<button class="ans-toggle" type="button" aria-pressed="false">모두 펼치기</button></h2>'
            f'{"".join(items)}</section>')


def jira(doc: Doc) -> str:
    """`## jira` — 작업 티켓 목록. 번호는 실제 Jira 링크, Initiative 는 파란 칩."""
    if not doc.jira_items:
        return ""
    rows = []
    for key, url, title, kind in doc.jira_items:
        kd = (f'<span class="kd{" initiative" if kind.lower() == "initiative" else ""}">{esc(kind)}</span>'
              if kind else "<span></span>")
        rows.append(f'<li><a class="key" href="{esc(url)}" target="_blank" rel="noopener">{esc(key)}</a>'
                    f'<span class="tt">{inline(title)}</span>{kd}</li>')
    return f'  <section class="jira" aria-label="{esc(doc.jira_title)}"><h2>{esc(doc.jira_title)}</h2><ul>{"".join(rows)}</ul></section>'


def render(doc: Doc) -> str:
    slots = {
        "TITLE": esc(doc.meta.get("title", doc.path.stem)),
        "TABS": tabs(doc),
        "PANELS": panels(doc),
        "ASISTOBE": asis_tobe(doc),
        "COMPARE": compare(doc),
        "MOVE": move(doc),
        "TABLES": tables(doc),
        "ANSWERS": answers(doc),
        "JIRA": jira(doc),
    }
    page = TEMPLATE.read_text(encoding="utf-8")
    for k, v in slots.items():
        page = page.replace("{{" + k + "}}", v)
    left = re.findall(r"\{\{[A-Z]+\}\}", page)
    if left:
        raise SystemExit(f"템플릿 자리 {left} 를 채우지 못했다")
    return page


BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
]
BROWSER_NAMES = ["msedge", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome"]


def find_browser(explicit: Optional[str] = None) -> Optional[str]:
    """정적 빌드에 쓸 크로미엄 계열 브라우저 — 인자 > 환경 변수 SYSTEM_DASHBOARD_BROWSER > 알려진 경로 > PATH."""
    for cand in [explicit, os.environ.get("SYSTEM_DASHBOARD_BROWSER")]:
        if cand:
            return cand if Path(cand).is_file() else shutil.which(cand)
    for p in BROWSERS:
        if Path(p).is_file():
            return p
    for name in BROWSER_NAMES:
        found = shutil.which(name)
        if found:
            return found
    return None


def _merge_style(tag: str, extra: str) -> str:
    """태그 문자열의 style 속성에 extra 를 덧붙인다(없으면 만든다)."""
    m = re.search(r'\sstyle="([^"]*)"', tag)
    if m:
        joined = (m.group(1).rstrip().rstrip(";") + ";" + extra) if m.group(1).strip() else extra
        return tag[:m.start()] + f' style="{joined}"' + tag[m.end():]
    return tag[:-1] + f' style="{extra}">'


def freeze(dom: str) -> str:
    """헤드리스 브라우저가 그린 DOM → 정적 페이지. 탭 패널의 hidden 을 풀어 스크립트가 없는 뷰어는 전부 차례로 보고,
    구조도 칸은 그린 폭으로 고정해 선과 카드가 어긋나지 않게 한다."""
    page = dom if dom.lstrip().lower().startswith("<!doctype") else "<!doctype html>\n" + dom
    page = re.sub(r'(<div class="(?:tb-)?panel" role="tabpanel"[^>]*?)\s+hidden(?:="")?(?=[\s>])', r"\1", page)

    def fix_canvas(m: "re.Match[str]") -> str:
        tag = m.group(0)
        w = re.search(r'data-w="(\d+)"', tag)
        return _merge_style(tag, f"width:{w.group(1)}px;min-width:0") if w else tag
    page = re.sub(r'<div class="arch-canvas[^"]*"[^>]*>', fix_canvas, page)
    return page


def prerender(page: str, browser: str, out_dir: Path) -> "tuple[Optional[str], str]":
    """임시 파일로 저장한 동적 페이지를 헤드리스로 열어 mermaid 그림·구조도 선이 그려진 DOM 을 받는다.
    돌려주는 값은 (정적 HTML 또는 None, 사람에게 보일 한 줄)."""
    with tempfile.TemporaryDirectory(prefix="system-dashboard-") as tmp:
        tmpd = Path(tmp)
        src = tmpd / "page.html"
        src.write_text(page.replace('<html lang="ko">', '<html lang="ko" data-static="1">', 1), encoding="utf-8")
        cmd = [browser, "--headless=new", "--disable-gpu", "--no-first-run", "--disable-extensions",
               "--hide-scrollbars", f"--user-data-dir={tmpd / 'profile'}", "--window-size=1400,900",
               "--virtual-time-budget=30000", "--dump-dom", src.resolve().as_uri()]
        if os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() == 0:
            cmd.insert(1, "--no-sandbox")
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=180)
        except (OSError, subprocess.TimeoutExpired) as e:
            return None, f"헤드리스 브라우저 실행 실패({type(e).__name__}) — 동적 페이지로 만든다"
        dom = r.stdout.decode("utf-8", errors="replace")
        if "<html" not in dom:
            return None, f"헤드리스 브라우저가 DOM 을 내지 않았다(rc={r.returncode}) — 동적 페이지로 만든다"
        total = len(re.findall(r'<pre class="mermaid"', dom))
        drawn = len(re.findall(r'<pre class="mermaid"[^>]*data-processed="true"[^>]*>\s*<svg', dom))
        if total and drawn < total:
            return None, f"그림 {total}개 중 {drawn}개만 그려졌다(CDN 에 닿지 못했나) — 동적 페이지로 만든다"
        return freeze(dom), f"정적 빌드: 그림 {drawn}개를 미리 그려 넣었다 (브라우저 {Path(browser).name})"


def _git_root(path: Path) -> Optional[Path]:
    """path 를 품은 git 작업 트리의 맨 위 폴더 — 없으면 None. `.git` 폴더·파일(worktree)을 위로 찾는다."""
    for p in [path, *path.parents]:
        if (p / ".git").exists():
            return p
    return None


def main(argv: List[str]) -> int:
    utf8_stdio()
    force = "--force" in argv
    dynamic = "--dynamic" in argv
    args = [a for a in argv if a not in ("--force", "--dynamic")]
    browser_arg: Optional[str] = None
    if "--browser" in args:
        k = args.index("--browser")
        if k + 1 >= len(args):
            print(__doc__.strip(), file=sys.stderr)
            return 2
        browser_arg = args[k + 1]
        del args[k:k + 2]
    out: Optional[Path] = None
    if "-o" in args:
        k = args.index("-o")
        if k + 1 >= len(args):
            print(__doc__.strip(), file=sys.stderr)
            return 2
        out = Path(args[k + 1])
        del args[k:k + 2]
    if len(args) != 1:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    src = Path(args[0])
    if not src.is_file():
        print(f"파일이 없다: {src}", file=sys.stderr)
        return 2

    doc = parse_document(src)
    print(report(doc))
    if doc.fails and not force:
        print("\nFAIL 이 있어 빌드하지 않았다 — dashboard.md 를 고친 뒤 다시 돌린다 (무시하려면 --force)")
        return 1

    out = out or src.with_suffix(".html")
    repo = _git_root(out.resolve().parent)
    if repo:
        print(f"\n알림: 출력이 git 작업 트리({repo}) 안에 있다 — 분석하는 개발 레포라면 레포 밖 폴더로 옮긴다")
    page = render(doc)
    note = "동적 페이지: 열 때 CDN 의 mermaid.js 로 그린다 (--dynamic)"
    if not dynamic:
        browser = find_browser(browser_arg)
        if browser:
            static, note = prerender(page, browser, out.resolve().parent)
            if static:
                page = static
        else:
            note = "정적 빌드를 못 했다: 크로미엄 계열 브라우저(Edge·Chrome·Chromium)를 못 찾았다 — 동적 페이지로 만든다 (--browser <경로> 또는 SYSTEM_DASHBOARD_BROWSER)"
    out.write_text(page, encoding="utf-8")
    print(f"\n{note}")
    print(f"빌드함 → {out.resolve().as_uri()}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
