# -*- coding: utf-8 -*-
"""data/words.txt 생성 스크립트 (초성 퀴즈 단어 판정용 한국어 사전).

원본: korean-word-game/db 의 kr_korean.csv (국립국어원 표준국어대사전 표제어+품사, 2018-11-13 수집)
      https://github.com/korean-word-game/db  (README: 낱말·품사 수집물로 저작권 제한 없음)
      같은 목록이 han-dle/pd-korean-noun-list-for-wordles (CC0-1.0) 에도 들어 있습니다.

처리:
  1) 표제어에서 표준국어대사전의 합성어 경계 표시 '^' 와 하이픈 '-', 공백을 지웁니다.
     (예: '아이스-크림' -> '아이스크림', '가감^소거법' -> '가감소거법')
  2) 한글 음절(가~힣)로만 이뤄진 표제어만 남깁니다. (한자·숫자·라틴문자 표제어 제외)
  3) 게임의 초성 문제가 2~3글자 초성(2~3음절 단어만 초성 일치 가능)이므로 2~3음절 표제어만 남깁니다.
  4) 품사가 일반 어휘(명사·동사·형용사·부사·대명사·수사·관형사·감탄사·의존명사·보조용언)인 것만 남깁니다.
     (방언·북한어·옛말·인명·지명·책명 등 전문 표기만 있는 항목 제외)
  5) 중복 제거 후 가나다순 정렬, 한 줄에 한 단어로 저장.

사용법:
  python3 tools/build_words.py /path/to/kr_korean.csv [출력경로]
"""
import csv
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT = os.path.join(ROOT, "data", "words.txt")

# 일반 어휘 품사 (여러 품사가 붙은 표제어는 하나라도 해당하면 포함)
CORE_POS = {
    "명사", "동사", "형용사", "부사", "관형사", "감탄사", "대명사", "수사", "의존명사",
    "보조형용사", "보조동사", "관형사·명사", "명사·부사", "감탄사·명사", "수사·관형사",
    "의존명사·조사", "관형사·감탄사", "대명사·감탄사", "수사·관형사·명사", "대명사·관형사",
    "부사·감탄사", "동사·형용사", "대명사·부사",
}
MIN_LEN, MAX_LEN = 2, 3


def build(src_path, out_path=DEFAULT_OUT):
    words = set()
    with open(src_path, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.reader(f):
            if len(row) < 2:
                continue
            word, pos = row[0].strip(), row[1].strip()
            if pos not in CORE_POS:
                continue
            word = word.replace("^", "").replace("-", "").replace(" ", "")
            if not re.fullmatch(r"[가-힣]+", word):
                continue
            if not (MIN_LEN <= len(word) <= MAX_LEN):
                continue
            words.add(word)
    out = sorted(words)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out))
    return out


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    result = build(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else DEFAULT_OUT)
    size = os.path.getsize(sys.argv[2] if len(sys.argv) > 2 else DEFAULT_OUT)
    print("단어 %d개 · %d bytes -> %s" % (len(result), size, sys.argv[2] if len(sys.argv) > 2 else DEFAULT_OUT))
