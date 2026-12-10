#!/usr/bin/env bash
# 재무·실적 분석 결과(docs/data/fin)와 앱 화면 파일만 gh-pages(앱)에 바로 반영해요.
#  - 전체를 다시 게시하는 publish_site.sh 보다 훨씬 빠름 (파일을 풀지 않고 git 으로 몇 개만 바꿔 끼움)
#  - fundamentals 워크플로 안에서 실행 (actions/checkout 이 저장해 둔 인증으로 push)
set -euo pipefail

export GIT_AUTHOR_NAME="github-actions[bot]" GIT_COMMITTER_NAME="github-actions[bot]"
export GIT_AUTHOR_EMAIL="41898282+github-actions[bot]@users.noreply.github.com"
export GIT_COMMITTER_EMAIL="$GIT_AUTHOR_EMAIL"

for attempt in 1 2 3; do
  if ! git fetch -q --depth 1 origin gh-pages 2>/dev/null; then
    echo "[게시] gh-pages 브랜치가 없어요 → 건너뜀 (Pages가 main/docs 라면 커밋만으로 반영돼요)"
    exit 0
  fi
  base=$(git rev-parse FETCH_HEAD)
  idx=$(mktemp)
  rm -f "$idx"
  export GIT_INDEX_FILE="$idx"
  git read-tree "$base"
  for f in docs/data/fin/*.json docs/index.html docs/sw.js; do
    [ -f "$f" ] || continue
    blob=$(git hash-object -w "$f")
    git update-index --add --cacheinfo "100644,$blob,${f#docs/}"
  done
  tree=$(git write-tree)
  unset GIT_INDEX_FILE
  rm -f "$idx"
  if [ "$tree" = "$(git rev-parse "$base^{tree}")" ]; then
    echo "[게시] 바뀐 내용 없음"
    exit 0
  fi
  commit=$(git commit-tree "$tree" -p "$base" -m "재무·실적 반영 $(TZ=Asia/Seoul date '+%F %H:%M')")
  if git push -q origin "$commit:refs/heads/gh-pages"; then
    echo "[게시] 앱(gh-pages)에 반영했어요"
    exit 0
  fi
  echo "[게시] 다른 실행과 겹쳐서 다시 시도해요 ($attempt/3)"
  sleep 5
done
echo "[게시] 반영 실패 — 다음 평일 16:00 실행 때 함께 반영돼요"
exit 1
