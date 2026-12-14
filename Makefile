.PHONY: dev build typecheck

# Update main only. A feature branch builds its own checkout, even without an upstream.
dev:
	@if [ "$$(git branch --show-current)" = main ] && git rev-parse --verify '@{upstream}' >/dev/null 2>&1; then git pull --ff-only --no-gpg-sign; fi
	app/build.sh
	open app/build/PhraseDJ.app

# Build app/build/PhraseDJ.app from this checkout.
build:
	app/build.sh

typecheck:
	tools/setup.sh
	uvx ty@1.4.0 check --python stems/.venv/bin/python --error deprecated \
		--extra-search-path phrasing --extra-search-path stems --extra-search-path autodj \
		--extra-search-path gridbench --extra-search-path djson --extra-search-path stembench \
		--extra-search-path tools *.py autodj phrasing stems djson tools gridbench stembench
	swift build --package-path app --arch arm64 -Xswiftc -warnings-as-errors
