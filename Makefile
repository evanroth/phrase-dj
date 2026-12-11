.PHONY: dev build

# Pull the latest main, build the app and open it.
dev:
	git pull --ff-only
	app/build.sh
	open app/build/PhraseDJ.app

# Build app/build/PhraseDJ.app from this checkout.
build:
	app/build.sh
