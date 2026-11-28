#!/usr/bin/env bash
# 앱(웹페이지)을 gh-pages 브랜치에 게시해요.
#  - docs/ 의 화면 파일과 관심종목 결과를 _site/ 에 덮어쓰고
#  - _site/ 전체를 gh-pages 브랜치에 "커밋 1개"로 강제 덮어쓰기 (매일 수천 개 파일이 쌓여 저장소가 커지는 것을 막음)
# GitHub Actions 안에서 실행 (GH_TOKEN, GITHUB_REPOSITORY 필요)
set -euo pipefail

SITE="${1:-_site}"
mkdir -p "$SITE"
cp -r docs/. "$SITE"/
touch "$SITE/.nojekyll"

cd "$SITE"
rm -rf .git
git init -q -b gh-pages
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add -A
git commit -qm "앱 게시 $(TZ=Asia/Seoul date '+%F %H:%M')"
git push -q -f "https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git" gh-pages
rm -rf .git
echo "[게시] gh-pages 브랜치에 앱을 올렸어요: $(find . -type f | wc -l)개 파일"
